# Phase 20 K1: what the spike downloads, with the SHA-256 MariaDB's API lists (2026-12-26).
# Sourced by the other scripts; SERIES is 11.8 or 12.3.
case "${SERIES:?set SERIES}" in
  11.8) VER=11.8.10
        SHA_SRC=77d62a86477d5b836da960f5228eb4e13458692ab775f2ad95d55fd4a4d3b117
        SHA_LINUX=15ca40274597af84fa8f89f8248b37740c5a712c003df80b4c7b32a4486e2027
        SHA_WINDOWS=05d04b46763ea3dc9111bfc82dc061e0a158c682a73d31ba34b13f2653c88d17 ;;
  12.3) VER=12.3.4
        SHA_SRC=75aae4d48df905734e24a85b955bbcdc43f4b122b450bc4ad2bc92f5d1ac578d
        SHA_LINUX=26868ab54e3fffa822ffe433537e9c6dde0bdaa45f45a83ef43bd72e29b58baa
        SHA_WINDOWS=178020ae8ff7d0caf77b5a3ad7e33e574e13001352d31b02503f97224e4b1f77 ;;
  *) echo "unknown series $SERIES" >&2; exit 1 ;;
esac
BASE="https://archive.mariadb.org/mariadb-$VER"
if command -v sha256sum > /dev/null; then sha256() { sha256sum "$1" | cut -d' ' -f1; }; else sha256() { shasum -a 256 "$1" | cut -d' ' -f1; }; fi
# get <url> <sha256 or -> <file>: download, check, and print the digest of an unpinned file.
get() {
  curl -fsSL --retry 5 --retry-delay 5 --retry-all-errors -o "$3" "$1"
  local got; got="$(sha256 "$3")"
  if [ "$2" = - ]; then echo "not pinned: $got  $1"; return; fi
  [ "$got" = "$2" ] || { echo "FAIL: $1 has SHA-256 $got, not $2" >&2; exit 1; }
  echo "SHA-256 ok: $1"
}
