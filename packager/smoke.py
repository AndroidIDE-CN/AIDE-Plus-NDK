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
        target = 'aarch64-linux-android28'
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
"$LLVM/ld.lld" --version
"$LLVM/lldb" --version
printf '#include <stdio.h>\\nint main(void) {{ puts("clang-link-run-ok"); }}\\n' > /tmp/hello.c
"$LLVM/clang" --target={target} -v -fuse-ld=lld -pie /tmp/hello.c -o /tmp/hello 2>link.log || {{ cat link.log; exit 1; }}
grep -F ld.lld link.log
/tmp/hello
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
"$NDK/ndk-build" NDK_PROJECT_PATH=/tmp/ndk-smoke APP_BUILD_SCRIPT=/tmp/ndk-smoke/jni/Android.mk \\
  NDK_APPLICATION_MK=/tmp/ndk-smoke/Application.mk -j2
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
