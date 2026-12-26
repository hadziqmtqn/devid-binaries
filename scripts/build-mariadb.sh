#!/bin/bash
# Build MariaDB from its official source for macOS (Devid D-071), since MariaDB publishes archives for
# Linux and Windows only: for the runner's arch, relocatable, for macOS 12 and later.
#   SERIES=11.8 scripts/build-mariadb.sh -> dist/mariadb-<ver>-darwin-<arch>.tar.gz
# The archive has the files of the Linux one (scripts/mariadb_files.py): bin/ (the server and its
# clients), lib/plugin/, share/, LICENSES/ and BUILDINFO.
#
# The server uses the wolfSSL in MariaDB's source, whose license has an exception for MariaDB, and the
# clients a static GnuTLS (scripts/build-gnutls.sh), as in MariaDB's own Linux archives. zlib is
# macOS's. It needs a bison newer than macOS's: 3.0 or later, for the build only (brew install bison).
# Left out: Mroonga, Spider, CONNECT, RocksDB, OQGraph, ColumnStore, S3, Sphinx, Galera, the
# compression providers (bzip2, LZ4, LZMA, LZO, Snappy) and the unit tests.
set -euo pipefail

[ "$(uname -s)" = Darwin ] || { echo "FAIL: on Linux, use scripts/mirror-mariadb.sh" >&2; exit 1; }
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SERIES="${SERIES:?set SERIES, e.g. 11.8}"
VER="$(python3 "$ROOT/scripts/db.py" version mariadb "$SERIES")"
read -r URL SHA <<<"$(python3 "$ROOT/scripts/db.py" mariadb-asset "$SERIES" source)"
WORK="${WORK:-$ROOT/work}/mariadb"
DIST="${DIST:-$ROOT/dist}"
ARCH="$(uname -m)"
PREFIX=/devid-mariadb   # only a placeholder: everything is installed under DESTDIR and moved
JOBS="$(sysctl -n hw.ncpu)"
export MACOSX_DEPLOYMENT_TARGET=12.0 SDKROOT="$(xcrun --show-sdk-path)"
unset PKG_CONFIG_PATH CPATH LIBRARY_PATH
mkdir -p "$WORK" "$DIST"
fail() { echo "FAIL: $*" >&2; exit 1; }
# fetch <url> <sha256> <file>
fetch() {
  [ -f "$3" ] || curl -fsSL --retry 5 --retry-delay 5 --retry-all-errors -o "$3" "$1"
  echo "$2  $3" | shasum -a 256 -c -
}

DEPS="$WORK/deps-gnutls-$ARCH"
"$ROOT/scripts/build-gnutls.sh" "$DEPS"
export PKG_CONFIG_LIBDIR="$DEPS/lib/pkgconfig"

cd "$WORK"
fetch "$URL" "$SHA" "mariadb-$VER.tar.gz"
S="$WORK/mariadb-$VER" BUILD="$WORK/build-$VER" DEST="$WORK/dest-$VER"
rm -rf "$S" "$BUILD" "$DEST" && tar xzf "mariadb-$VER.tar.gz"

# MariaDB's CMake files download PCRE2 and fmt and check only an MD5. They get files checked here
# against db/versions.json instead. A URL that is not pinned becomes one that cannot be downloaded: fmt
# has a second one, for older compilers, which this build does not use.
bundled=""
for f in pcre libfmt; do
  urls="$(grep -oE 'https://[^" )]+\.zip' "$S/cmake/$f.cmake" | sort -u)"
  found=""
  for url in $urls; do
    sha="$(python3 "$ROOT/scripts/db.py" source-sha256 "$url")"
    if [ -n "$sha" ]; then
      zip="$WORK/$(basename "$url")"
      fetch "$url" "$sha" "$zip"
      found="$url" bundled+="bundled $url sha256 $sha"$'\n'
      sed -i '' "s|$url|file://$zip|" "$S/cmake/$f.cmake"
    else
      sed -i '' "s|$url|file:///not-pinned-in-db-versions.json/$(basename "$url")|" "$S/cmake/$f.cmake"
    fi
  done
  [ -n "$found" ] || fail "cmake/$f.cmake wants a source that db/versions.json does not pin: $urls"
done

# Client plugins are switched off with OFF, the server's with NO.
plugins=(-DCLIENT_PLUGIN_AUTH_GSSAPI_CLIENT=OFF -DPLUGIN_AUTH_GSSAPI_CLIENT=OFF -DCLIENT_PLUGIN_REMOTE_IO=OFF -DCLIENT_PLUGIN_ZSTD=OFF)
for p in MROONGA SPIDER CONNECT ROCKSDB OQGRAPH COLUMNSTORE TIDESDB VIDEX S3 SPHINX CRACKLIB_PASSWORD_CHECK \
         AUTH_GSSAPI AUTH_PAM AUTH_PAM_V1 HASHICORP_KEY_MANAGEMENT AWS_KEY_MANAGEMENT \
         PROVIDER_BZIP2 PROVIDER_LZ4 PROVIDER_LZMA PROVIDER_LZO PROVIDER_SNAPPY \
         AUDIT_NULL AUTH_TEST_PLUGIN DAEMON_EXAMPLE DEBUG_KEY_MANAGEMENT DIALOG_EXAMPLES EXAMPLE FTEXAMPLE \
         FUNC_TEST QA_AUTH_INTERFACE QA_AUTH_SERVER TEST_SQL_DISCOVERY TEST_SQL_SERVICE TEST_VERSIONING TYPE_TEST; do
  plugins+=("-DPLUGIN_$p=NO")
done
frameworks="-framework CoreFoundation -framework Security -Wl,-dead_strip_dylibs"   # for GnuTLS
generator=()
command -v ninja > /dev/null && generator=(-G Ninja)
# Homebrew is on the runner and on no user's Mac: nothing may be found there.
cmake -S "$S" -B "$BUILD" "${generator[@]+"${generator[@]}"}" -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_OSX_DEPLOYMENT_TARGET="$MACOSX_DEPLOYMENT_TARGET" -DCMAKE_OSX_ARCHITECTURES="$ARCH" \
  -DCMAKE_IGNORE_PREFIX_PATH="/opt/homebrew;/usr/local" \
  -DCMAKE_INSTALL_PREFIX="$PREFIX" -DINSTALL_LAYOUT=STANDALONE -DINSTALL_MYSQLTESTDIR= -DINSTALL_SQLBENCHDIR= \
  -DWITH_SSL=bundled -DGNUTLS_INCLUDE_DIR="$DEPS/include" -DGNUTLS_LIBRARY="$DEPS/lib/libgnutls-all.a" \
  -DNETTLE_INCLUDE_DIR="$DEPS/include" -DNETTLE_LIBRARY="$DEPS/lib/libnettle.a" \
  -DHOGWEED_INCLUDE_DIR="$DEPS/include" -DHOGWEED_LIBRARY="$DEPS/lib/libhogweed.a" \
  -DCMAKE_EXE_LINKER_FLAGS="$frameworks" -DCMAKE_SHARED_LINKER_FLAGS="$frameworks" -DCMAKE_MODULE_LINKER_FLAGS="$frameworks" \
  -DWITH_PCRE=bundled -DWITH_LIBFMT=bundled -DWITH_ZLIB=system -DWITH_EXTRA_CHARSETS=all \
  -DPLUGIN_AUTH_SOCKET=STATIC -DCOMPILATION_COMMENT="MariaDB Server, built for Devid" \
  -DWITH_UNIT_TESTS=OFF -DWITH_EMBEDDED_SERVER=OFF -DWITH_WSREP=OFF -DWITH_SBOM=OFF -DENABLE_DTRACE=OFF -DWITH_NUMA=OFF \
  -DMYSQL_MAINTAINER_MODE=NO "${plugins[@]}" > "configure-$VER.log" 2>&1 || { tail -60 "configure-$VER.log" >&2; exit 1; }
cmake --build "$BUILD" -j "$JOBS" > "make-$VER.log" 2>&1 ||
  { grep -nE 'error:|FAILED' "make-$VER.log" | head -20 >&2; tail -40 "make-$VER.log" >&2; exit 1; }
DESTDIR="$DEST" cmake --install "$BUILD" > "install-$VER.log" 2>&1 || { tail -40 "install-$VER.log" >&2; exit 1; }

NAME="mariadb-$VER-darwin-$ARCH"
STAGE="$WORK/stage/$NAME"
rm -rf "$STAGE" && mkdir -p "$STAGE/LICENSES"
python3 "$ROOT/scripts/mariadb_files.py" "$DEST$PREFIX" "$STAGE"
cp "$S/COPYING" "$STAGE/LICENSES/mariadb.txt"
cp "$S/THIRDPARTY" "$STAGE/LICENSES/mariadb-THIRDPARTY.txt"
cp "$S/extra/wolfssl/wolfssl/LICENSING" "$STAGE/LICENSES/wolfssl.txt"
cp "$DEPS"/LICENSES/* "$STAGE/LICENSES/"
unzip -p "$WORK"/pcre2-*.zip '*/LICENCE*' > "$STAGE/LICENSES/pcre2.txt"
unzip -p "$WORK"/fmt-*.zip 'fmt-*/LICENSE' > "$STAGE/LICENSES/fmt.txt"
for f in "$STAGE"/LICENSES/*; do [ -s "$f" ] || fail "$f is empty"; done

# Every program and plugin: stripped, signed ad hoc (Devid D-010), linked to macOS's own libraries only,
# and for macOS 12.
while read -r f; do
  strip -x "$f" 2> /dev/null
  codesign --force --sign - "$f" 2> /dev/null
  id="$(otool -D "$f" | sed -n 2p)"
  links="$(otool -L "$f" | sed 1d | awk '{print $1}' | grep -vxF "${id:-//none//}" | grep -vE '^(/usr/lib|/System)/' || true)"
  [ -z "$links" ] || fail "$f links outside the system: $links"
  min="$(vtool -show-build "$f" | awk '/minos/ {print $2; exit}')"
  [ "$min" = "$MACOSX_DEPLOYMENT_TARGET" ] || fail "$f is for macOS $min"
done < <(find "$STAGE/bin" "$STAGE/lib" -type f)
info="$("$STAGE/bin/mariadbd" --no-defaults --version)"
grep -qF " $VER-MariaDB " <<<"$info" || fail "mariadbd --version: $info"

{
  echo "mariadb $VER"
  echo "os darwin"
  echo "arch $ARCH"
  echo "macos_min $MACOSX_DEPLOYMENT_TARGET"
  echo "source $URL (built by scripts/build-mariadb.sh of devid-binaries)"
  echo "sha256 $SHA"
  printf '%s' "$bundled"
  echo "server_tls wolfSSL, from MariaDB's source"
  while read -r name ver url sha; do echo "client_tls $name $ver (static) $url sha256 $sha"; done < "$DEPS/versions"
  echo "left out: large storage engines, tests, development files; see scripts/mariadb_files.py"
  echo "built $(date -u +%Y-%m-%dT%H:%M:%SZ) on macOS $(sw_vers -productVersion)"
} > "$STAGE/BUILDINFO"

tar -C "$STAGE" -czf "$DIST/$NAME.tar.gz" .
ls -lh "$DIST/$NAME.tar.gz"
if [ "${SMOKE:-1}" = 1 ]; then "$ROOT/scripts/db-smoke.sh" "$DIST/$NAME.tar.gz"; fi
