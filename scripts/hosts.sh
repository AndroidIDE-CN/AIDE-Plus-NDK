#!/usr/bin/env bash
set -euo pipefail
export LC_ALL=C TZ=UTC SOURCE_DATE_EPOCH=946684800
work=$PWD/.work
ndk=$work/bootstrap/android-ndk-r29
tc=$ndk/toolchains/llvm/prebuilt/linux-x86_64
out=$work/hosts
src=$work/src
tag=$1
python3 -m packager.sources prepare "$tag"
mkdir -p "$out"/{bin,shaders,licenses,sources}
unzip -q "$work/android-ndk-$tag-linux"*.zip -d "$work/original"
base=$work/original/android-ndk-$tag
tools=$base/prebuilt/linux-x86_64/bin
orig=$base/toolchains/llvm/prebuilt/linux-x86_64
versions=$out/versions
mkdir -p "$versions"
for name in make yasm; do
  if [[ -x $tools/$name ]]; then "$tools/$name" --version | sed -n '1p' > "$versions/$name"; fi
done
if [[ -x $base/shader-tools/linux-x86_64/glslc ]]; then
  "$base/shader-tools/linux-x86_64/glslc" --version > "$versions/glslc"
fi
cat "$versions"/*
python3 -m packager.sources hosts "$tag"
cp "$work/host-revisions.json" "$out/"
export CC=$tc/bin/aarch64-linux-android28-clang CXX=$tc/bin/aarch64-linux-android28-clang++
export AR=$tc/bin/llvm-ar RANLIB=$tc/bin/llvm-ranlib STRIP=$tc/bin/llvm-strip
export CFLAGS="-O2 -fPIE -ffile-prefix-map=$PWD=/aide -Wno-error=implicit-function-declaration -Wno-error=incompatible-pointer-types"
export LDFLAGS='-pie -Wl,-z,max-page-size=16384'
for name in make yasm; do
  [[ -d $src/$name ]] || continue
  if [[ $name == make ]] && compgen -G "$work/make-*.tar.gz" >/dev/null; then
    cp "$work"/make-*.tar.gz "$out/sources/"
  else
    git -C "$src/$name" archive --prefix="$name/" HEAD | gzip -n > "$out/sources/$name.tar.gz"
  fi
  mkdir -p "$out/licenses/$name"
  for file in COPYING Artistic.txt BSD.txt GNU_GPL-2.0 GNU_LGPL-2.0 NOTICE; do
    if [[ -f $src/$name/$file ]]; then cp "$src/$name/$file" "$out/licenses/$name/"; fi
  done
  (
    cd "$src/$name"
    # Git checkout gives Makefile.am a newer timestamp than the pre-generated
    # Makefile.in. Refresh every generated input to avoid running maintainer
    # rules that require gnulib's intentionally omitted m4 files.
    find . -type f -name Makefile.in -exec touch {} +
    # GNU Make 3.81's 2006 config.sub predates aarch64. Use the copy in
    # the same NDK's pinned AOSP binutils sources, never a moving branch.
    if [[ -f config/config.sub ]] && ! bash config/config.sub aarch64-linux-android >/dev/null 2>&1; then
      cp "$src"/binutils/binutils-*/config.sub config/config.sub
    fi
    config=()
    if [[ $name == make ]]; then
      # make 4.3 uses confstr(_CS_PATH) in its posix_spawn branch, absent on bionic.
      config+=(--disable-posix-spawn)
      job=src/job.c
      if [[ ! -f $job ]]; then job=job.c; fi
      sed -i 's|default_shell\(\[\]\)\? = "/bin/sh"|default_shell\1 = "/system/bin/sh"|' "$job"
      if [[ $job == job.c ]]; then export CFLAGS="$CFLAGS -fcommon -D__alloca=__builtin_alloca -D__stat=stat"; fi
    fi
    CC_FOR_BUILD=cc BUILD_CC=cc bash configure "${config[@]}" --host=aarch64-linux-android --build=x86_64-linux-gnu \
      --disable-nls --disable-dependency-tracking --disable-maintainer-mode --without-guile --disable-rpath --prefix=/system
    if [[ $name == make ]]; then
      if [[ -f lib/Makefile ]]; then make -j4 -C lib; fi
      if [[ -f glob/Makefile ]]; then make -j4 -C glob; fi
      # maintMakefile adds GCC-only diagnostics even with maintainer mode off.
      make -j4 make MAKE_CFLAGS= MAKE_MAINTAINER_MODE=
      "$STRIP" -o "$out/bin/make" make
    else
      # tasm.c includes license.c without a Makefile dependency on it.
      make license.c CC_FOR_BUILD=cc
      make -j4 yasm vsyasm ytasm CC_FOR_BUILD=cc
      for tool in yasm vsyasm ytasm; do "$STRIP" -o "$out/bin/$tool" "$tool"; done
    fi
  )
done
if [[ -d $src/binutils ]]; then
  bash scripts/binutils.sh "$base" "$src/binutils" "$out"
fi
unset CC CXX AR RANLIB CFLAGS LDFLAGS
if [[ -d $src/shaderc ]]; then
  # Python 3 already performs universal newline translation. Its obsolete
  # rU spelling was removed in Python 3.11, but old SPIRV-Tools still uses it.
  if [[ -f $src/spirv-tools/utils/update_build_version.py ]]; then
    sed -i "s/mode='rU'/mode='r'/g" "$src/spirv-tools/utils/update_build_version.py"
  fi
  # These glslang versions store an allocator reference that cannot be
  # rebound. The unused setter attempts private copy assignment and fails
  # with current Clang. Delete that exact invalid definition; any real
  # caller will cause a build error rather than silently change semantics.
  pool=$src/glslang/glslang/Include/PoolAlloc.h
  if [[ -f $pool ]]; then
    sed -i '/void setAllocator(TPoolAllocator\* a) { allocator = \*a; }/d' "$pool"
  fi
  cmake -G Ninja -S "$src/shaderc" -B "$work/shader-build" \
    -DCMAKE_TOOLCHAIN_FILE="$ndk/build/cmake/android.toolchain.cmake" -DANDROID_ABI=arm64-v8a \
    -DANDROID_PLATFORM=android-28 -DANDROID_STL=c++_static -DCMAKE_BUILD_TYPE=Release \
    -DSHADERC_THIRD_PARTY_ROOT_DIR="$src" -DSPIRV-Headers_SOURCE_DIR="$src/spirv-headers" \
    -DSHADERC_SKIP_TESTS=ON -DSHADERC_SKIP_EXAMPLES=ON -DSHADERC_SKIP_COPYRIGHT_CHECK=ON \
    -DSPIRV_SKIP_TESTS=ON -DSHADERC_ENABLE_WGSL_OUTPUT=OFF -DENABLE_GLSLANG_BINARIES=OFF \
    -DCMAKE_CXX_FLAGS="-ffile-prefix-map=$PWD=/aide" -DCMAKE_EXE_LINKER_FLAGS='-pie -Wl,--as-needed -Wl,-z,max-page-size=16384'
  shader_targets=(glslc_exe)
  for exe in spirv-{as,dis,val,opt,cfg,link,reduce}; do
    if [[ -f $base/shader-tools/linux-x86_64/$exe ]]; then shader_targets+=("$exe"); fi
  done
  ninja -C "$work/shader-build" -j4 "${shader_targets[@]}"
  for exe in glslc "${shader_targets[@]:1}"; do
    file=$(find "$work/shader-build" -type f -name "$exe" -print -quit)
    "$STRIP" --strip-unneeded "$file" -o "$out/shaders/$exe"
  done
  for dir in shaderc spirv-headers spirv-tools glslang; do
    mkdir -p "$out/licenses/$dir"
    git -C "$src/$dir" archive --prefix="$dir/" HEAD | gzip -n > "$out/sources/$dir.tar.gz"
    licenses=("$src/$dir"/LICENSE*)
    if [[ -f ${licenses[0]} ]]; then
      cp "${licenses[@]}" "$out/licenses/$dir/"
    elif [[ $dir == glslang ]]; then
      # Older glslang has per-file BSD/MIT notices but no root LICENSE.
      # Preserve the full original text of every tracked file carrying a
      # copyright notice, as well as the exact source archive above.
      python3 - "$src/$dir" "$out/licenses/$dir/SOURCE-NOTICES.txt" <<'PY'
from pathlib import Path
import subprocess
import sys

source, output = map(Path, sys.argv[1:])
names = subprocess.check_output(['git', '-C', str(source), 'ls-files', '-z']).decode().split('\0')
notices = []
for name in names:
    path = source / name
    if not path.is_file():
        continue
    text = subprocess.check_output(['git', '-C', str(source), 'show', 'HEAD:' + name]).decode(errors='replace')
    if 'copyright' in text.lower():
        notices.append(name + '\n' + text)
if not notices:
    raise ValueError('glslang source contains no copyright notices')
output.write_text('\n\n'.join(notices))
PY
    else
      echo "error: missing upstream license for $dir" >&2
      exit 1
    fi
  done
fi
chmod 755 "$out"/bin/*
if [[ -f $out/shaders/glslc ]]; then chmod 755 "$out"/shaders/*; fi
cp scripts/hosts.sh "$out/sources/"
tar -C "$work" -czf hosts.tar.gz hosts
