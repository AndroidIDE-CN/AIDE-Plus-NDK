"""Run NDK host tools and real build paths in an Android bionic container."""
import argparse
import subprocess
import tarfile
import tempfile
from pathlib import Path

TERMUX_IMAGE = ('termux/termux-docker@sha256:'
                '79a8f193dbe58ff951313341e5951588183b3a48debc082395939fdf415f2f32')


def smoke(archive):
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
            package.extractall(extracted, filter='data')
        target = 'aarch64-linux-android' + '28'
        script = f'''set -eu
NDK=/pkg/{root}
LLVM="$NDK/toolchains/llvm/prebuilt/linux-aarch64/bin"
PREBUILT="$NDK/prebuilt/linux-aarch64/bin"
SHADERS="$NDK/shader-tools/linux-aarch64"
"$LLVM/clang" --version
printf '#include <stdio.h>\\nint main(void) {{ puts("clang-link-run-ok"); }}\\n' > /tmp/hello.c
"$LLVM/clang" --target={target} -fuse-ld=lld -pie /tmp/hello.c -o /tmp/hello
/tmp/hello
"$PREBUILT/make" --version
"$PREBUILT/yasm" --version
"$SHADERS/glslc" --version
printf 'void main() {{ gl_Position = vec4(0.0); }}\\n' > /tmp/smoke.vert
"$SHADERS/glslc" -fshader-stage=vert /tmp/smoke.vert -o /tmp/smoke.spv
test -s /tmp/smoke.spv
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
'''
        subprocess.run([
            'docker', 'run', '--rm', '--entrypoint', '/system/bin/sh',
            '--volume', f'{extracted}:/pkg:ro', TERMUX_IMAGE, '-ec', script,
        ], check=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('archive')
    args = parser.parse_args()
    smoke(args.archive)
    print('BIONIC_SMOKE_OK')


if __name__ == '__main__':
    main()
