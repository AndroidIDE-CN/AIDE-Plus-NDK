#!/usr/bin/env bash
set -euo pipefail
export SOURCE_DATE_EPOCH=946684800 LC_ALL=C TZ=UTC
work=$PWD/.work
ndk=$work/bootstrap/android-ndk-r29
bin=$ndk/toolchains/llvm/prebuilt/linux-x86_64/bin
src=$work/llvm-project
native=$work/native
cross=$work/cross
result=$work/llvm
projects='clang;lld;clang-tools-extra;lldb'
if [[ -f $work/lock.json ]]; then
  major=$(jq -r '.version | split(".")[0]' "$work/lock.json")
  if ((major <= 9)); then
    projects=clang
    if ((major >= 7)); then projects+=';lld'; fi
  elif ((major >= 14)) && [[ $TAG != r24 ]]; then projects+=';bolt'; fi
fi
common=(-G Ninja -S "$src/llvm" -DCMAKE_BUILD_TYPE=Release
  -DLLVM_ENABLE_PROJECTS="$projects" -DLLVM_TARGETS_TO_BUILD='AArch64;ARM;X86;RISCV'
  -DLLVM_INCLUDE_TESTS=OFF -DLLVM_INCLUDE_BENCHMARKS=OFF -DLLVM_INCLUDE_EXAMPLES=OFF
  -DLLVM_INCLUDE_DOCS=OFF -DLLVM_ENABLE_LIBXML2=OFF -DLLVM_ENABLE_ZSTD=OFF
  -DLLVM_ENABLE_TERMINFO=OFF -DLLVM_ENABLE_LIBEDIT=OFF -DLLVM_ENABLE_LIBCXX=OFF
  -DLLVM_ENABLE_BINDINGS=OFF -DLLVM_ENABLE_LIBPFM=OFF -DLLVM_ENABLE_LTO=OFF
  -DLLVM_APPEND_VC_REV=OFF -DLLVM_PARALLEL_LINK_JOBS=1 -DLLVM_ENABLE_FFI=OFF
  -DLLDB_ENABLE_PYTHON=OFF -DLLDB_ENABLE_CURSES=OFF -DLLDB_ENABLE_LIBEDIT=OFF
  -DLLDB_ENABLE_LUA=OFF -DLLDB_ENABLE_LZMA=OFF -DLLDB_ENABLE_LIBXML2=OFF
  -DLLDB_ENABLE_SWIG=OFF -DBOLT_ENABLE_RUNTIME=OFF)

case $1 in
  configure)
    python3 -m packager.sources llvm
    if ((major <= 14)); then
      # Old LLVM relied on a transitive include removed from current libstdc++.
      sed -i '1i#include <cstdint>' "$src/llvm/include/llvm/Support/Signals.h"
    fi
    if ((major >= 11 && major <= 17)); then
      # libc++ deliberately does not provide char_traits<unsigned char>.
      # LLVM 17's GDB remote server used basic_string<uint8_t> for zeroed
      # register data, so use a byte-compatible std::string explicitly.
      zeros="$src/lldb/source/Plugins/Process/gdb-remote/GDBRemoteCommunicationServerLLGS.cpp"
      if [[ -f $zeros ]] && grep -q 'std::basic_string<uint8_t> zeros' "$zeros"; then
        sed -i 's/std::basic_string<uint8_t> zeros/std::string zeros/' "$zeros"
        sed -i 's/AppendHexValue(response, zeros.data(), zeros.size(), false);/AppendHexValue(response, reinterpret_cast<const uint8_t *>(zeros.data()), zeros.size(), false);/' "$zeros"
      fi
      # Bionic intentionally leaves FILE (__sFILE) opaque.  The reproducer
      # serializer's generic pointer overload otherwise instantiates a
      # sizeof(FILE) expression even though only the pointer identity is
      # needed for LLDB's recording path.
      repro="$src/lldb/include/lldb/Utility/ReproducerInstrumentation.h"
      if [[ -f $repro ]] && ! grep -qF 'void Serialize(FILE *t)' "$repro"; then
        python3 - "$repro" <<'PY'
from pathlib import Path
import sys
path = Path(sys.argv[1])
text = path.read_text()
text = text.replace('#include <type_traits>', '#include <cstdio>\n#include <type_traits>', 1)
marker = 'private:\n  /// Serialize pointers.'
insert = '''private:
  void Serialize(FILE *t) {
    unsigned idx = m_tracker.GetIndexForObject(t);
    Serialize(idx);
  }

  /// Serialize pointers.'''
if marker not in text:
    raise SystemExit('missing Serializer private marker')
path.write_text(text.replace(marker, insert, 1))
PY
      fi
      sancov="$src/llvm/tools/sancov/sancov.cpp"
      if [[ -f $sancov ]]; then
        sed -i -e 's/createOrDie({{ClBlacklist}}/createOrDie({std::string(ClBlacklist)}/' \
               -e 's/createOrDie({{ClIgnorelist}}/createOrDie({std::string(ClIgnorelist)}/' "$sancov"
      fi
    fi
    if ((major >= 6 && major <= 17)); then
      # Bionic's open is variadic, so taking its address is ambiguous when
      # forwarding it through LLVM's generic RetryAfterSignal template. This
      # also applies to LLVM 6–8, whose Path and Process sources use the same
      # template despite not building LLDB.
      while IFS= read -r file; do
        perl -0pi -e 's/RetryAfterSignal\((-1), (::)?open,\s*/RetryAfterSignal($1, [](const char *path, int flags, auto... mode) { return ::open(path, flags, mode...); }, /g' "$file"
      done < <(grep -rl -E --include='*.cpp' --include='*.inc' 'RetryAfterSignal\(-1, (::)?open,' "$src/llvm")
      # LLDB entered the selected build only in later revisions, and its
      # Host subtree is absent from the split LLVM 6–8 source trees.
      while IFS= read -r file; do
        perl -0pi -e 's/RetryAfterSignal\((-1), ::open,\s*/RetryAfterSignal($1, [](const char *path, int flags, auto... mode) { return ::open(path, flags, mode...); }, /g' "$file"
      done < <(grep -rl --include='*.cpp' 'RetryAfterSignal(-1, ::open,' "$src/lldb/source/Host" 2>/dev/null || true)
    fi
    if ((major <= 9)); then
      common+=(-DLLVM_TARGETS_TO_BUILD='AArch64;ARM;X86' -DCMAKE_CXX_STANDARD=14
        '-DCMAKE_CXX_FLAGS=-include cstdint -include limits -include string')
      if ((major <= 8)); then
        common+=(-DLLVM_EXTERNAL_CLANG_SOURCE_DIR="$src/clang" -DLLVM_TOOL_CLANG_BUILD=ON)
        if ((major >= 7)); then common+=(-DLLVM_EXTERNAL_LLD_SOURCE_DIR="$src/lld" -DLLVM_TOOL_LLD_BUILD=ON); fi
      fi
    fi
    cmake "${common[@]}" -B "$native" -DCMAKE_C_COMPILER=clang -DCMAKE_CXX_COMPILER=clang++ \
      -DCMAKE_CXX_FLAGS_RELEASE='-O1 -DNDEBUG' -DLLVM_ENABLE_ZLIB=OFF
    generators=(llvm-tblgen clang-tblgen llvm-config)
    if ((major >= 11)); then generators+=(lldb-tblgen); fi
    ninja -C "$native" -t targets all > "$work/targets.txt"
    for tool in clang-pseudo-gen clang-tidy-confusable-chars-gen llvm-min-tblgen; do
      if grep -q "^$tool:" "$work/targets.txt"; then generators+=("$tool"); fi
    done
    ninja -j4 -C "$native" "${generators[@]}"
    version=$(jq -r .version "$work/lock.json")
    flags="-O2 -DNDEBUG -ffile-prefix-map=$PWD=/aide"
    linker=lld
    runtime=compiler-rt
    if ((major <= 11)); then runtime=libgcc; fi
    if ((major <= 9)); then
      linker=ld
      common+=(-DLLVM_TABLEGEN="$native/bin/llvm-tblgen" -DCLANG_TABLEGEN="$native/bin/clang-tblgen"
        -DLLVM_CONFIG_PATH="$native/bin/llvm-config" -DCLANG_VERSION_PATCHLEVEL="${version##*.}")
    fi
    cmake "${common[@]}" -B "$cross" -DCMAKE_TOOLCHAIN_FILE="$ndk/build/cmake/android.toolchain.cmake" \
      '-DCROSS_TOOLCHAIN_FLAGS_LLVM_NATIVE=-DLLDB_ENABLE_LUA=OFF;-DLLDB_ENABLE_PYTHON=OFF;-DLLDB_ENABLE_SWIG=OFF' \
      -DANDROID_ABI=arm64-v8a -DANDROID_PLATFORM=android-28 -DANDROID_STL=c++_static \
      -DLLVM_NATIVE_TOOL_DIR="$native/bin" -DLLVM_HOST_TRIPLE=aarch64-linux-android \
      -DLLVM_DEFAULT_TARGET_TRIPLE=aarch64-linux-android28 -DLLVM_ENABLE_ZLIB=FORCE_ON \
      -DLLVM_VERSION_PATCH="${version##*.}" -DLLVM_VERSION_SUFFIX='' -DCLANG_VENDOR="Android ($(jq -r .revision "$work/lock.json")) " \
      -DCLANG_DEFAULT_LINKER="$linker" -DCLANG_DEFAULT_CXX_STDLIB=libc++ -DCLANG_DEFAULT_RTLIB="$runtime" \
      -DCMAKE_C_FLAGS_RELEASE="$flags" -DCMAKE_CXX_FLAGS_RELEASE="$flags" \
      -DCMAKE_EXE_LINKER_FLAGS='-Wl,-z,max-page-size=16384 -Wl,--gc-sections -pie' \
      -DCMAKE_BUILD_WITH_INSTALL_RPATH=ON -DCMAKE_INSTALL_RPATH='$ORIGIN/../lib' \
      -DLLVM_ENABLE_PIC=ON -DLLVM_ENABLE_PER_TARGET_RUNTIME_DIR=OFF
    ;;
  build)
    targets=(clang clangd clang-check clang-format clang-tidy lld lldb lldb-argdumper
      llvm-ar llvm-as llvm-cfi-verify llvm-config llvm-cov llvm-cxxfilt llvm-dis llvm-dwarfdump
      llvm-dwp llvm-link llvm-modextract llvm-nm llvm-objcopy llvm-objdump llvm-profdata
      llvm-rc llvm-readobj llvm-size llvm-strings llvm-symbolizer dsymutil sancov sanstats)
    if [[ $projects == *bolt* ]]; then targets+=(llvm-bolt merge-fdata); fi
    if ((major >= 17)); then targets+=(llvm-ifs llvm-ml); fi
    if ((major >= 18)); then targets+=(clang-scan-deps); fi
    if ((major >= 23)); then targets+=(clang-apply-replacements lldb-dap llvm-profgen); fi
    if ((major <= 9)); then
      targets=(clang llvm-ar llvm-nm llvm-readobj llvm-symbolizer llvm-as llvm-dis llvm-link llvm-cov llvm-profdata)
      if ((major >= 7)); then targets+=(lld llvm-objcopy); fi
    fi
    # End cleanly before the runner deadline. Only a time limit may be resumed.
    status=0
    timeout --signal=INT --kill-after=90 245m ninja -j4 -C "$cross" "${targets[@]}" || status=$?
    if ((status == 124)) && [[ $2 != final ]]; then
      echo 'Build will continue on the next runner'
      exit 0
    fi
    if ((status != 0)); then exit "$status"; fi
    mkdir -p "$result/bin" "$result/lib"
    # The LLDB driver links the API DSO even in a static-LLVM build.
    soname=none
    if ((major >= 11)); then
      "$bin/llvm-strip" --strip-unneeded "$cross/lib/liblldb.so" -o "$result/lib/liblldb.so"
      soname=$(patchelf --print-soname "$result/lib/liblldb.so")
      if [[ $soname != liblldb.so ]]; then
        [[ $soname =~ ^liblldb\.so\.[0-9.]+$ ]]
        ln -s liblldb.so "$result/lib/$soname"
      fi
    fi
    for name in "${targets[@]}"; do
      "$bin/llvm-strip" --strip-unneeded "$cross/bin/$name" -o "$result/bin/$name"
      if patchelf --print-needed "$result/bin/$name" | grep -Fx "$soname"; then
        if [[ $(patchelf --print-rpath "$result/bin/$name") != '$ORIGIN/../lib' ]]; then
          patchelf --page-size 16384 --set-rpath '$ORIGIN/../lib' "$result/bin/$name"
        fi
        readelf -Wd "$result/bin/$name" | grep -F '(RUNPATH)' | grep -F '[$ORIGIN/../lib]'
      fi
      chmod 755 "$result/bin/$name"
    done
    cp "$work/lock.json" "$result/"
    cp "$src/llvm/LICENSE.TXT" "$result/LLVM-LICENSE.txt"
    ;;
  checkpoint)
    cd "$work"
    df -h .
    if [[ -f llvm/lock.json ]]; then
      tar -cf - llvm | zstd -T2 -3 -o ../stage.tar.zst
    else
      tar --format=posix --exclude=.git -cf - llvm-project native cross lock.json | zstd -T2 -2 -o ../stage.tar.zst
    fi
    ;;
  *) exit 2 ;;
esac
