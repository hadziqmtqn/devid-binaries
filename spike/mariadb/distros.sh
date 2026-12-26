#!/bin/bash
# Phase 20 K1: which libraries does the trimmed Linux archive lack on the distributions Devid supports,
# and does it set up and start there? All three at once.
#   spike/mariadb/distros.sh <archive>
set -uo pipefail
A="$(readlink -f "$1")"; OUT="$(mktemp -d)"
cat > "$OUT/in.sh" <<'I'
[ -z "${EXTRA:-}" ] || pacman -Sy --noconfirm "$EXTRA" > /dev/null 2>&1
mkdir -p /tmp/m && tar xzf /a.tgz -C /tmp/m && cd /tmp/m && chown -R nobody /tmp/m
echo "missing:"; for f in bin/mariadbd bin/mariadb bin/mariadb-dump bin/mariadb-admin bin/my_print_defaults bin/resolveip lib/plugin/*.so; do ldd $f 2>&1 | grep 'not found' | sed "s|^|  $(basename $f) |"; done | sort | uniq -c
run() { if command -v setpriv >/dev/null; then setpriv --reuid=65534 --regid=65534 --clear-groups "$@"; else su -s /bin/sh nobody -c "$*"; fi; }
mkdir /tmp/r && chown 65534:65534 /tmp/r
run scripts/mariadb-install-db --no-defaults --basedir=/tmp/m --datadir=/tmp/r/d --auth-root-authentication-method=normal --skip-test-db > /tmp/r.log 2>&1 && echo "install-db ok" || { echo "install-db FAILED"; tail -15 /tmp/r.log; }
run bin/mariadbd --no-defaults --basedir=/tmp/m --datadir=/tmp/r/d --socket=/tmp/r/s --port=3399 --bind-address=127.0.0.1 --log-error=/tmp/r/e &
for i in $(seq 60); do [ -S /tmp/r/s ] && break; sleep 0.25; done
bin/mariadb --no-defaults -uroot --socket=/tmp/r/s -N -e 'SELECT VERSION(), @@version_ssl_library' && echo "client ok" || { echo "client FAILED"; tail -8 /tmp/r/e; }
I
for img in debian:12 ubuntu:22.04 archlinux:latest; do
  docker run --rm -v "$A:/a.tgz:ro" -v "$OUT/in.sh:/in.sh:ro" "$img" sh /in.sh > "$OUT/${img%%:*}" 2>&1 &
done
docker run --rm -e EXTRA=libxcrypt-compat -v "$A:/a.tgz:ro" -v "$OUT/in.sh:/in.sh:ro" archlinux:latest sh /in.sh > "$OUT/archlinux-with-libcrypt.so.1" 2>&1 &
wait
for f in debian ubuntu archlinux archlinux-with-libcrypt.so.1; do echo "== $f"; cat "$OUT/$f"; done
