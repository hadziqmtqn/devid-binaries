#!/usr/bin/env python3
"""The files of a MariaDB build that Devid ships (Devid D-071), the same on every platform.

  scripts/mariadb_files.py <MariaDB folder> <new folder>    copy them (build-mariadb.sh, mirror-mariadb.sh)
  scripts/mariadb_files.py --self-test
windows-db.py imports copy().

MariaDB's own archives take 1.3 GB unpacked, most of it debug symbols, tests, development files and
the large storage engines. This is a list of what is kept, not of what is dropped, so that a new
release cannot add a large plugin unseen: the names left out are printed, and a kept file that a
release no longer has stops the build.

Not here on purpose:
- the mysql* names of the programs, which are only links to these: Devid's `mysql` and `mysqldump`
  stay MySQL's;
- mariadb-install-db and its helpers: Devid runs `mariadbd --bootstrap` with SQL below, since the shell
  script fails on a path with a space and the Windows program always makes a `test` database;
- libmariadb: the programs have the client library inside.
"""

import pathlib
import shutil
import sys
import tempfile

# The server, its clients, and what an upgrade or a repair needs.
PROGRAMS = ["mariadbd", "mariadb", "mariadb-admin", "mariadb-binlog", "mariadb-check", "mariadb-dump",
            "mariadb-import", "mariadb-show", "mariadb-tzinfo-to-sql", "mariadb-upgrade", "aria_chk"]
# On Windows the server itself is in server.dll.
WINDOWS_PROGRAMS = ["server.dll"]
PLUGINS = ["auth_ed25519", "caching_sha2_password", "client_ed25519", "dialog", "file_key_management",
           "ha_archive", "ha_blackhole", "ha_federated", "ha_federatedx", "locales", "metadata_lock_info",
           "mysql_clear_password", "parsec", "password_reuse_check", "query_cache_info", "query_response_time",
           "server_audit", "simple_password_check", "sql_errlog", "type_mysql_json"]
# Unix only, and Windows only.
MORE_PLUGINS = ["disks", "type_mysql_timestamp", "auth_named_pipe", "authentication_windows_client", "sha256_password"]
# What `mariadbd --bootstrap` reads for a new data folder, in this order (as mariadb-install-db does).
SETUP_SQL = ["mariadb_system_tables", "mariadb_performance_tables", "mariadb_system_tables_data", "fill_help_tables",
             "maria_add_gis_sp_bootstrap", "mariadb_sys_schema"]


def copy(src, dest):
    """Copies the kept files of the MariaDB folder `src` to `dest`, and returns the names left out of
    bin/ and lib/plugin/."""
    src, dest = pathlib.Path(src), pathlib.Path(dest)
    windows = (src / "bin" / "mariadbd.exe").exists()
    exe, module = (".exe", ".dll") if windows else ("", ".so")
    programs = [p + exe for p in PROGRAMS] + (WINDOWS_PROGRAMS if windows else [])
    plugins = [p + module for p in PLUGINS]
    more = [p + module for p in MORE_PLUGINS if (src / "lib/plugin" / (p + module)).exists()]
    wanted = [f"bin/{p}" for p in programs] + [f"lib/plugin/{p}" for p in plugins + more]
    wanted += [f"share/{f}.sql" for f in SETUP_SQL]
    # The error messages, one folder per language, and the character sets.
    wanted += sorted(f.relative_to(src).as_posix() for f in (src / "share").glob("*/errmsg.sys"))
    wanted += sorted(f.relative_to(src).as_posix() for f in (src / "share/charsets").glob("*.xml"))
    gone = [w for w in [*wanted, "share/english/errmsg.sys", "share/charsets/Index.xml"] if not (src / w).is_file()]
    if gone:
        sys.exit(f"FAIL: {src} lacks {', '.join(gone)}")
    for w in wanted:
        (dest / w).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src / w, dest / w)   # follows links, so no archive carries one
    return [f"{folder}/{f.name}" for folder in ("bin", "lib/plugin") for f in sorted((src / folder).iterdir())
            if f"{folder}/{f.name}" not in wanted]


def self_test():
    with tempfile.TemporaryDirectory() as t:
        for exe, module in ((("", ".so"), (".exe", ".dll"))):
            src, dest = pathlib.Path(t, "src" + exe), pathlib.Path(t, "dest" + exe)
            files = [f"bin/{p}{exe}" for p in [*PROGRAMS, "mariadb-test"]] + [f"lib/plugin/{p}{module}" for p in [*PLUGINS, "ha_rocksdb"]]
            files += [f"share/{f}.sql" for f in [*SETUP_SQL, "mariadb_test_db"]] + ["share/english/errmsg.sys", "share/charsets/Index.xml"]
            files += ["bin/server.dll"] if exe else []
            for f in files:
                (src / f).parent.mkdir(parents=True, exist_ok=True)
                (src / f).write_text(f)
            assert copy(src, dest) == [f"bin/mariadb-test{exe}", f"lib/plugin/ha_rocksdb{module}"]
            kept = {f.relative_to(dest).as_posix() for f in dest.rglob("*") if f.is_file()}
            assert kept == set(files) - {f"bin/mariadb-test{exe}", f"lib/plugin/ha_rocksdb{module}", "share/mariadb_test_db.sql"}
            (src / f"bin/aria_chk{exe}").unlink()
            try:
                copy(src, dest)
                raise AssertionError("a missing program was accepted")
            except SystemExit as e:
                assert f"bin/aria_chk{exe}" in str(e)
    print("mariadb_files.py self-test ok")


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        self_test()
    elif len(sys.argv) == 3:
        print("left out:", " ".join(copy(*sys.argv[1:])))
    else:
        sys.exit(__doc__)
