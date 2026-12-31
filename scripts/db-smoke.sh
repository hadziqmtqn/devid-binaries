#!/bin/bash
# Smoke-test one database archive exactly as it ships (Devid D-058): unpack it into a fresh
# directory, create a data directory, start the server on 127.0.0.1 and a spare port, run a query
# with the bundled client, and stop it. Run it on the archive's own OS and arch. MariaDB needs openssl(1),
# for a certificate.
#   scripts/db-smoke.sh <archive.tar.gz>
set -euo pipefail
ARCHIVE="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
NAME="$(basename "$ARCHIVE" .tar.gz)"
ENGINE="${NAME%%-*}"
# A spare port that stays clear of the usual 3306, 5432 and 27017 (servers on this machine keep them).
PORT="${SMOKE_PORT:-$((40000 + RANDOM % 20000))}"
T="$(mktemp -d "${TMPDIR:-/tmp}/db-smoke.XXXXXX")"
PID=""
stop() {
  if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then kill "$PID" 2>/dev/null || true; wait "$PID" 2>/dev/null || true; fi
  rm -rf "$T"
}
trap stop EXIT
fail() { echo "FAIL: $NAME: $*" >&2; [ -f "$T/log" ] && tail -40 "$T/log" >&2; exit 1; }
# On Linux with gdb, run a command that failed again under gdb, for the backtrace of a crash.
trace() {
  [ "$(uname -s)" = Linux ] && command -v gdb > /dev/null || return 0
  gdb -q -batch -ex run -ex bt --args "$@" 2>&1 | tail -30 >&2 || true
}
# The archive is unpacked under a path that is not where it was built, so a hard-coded path shows.
mkdir -p "$T/moved/here" && tar -xzf "$ARCHIVE" -C "$T/moved/here"
D="$T/moved/here"
# On Linux, the bundled libraries must be the ones loaded: ldd_from <dir> <binary> <soname...>
# (with LIBS set, as LD_LIBRARY_PATH).
ldd_from() {
  [ "$(uname -s)" = Linux ] || return 0
  local dir bin="$2" lib map path
  dir="$(readlink -f "$1")"
  shift 2
  map="$(env ${LIBS:+LD_LIBRARY_PATH="$LIBS"} ldd "$bin")" || fail "ldd $bin"
  ! grep -q 'not found' <<<"$map" || fail "$(basename "$bin") lacks libraries: $(grep 'not found' <<<"$map" | tr -s ' \t' ' ')"
  for lib in "$@"; do
    path="$(awk -v l="$lib" '$1 == l {print $3}' <<<"$map")"
    [ -n "$path" ] && [ "$(readlink -f "$path")" = "$dir/$lib" ] ||
      fail "$(basename "$bin") loads $lib from ${path:-nowhere}, not $dir"
  done
}
wait_for() { for _ in $(seq 60); do eval "$1" && return 0; kill -0 "$PID" 2>/dev/null || return 1; sleep 1; done; return 1; }

case "$ENGINE" in
  mysql)
    ldd_from "$D/lib/private" "$D/bin/mysqld" libaio.so.1 libnuma.so.1
    ldd_from "$D/lib/private" "$D/bin/mysql" libncurses.so.6 libtinfo.so.6
    "$D/bin/mysqld" --no-defaults --initialize-insecure --basedir="$D" --datadir="$T/data" > "$T/log" 2>&1 || {
      trace "$D/bin/mysqld" --no-defaults --initialize-insecure --basedir="$D" --datadir="$T/data-trace"
      fail "mysqld --initialize-insecure"
    }
    "$D/bin/mysqld" --no-defaults --basedir="$D" --datadir="$T/data" --port="$PORT" --bind-address=127.0.0.1 \
      --socket="$T/mysql.sock" --mysqlx=OFF --log-error="$T/log" &
    PID=$!
    wait_for '[ -S "$T/mysql.sock" ]' || fail "mysqld did not start"
    out="$("$D/bin/mysql" --no-defaults -uroot -h127.0.0.1 -P"$PORT" -N -e \
      "CREATE DATABASE smoke; CREATE TABLE smoke.t (id INT PRIMARY KEY, s VARCHAR(10)) ENGINE=InnoDB;
       INSERT INTO smoke.t VALUES (1, 'ok'); SELECT CONCAT(VERSION(), ' ', s) FROM smoke.t;")" || fail "query"
    "$D/bin/mysqldump" --no-defaults -uroot -h127.0.0.1 -P"$PORT" smoke > /dev/null 2>> "$T/log" || fail "mysqldump"
    "$D/bin/mysqladmin" --no-defaults -uroot -h127.0.0.1 -P"$PORT" shutdown || fail "mysqladmin shutdown"
    ;;
  mariadb)
    # As Devid runs it (D-071): set up by --bootstrap, in a folder with a space; a certificate made
    # beforehand, since MariaDB otherwise makes an RSA key at every start; a folder of its own for
    # temporary files; and "ready" is a first sign-in, not an open port.
    LIBS=""; [ -d "$D/lib" ] && [ "$(uname -s)" = Linux ] && LIBS="$D/lib"
    ldd_from "$D/lib" "$D/bin/mariadbd" libcrypt.so.1
    for f in "$D"/bin/* "$D"/lib/plugin/*.so; do ldd_from "$D/lib" "$f"; done
    for f in "$D"/bin/*; do
      # Those two run below; mariadb-upgrade --version ends with 1.
      case "$f" in */mariadbd|*/mariadb-upgrade) ;; *) "$f" --version > /dev/null 2> "$T/log" || fail "$(basename "$f") --version" ;; esac
    done
    server=(env ${LIBS:+LD_LIBRARY_PATH="$LIBS"} "$D/bin/mariadbd" --no-defaults --basedir="$D" --datadir="$T/data dir" --tmpdir="$T/tmp")
    sql() { "$D/bin/mariadb" --no-defaults --batch -N "$@"; }
    mkdir "$T/data dir" "$T/tmp"
    # MariaDB's own SQL, in the order of scripts/mariadb_files.py, without the root account for the
    # computer's name. --bootstrap reads one statement per line.
    {
      printf '%s\n' "CREATE DATABASE mysql;" "USE mysql;" "SET @auth_root_socket=NULL;"
      for f in mariadb_system_tables mariadb_performance_tables mariadb_system_tables_data fill_help_tables \
        maria_add_gis_sp_bootstrap mariadb_sys_schema; do cat "$D/share/$f.sql"; echo; done
    } > "$T/setup"
    grep -v '@current_hostname' "$T/setup" > "$T/setup.sql"
    "${server[@]}" --bootstrap --enforce-storage-engine= --max-allowed-packet=8M --net-buffer-length=16K < "$T/setup.sql" > "$T/log" 2>&1 ||
      fail "mariadbd --bootstrap"
    # wolfSSL refuses an EC key that spells its curve out instead of naming it.
    { openssl ecparam -name prime256v1 -genkey -noout -param_enc named_curve -out "$T/key.pem" &&
      openssl req -x509 -new -key "$T/key.pem" -out "$T/cert.pem" -days 2 -subj /CN=smoke; } 2> "$T/log" || fail "openssl"
    "${server[@]}" --port="$PORT" --bind-address=127.0.0.1 --socket="$T/s" --skip-log-bin --performance-schema=OFF \
      --ssl-cert="$T/cert.pem" --ssl-key="$T/key.pem" 2>> "$T/log" &
    PID=$!
    wait_for 'sql -uroot --socket="$T/s" -e "SELECT 1" > /dev/null 2>&1' || fail "mariadbd did not answer"
    out="$(sql -uroot --socket="$T/s" -e \
      "CREATE DATABASE smoke; CREATE TABLE smoke.t (id INT PRIMARY KEY, s VARCHAR(10)) ENGINE=InnoDB;
       INSERT INTO smoke.t VALUES (1, 'ok'); INSTALL SONAME 'ha_blackhole';
       CREATE USER smoke@'127.0.0.1' IDENTIFIED BY 'smoke'; GRANT ALL ON smoke.* TO smoke@'127.0.0.1';
       SELECT CONCAT(VERSION(), ' ', s) FROM smoke.t;")" || fail "query"
    users="$(sql -uroot --socket="$T/s" -e "SELECT GROUP_CONCAT(User, '@', Host ORDER BY User, Host) FROM mysql.user; SHOW DATABASES LIKE 'test'")"
    [ "$users" = "mariadb.sys@localhost,root@127.0.0.1,root@::1,root@localhost,smoke@127.0.0.1" ] || fail "accounts or a test database: $users"
    # An account with a password signs in over TCP only through TLS, which is the clients' own library.
    tls="$(MYSQL_PWD=smoke sql -usmoke -h127.0.0.1 -P"$PORT" -e "SHOW STATUS LIKE 'Ssl_cipher'" smoke)" || fail "sign-in with a password"
    grep -q 'TLS_' <<<"$tls" || fail "no TLS with a password: $tls"
    out="$out ${tls##*[[:space:]]}"
    MYSQL_PWD=smoke "$D/bin/mariadb-dump" --no-defaults -usmoke -h127.0.0.1 -P"$PORT" smoke > "$T/dump" 2>> "$T/log" || fail "mariadb-dump"
    grep -q "(1,'ok')" "$T/dump" || fail "the dump lacks the row"
    # It runs mariadb and mariadb-check from its own folder, as a new version of a series needs.
    "$D/bin/mariadb-upgrade" --no-defaults -uroot --socket="$T/s" --force > "$T/upgrade" 2>&1 ||
      { tail -20 "$T/upgrade" >&2; fail "mariadb-upgrade"; }
    "$D/bin/mariadb-admin" --no-defaults -uroot --socket="$T/s" shutdown || fail "mariadb-admin shutdown"
    wait "$PID" || fail "mariadbd stopped with an error"
    grep -q 'Shutdown complete' "$T/log" || fail "mariadbd did not shut down cleanly"
    ;;
  postgresql)
    "$D/bin/initdb" -D "$T/data" -U postgres -A trust -E UTF8 --locale=C > "$T/log" 2>&1 || {
      trace "$D/bin/initdb" -D "$T/data-trace" -U postgres -A trust -E UTF8 --locale=C
      fail "initdb"
    }
    "$D/bin/postgres" -D "$T/data" -p "$PORT" -k "$T" -c listen_addresses=127.0.0.1 >> "$T/log" 2>&1 &
    PID=$!
    wait_for '"$D/bin/pg_isready" -q -h 127.0.0.1 -p "$PORT"' || fail "postgres did not start"
    out="$("$D/bin/psql" -X -q -A -t -v ON_ERROR_STOP=1 -h 127.0.0.1 -p "$PORT" -U postgres -c \
      "CREATE EXTENSION pgcrypto; CREATE EXTENSION pg_trgm; CREATE EXTENSION hstore; CREATE EXTENSION citext;
       CREATE TABLE t (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), s text);
       INSERT INTO t (s) VALUES ('ok');
       SELECT current_setting('server_version') || ' ' || current_setting('ssl_library') || ' ' || s || ' ' || length(digest('x', 'sha256')) FROM t;")" ||
      fail "query"
    # Linux: an interactive psql finds the terminal in the system's terminfo, not only in the build
    # machine's. It sets up its line editor (libedit, linked in) only on a terminal, hence script(1).
    # A TERM that no system has must bring libedit's warning, so the check cannot pass without it.
    if [ "$(uname -s)" = Linux ]; then
      line_editor() {
        env -u TERMINFO -u TERMINFO_DIRS -u TERMCAP HOME="$T" SHELL=/bin/sh TERM="$1" \
          timeout 30 script -qec "'$D/bin/psql' -X -q -h 127.0.0.1 -p $PORT -U postgres" /dev/null <<<'\q' 2>&1 || true
      }
      said="$(line_editor devid-no-such-terminal)"
      grep -q 'dumb terminal' <<<"$said" || fail "psql took an unknown TERM without a warning: ${said:-(no output)}"
      said="$(line_editor xterm-256color)"
      grep -q 'postgres=#' <<<"$said" || fail "psql gave no prompt on a terminal: ${said:-(no output)}"
      ! grep -q 'dumb terminal' <<<"$said" || fail "psql with TERM=xterm-256color: $said"
    fi
    "$D/bin/pg_dump" -h 127.0.0.1 -p "$PORT" -U postgres postgres > /dev/null || fail "pg_dump"
    "$D/bin/pg_ctl" -D "$T/data" stop -m fast > /dev/null || fail "pg_ctl stop"
    ;;
  mongodb)
    mkdir "$T/data"
    # On Linux, mongod runs with its bundled OpenSSL 3 (lib/), as Devid will run it.
    LIBS=""; [ -d "$D/lib" ] && LIBS="$D/lib"
    ldd_from "$D/lib" "$D/bin/mongod" libssl.so.3 libcrypto.so.3
    env ${LIBS:+LD_LIBRARY_PATH="$LIBS"} "$D/bin/mongod" --dbpath "$T/data" --port "$PORT" --bind_ip 127.0.0.1 --unixSocketPrefix "$T" --logpath "$T/log" &
    PID=$!
    wait_for 'grep -q "Waiting for connections" "$T/log" 2>/dev/null' || fail "mongod did not start"
    out="$(env ${LIBS:+LD_LIBRARY_PATH="$LIBS"} "$D/bin/mongod" --version | head -1)"
    # With a mongosh archive (MONGOSH=<archive>), a write and a read as well.
    if [ -n "${MONGOSH:-}" ]; then
      mkdir "$T/mongosh" && tar -xzf "$MONGOSH" -C "$T/mongosh"
      got="$("$T/mongosh/bin/mongosh" --quiet --nodb --norc --eval \
        "const c = connect('mongodb://127.0.0.1:$PORT/smoke'); c.t.insertOne({s: 'ok'}); print(c.t.findOne().s)")" ||
        fail "mongosh query"
      [ "$got" = ok ] || fail "mongosh read back '$got'"
      out="$out $got"
    fi
    # mongod shuts down cleanly on SIGTERM (its --shutdown option is Linux-only).
    kill -TERM "$PID"
    wait "$PID" || fail "mongod did not shut down cleanly"
    ;;
  valkey)
    # As Devid runs it (D-073): with its settings, in a folder with a space, and stopped by SIGTERM,
    # after which what it held must be back.
    for f in "$D"/bin/*; do ldd_from "$D/bin" "$f"; done
    mkdir "$T/data dir"
    cli() { "$D/bin/valkey-cli" -e -h 127.0.0.1 -p "$PORT" "$@"; }
    start() {
      "$D/bin/valkey-server" --bind 127.0.0.1 --port "$PORT" --unixsocket "$T/s" --dir "$T/data dir" --save 300 1 \
        --maxmemory 128mb --maxmemory-policy volatile-lru --stop-writes-on-bgsave-error no --hz 1 >> "$T/log" 2>&1 &
      PID=$!
      wait_for '[ "$(cli ping 2>/dev/null)" = PONG ]' || fail "valkey-server did not answer"
    }
    start
    { cli set smoke:before ok EX 3600 && cli rpush smoke:queue 1 2; } > /dev/null || fail "a write"
    # Laravel's queue is Lua scripts, and a save in the background is a second process.
    out="$(cli eval "return redis.call('llen', KEYS[1])" 1 smoke:queue)" && [ "$out" = 2 ] || fail "a Lua script answered '$out'"
    cli bgsave > /dev/null || fail "bgsave"
    wait_for 'cli info persistence | grep -q "^rdb_bgsave_in_progress:0"' || fail "the save did not end"
    grep -q '^rdb_last_bgsave_status:ok' <<<"$(cli info persistence)" || fail "the save failed"
    [ -s "$T/data dir/dump.rdb" ] || fail "the save left no dump.rdb"
    [ "$("$D/bin/valkey-cli" -e -s "$T/s" set smoke:after ok)" = OK ] || fail "a write through the socket"
    kill -TERM "$PID"
    wait "$PID" || fail "valkey-server stopped with an error"
    start
    out="$("$D/bin/valkey-server" --version | grep -o 'v=[0-9.]*') $(cli mget smoke:before smoke:after | tr '\n' ' ')$(cli llen smoke:queue)"
    [ "$out" = "v=$(cut -d- -f2 <<<"$NAME") ok ok 2" ] || fail "after a stop and a start: $out"
    kill -TERM "$PID"
    wait "$PID" || fail "valkey-server stopped with an error"
    ;;
  mongosh)
    out="$("$D/bin/mongosh" --version)" || fail "mongosh --version"
    ;;
  *) fail "unknown engine $ENGINE" ;;
esac
wait "$PID" 2>/dev/null || true
PID=""
echo "smoke ok: $NAME: $out"
