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
export CC_FOR_BUILD=cc CXX_FOR_BUILD=c++ AR_FOR_BUILD=ar RANLIB_FOR_BUILD=ranlib
export CFLAGS="$CFLAGS -fcommon -Wno-error=int-conversion -Wno-error=implicit-int"
export CXXFLAGS="-O2 -fPIE -std=gnu++11 -ffile-prefix-map=$PWD=/aide"
export LDFLAGS="$LDFLAGS -static-libstdc++"
for triple in aarch64-linux-android arm-linux-androideabi i686-linux-android x86_64-linux-android; do
  tools=("$base"/toolchains/*/prebuilt/linux-x86_64/bin/"$triple"-as)
  [[ -f ${tools[0]} ]] || continue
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
    make -j4 MAKEINFO=true "${targets[@]}"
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
      else echo "Unrecognized upstream ld for $triple" >&2; exit 1; fi
      ln -s "$triple-ld.$default" "$out/binutils/$triple-ld"
    fi
  )
done
test -x "$out/binutils/aarch64-linux-android-as"
