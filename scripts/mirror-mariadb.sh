#!/bin/bash
# Mirror MariaDB's official Linux archive for Devid (D-071): verify it against the SHA-256 pinned in
# db/versions.json, and repackage the files a local server needs (scripts/mariadb_files.py), stripped.
#   SERIES=11.8 scripts/mirror-mariadb.sh -> dist/mariadb-<ver>-linux-x86_64.tar.gz (on Linux)
# macOS is scripts/build-mariadb.sh, and Windows scripts/windows-db.py.
#
# Stripping changes the files, unlike in the other mirrors: mariadbd alone is 382 MB with its debug
# symbols and 32 MB without them. mariadbd links libcrypt.so.1, which Arch lacks, so
# scripts/db-linux-libs.sh builds it into lib/: run mariadbd with LD_LIBRARY_PATH=<archive>/lib, as
# mongod (the programs have no runpath).
set -euo pipefail

[ "$(uname -s)-$(uname -m)" = Linux-x86_64 ] || { echo "FAIL: Linux x86_64 only" >&2; exit 1; }
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SERIES="${SERIES:?set SERIES, e.g. 11.8}"
VER="$(python3 "$ROOT/scripts/db.py" version mariadb "$SERIES")"
read -r URL SHA <<<"$(python3 "$ROOT/scripts/db.py" mariadb-asset "$SERIES" linux-x86_64)"
WORK="${WORK:-$ROOT/work}/mariadb/$VER-linux-x86_64"
DIST="${DIST:-$ROOT/dist}"
ASSET="$(basename "$URL")"
GLIBC_MIN=2.28
fail() { echo "FAIL: $*" >&2; exit 1; }

rm -rf "$WORK" && mkdir -p "$WORK" "$DIST"
cd "$WORK"
curl -fsSL --retry 5 --retry-delay 5 --retry-all-errors -o "$ASSET" "$URL"
echo "$SHA  $ASSET" | sha256sum -c -
mkdir unpacked && tar -xzf "$ASSET" -C unpacked --strip-components=1
SRC=unpacked

NAME="mariadb-$VER-linux-x86_64"
STAGE="$WORK/stage"
mkdir -p "$STAGE/LICENSES"
python3 "$ROOT/scripts/mariadb_files.py" "$SRC" "$STAGE"
for f in COPYING:mariadb THIRDPARTY:mariadb-THIRDPARTY CREDITS:mariadb-CREDITS; do
  cp "$SRC/${f%%:*}" "$STAGE/LICENSES/${f##*:}.txt"
done
xcrypt="$(LICENSES_DIR="$STAGE/LICENSES" "$ROOT/scripts/db-linux-libs.sh" libxcrypt "$STAGE/lib" | tail -1)"

# Every program and plugin: stripped, for glibc 2.28, and with nothing missing on this machine. The
# distros job of db-release.yml checks the same in Arch, Debian 12 and Ubuntu 22.04.
while read -r f; do
  strip --strip-unneeded "$f"
  newest="$(objdump -T "$f" | grep -oE 'GLIBC_[0-9]+\.[0-9]+(\.[0-9]+)?' | sed 's/GLIBC_//' | sort -uV | tail -1)"
  [ "$(printf '%s\n%s\n' "$newest" "$GLIBC_MIN" | sort -V | tail -1)" = "$GLIBC_MIN" ] || fail "$f needs glibc $newest"
  missing="$(LD_LIBRARY_PATH="$STAGE/lib" ldd "$f" | grep 'not found' || true)"
  [ -z "$missing" ] || fail "$f lacks libraries: $missing"
done < <(find "$STAGE/bin" "$STAGE/lib/plugin" -type f)

{
  echo "mariadb $VER"
  echo "os linux"
  echo "arch x86_64"
  echo "glibc_min $GLIBC_MIN; bundles ${xcrypt% *} in lib/ (run mariadbd with LD_LIBRARY_PATH=<archive>/lib)"
  echo "source $URL (official build; a subset, stripped with strip --strip-unneeded, otherwise not modified)"
  echo "sha256 $SHA"
  echo "mirrored $(date -u +%Y-%m-%dT%H:%M:%SZ)"
} > "$STAGE/BUILDINFO"

tar -C "$STAGE" -czf "$DIST/$NAME.tar.gz" .
ls -lh "$DIST/$NAME.tar.gz"
if [ "${SMOKE:-1}" = 1 ]; then "$ROOT/scripts/db-smoke.sh" "$DIST/$NAME.tar.gz"; fi
