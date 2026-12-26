#!/bin/bash
# Phase 20 K1: build MariaDB from its official source on macOS, for the runner's arch, relocatable,
# for macOS 12 and later. Throwaway; K2's build-mariadb.sh comes from what this finds.
#   SERIES=11.8 spike/mariadb/build-macos.sh -> dist/mariadb-<ver>-darwin-<arch>.tar.gz
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
. "$ROOT/spike/mariadb/pins.sh"
WORK="$ROOT/work/mariadb"; DIST="$ROOT/dist"; ARCH="$(uname -m)"
mkdir -p "$WORK" "$DIST"; cd "$WORK"
export MACOSX_DEPLOYMENT_TARGET=12.0 SDKROOT="$(xcrun --show-sdk-path)"
unset PKG_CONFIG_PATH CPATH LIBRARY_PATH || true
JOBS="$(sysctl -n hw.ncpu)"
T0=$(date +%s); step() { echo "::notice title=$ARCH $SERIES::$1 at $(( ($(date +%s) - T0) / 60 )) min"; }

get "$BASE/source/mariadb-$VER.tar.gz" "$SHA_SRC" src.tar.gz
rm -rf "mariadb-$VER" build dest stage && tar xzf src.tar.gz
S="$WORK/mariadb-$VER"
echo "generated parser in the source: $(ls "$S"/sql/yy_*.cc 2>/dev/null | tr '\n' ' ')"
sed -n 1,30p "$S/extra/wolfssl/wolfssl/LICENSING" || true

# What the build would fetch by MD5 is fetched here, and its SHA-256 shown to be pinned.
for f in pcre libfmt; do
  grep -oE 'https://github.com/[^"]+\.zip" *$|https://github.com/[^"]+\.zip"' "$S/cmake/$f.cmake" | tr -d '" ' | sort -u | while read -r url; do
    zip="$WORK/$(basename "$url")"
    get "$url" - "$zip"
    sed -i '' "s|$url|file://$zip|" "$S/cmake/$f.cmake"
  done
done

PLUGINS=()
for p in MROONGA SPIDER CONNECT ROCKSDB OQGRAPH COLUMNSTORE TOKUDB S3 SPHINX CRACKLIB_PASSWORD_CHECK AUTH_GSSAPI \
         AUTH_GSSAPI_CLIENT AUTH_PAM AUTH_PAM_V1 HASHICORP_KEY_MANAGEMENT AWS_KEY_MANAGEMENT TIDESDB VIDEX \
         PROVIDER_BZIP2 PROVIDER_LZ4 PROVIDER_LZMA PROVIDER_LZO PROVIDER_SNAPPY \
         AUDIT_NULL AUTH_TEST_PLUGIN DAEMON_EXAMPLE DEBUG_KEY_MANAGEMENT DIALOG_EXAMPLES EXAMPLE FTEXAMPLE \
         FUNC_TEST QA_AUTH_INTERFACE QA_AUTH_SERVER TEST_SQL_DISCOVERY TEST_SQL_SERVICE TEST_VERSIONING TYPE_TEST; do
  PLUGINS+=("-DPLUGIN_$p=NO")
done
gen=(); command -v ninja > /dev/null && gen=(-G Ninja)
# Homebrew is on the runner, never on a user's Mac: nothing may be found there.
cmake -S "$S" -B build "${gen[@]}" -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_OSX_DEPLOYMENT_TARGET=12.0 -DCMAKE_OSX_ARCHITECTURES="$ARCH" \
  -DCMAKE_IGNORE_PREFIX_PATH="/opt/homebrew;/usr/local" -DCMAKE_DISABLE_FIND_PACKAGE_PkgConfig=ON \
  -DCMAKE_INSTALL_PREFIX=/devid-mariadb -DINSTALL_LAYOUT=STANDALONE \
  -DINSTALL_MYSQLTESTDIR= -DINSTALL_SQLBENCHDIR= \
  -DWITH_SSL=bundled -DWITH_PCRE=bundled -DWITH_LIBFMT=bundled -DWITH_ZLIB=system \
  -DWITH_EXTRA_CHARSETS=all -DPLUGIN_AUTH_SOCKET=STATIC -DCOMPILATION_COMMENT="MariaDB Server, built for Devid" \
  -DWITH_UNIT_TESTS=OFF -DWITH_EMBEDDED_SERVER=OFF -DWITH_WSREP=OFF -DWITH_SBOM=OFF -DENABLE_DTRACE=OFF \
  -DWITH_NUMA=OFF -DCLIENT_PLUGIN_ZSTD=OFF -DMYSQL_MAINTAINER_MODE=NO "${PLUGINS[@]}" > configure.log 2>&1 ||
  { tail -60 configure.log; exit 1; }
sed -n '/following/,$p' configure.log | head -80
grep -iE 'homebrew|/usr/local/(lib|include|opt)' build/CMakeCache.txt | grep -v 'IGNORE\|_PROGRAM\|EXECUTABLE' | head -20 || true
step "configured"
cmake --build build -j "$JOBS" > build.log 2>&1 || { grep -nE 'error:|FAILED' build.log | head -40; tail -40 build.log; exit 1; }
step "built"
DESTDIR="$WORK/dest" cmake --install build > install.log 2>&1 || { tail -40 install.log; exit 1; }
D="$WORK/dest/devid-mariadb"
echo "== everything installed: $(du -sh "$D" | cut -f1)"; du -sh "$D"/* | sort -h | tail -20

NAME="mariadb-$VER-darwin-$ARCH"; STAGE="$WORK/stage/$NAME"
mkdir -p "$STAGE/LICENSES"
cp -R "$D/bin" "$D/lib" "$D/share" "$D/scripts" "$STAGE/"
cp "$S/COPYING" "$STAGE/LICENSES/mariadb.txt"; cp "$S/THIRDPARTY" "$STAGE/LICENSES/mariadb-thirdparty.txt"
cp "$S/extra/wolfssl/wolfssl/LICENSING" "$STAGE/LICENSES/wolfssl.txt"
rm -rf "$STAGE/lib/pkgconfig" "$STAGE/share/aclocal" "$STAGE"/share/man "$STAGE/share/pkgconfig"
rm -f "$STAGE"/lib/*.a "$STAGE"/lib/plugin/*.a "$STAGE"/bin/mariadb-test* "$STAGE"/bin/mysqltest* "$STAGE"/bin/mysql_client_test*

# The clean-up, and what every program links.
bad=0
while read -r f; do
  file -b "$f" | grep -q Mach-O || continue
  strip -x "$f" 2>/dev/null || true
  while read -r dep; do
    case "$dep" in
      /usr/lib/*|/System/*) ;;
      /devid-mariadb/lib/*|@rpath/*) install_name_tool -change "$dep" "@loader_path/$(python3 -c 'import os,sys;print(os.path.relpath(sys.argv[1],os.path.dirname(sys.argv[2])))' "$STAGE/lib" "$f")/$(basename "$dep")" "$f" 2>/dev/null; echo "relinked $(basename "$f"): $dep" ;;
      *) echo "BAD LINK $(basename "$f"): $dep"; bad=1 ;;
    esac
  done < <(otool -L "$f" | sed 1d | awk '{print $1}' | grep -vF "$(otool -D "$f" | sed -n 2p | grep . || echo //none//)")
  codesign --force --sign - "$f" 2>/dev/null
  echo "minos $(vtool -show-build "$f" | awk '/minos/ {print $2; exit}') $(basename "$f")" >> minos.txt
done < <(find "$STAGE/bin" "$STAGE/lib" -type f)
echo "== minimum macOS of the programs:"; cut -d' ' -f1,2 minos.txt | sort | uniq -c
echo "== mariadbd links:"; otool -L "$STAGE/bin/mariadbd"
echo "== the build prefix inside the programs:"; grep -rl /devid-mariadb "$STAGE" | sed "s|$STAGE/||" | head -30 || true
[ "$bad" = 0 ]
echo "== in the archive: $(du -sh "$STAGE" | cut -f1)"; du -sh "$STAGE"/* | sort -h; ls -lhS "$STAGE/bin" | head -30; ls "$STAGE/lib/plugin"
tar -C "$STAGE" -czf "$DIST/$NAME.tar.gz" .
ls -lh "$DIST/$NAME.tar.gz"
"$STAGE/bin/mariadbd" --no-defaults --version
step "packed, $(( $(stat -f %z "$DIST/$NAME.tar.gz") >> 20 )) MB"
