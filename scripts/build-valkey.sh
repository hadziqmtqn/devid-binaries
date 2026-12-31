#!/bin/bash
# Build Valkey from its official source for Devid (D-073), since Valkey publishes no macOS or Windows
# binaries and only Ubuntu's for Linux: on macOS for the runner's arch (macOS 12 and later), on Linux
# for x86_64 with glibc 2.17 and later, and on Windows x86_64 in MSYS2, where scripts/windows-db.py
# starts it.
#   SERIES=9.1 scripts/build-valkey.sh -> dist/valkey-<ver>-<os>-<arch>.tar.gz
# The archive is relocatable: bin/ (valkey-server and valkey-cli), LICENSES/ and BUILDINFO.
#
# Without TLS (Devid's server listens on 127.0.0.1 only), systemd and the redis-* names. -O2 instead
# of Valkey's -O3, which turns on link-time optimization: zig's archiver and MSYS2's linker would each
# need help with that. Devid's phase-22.md, "C1 results", has the tests behind these choices.
#
# JOBS limits the cores. VALKEY_SOURCE replaces db.py's answer where there is no python3 (MSYS2).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SERIES="${SERIES:?set SERIES, e.g. 9.1}"
read -r VER URL SHA <<<"${VALKEY_SOURCE:-$(python3 "$ROOT/scripts/db.py" valkey-source "$SERIES")}"
WORK="${WORK:-$ROOT/work}/valkey"
DIST="${DIST:-$ROOT/dist}"
ARCH="$(uname -m)"
GLIBC_MIN=2.17
EXE=""
case "$(uname -s)" in
  Darwin) OS=darwin JOBS="${JOBS:-$(sysctl -n hw.ncpu)}" ;;
  Linux) OS=linux JOBS="${JOBS:-$(nproc)}" ;;
  MSYS_NT*) OS=windows JOBS="${JOBS:-$(nproc)}" EXE=.exe ;;
  *) echo "FAIL: not for $(uname -s)" >&2; exit 1 ;;
esac
fail() { echo "FAIL: $*" >&2; exit 1; }
sha256() { if command -v sha256sum > /dev/null; then sha256sum "$@"; else shasum -a 256 "$@"; fi; }
# download <url> <sha256> <file>, into $WORK/downloads
download() {
  [ -f "$WORK/downloads/$3" ] || curl -fsSL --retry 5 --retry-delay 5 --retry-all-errors -o "$WORK/downloads/$3" "$1"
  (cd "$WORK/downloads" && echo "$2  $3" | sha256 -c -)
}

mkdir -p "$WORK/downloads" "$DIST"
download "$URL" "$SHA" "valkey-$VER.tar.gz"
rm -rf "$WORK/valkey-$VER" && tar -C "$WORK" -xzf "$WORK/downloads/valkey-$VER.tar.gz"
S="$WORK/valkey-$VER"

# Valkey builds into the server which commit it is and whether its files were changed, which git would
# answer for this repository, and the computer's name and the time. So: no git, and the source's date.
mkdir -p "$WORK/no-git"
printf '#!/bin/sh\nexit 1\n' > "$WORK/no-git/git"
chmod +x "$WORK/no-git/git"
SOURCE_DATE_EPOCH="$(date -r "$S/src/version.h" +%s)"
export SOURCE_DATE_EPOCH

ARGS=(BUILD_TLS=no USE_SYSTEMD=no USE_REDIS_SYMLINKS=no OPTIMIZATION=-O2)
if [ "$OS" = darwin ]; then
  SDKROOT="$(xcrun --show-sdk-path)"
  export SDKROOT MACOSX_DEPLOYMENT_TARGET=12.0
elif [ "$OS" = linux ]; then
  # zig, for the old glibc, from its makers' package on PyPI: the one that C1 tried.
  read -r ZIG_VER ZIG_URL ZIG_SHA <<<"$(python3 "$ROOT/scripts/db.py" source zig)"
  ZIG="$WORK/zig-$ZIG_VER/ziglang/zig"
  if [ ! -x "$ZIG" ]; then
    download "$ZIG_URL" "$ZIG_SHA" "zig-$ZIG_VER.whl"
    python3 -m zipfile -e "$WORK/downloads/zig-$ZIG_VER.whl" "$WORK/zig-$ZIG_VER"
    chmod +x "$ZIG"
  fi
  # `--version`, by which Valkey's Makefile knows clang, does not take a target with a glibc version.
  cat > "$WORK/zigcc" <<EOS
#!/bin/sh
[ "\$*" = --version ] && exec "$ZIG" cc --version
exec "$ZIG" cc -target x86_64-linux-gnu.$GLIBC_MIN -fno-sanitize=undefined "\$@"
EOS
  for tool in ar ranlib; do printf '#!/bin/sh\nexec "%s" %s "$@"\n' "$ZIG" "$tool" > "$WORK/zig$tool"; done
  chmod +x "$WORK"/zig{cc,ar,ranlib}
  export CC="$WORK/zigcc"
  # libgcc.a: Valkey picks its fastest code for the processor at run time, through a table that GCC's
  # own small library has and zig's has not.
  ARGS+=("CC=$CC" "AR=$WORK/zigar" "RANLIB=$WORK/zigranlib" "SERVER_LDFLAGS=$(gcc -print-libgcc-file-name)")
else
  # These flags do not exist there. The server finds its Lua engine by name among its own exported
  # functions, one when it loads it and one at a stop, so both must be exported.
  sed -i -e 's/-rdynamic//g' -e 's/-ldl//g' -e 's/-lrt//g' "$S/src/Makefile"
  sed -i 's/^int ValkeyModule_On[A-Za-z]*_lua(/__attribute__((dllexport)) &/' "$S/src/modules/lua/engine_lua.c"
  [ "$(grep -c dllexport "$S/src/modules/lua/engine_lua.c")" = 2 ] || fail "engine_lua.c has changed: look for its entry points"
  # select() is all there is, and 64 connections its default. A static libgcc saves a second DLL.
  ARGS+=("CFLAGS=-Wno-char-subscripts -D_GNU_SOURCE -DFD_SETSIZE=4096" "SERVER_LDFLAGS=-static-libgcc")
fi
PATH="$WORK/no-git:$PATH" make -C "$S/src" -j"$JOBS" "${ARGS[@]}" valkey-server valkey-cli > "$WORK/make-$VER.log" 2>&1 || {
  grep -nE 'error: |undefined (symbol|reference)|\*\*\*' "$WORK/make-$VER.log" | tail -40 >&2 || true
  tail -30 "$WORK/make-$VER.log" | cut -c1-400 >&2
  fail "make"
}

NAME="valkey-$VER-$OS-$ARCH"
STAGE="$WORK/stage/$NAME"
rm -rf "$STAGE" && mkdir -p "$STAGE/bin" "$STAGE/LICENSES"
BINS=("$STAGE/bin/valkey-server$EXE" "$STAGE/bin/valkey-cli$EXE")
cp "$S/src/valkey-server$EXE" "$S/src/valkey-cli$EXE" "$STAGE/bin/"
if [ "$OS" = darwin ]; then
  strip -x "${BINS[@]}"
  codesign --force --sign - "${BINS[@]}" 2>/dev/null   # ad-hoc (Devid D-010)
else
  strip "${BINS[@]}"
fi

cp "$S/COPYING" "$STAGE/LICENSES/valkey.txt"
cp "$S/deps/lua/COPYRIGHT" "$STAGE/LICENSES/lua.txt"
cp "$S/deps/libvalkey/COPYING" "$STAGE/LICENSES/libvalkey.txt"
cp "$S/deps/fpconv/LICENSE.txt" "$STAGE/LICENSES/fpconv.txt"
cat "$S"/deps/hdr_histogram/{LICENSE,COPYING}.txt > "$STAGE/LICENSES/hdr_histogram.txt"
sed '/^\/\//!q' "$S/deps/fast_float/ffc.h" > "$STAGE/LICENSES/fast_float.txt"
[ "$OS" != linux ] || cp "$S/deps/jemalloc/COPYING" "$STAGE/LICENSES/jemalloc.txt"
# Files by others in Valkey's own folder have their notice at the top, and COPYING does not name them.
for f in "$S"/deps/linenoise/linenoise.h "$S"/src/*.[ch]; do
  notice="$(awk '/\/\*/ {on = 1} on {print} on && /\*\// {exit}' "$f")"
  by="$(grep -iE 'copyright.*(19|20)[0-9][0-9]' <<<"$notice" | grep -viE 'valkey|redis' || true)"
  [ -z "$by" ] || printf '%s:\n%s\n\n' "${f#"$S"/}" "$notice"
done > "$STAGE/LICENSES/valkey-files.txt"
for f in linenoise.h lzf_c.c mt19937-64.c; do
  grep -q "/$f:" "$STAGE/LICENSES/valkey-files.txt" || fail "no notice found in $f"
done
grep -q 'fast_float authors' "$STAGE/LICENSES/fast_float.txt" || fail "no notice found in ffc.h"

if [ "$OS" = darwin ]; then
  for f in "${BINS[@]}"; do
    links="$(otool -L "$f" | sed 1d)"
    ! grep -qvE '^[[:space:]]*(/usr/lib/|/System/)' <<<"$links" || fail "$f links outside the system: $links"
    grep -qE "minos $MACOSX_DEPLOYMENT_TARGET\$" <<<"$(vtool -show-build "$f")" || fail "$f is not for macOS $MACOSX_DEPLOYMENT_TARGET"
  done
  built="macos_min $MACOSX_DEPLOYMENT_TARGET" host="macOS $(sw_vers -productVersion)"
elif [ "$OS" = linux ]; then
  "$ROOT/scripts/check-linux.sh" "$GLIBC_MIN" "${BINS[@]}"
  # An older CPU (Devid Phase 12 L1): both must at least start there.
  for f in "${BINS[@]}"; do
    out="$(qemu-x86_64 -cpu Nehalem "$f" --version 2>&1)" || fail "$f does not run on a Nehalem CPU: $out"
  done
  built="glibc_min $GLIBC_MIN (zig $ZIG_VER)" host="$(. /etc/os-release && echo "$PRETTY_NAME")"
else
  dlls="$(ldd "${BINS[@]}" | awk '$3 ~ /^\/usr\/bin\// {print $3}' | sort -u)"
  [ "$dlls" = /usr/bin/msys-2.0.dll ] || fail "the programs need other DLLs of MSYS2 than its runtime: $dlls"
  cp "$dlls" "$STAGE/bin/"
  # The runtime's license, LGPL-3 with an exception for what links it, asks for its source: MSYS2
  # keeps the one of every version, and BUILDINFO names it. It also asks for the texts of LGPL-3, which
  # MSYS2 does not carry, and GPL-3.
  runtime="$(pacman -Q msys2-runtime | awk '{print $2}')"
  runtime_source="https://repo.msys2.org/msys/sources/msys2-runtime-$runtime.src.tar.zst"
  curl -fsSIL --retry 5 --retry-delay 5 --retry-all-errors "$runtime_source" > /dev/null || fail "no source at $runtime_source"
  cp /usr/share/doc/Cygwin/CYGWIN_LICENSE "$STAGE/LICENSES/msys2-runtime.txt"
  cp "$ROOT/db/licenses/lgpl-3.0.txt" "$STAGE/LICENSES/"
  cp /usr/share/doc/Cygwin/COPYING "$STAGE/LICENSES/gpl-3.0.txt"
  grep -q 'Version 3, 29 June 2007' "$STAGE/LICENSES/gpl-3.0.txt" || fail "MSYS2's COPYING is not GPL-3"
  built="msys2_runtime $runtime (msys-2.0.dll, not modified; its source: $runtime_source)" host="$(uname -s), $(gcc --version | head -1)"
fi

{
  echo "valkey $VER"
  echo "os $OS"
  echo "arch $ARCH"
  echo "$built"
  echo "source $URL"
  echo "sha256 $SHA"
  echo "make ${ARGS[*]}" | sed "s|$WORK|<work>|g"
  [ "$OS" != windows ] || echo "changed src/Makefile (flags that MSYS2 lacks) and src/modules/lua/engine_lua.c (its entry points are exported)"
  echo "built $(date -u +%Y-%m-%dT%H:%M:%SZ) on $host"
} > "$STAGE/BUILDINFO"

tar -C "$STAGE" -czf "$DIST/$NAME.tar.gz" .
ls -lh "$DIST/$NAME.tar.gz"
# On Windows scripts/windows-db.py does that, outside MSYS2: a program there cannot start one that
# brings its own copy of the runtime.
if [ "${SMOKE:-1}" = 1 ] && [ "$OS" != windows ]; then "$ROOT/scripts/db-smoke.sh" "$DIST/$NAME.tar.gz"; fi
