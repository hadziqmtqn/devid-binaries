#!/usr/bin/env python3
"""Windows x86_64 database archives for Devid (Phase 17 W2, D-066): the official builds, mirrored,
trimmed as on the other platforms, and smoke-tested on a Windows runner as they ship. Valkey, which
has no official Windows build, is built here from its source.

  python scripts/windows-db.py mysql <series>       -> dist/mysql-<ver>-windows-x86_64.tar.gz
  python scripts/windows-db.py mariadb <series>     -> dist/mariadb-<ver>-windows-x86_64.tar.gz
  python scripts/windows-db.py postgresql <series>  -> dist/postgresql-<ver>-windows-x86_64.tar.gz
  python scripts/windows-db.py mongodb <series>     -> dist/mongodb-<ver>-windows-x86_64.tar.gz
  python scripts/windows-db.py mongosh              -> dist/mongosh-<ver>-windows-x86_64.tar.gz
  python scripts/windows-db.py valkey <series>      -> dist/valkey-<ver>-windows-x86_64.tar.gz
  python scripts/windows-db.py matrix               the db release workflow's Windows jobs (JSON)

Sources:
- MySQL: Oracle's "ZIP Archive" for Windows, checked against the SHA-256 that db/versions.json pins
  under "windows-x86_64" (reviewed in its pull request, as for the other platforms). Left out, as
  elsewhere: debug builds and plugins, the MeCab parser, import libraries and headers.
- MariaDB (Devid D-071): MariaDB's own zip, checked against the SHA-256 that db/versions.json pins.
  Kept: the files that scripts/mariadb_files.py lists, as elsewhere.
- PostgreSQL: EDB's binaries zip, the one postgresql.org names for bundling PostgreSQL in another
  program. db/versions.json pins its EDB build (such as 18.7-1) and SHA-256 under
  "postgresql-windows". Kept: bin\\, lib\\, share\\ and include\\, as elsewhere; left out: pgAdmin 4,
  StackBuilder, documentation and debug symbols.
- MongoDB: the Community build for Windows, checked against the SHA-256 in MongoDB's full.json;
  bin\\mongod.exe, as elsewhere.
- mongosh: the win32-x64 zip, checked against the SHA-256 GitHub records for the release asset.
- Valkey (Devid D-073): its official source, built by scripts/build-valkey.sh in the MSYS2 that is on
  the runner. The archive carries MSYS2's runtime, msys-2.0.dll, which the programs need.

Each other archive carries the Visual C++ runtime DLLs its programs import, beside them
(scripts/vcredist.py), since a fresh Windows 11 has none and the runner's System32 would hide that.

A pin that db/versions.json lacks stops the job after its smoke test, with the digest to review
and pin; the archive is not written.

The smoke test unpacks the archive into a fresh folder, makes a data directory, starts the server on
127.0.0.1 and a spare port, runs a query with the bundled client, and stops it with its own command:
mysqladmin or mariadb-admin shutdown; pg_ctl stop (pg_ctl also starts it, since PostgreSQL refuses an elevated token,
which pg_ctl drops); MongoDB's shutdown command, as `mongod --shutdown` is Linux-only; and Valkey's
SHUTDOWN, since Windows has no SIGTERM.
"""

import hashlib
import json
import os
import pathlib
import random
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request
import zipfile
from datetime import datetime, timezone

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import db  # noqa: E402  (db.py: pins and MongoDB's full.json)
import mariadb_files  # noqa: E402  (which of MariaDB's files to keep)
import vcredist  # noqa: E402  (the Visual C++ runtime beside the programs)

WORK = pathlib.Path(os.environ.get("WORK", ROOT / "work")) / "windows-db"
DIST = pathlib.Path(os.environ.get("DIST", ROOT / "dist"))
OS_ARCH = "windows-x86_64"
UNPINNED = []


def say(text):
    print(text, flush=True)


def fail(text):
    sys.exit(f"FAIL: {text}")


def fresh(path):
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True)
    return path


def sha256_file(path, algorithm="sha256"):
    h = hashlib.new(algorithm)
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch(urls, name, sha=None, what=""):
    """The first URL that downloads, into WORK/downloads/<name>. Checks `sha` when pinned; otherwise
    records the digest to pin. Returns (path, url, sha256)."""
    path = WORK / "downloads" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    errors = []
    for url in urls:
        if not path.exists():
            r = subprocess.run(["curl.exe", "-fsSL", "--retry", "5", "--retry-all-errors", "-o", str(path), url])
            if r.returncode != 0:
                errors.append(f"{url}: curl {r.returncode}")
                path.unlink(missing_ok=True)
                continue
        digest = sha256_file(path)
        if sha and digest != sha:
            fail(f"{url}: SHA-256 {digest} does not match the pin {sha}")
        if not sha:
            UNPINNED.append(f"{what or name}: sha256 {digest} ({url})")
        say(f"{name}: {path.stat().st_size >> 20} MB, SHA-256 {'matches its pin' if sha else digest + ' (not pinned)'}")
        return path, url, digest
    fail("; ".join(errors))


def unzip(path, dest):
    with zipfile.ZipFile(path) as z:
        z.extractall(dest)
    return dest


def only_child(folder):
    kids = [p for p in folder.iterdir() if p.is_dir()]
    if len(kids) != 1:
        fail(f"{folder} holds {len(kids)} folders, expected one")
    return kids[0]


def buildinfo(stage, lines):
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    (stage / "BUILDINFO").write_text("\n".join([*lines, "os windows", "arch x86_64", f"mirrored {stamp}"]) + "\n", encoding="utf-8")


def pack(stage, name):
    DIST.mkdir(parents=True, exist_ok=True)
    out = DIST / f"{name}.tar.gz"
    with tarfile.open(out, "w:gz") as tar:
        tar.add(stage, arcname=".")
    say(f"packed {out.name} ({out.stat().st_size >> 20} MB)")
    return out


def unpacked(archive):
    """The archive as it ships, unpacked into a fresh folder."""
    folder = fresh(WORK / "smoke" / archive.name.removesuffix(".tar.gz"))
    with tarfile.open(archive) as tar:
        tar.extractall(folder, filter="data")
    return folder


def spare_port():
    """A port for a smoke test, checked with a test bind. It is drawn below Windows' dynamic range
    (49152 and up), where Hyper-V and WinNAT reserve blocks that no process may bind: in run
    46560861283 PostgreSQL 19 drew one and got "Permission denied". A reserved port lower down fails
    the test bind and another is drawn."""
    import socket

    for _ in range(50):
        port = random.randint(20000, 39999)
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    fail("no port between 20000 and 39999 could be bound")


def run(cmd, timeout=300, **kwargs):
    return subprocess.run([str(c) for c in cmd], capture_output=True, text=True, errors="replace", timeout=timeout, **kwargs)


def until(fn, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if fn():
            return True
        time.sleep(0.5)
    return False


def tail(path, n=40):
    try:
        return "\n".join(pathlib.Path(path).read_text(errors="replace").splitlines()[-n:])
    except OSError:
        return ""


def pinned_or_stop(archive):
    """After the smoke test: an archive from an unpinned download is removed, and the job stops
    with the digests to review and pin."""
    if UNPINNED:
        archive.unlink(missing_ok=True)
        fail("db/versions.json lacks these pins; review and add them:\n  " + "\n  ".join(UNPINNED))


# MySQL.
def mysql(series):
    p = db.pins()
    build = p["mysql"].get(series, {}).get(OS_ARCH)
    if not build:
        fail(f"db/versions.json pins no MySQL {series} for {OS_ARCH}")
    version, sha = build["version"], build.get("sha256")
    name = f"mysql-{version}-winx64.zip"
    zp, url, digest = fetch(
        [f"https://cdn.mysql.com/Downloads/MySQL-{series}/{name}", f"https://downloads.mysql.com/archives/get/p/23/file/{name}"],
        name, sha, f"mysql {series} {OS_ARCH} {version}",
    )
    src = only_child(unzip(zp, fresh(WORK / "unzip" / f"mysql-{series}")))
    if not (src / "bin" / "mysqld.exe").exists() or not (src / "LICENSE").exists():
        fail(f"{name} lacks bin\\mysqld.exe or LICENSE")
    out = f"mysql-{version}-{OS_ARCH}"
    stage = fresh(WORK / "stage" / out)
    for part in ("bin", "lib", "share", "docs"):
        if (src / part).exists():
            shutil.copytree(src / part, stage / part)
    (stage / "LICENSES").mkdir()
    shutil.copy2(src / "LICENSE", stage / "LICENSES" / "mysql.txt")
    if (src / "README").exists():
        shutil.copy2(src / "README", stage / "LICENSES" / "mysql-README.txt")
    for gone in ("bin/mysqld-debug.exe", "lib/plugin/debug", "lib/mecab", "lib/plugin/libpluginmecab.dll", "include"):
        target = stage / gone
        shutil.rmtree(target, ignore_errors=True) if target.is_dir() else target.unlink(missing_ok=True)
    for pattern in ("*.pdb", "*.lib"):
        for f in stage.rglob(pattern):
            f.unlink()
    # Oracle's download page shows only an MD5: a reviewer compares this one with it.
    md5 = sha256_file(zp, "md5")
    say(f"{name}: MD5 {md5} (compare with Oracle's download page)")
    vc = vcredist.bundle(stage, WORK)
    vcredist.check(stage)
    buildinfo(stage, [f"mysql {version}", f"source {url} (official build, not modified; trimmed)", f"sha256 {digest}", f"md5 {md5}", *vc])
    archive = pack(stage, out)
    mysql_smoke(archive, version)
    pinned_or_stop(archive)


def mysql_smoke(archive, version):
    root = unpacked(archive)
    bin_, data, log = root / "bin", root.parent / f"{root.name}-data", root.parent / f"{root.name}.log"
    shutil.rmtree(data, ignore_errors=True)
    base = ["--no-defaults", f"--basedir={root}", f"--datadir={data}"]
    r = run([bin_ / "mysqld.exe", *base, "--initialize-insecure", "--console"], timeout=600)
    if r.returncode != 0:
        fail(f"mysqld --initialize-insecure: {r.stdout[-800:]}{r.stderr[-800:]}")
    port = spare_port()
    with open(log, "w", encoding="utf-8") as out:
        server = subprocess.Popen([str(bin_ / "mysqld.exe"), *base, f"--port={port}", "--bind-address=127.0.0.1", "--mysqlx=OFF", "--console"],
                                  stdout=out, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
    admin = [bin_ / "mysqladmin.exe", "--no-defaults", "-h127.0.0.1", f"-P{port}", "-uroot"]
    if not until(lambda: run([*admin, "ping"], timeout=10).returncode == 0, 120):
        server.kill()
        fail(f"mysqld did not answer:\n{tail(log)}")
    r = run([bin_ / "mysql.exe", "--no-defaults", "-h127.0.0.1", f"-P{port}", "-uroot", "-N", "-e", "SELECT VERSION()"])
    # A hotfix re-release such as 8.4.13.1 may still call itself 8.4.13.
    if ".".join(version.split(".")[:3]) not in r.stdout:
        server.kill()
        fail(f"mysql.exe: {r.stdout}{r.stderr}")
    run([*admin, "shutdown"], timeout=120)
    try:
        server.wait(120)
    except subprocess.TimeoutExpired:
        server.kill()
        fail("mysqladmin shutdown did not stop mysqld")
    if server.returncode != 0 or "Shutdown complete" not in tail(log, 400):
        fail(f"mysqld stopped with {server.returncode}:\n{tail(log)}")
    say(f"ok: MySQL {version} starts, answers SELECT VERSION() and stops cleanly")


# MariaDB.
def mariadb(series):
    build = db.pins()["mariadb"][series]
    version, sha = build["version"], build.get(OS_ARCH)
    url = db.mariadb_url(version, OS_ARCH)
    zp, url, digest = fetch([url], url.rsplit("/", 1)[1], sha, f"mariadb {series} {OS_ARCH} {version}")
    src = only_child(unzip(zp, fresh(WORK / "unzip" / f"mariadb-{series}")))
    out = f"mariadb-{version}-{OS_ARCH}"
    stage = fresh(WORK / "stage" / out)
    say("left out: " + " ".join(mariadb_files.copy(src, stage)))
    (stage / "LICENSES").mkdir()
    for f, name in (("COPYING", "mariadb"), ("THIRDPARTY", "mariadb-THIRDPARTY"), ("CREDITS", "mariadb-CREDITS")):
        shutil.copy2(src / f, stage / "LICENSES" / f"{name}.txt")
    vc = vcredist.bundle(stage, WORK)
    vcredist.check(stage)
    buildinfo(stage, [f"mariadb {version}", f"source {url} (official build, not modified; trimmed)", f"sha256 {digest}", *vc])
    archive = pack(stage, out)
    mariadb_smoke(archive, version)
    pinned_or_stop(archive)


def mariadb_smoke(archive, version):
    """As scripts/db-smoke.sh does on macOS and Linux: set up by --bootstrap, with a certificate and a
    temporary folder of its own, in folders with a space, and ready at the first sign-in."""
    root = unpacked(archive)
    bin_, home = root / "bin", fresh(root.parent / f"{root.name} data")
    data, tmp, log, cert, key = home / "data dir", home / "tmp", home / "log.err", home / "cert.pem", home / "key.pem"
    data.mkdir()
    tmp.mkdir()
    for f in sorted(bin_.glob("*.exe")):
        # Those two run below; mariadb-upgrade --version ends with 1.
        if f.stem not in ("mariadbd", "mariadb-upgrade"):
            r = run([f, "--version"], timeout=60)
            if r.returncode != 0:
                fail(f"{f.name} --version exited {r.returncode}: {r.stdout}{r.stderr}")
    base = [bin_ / "mariadbd.exe", "--no-defaults", f"--basedir={root}", f"--datadir={data}", f"--tmpdir={tmp}"]
    sql = "CREATE DATABASE mysql;\nUSE mysql;\nSET @auth_root_socket=NULL;\n"
    sql += "\n".join((root / "share" / f"{f}.sql").read_text(encoding="utf-8") for f in mariadb_files.SETUP_SQL)
    sql = "".join(line for line in sql.splitlines(True) if "@current_hostname" not in line)
    r = subprocess.run([str(c) for c in [*base, "--bootstrap", "--enforce-storage-engine=", "--max-allowed-packet=8M",
                                         "--net-buffer-length=16K"]], input=sql.encode(), capture_output=True, timeout=600)
    if r.returncode != 0:
        fail(f"mariadbd --bootstrap: {(r.stdout + r.stderr).decode(errors='replace')[-1500:]}")
    for cmd in (["ecparam", "-name", "prime256v1", "-genkey", "-noout", "-param_enc", "named_curve", "-out", key],
                ["req", "-x509", "-new", "-key", key, "-out", cert, "-days", "2", "-subj", "/CN=smoke"]):
        r = run(["openssl", *cmd])
        if r.returncode != 0:
            fail(f"openssl {cmd[0]}: {r.stderr}")
    port = spare_port()
    server = subprocess.Popen([str(c) for c in [*base, f"--port={port}", "--bind-address=127.0.0.1", "--skip-log-bin", "--performance-schema=OFF",
                                                f"--ssl-cert={cert}", f"--ssl-key={key}", f"--log-error={log}"]],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    at = ["-h127.0.0.1", f"-P{port}"]

    def client(program, *args, password=None, timeout=120):
        r = run([bin_ / f"{program}.exe", "--no-defaults", *at, *args], timeout=timeout,
                env={**os.environ, **({"MYSQL_PWD": password} if password else {})})
        if r.returncode != 0:
            server.kill()
            fail(f"{program} {args}: {r.stdout[-1500:]}{r.stderr[-1500:]}\n{tail(log)}")
        return r.stdout

    if not until(lambda: run([bin_ / "mariadb.exe", "--no-defaults", *at, "-uroot", "-e", "SELECT 1"], timeout=30).returncode == 0, 120):
        server.kill()
        fail(f"mariadbd did not answer:\n{tail(log)}")
    got = client("mariadb", "-uroot", "--batch", "-N", "-e",
                 "CREATE DATABASE smoke; CREATE TABLE smoke.t (id INT PRIMARY KEY, s VARCHAR(10)) ENGINE=InnoDB; INSERT INTO smoke.t VALUES (1, 'ok');"
                 "INSTALL SONAME 'ha_blackhole'; CREATE USER smoke@'127.0.0.1' IDENTIFIED BY 'smoke'; GRANT ALL ON smoke.* TO smoke@'127.0.0.1';"
                 "SELECT CONCAT(VERSION(), ' ', s) FROM smoke.t; SELECT GROUP_CONCAT(User, '@', Host ORDER BY User, Host) FROM mysql.user; SHOW DATABASES LIKE 'test'").split("\n")
    if got != [f"{version}-MariaDB ok", "mariadb.sys@localhost,root@127.0.0.1,root@::1,root@localhost,smoke@127.0.0.1", ""]:
        server.kill()
        fail(f"version, accounts and no test database: {got}")
    # An account with a password signs in over TCP only through TLS.
    tls = client("mariadb", "-usmoke", "--batch", "-N", "-e", "SHOW STATUS LIKE 'Ssl_cipher'", "smoke", password="smoke")
    dump = client("mariadb-dump", "-usmoke", "smoke", password="smoke")
    if "TLS_" not in tls or "(1,'ok')" not in dump:
        server.kill()
        fail(f"sign-in with a password and a dump: {tls!r}\n{dump[-800:]}")
    client("mariadb-upgrade", "-uroot", "--force", timeout=300)
    client("mariadb-admin", "-uroot", "shutdown")
    try:
        server.wait(120)
    except subprocess.TimeoutExpired:
        server.kill()
        fail("mariadb-admin shutdown did not stop mariadbd")
    if server.returncode != 0 or "Shutdown complete" not in tail(log, 400):
        fail(f"mariadbd stopped with {server.returncode}:\n{tail(log)}")
    say(f"ok: MariaDB {version} is set up, starts, answers with and without a password ({tls.split()[-1]}), dumps, upgrades and stops cleanly")


# PostgreSQL.
def postgresql(series):
    p = db.pins()
    version = p["postgresql"][series]
    pin = p.get("postgresql-windows", {}).get(series, {})
    builds = [pin["build"]] if pin.get("build") else [f"{version}-{n}" for n in (1, 2, 3)]
    if pin.get("build") and not pin["build"].startswith(version + "-"):
        fail(f"postgresql-windows {series} pins build {pin['build']}, not of {version}")
    urls = [f"https://get.enterprisedb.com/postgresql/postgresql-{b}-windows-x64-binaries.zip" for b in builds]
    if not pin.get("build"):
        urls = [u for u in urls if db.exists(u)][:1] or urls
    build = urls[0].rsplit("postgresql-", 1)[1].removesuffix("-windows-x64-binaries.zip")
    zp, url, digest = fetch(urls, f"postgresql-{version}-windows-x64-binaries.zip", pin.get("sha256"),
                            f"postgresql-windows {series} build {build}")
    src = unzip(zp, fresh(WORK / "unzip" / f"postgresql-{series}")) / "pgsql"
    if not (src / "bin" / "postgres.exe").exists():
        fail(f"{zp.name} lacks pgsql\\bin\\postgres.exe")
    out = f"postgresql-{version}-{OS_ARCH}"
    stage = fresh(WORK / "stage" / out)
    for part in ("bin", "lib", "share", "include"):
        if (src / part).exists():
            shutil.copytree(src / part, stage / part)
    (stage / "LICENSES").mkdir()
    for f in src.glob("*"):
        if f.is_file() and f.suffix.lower() in (".txt", "") and any(k in f.name.lower() for k in ("licen", "copyright")):
            shutil.copy2(f, stage / "LICENSES" / f"postgresql-{f.name}")
    copyright_ = src / "doc" / "COPYRIGHT"
    if copyright_.exists():
        shutil.copy2(copyright_, stage / "LICENSES" / "postgresql.txt")
    for f in stage.rglob("*.pdb"):
        f.unlink()
    vc = vcredist.bundle(stage, WORK)
    vcredist.check(stage)
    buildinfo(stage, [f"postgresql {version}", f"source {url} (EDB's binaries zip, not modified; trimmed)", f"edb_build {build}", f"sha256 {digest}", *vc])
    archive = pack(stage, out)
    postgresql_smoke(archive, version)
    pinned_or_stop(archive)


def postgresql_smoke(archive, version):
    root = unpacked(archive)
    bin_, data, log = root / "bin", root.parent / f"{root.name}-data", root.parent / f"{root.name}.log"
    shutil.rmtree(data, ignore_errors=True)
    r = run([bin_ / "initdb.exe", "-D", data, "-U", "postgres", "-A", "trust", "-E", "UTF8", "--no-instructions"], timeout=600)
    if r.returncode != 0:
        fail(f"initdb: {r.stdout[-800:]}{r.stderr[-800:]}")
    port = spare_port()
    # pg_ctl's server inherits its standard handles: a file, not pipes, or subprocess waits on them.
    with open(root.parent / f"{root.name}.pg_ctl", "w", encoding="utf-8") as out:
        code = subprocess.run([str(bin_ / "pg_ctl.exe"), "start", "-D", str(data), "-o", f"-p {port} -c listen_addresses=127.0.0.1",
                               "-l", str(log), "-w", "-t", "120"], stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                              timeout=180).returncode
    if code != 0:
        fail(f"pg_ctl start exited {code}:\n{tail(log)}")
    lines = (data / "postmaster.pid").read_text().splitlines()
    if len(lines) < 8 or lines[7].strip() != "ready":
        fail(f"postmaster.pid does not say ready on line 8: {lines}")
    r = run([bin_ / "psql.exe", "-h", "127.0.0.1", "-p", port, "-U", "postgres", "-At", "-c", "SELECT version()"])
    if f"PostgreSQL {version}" not in r.stdout:
        fail(f"psql: {r.stdout}{r.stderr}")
    with open(root.parent / f"{root.name}.pg_ctl", "a", encoding="utf-8") as out:
        code = subprocess.run([str(bin_ / "pg_ctl.exe"), "stop", "-D", str(data), "-m", "fast", "-w"], stdout=out,
                              stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=180).returncode
    if code != 0 or "database system is shut down" not in tail(log, 400):
        fail(f"pg_ctl stop exited {code}:\n{tail(log)}")
    say(f"ok: PostgreSQL {version} starts through pg_ctl, says ready, answers psql and stops cleanly")


# MongoDB and mongosh.
def mongosh_archive():
    version = db.pins()["mongosh"]
    asset = f"mongosh-{version}-win32-x64.zip"
    release = json.loads(db.get(f"https://api.github.com/repos/mongodb-js/mongosh/releases/tags/v{version}"))
    entry = next((a for a in release.get("assets", []) if a["name"] == asset), None)
    if not entry or not str(entry.get("digest", "")).startswith("sha256:"):
        fail(f"mongosh {version}: no {asset} with a digest on GitHub")
    zp, url, digest = fetch([entry["browser_download_url"]], asset, entry["digest"].removeprefix("sha256:"))
    src = only_child(unzip(zp, fresh(WORK / "unzip" / "mongosh")))
    out = f"mongosh-{version}-{OS_ARCH}"
    stage = fresh(WORK / "stage" / out)
    (stage / "bin").mkdir()
    for f in (src / "bin").iterdir():
        shutil.copy2(f, stage / "bin" / f.name)
    (stage / "LICENSES").mkdir()
    for f in src.iterdir():
        if f.is_file() and any(k in f.name.upper() for k in ("LICENSE", "THIRD_PARTY", "NOTICE")):
            shutil.copy2(f, stage / "LICENSES" / f"mongosh-{f.name}")
    vc = vcredist.bundle(stage, WORK)
    vcredist.check(stage)
    buildinfo(stage, [f"mongosh {version}", f"source {url} (official build, not modified)", f"sha256 {digest}", *vc])
    archive = pack(stage, out)
    r = run([unpacked(archive) / "bin" / "mongosh.exe", "--version"], timeout=60)
    if version not in r.stdout:
        fail(f"mongosh --version: {r.stdout}{r.stderr}")
    say(f"ok: mongosh {version} runs")
    return archive


def mongodb(series):
    version = db.pins()["mongodb"][series]
    url, sha = db.mongodb_pick(db.mongodb_full(), version, "windows", "x86_64")
    zp, url, digest = fetch([url], url.rsplit("/", 1)[-1], sha)
    src = only_child(unzip(zp, fresh(WORK / "unzip" / f"mongodb-{series}")))
    if not (src / "bin" / "mongod.exe").exists() or not (src / "LICENSE-Community.txt").exists():
        fail(f"{zp.name} lacks bin\\mongod.exe or LICENSE-Community.txt")
    out = f"mongodb-{version}-{OS_ARCH}"
    stage = fresh(WORK / "stage" / out)
    (stage / "bin").mkdir()
    shutil.copy2(src / "bin" / "mongod.exe", stage / "bin" / "mongod.exe")
    (stage / "LICENSES").mkdir()
    shutil.copy2(src / "LICENSE-Community.txt", stage / "LICENSES" / "mongodb-sspl.txt")
    for f in ("MPL-2", "THIRD-PARTY-NOTICES", "README"):
        if (src / f).exists():
            shutil.copy2(src / f, stage / "LICENSES" / f"mongodb-{f}.txt")
    vc = vcredist.bundle(stage, WORK)
    vcredist.check(stage)
    buildinfo(stage, [f"mongodb {version}", f"source {url} (official Community build, not modified; mongod.exe)", f"sha256 {digest}", *vc])
    archive = pack(stage, out)
    mongodb_smoke(archive, version)


def mongodb_smoke(archive, version):
    shell = sorted(DIST.glob("mongosh-*.tar.gz")) or [mongosh_archive()]
    mongosh = unpacked(shell[-1]) / "bin" / "mongosh.exe"
    root = unpacked(archive)
    data, log = fresh(root.parent / f"{root.name}-data"), root.parent / f"{root.name}.log"
    port = spare_port()
    server = subprocess.Popen([str(root / "bin" / "mongod.exe"), "--dbpath", str(data), "--port", str(port), "--bind_ip", "127.0.0.1",
                               "--logpath", str(log)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              creationflags=subprocess.CREATE_NO_WINDOW)
    uri = f"mongodb://127.0.0.1:{port}/?directConnection=true"
    ping = lambda: run([mongosh, uri, "--quiet", "--eval", "db.adminCommand({ping: 1}).ok"], timeout=30).stdout.strip() == "1"  # noqa: E731
    if not until(ping, 120):
        server.kill()
        fail(f"mongod did not answer:\n{tail(log)}")
    r = run([mongosh, uri, "--quiet", "--eval", 'db.w.insertOne({a: 1}); db.w.findOne().a'], timeout=60)
    if r.stdout.strip().splitlines()[-1:] != ["1"]:
        server.kill()
        fail(f"mongosh insert and find: {r.stdout}{r.stderr}")
    run([mongosh, uri, "--quiet", "--eval", "db.adminCommand({shutdown: 1})"], timeout=60)
    try:
        server.wait(120)
    except subprocess.TimeoutExpired:
        server.kill()
        fail("the shutdown command did not stop mongod")
    if server.returncode != 0:
        fail(f"mongod exited {server.returncode}:\n{tail(log)}")
    say(f"ok: MongoDB {version} starts, answers mongosh and stops cleanly with its shutdown command")


# Valkey.
def valkey(series):
    version, url, sha = db.valkey_source(db.pins(), series)
    env = {**os.environ, "MSYSTEM": "MSYS", "CHERE_INVOKING": "1", "SERIES": series, "VALKEY_SOURCE": f"{version} {url} {sha}"}

    def msys2(command):
        say(f"MSYS2: {command}")
        return subprocess.run([r"C:\msys64\usr\bin\bash.exe", "-lc", command], cwd=ROOT, env=env).returncode

    # The runtime first and alone: its update ends the shell that asked for it, so the next command says
    # whether MSYS2 works.
    msys2("pacman -Sy --noconfirm msys2-runtime")
    for command in ("pacman -S --noconfirm --needed gcc make tar", "scripts/build-valkey.sh"):
        code = msys2(command)
        if code != 0:
            fail(f"{command} exited {code}")
    valkey_smoke(DIST / f"valkey-{version}-{OS_ARCH}.tar.gz", version)


def valkey_smoke(archive, version):
    """As scripts/db-smoke.sh does on macOS and Linux: with Devid's settings, in a folder with a space,
    and what it held must be back after a stop."""
    root = unpacked(archive)
    data, log = fresh(root.parent / f"{root.name} data"), root.parent / f"{root.name}.log"
    port = spare_port()
    # Windows' own folders only: Git and MSYS2, whose DLLs would hide one that the archive lacks, are
    # on the runner's PATH.
    windows = os.environ["SystemRoot"]
    env = {**os.environ, "PATH": rf"{windows}\System32;{windows}"}
    server = None

    def stop_with(text):
        if server:
            server.kill()
        fail(f"{text}\n{tail(log)}")

    def cli(*args):
        r = run([root / "bin" / "valkey-cli.exe", "-e", "-h", "127.0.0.1", "-p", port, *args], timeout=60, env=env)
        return r.stdout.strip() if r.returncode == 0 else f"exit {r.returncode}: {r.stdout}{r.stderr}"

    def expect(want, *args):
        got = cli(*args)
        if got.split() != want.split():
            stop_with(f"valkey-cli {' '.join(args)}: {got!r}, not {want!r}")

    def start():
        # It takes a path with forward slashes, as a Cygwin program does.
        with open(log, "ab") as out:
            p = subprocess.Popen([str(root / "bin" / "valkey-server.exe"), "--bind", "127.0.0.1", "--port", str(port), "--dir", data.as_posix(),
                                  "--save", "300", "1", "--maxmemory", "128mb", "--maxmemory-policy", "volatile-lru",
                                  "--stop-writes-on-bgsave-error", "no", "--hz", "1"],
                                 stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
        if not until(lambda: p.poll() is not None or cli("ping") == "PONG", 60) or p.poll() is not None:
            p.kill()
            fail(f"valkey-server did not answer (exit code {p.poll()}):\n{tail(log)}")
        return p

    def shutdown():
        cli("shutdown")
        try:
            server.wait(60)
        except subprocess.TimeoutExpired:
            stop_with("SHUTDOWN did not stop valkey-server")
        if server.returncode != 0:
            fail(f"valkey-server stopped with {server.returncode}:\n{tail(log)}")

    r = run([root / "bin" / "valkey-server.exe", "--version"], timeout=60, env=env)
    if f"v={version} " not in r.stdout:
        fail(f"valkey-server --version exited {r.returncode}: {r.stdout}{r.stderr}")
    server = start()
    expect("OK", "set", "smoke:before", "ok", "EX", "3600")
    expect("2", "rpush", "smoke:queue", "1", "2")
    expect("2", "eval", "return redis.call('llen', KEYS[1])", "1", "smoke:queue")  # Laravel's queue is Lua scripts
    # A save in the background is a second process, which Windows has no fork() for: the runtime imitates it.
    expect("Background saving started", "bgsave")
    if not until(lambda: "rdb_bgsave_in_progress:0" in cli("info", "persistence"), 60):
        stop_with("the save did not end")
    if "rdb_last_bgsave_status:ok" not in cli("info", "persistence") or not (data / "dump.rdb").exists():
        stop_with("the save failed")
    expect("OK", "set", "smoke:after", "ok")
    shutdown()
    server = start()
    expect("ok ok", "mget", "smoke:before", "smoke:after")
    expect("2", "llen", "smoke:queue")
    shutdown()
    say(f"ok: Valkey {version} starts, runs a Lua script, saves in the background and stops with its data saved")


def matrix():
    p = db.pins()
    jobs = [{"engine": "mysql", "series": s} for s in p["mysql"]]
    jobs += [{"engine": "mariadb", "series": s} for s in p["mariadb"]]
    jobs += [{"engine": "postgresql", "series": s} for s in p["postgresql"]]
    jobs += [{"engine": "mongodb", "series": s} for s in p["mongodb"]]
    jobs.append({"engine": "mongosh", "series": ""})
    jobs += [{"engine": "valkey", "series": s} for s in p["valkey"]]
    out = json.dumps({"include": jobs})
    print(out)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"windows_matrix={out}\n")


def main():
    args = sys.argv[1:]
    if args == ["matrix"]:
        matrix()
    elif args == ["mongosh"]:
        mongosh_archive()
    elif len(args) == 2 and args[0] in ("mysql", "mariadb", "postgresql", "mongodb", "valkey"):
        {"mysql": mysql, "mariadb": mariadb, "postgresql": postgresql, "mongodb": mongodb, "valkey": valkey}[args[0]](args[1])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
