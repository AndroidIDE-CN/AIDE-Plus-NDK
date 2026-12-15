#!/usr/bin/env bash
# Build only the targets present in the verified Google ZIP. Build-machine
# generators must run on Ubuntu, while the installed tools run on bionic.
set -euo pipefail
base=$1
src=$2
out=$3
work=$PWD/.work
dirs=("$src"/binutils-*)
[[ ${#dirs[@]} == 1 && -f ${dirs[0]}/configure ]]
mkdir -p "$out/licenses/binutils" "$out/binutils"
git -C "$src" archive --prefix=binutils/ HEAD | gzip -n > "$out/sources/binutils.tar.gz"
cp "${dirs[0]}"/COPYING* "$out/licenses/binutils/"
cp scripts/binutils.sh "$out/sources/"
# GCC 4.9's gold source explicitly spells the directory index template
# argument to make_pair. Current libc++ rejects that spelling; construct the
# pair directly while preserving the original types and values.
python3 - "${dirs[0]}/gold/dwarf_reader.cc" <<'PY'
from pathlib import Path
import sys

source = Path(sys.argv[1])
text = source.read_text()
old = 'std::make_pair<int, std::string>(dirindex, path)'
new = 'std::pair<int, std::string>(dirindex, path)'
if text.count(old) > 1:
    raise ValueError('unexpected duplicate gold dwarf_reader make_pair')
if old in text:
    source.write_text(text.replace(old, new))
PY
# Only instantiate basic_string overloads for callers that pass a string.
# LLVM libc++ has no char_traits<uint16_t> or char_traits<uint32_t>.
python3 - "${dirs[0]}/gold/stringpool.h" <<'PY'
from pathlib import Path
import sys
header = Path(sys.argv[1])
text = header.read_text()
for signature in ('const Stringpool_char*\n  add', 'section_offset_type\n  get_offset'):
    old = signature + '(const std::basic_string<Stringpool_char>&'
    if text.count(old) != 1:
        raise ValueError('unexpected gold stringpool template: ' + signature)
    text = text.replace(old, 'template<typename Char>\n  ' + signature + '(const std::basic_string<Char>&')
header.write_text(text)
PY
# The 2.27 makefile still builds this fallback when the probe succeeds.
# Bionic defines ffsll inline in strings.h on API 28.
printf '#include <strings.h>\n' > "${dirs[0]}/gold/ffsll.c"
# The top-level binutils make clears propagated command-line overrides for
# submakes. Patch gold's generated input too, rather than relying solely on
# THREADSLIB= at the outer make invocation. Keep --enable-threads: pthread
# implementation and symbols are part of bionic's libc.
sed -i 's/THREADSLIB = -lpthread/THREADSLIB =/' "${dirs[0]}/gold/Makefile.am" "${dirs[0]}/gold/Makefile.in"
export CC_FOR_BUILD=cc CXX_FOR_BUILD=c++ AR_FOR_BUILD=ar RANLIB_FOR_BUILD=ranlib
export CFLAGS="$CFLAGS -fcommon -Wno-error=int-conversion -Wno-error=implicit-int"
export CXXFLAGS="-O2 -fPIE -std=gnu++11 -ffile-prefix-map=$PWD=/aide"
export LDFLAGS="$LDFLAGS -static-libstdc++"
for triple in aarch64-linux-android arm-linux-androideabi i686-linux-android x86_64-linux-android; do
  tools=("$base"/toolchains/*/prebuilt/linux-x86_64/bin/"$triple"-as)
  [[ -f ${tools[0]} ]] || continue
  # r19–r22 duplicate GNU tools under LLVM, but r22 removes the unqualified
  # ld entry there. Prefer the original GCC-layout directory when it exists;
  # lexical glob order otherwise picks LLVM before x86/x86_64 toolchains.
  for candidate in "${tools[@]}"; do
    if [[ $candidate != "$base/toolchains/llvm/"* ]]; then tools=("$candidate"); break; fi
  done
  original=${tools[0]%-as}
  build=$work/binutils-$triple
  mkdir -p "$build"
  (
    cd "$build"
    targets=(all-gas)
    opts=(--disable-gold --disable-ld)
    if [[ -f $original-ld.gold ]]; then
      targets+=(all-binutils all-ld all-gold all-gprof)
      opts=(--enable-gold --enable-ld --enable-threads --enable-initfini-array)
      if [[ $triple == aarch64* ]]; then opts+=(--enable-fix-cortex-a53-835769); fi
    fi
    bash "${dirs[0]}/configure" --build=x86_64-linux-gnu --host=aarch64-linux-android --target="$triple" \
      --disable-werror --disable-nls --disable-shared --disable-gdb --disable-sim --disable-readline \
      --disable-libctf --disable-plugins --without-included-gettext --prefix=/system "${opts[@]}"
    # Android bionic provides pthread symbols from libc; it has no separate
    # libpthread linker input. GNU gold wires this variable into its link.
    make -j4 MAKEINFO=true THREADSLIB= "${targets[@]}"
    install_tool() {
      "$STRIP" --strip-unneeded "$1" -o "$out/binutils/$triple-$2"
      chmod 755 "$out/binutils/$triple-$2"
    }
    install_tool gas/as-new as
    if [[ -f $original-ld.gold ]]; then
      install_tool ld/ld-new ld.bfd
      install_tool gold/ld-new ld.gold
      install_tool gold/dwp dwp
      install_tool gprof/gprof gprof
      for name in addr2line ar elfedit nm objcopy objdump ranlib readelf size strings strip c++filt; do
        case $name in
          nm|strip) exe=$name-new ;;
          c++filt) exe=cxxfilt ;;
          *) exe=$name ;;
        esac
        install_tool "binutils/$exe" "$name"
      done
      if cmp -s "$original-ld" "$original-ld.gold"; then default=gold
      elif cmp -s "$original-ld" "$original-ld.bfd"; then default=bfd
      else echo "error: unrecognized upstream ld for $triple" >&2; exit 1; fi
      ln -s "$triple-ld.$default" "$out/binutils/$triple-ld"
    fi
  )
done
test -x "$out/binutils/aarch64-linux-android-as"
