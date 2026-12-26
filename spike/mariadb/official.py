#!/usr/bin/env python3
"""Phase 20 K1: what MariaDB's official Linux and Windows archives hold, and how small one gets.

  SERIES=11.8 python spike/mariadb/official.py -> dist/mariadb-<ver>-<linux|windows>-x86_64.tar.gz
"""
import hashlib, os, pathlib, re, shutil, subprocess, sys, tarfile, urllib.request, zipfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
WIN = os.name == "nt"
SERIES = os.environ["SERIES"]
pins = (ROOT / "spike/mariadb/pins.sh").read_text().split(f"  {SERIES})")[1].split(";;")[0]
VER = re.search(r"VER=(\S+)", pins)[1]
SHA = re.search(r"SHA_WINDOWS=(\S+)" if WIN else r"SHA_LINUX=(\S+)", pins)[1]
ASSET = f"mariadb-{VER}-winx64.zip" if WIN else f"mariadb-{VER}-linux-systemd-x86_64.tar.gz"
URL = f"https://archive.mariadb.org/mariadb-{VER}/{'winx64-packages' if WIN else 'bintar-linux-systemd-x86_64'}/{ASSET}"
WORK, DIST = ROOT / "work/official", ROOT / "dist"
mb = lambda n: f"{n / 1048576:.1f} MB"
size = lambda p: sum(f.lstat().st_size for f in p.rglob("*") if f.is_file() and not f.is_symlink()) if p.is_dir() else p.lstat().st_size


def note(title, text):
    print(f"::notice title={title}::{text}", flush=True)


shutil.rmtree(WORK, ignore_errors=True); WORK.mkdir(parents=True); DIST.mkdir(exist_ok=True)
subprocess.run(["curl", "-fsSL", "--retry", "5", "--retry-delay", "5", "-o", str(WORK / ASSET), URL], check=True)
got = hashlib.file_digest(open(WORK / ASSET, "rb"), "sha256").hexdigest()
assert got == SHA, f"SHA-256 {got}, not {SHA}"
print(f"SHA-256 ok, {mb((WORK / ASSET).stat().st_size)}: {URL}")
if WIN:
    zipfile.ZipFile(WORK / ASSET).extractall(WORK / "u")
else:
    subprocess.run(["tar", "xzf", str(WORK / ASSET), "-C", str(WORK)], check=True)
src = next(p for p in [*(WORK / "u").glob("*"), *WORK.glob("mariadb-*")] if p.is_dir())
total = size(src)
print(f"== unpacked: {mb(total)}")
for p in sorted(src.iterdir(), key=size, reverse=True)[:12]:
    print(f"  {mb(size(p)):>10}  {p.name}")
files = sorted((f for f in src.rglob("*") if f.is_file() and not f.is_symlink()), key=lambda f: f.stat().st_size, reverse=True)
print("== largest files")
for f in files[:45]:
    print(f"  {mb(f.stat().st_size):>10}  {f.relative_to(src)}")

out = f"mariadb-{VER}-{'windows' if WIN else 'linux'}-x86_64"
stage = WORK / "stage" / out
stage.mkdir(parents=True)
for part in ("bin", "lib", "share", "scripts"):
    if (src / part).exists():
        shutil.copytree(src / part, stage / part, symlinks=True)
(stage / "LICENSES").mkdir()
for f in ("COPYING", "THIRDPARTY", "CREDITS"):
    if (src / f).exists():
        shutil.copy2(src / f, stage / "LICENSES" / f)
# Not for a local development server: tests, development files, Galera, and the large engines.
GONE = r"""(mariadb-(client-)?test|mysql_?-?(client_)?test|mariadb-embedded|mysql_embedded|test-connect|garbd|galera|wsrep
|mariabackup|mariadb-backup|mbstream|mariadb[_-]config|mysql_config|mariadb-ldb|mysql_ldb|sst_dump|myrocks|ha_rocksdb|ha_mroonga|ha_connect|ha_spider|ha_oqgraph
|ha_columnstore|ha_sphinx|ha_s3|ha_tidesdb|ha_videx|JavaWrappers|JdbcInterface|mytop|aws_key|hashicorp|cracklib|auth_gssapi|auth_pam|pam_|provider_
|ha_example|ha_test_sql|test_|auth_test|qa_auth|dialog_examples|daemon_example|libdaemon|func_test|ftexample|mypluglib|adt_null|auth_0x0100|type_test
|debug_key|example_key|UpgradeWizard|HeidiSQL)"""
gone = re.compile(re.sub(r"\s", "", GONE), re.I)
dropped = {}
for f in sorted(stage.rglob("*")):
    rel = f.relative_to(stage)
    if not (f.is_file() or f.is_symlink()) or rel.parts[0] == "LICENSES":
        continue
    why = "engine or tool" if rel.parts[0] in ("bin", "lib", "scripts") and gone.search(f.name) else \
          "development" if f.suffix in (".a", ".lib", ".pdb", ".pc", ".m4", ".h", ".la") else \
          "groonga" if any(p in ("groonga", "mroonga", "groonga-normalizer-mysql", "aclocal", "man", "systemd") for p in rel.parts) else ""
    if why:
        dropped[why] = dropped.get(why, 0) + (0 if f.is_symlink() else f.stat().st_size)
        f.unlink()
print("== dropped:", {k: mb(v) for k, v in dropped.items()}, "and", ", ".join(p.name for p in src.iterdir() if not (stage / p.name).exists()))
for d in sorted((d for d in stage.rglob("*") if d.is_dir()), reverse=True):
    if not any(d.iterdir()):
        d.rmdir()
# Programs: the server, its clients, and what setup, upgrades and repairs need. The mysql* names are
# links on Linux and copies on Windows; Devid's mysql commands stay MySQL's.
KEEP = {"mariadbd", "server.dll", "mariadb", "mariadb-dump", "mariadb-admin", "mariadb-check", "mariadb-import", "mariadb-show", "mariadb-binlog",
        "mariadb-upgrade", "mariadb-tzinfo-to-sql", "mariadb-install-db", "my_print_defaults", "resolveip", "aria_chk"}
if WIN:
    KEEP.add("mysqld")   # mariadb-install-db.exe starts the server by that name
whole = size(stage)
for f in [*(stage / "bin").iterdir(), *(stage / "scripts").glob("mysql*"), *stage.rglob("Mongo*.jar"), *stage.rglob("handlersocket.so"), *stage.rglob("plugin_name_*"), *stage.rglob("zstd.so")]:
    if f.name.removesuffix(".exe") not in KEEP:
        f.unlink()
print(f"== without the programs a local server does not need: {mb(whole)} -> {mb(size(stage))}")
before = size(stage)
if not WIN:
    dangling = [str(f.relative_to(stage)) for f in stage.rglob("*") if f.is_symlink() and not f.exists()]
    print("dangling links removed:", dangling)
    for d in dangling:
        (stage / d).unlink()
    elf = [f for f in stage.rglob("*") if f.is_file() and not f.is_symlink() and f.open("rb").read(4) == b"\x7fELF"]
    d = subprocess.run(["readelf", "-S", "-W", str(stage / "bin/mariadbd")], capture_output=True, text=True).stdout
    print("== mariadbd's sections over 1 MB:")
    for m in re.finditer(r"\] (\S+)\s+\S+\s+\S+ \S+ (\S+)", d):
        if int(m[2], 16) > 1 << 20:
            print(f"  {mb(int(m[2], 16)):>10}  {m[1]}")
    subprocess.run(["strip", "--strip-debug", *map(str, elf)], check=True)
    print(f"== --strip-debug: {mb(before)} -> {mb(size(stage))}")
    subprocess.run(["strip", "--strip-unneeded", *map(str, elf)], check=True)
    print(f"== --strip-unneeded: {mb(size(stage))}")
    need, glibc = {}, set()
    for f in elf:
        o = subprocess.run(["objdump", "-p", str(f)], capture_output=True, text=True).stdout
        glibc.update(re.findall(r"GLIBC_([0-9.]+)", o))
        for lib in re.findall(r"NEEDED\s+(\S+)", o):
            need.setdefault(lib, []).append(f.name)
        for r in re.findall(r"R(?:UN)?PATH\s+(\S+)", o):
            print("runpath", r, f.name)
    print("== libraries needed:")
    for lib, by in sorted(need.items()):
        print(f"  {lib}: {len(by)} ({', '.join(sorted(by)[:8])})")
    note(f"Linux {SERIES} glibc", f"newest glibc symbol {max(glibc, key=lambda v: [int(x) for x in v.split('.')])}")
else:
    import vcredist
    print("== Visual C++ runtime imported:", sorted(vcredist.needed(stage)))
    print("\n".join(vcredist.bundle(stage, WORK)))
    vcredist.check(stage)
    names = {}
    for f in stage.rglob("*"):
        if f.is_file() and vcredist.is_pe(f):
            for n in vcredist.pe_imports(f):
                names.setdefault(n, []).append(f.name)
    print("mariadbd imports:", [n for n, by in names.items() if "mariadbd.exe" in by and not n.startswith("api-ms")])
print(f"== staged: {mb(size(stage))}")
for part in ("bin", "scripts", "lib", "share"):
    p = stage / part
    if p.exists():
        print(f"-- {part}: {mb(size(p))}")
        for f in sorted((f for f in p.rglob('*') if f.is_file()), key=lambda f: f.lstat().st_size, reverse=True)[:40 if part != "share" else 6]:
            print(f"  {mb(f.lstat().st_size):>10}  {f.relative_to(p)}{' -> ' + os.readlink(f) if f.is_symlink() else ''}")
archive = DIST / f"{out}.tar.gz"
with tarfile.open(archive, "w:gz", compresslevel=6) as t:
    t.add(stage, arcname=".")
note(f"{'Windows' if WIN else 'Linux'} {SERIES} size", f"official {mb((WORK / ASSET).stat().st_size)} ({mb(total)} unpacked) -> {mb(archive.stat().st_size)} ({mb(size(stage))} unpacked)")
