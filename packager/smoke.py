"""Run NDK host tools and real build paths in an Android bionic container."""
import argparse
import re
import subprocess
import tarfile
import tempfile
from pathlib import Path

TERMUX_IMAGE = ('termux/termux-docker@sha256:'
                '79a8f193dbe58ff951313341e5951588183b3a48debc082395939fdf415f2f32')


def smoke(archive, cmake):
    archive = Path(archive).resolve()
    with tempfile.TemporaryDirectory(prefix='ndk-smoke-') as temporary:
        extracted = Path(temporary) / 'package'
        extracted.mkdir()
        with tarfile.open(archive, 'r:xz') as package:
            names = package.getnames()
            roots = {Path(name).parts[0] for name in names if Path(name).parts}
            if len(roots) != 1 or any(Path(name).is_absolute() or '..' in Path(name).parts for name in names):
                raise ValueError('archive must contain one safe root directory')
            root = roots.pop()
            if not re.fullmatch(r'android-ndk-r\d+[a-z]?(?:-(?:beta|rc)\d+)?', root):
                raise ValueError('unexpected NDK root')
            package.extractall(extracted, filter='data')
        major = int(re.match(r'android-ndk-r(\d+)', root)[1])
        script = f'''set -eu
export PATH=/cmake/bin:/system/bin:$PATH TMPDIR=/tmp
cd /tmp
NDK=/pkg/{root}
LLVM="$NDK/toolchains/llvm/prebuilt/linux-aarch64/bin"
PREBUILT="$NDK/prebuilt/linux-aarch64/bin"
SHADERS="$NDK/shader-tools/linux-aarch64"
"$LLVM/clang" --version > clang.txt
cat clang.txt
grep -F "clang version $(head -1 "$LLVM/../AndroidVersion.txt")" clang.txt
if [ {major} -ge 18 ]; then "$LLVM/ld.lld" --version; fi
if [ {major} -ge 22 ]; then "$LLVM/lldb" --version; fi
printf '#include <stdio.h>\\nint main(void) {{ puts("clang-link-run-ok"); }}\\n' > /tmp/hello.c
GNU="$LLVM"
if [ {major} -le 18 ]; then GNU="$NDK/toolchains/aarch64-linux-android-4.9/prebuilt/linux-aarch64/bin"; fi
if [ {major} -le 23 ]; then
  printf '.text\\n.globl smoke_asm\\nsmoke_asm: ret\\n' > smoke.s
  "$GNU/aarch64-linux-android-as" -o smoke.o smoke.s
  test -s smoke.o
fi
set -- --target=aarch64-linux-android28 -v -pie /tmp/hello.c -o /tmp/hello
if [ {major} -le 18 ]; then
  set -- "$@" --gcc-toolchain="$GNU/.." -isystem "$NDK/sysroot/usr/include/aarch64-linux-android" \\
    -isystem "$NDK/sysroot/usr/include" --sysroot="$NDK/platforms/android-28/arch-arm64"
fi
if [ {major} -le 21 ]; then
  set -- "$@" -B"$GNU/../aarch64-linux-android/bin"
  linkers='default bfd gold'
elif [ {major} -eq 22 ]; then
  linkers='lld bfd gold'
else
  linkers=lld
fi
for ld in $linkers; do
  flag=
  if [ "$ld" != default ]; then flag="-fuse-ld=$ld"; fi
  "$LLVM/clang" "$@" $flag -Wl,-v >link.log 2>&1 || {{ cat link.log; exit 1; }}
  cat link.log
  case $ld in
    lld) grep -F ld.lld link.log ;;
    bfd) grep -F 'GNU ld' link.log ;;
    gold) grep -F 'GNU gold' link.log ;;
    default) grep -E 'GNU (ld|gold)' link.log ;;
  esac
  test "$(/tmp/hello)" = clang-link-run-ok
  echo "clang-link-run-ok $ld"
done
for tool in "$PREBUILT/make" "$PREBUILT/yasm" "$SHADERS/glslc"; do
  ref="$NDK/sources/aide-plus-host-tools/versions/${{tool##*/}}"
  if [ "$tool" != "$PREBUILT/make" ] && ! test -e "$tool" && ! test -f "$ref"; then continue; fi
  "$tool" --version > version.txt
  cat version.txt
  if test -f "$ref"; then
    case "$tool" in
      */glslc) for component in shaderc spirv-tools; do
        set -- $(grep "^$component " "$ref")
        grep -F "$1 $2 " version.txt
      done ;;
      *) test "$(head -1 "$ref")" = "$(head -1 version.txt)" ;;
    esac
  fi
done
if test -x "$SHADERS/glslc"; then
printf '#version 450\\nvoid main() {{ gl_Position = vec4(0.0); }}\\n' > /tmp/smoke.vert
"$SHADERS/glslc" -fshader-stage=vert /tmp/smoke.vert -o /tmp/smoke.spv
test -s /tmp/smoke.spv
fi
mkdir -p /tmp/ndk-smoke/jni
cat > /tmp/ndk-smoke/jni/hello.c <<'EOF'
#include <jni.h>
JNIEXPORT jint JNICALL JNI_OnLoad(JavaVM *vm, void *reserved) {{ return JNI_VERSION_1_6; }}
EOF
cat > /tmp/ndk-smoke/jni/Android.mk <<'EOF'
LOCAL_PATH := $(call my-dir)
include $(CLEAR_VARS)
LOCAL_MODULE := smoke
LOCAL_SRC_FILES := hello.c
include $(BUILD_SHARED_LIBRARY)
EOF
cat > /tmp/ndk-smoke/Application.mk <<'EOF'
APP_ABI := arm64-v8a
APP_PLATFORM := android-28
EOF
if [ {major} -le 18 ]; then echo 'NDK_TOOLCHAIN_VERSION := clang' >> /tmp/ndk-smoke/Application.mk; fi
"$NDK/ndk-build" NDK_PROJECT_PATH=null APP_BUILD_SCRIPT=/tmp/ndk-smoke/jni/Android.mk \\
  NDK_OUT=/tmp/ndk-smoke/obj NDK_LIBS_OUT=/tmp/ndk-smoke/libs NDK_DEBUG=0 \\
  NDK_APPLICATION_MK=/tmp/ndk-smoke/Application.mk V=1 -j2
test -s /tmp/ndk-smoke/libs/arm64-v8a/libsmoke.so
cat > /tmp/ndk-smoke/CMakeLists.txt <<'EOF'
cmake_minimum_required(VERSION 3.10)
project(smoke C)
add_library(smoke SHARED jni/hello.c)
EOF
cmake -G Ninja -S /tmp/ndk-smoke -B /tmp/cmake-smoke \\
  -DCMAKE_TOOLCHAIN_FILE="$NDK/build/cmake/android.toolchain.cmake" \\
  -DANDROID_ABI=arm64-v8a -DANDROID_PLATFORM=android-28 -DANDROID_TOOLCHAIN=clang
cmake --build /tmp/cmake-smoke --verbose
test -s /tmp/cmake-smoke/libsmoke.so
'''
        subprocess.run([
            'docker', 'run', '--rm', '--network=none', '--tmpfs', '/tmp:exec,mode=1777', '--entrypoint', '/system/bin/sh',
            '--volume', f'{extracted}:/pkg:ro', '--volume', f'{Path(cmake).resolve()}:/cmake:ro', TERMUX_IMAGE, '-ec', script,
        ], check=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('archive')
    parser.add_argument('--cmake', required=True)
    args = parser.parse_args()
    smoke(args.archive, args.cmake)
    print('BIONIC_SMOKE_OK')


if __name__ == '__main__':
    main()
