#!/bin/bash
# Static GnuTLS for MariaDB's client programs on macOS (Devid D-071), with the nettle, GMP and
# libtasn1 it needs, for the runner's arch and macOS 12 and later. MariaDB's client library cannot use
# the wolfSSL that its server has, and OpenSSL 3 (Apache-2.0) does not fit MariaDB's GPL-2.0-only;
# these four do. MariaDB's own Linux archives have GnuTLS too.
#   scripts/build-gnutls.sh <dir> -> <dir>/include, <dir>/lib/libgnutls-all.a (all four in one),
#   <dir>/lib/lib{nettle,hogweed}.a, <dir>/LICENSES and <dir>/versions ("<name> <version> <url> <sha256>")
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DEPS="$(mkdir -p "${1:?usage: build-gnutls.sh <dir>}" && cd "$1" && pwd)"
[ ! -f "$DEPS/done" ] || exit 0
SRC="$DEPS/src"
ARCH="$(uname -m)"
JOBS="$(sysctl -n hw.ncpu)"
mkdir -p "$SRC" "$DEPS/lib/pkgconfig" "$DEPS/LICENSES"
rm -f "$DEPS/versions"
export MACOSX_DEPLOYMENT_TARGET=12.0 SDKROOT="$(xcrun --show-sdk-path)"
export CFLAGS="-O2 -mmacosx-version-min=12.0" CPPFLAGS="-I$DEPS/include" LDFLAGS="-L$DEPS/lib"
# pkg-config may find these libraries and no others: Homebrew, which is on the runner and on no user's
# Mac, has nettle and libtasn1 too.
unset PKG_CONFIG_PATH
export PKG_CONFIG_LIBDIR="$DEPS/lib/pkgconfig"

dep() { # <name> "<license files>" <configure arguments...>
  local name="$1" licenses="$2" ver url sha tar dir f
  read -r ver url sha <<<"$(python3 "$ROOT/scripts/db.py" source "$name")"
  tar="$SRC/$(basename "$url")" dir="$SRC/$name-$ver"
  [ -f "$tar" ] || curl -fsSL --retry 5 --retry-delay 5 --retry-all-errors -o "$tar" "$url"
  echo "$sha  $tar" | shasum -a 256 -c -
  rm -rf "$dir" && mkdir "$dir" && tar xf "$tar" -C "$dir" --strip-components=1
  (cd "$dir" && ./configure --prefix="$DEPS" --libdir="$DEPS/lib" --enable-static --disable-shared "${@:3}" &&
    make -j"$JOBS" && make install) > "$SRC/$name.log" 2>&1 || { tail -40 "$SRC/$name.log" >&2; exit 1; }
  for f in $licenses; do cp "$dir/$f" "$DEPS/LICENSES/$name-$(basename "$f").txt"; done
  echo "$name $ver $url $sha" >> "$DEPS/versions"
}

# Built for any CPU of the arch, not for the runner's: the generic code on Apple silicon; on Intel
# GMP's fat build, which picks at run time, as nettle's does. Without it GMP is tuned to the build
# machine and may not start on an older Mac.
if [ "$ARCH" = arm64 ]; then gmp=(--build=aarch64-apple-darwin); else gmp=(--build=x86_64-apple-darwin --enable-fat); fi
dep gmp "COPYINGv2 COPYINGv3 COPYING.LESSERv3" "${gmp[@]}" --with-pic
dep nettle "COPYINGv2 COPYINGv3 COPYING.LESSERv3" --enable-fat --disable-documentation --disable-openssl
dep libtasn1 "COPYING.LESSERv2" --disable-doc
export NETTLE_CFLAGS="-I$DEPS/include" NETTLE_LIBS="-L$DEPS/lib -lnettle" HOGWEED_CFLAGS="-I$DEPS/include" \
  HOGWEED_LIBS="-L$DEPS/lib -lhogweed -lnettle -lgmp" GMP_CFLAGS="-I$DEPS/include" GMP_LIBS="-L$DEPS/lib -lgmp"
dep gnutls "COPYING.LESSERv2" \
  --with-included-unistring --without-p11-kit --without-idn --without-brotli --without-zstd --without-zlib \
  --without-tpm --without-tpm2 --disable-tools --disable-tests --disable-doc --disable-cxx --disable-nls \
  --disable-libdane --disable-heartbeat-support --with-default-trust-store-file=/etc/ssl/cert.pem
libtool -static -o "$DEPS/lib/libgnutls-all.a" "$DEPS"/lib/lib{gnutls,tasn1,hogweed,nettle,gmp}.a 2> /dev/null
rm -rf "$SRC"
touch "$DEPS/done"
