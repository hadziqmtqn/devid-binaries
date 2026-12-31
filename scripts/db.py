#!/usr/bin/env python3
"""Database binaries for Devid (D-058, D-071, D-073): pinned versions, upstream lookups and the db release manifest.

db/versions.json pins every version, and the SHA-256 of each MySQL archive (Oracle publishes only
an MD5 on a download page that refuses scripts, so a pin is reviewed in its pull request). MySQL is
pinned per platform: Oracle stopped building for Intel Macs after 8.4.11 and 9.7.4, so those stay on
their last build while the other platforms move on.
MariaDB (D-071) has one version per series, with the SHA-256 that MariaDB's download API lists for the
source (built for macOS, which MariaDB does not publish) and for its Linux and Windows archives.
Valkey (D-073) has one version per series, with the SHA-256 that Valkey publishes for its source
(valkey-hashes): scripts/build-valkey.sh builds it for every platform.
MongoDB's SHA-256 comes from its own full.json, PostgreSQL's from the .sha256 file next to the source
and mongosh's from the digest GitHub records for the release asset.

Windows x86_64 (Devid D-066) comes from scripts/windows-db.py, on its own Windows runners: Oracle's ZIP
Archive pinned under "windows-x86_64" like the other MySQL builds, EDB's PostgreSQL binaries zip pinned
under "postgresql-windows" (its EDB build and SHA-256), MongoDB's and mongosh's official Windows
builds, and Valkey built in MSYS2. A release needs every engine and series on every platform, Windows
included: Devid reads the Windows archives since 0.25.0, and db-latest's manifest replaces the one
before it, so an engine left out could no longer be installed there.

  scripts/db.py series <engine>                 the pinned series, one per line (mysql, mariadb, postgresql, mongodb, valkey)
  scripts/db.py version <engine> [<series>] [<os-arch>]
                                                the pinned version (mongosh has no series; MySQL needs <os-arch>)
  scripts/db.py mysql-sha256 <series> <os-arch> the pinned SHA-256 of one MySQL archive
  scripts/db.py mariadb-asset <series> <source|linux-x86_64|windows-x86_64>
                                                "<url> <sha256>" of a MariaDB archive
  scripts/db.py valkey-source <series>          "<version> <url> <sha256>" of Valkey's source
  scripts/db.py source <name>                   "<version> <url> <sha256>" of a pinned source (openssl, libaio, gnutls, ...)
  scripts/db.py source-sha256 <url>             the SHA-256 of the pinned source with this URL, or nothing
  scripts/db.py sources                         "<url> <sha256>" of every source a release carries, one per line
  scripts/db.py mongodb-asset <version> <os> <arch>
                                                "<url> <sha256>" of the official MongoDB Community archive
  scripts/db.py matrix                          the release workflow's job matrix as JSON (in $GITHUB_OUTPUT too)
  scripts/db.py manifest --tag T [--dist dist] [--repo owner/name]
                                                write manifest.json and checksums.txt for the db release
  scripts/db.py check                           report newer upstream versions and series, changes nothing
  scripts/db.py digests                         SHA-256 and MD5 of each MySQL archive pinned without a SHA-256
  scripts/db.py --self-test
"""

import argparse
import hashlib
import json
import os
import pathlib
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone

ROOT = pathlib.Path(__file__).resolve().parent.parent
VERSIONS = ROOT / "db" / "versions.json"
ENGINES = ["mysql", "mariadb", "postgresql", "mongodb", "valkey"]
# Devid's arch keys (platform::arch_key()): bare arch on macOS, os-arch on Linux, as in manifest.py.
TARGETS = [
    {"os": "darwin", "arch": "x86_64", "key": "x86_64", "runner": "macos-15-intel"},
    {"os": "darwin", "arch": "arm64", "key": "arm64", "runner": "macos-15"},
    {"os": "linux", "arch": "x86_64", "key": "linux-x86_64", "runner": "ubuntu-24.04"},
]
# mysql-9.7.4-darwin-arm64.tar.gz / postgresql-17.12-linux-x86_64.tar.gz / mongosh-2.14.3-darwin-x86_64.tar.gz
NAME = re.compile(r"^(?P<tool>mysql|mariadb|postgresql|mongodb|mongosh|valkey)-(?P<version>\d+\.\d+(?:\.\d+){0,2})"
                  r"-(?P<os>darwin|linux|windows)-(?P<arch>x86_64|arm64)\.tar\.gz$")
# The Windows key every engine has besides TARGETS' (Devid D-066), built by scripts/windows-db.py.
WINDOWS = "windows-x86_64"


def pins():
    return json.loads(VERSIONS.read_text())


def series_of(engine, version):
    """'9.7.4' -> '9.7' (MySQL, MariaDB, MongoDB, Valkey); '17.12' -> '17' (PostgreSQL)."""
    parts = version.split(".")
    return parts[0] if engine == "postgresql" else ".".join(parts[:2])


def pinned_version(p, engine, series=None, os_arch=None):
    """MySQL is pinned per platform ("darwin-x86_64", ...), the others per series."""
    if engine == "mongosh":
        return p["mongosh"]
    if engine == "mysql":
        return p["mysql"][series][os_arch]["version"]
    if engine in ("mariadb", "valkey"):
        return p[engine][series]["version"]
    return p[engine][series]


def get(url, accept="application/json"):
    headers = {"User-Agent": "devid-binaries", "Accept": accept}
    if "api.github.com" in url and os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as r:
        return r.read()


def exists(url):
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "devid-binaries"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status == 200 and int(r.headers.get("Content-Length") or 0) > 1_000_000
    except urllib.error.HTTPError:
        return False


def vtuple(v):
    return tuple(int(p) for p in v.split("."))


# MongoDB --------------------------------------------------------------------------------------

def mongodb_full():
    return json.loads(get("https://downloads.mongodb.org/full.json"))


def mongodb_pick(full, version, os_name, arch):
    """The Community archive: macOS's "base" edition; on Linux the Ubuntu 22.04 build, which also
    runs on 24.04 and Debian 12 (MongoDB publishes no generic Linux build since 4.4)."""
    target, edition, want_arch = {
        ("darwin", "x86_64"): ("macos", "base", "x86_64"),
        ("darwin", "arm64"): ("macos", "base", "arm64"),
        ("linux", "x86_64"): ("ubuntu2204", "targeted", "x86_64"),
        ("windows", "x86_64"): ("windows", "base", "x86_64"),
    }[(os_name, arch)]
    for v in full["versions"]:
        if v["version"] != version:
            continue
        for dl in v["downloads"]:
            if dl.get("target") == target and dl.get("edition") == edition and dl.get("arch") == want_arch:
                a = dl["archive"]
                if not re.fullmatch(r"[0-9a-f]{64}", a.get("sha256", "")):
                    raise SystemExit(f"mongodb {version} {target}: no sha256 in full.json")
                return a["url"], a["sha256"]
        raise SystemExit(f"mongodb {version}: no {edition} build for {target} {want_arch}")
    raise SystemExit(f"mongodb {version}: not in full.json")


def mongodb_latest(full):
    """{series: newest production version} for every series with a macOS and an Ubuntu 22.04 build."""
    out = {}
    for v in full["versions"]:
        if not v.get("production_release") or v.get("release_candidate"):
            continue
        targets = {(d.get("target"), d.get("edition")) for d in v["downloads"]}
        if ("macos", "base") not in targets or ("ubuntu2204", "targeted") not in targets:
            continue
        s = series_of("mongodb", v["version"])
        if s not in out or vtuple(v["version"]) > vtuple(out[s]):
            out[s] = v["version"]
    return out


# MariaDB --------------------------------------------------------------------------------------

def mariadb_url(version, kind):
    folder, name = {
        "source": ("source", f"mariadb-{version}.tar.gz"),
        "linux-x86_64": ("bintar-linux-systemd-x86_64", f"mariadb-{version}-linux-systemd-x86_64.tar.gz"),
        WINDOWS: ("winx64-packages", f"mariadb-{version}-winx64.zip"),
    }[kind]
    return f"https://archive.mariadb.org/mariadb-{version}/{folder}/{name}"


# What is linked into MariaDB's macOS programs besides MariaDB itself, and the LGPL libraries that
# scripts/db-linux-libs.sh builds. A release carries their sources beside the archives, as the GPL and
# the LGPL ask of whoever compiles them. A new one goes here too.
COMPILED = ["pcre2", "fmt", "gmp", "nettle", "libtasn1", "gnutls", "libxcrypt", "libaio", "numactl"]


def release_sources(p):
    mariadb = [(mariadb_url(b["version"], "source"), b["source"]) for b in p["mariadb"].values()]
    return mariadb + [(p["sources"][n]["url"], p["sources"][n]["sha256"]) for n in COMPILED]


def mariadb_api(series):   # "" for the list of series
    return json.loads(get(f"https://downloads.mariadb.org/rest-api/mariadb/{series}{'/' if series else ''}"))


def mariadb_report(pinned, api=mariadb_api):
    """Lines for check(): newer versions of the pinned series, new LTS series, and macOS archives, which
    would replace our build (D-071)."""
    lines = []
    for s, build in pinned.items():
        releases = api(s)["releases"]
        newest = max(releases, key=vtuple)
        if vtuple(newest) > vtuple(build["version"]):
            sums = {f["file_name"]: f["checksum"]["sha256sum"] for f in releases[newest]["files"] if f.get("checksum")}
            lines.append(f"- MariaDB {s}: {build['version']} -> **{newest}**")
            for kind in ("source", "linux-x86_64", WINDOWS):
                lines.append(f"  - {kind}: `{sums.get(mariadb_url(newest, kind).rsplit('/', 1)[1], 'not listed')}`")
        if any(re.search(r"mac|darwin|osx", f"{f.get('os')} {f['file_name']}", re.I) for f in releases[newest]["files"]):
            lines.append(f"- MariaDB {newest} has files for macOS: they may replace `scripts/build-mariadb.sh`")
    for m in api("")["major_releases"]:
        s = m["release_id"]
        if m["release_status"] == "Stable" and m["release_support_type"] == "Long Term Support" and \
                vtuple(s) > max(map(vtuple, pinned)):
            lines.append(f"- new MariaDB LTS series **{s}**: add it to `db/versions.json`")
    return lines


# Valkey ---------------------------------------------------------------------------------------

def valkey_source(p, series):
    b = p["valkey"][series]
    return b["version"], f"https://github.com/valkey-io/valkey/archive/refs/tags/{b['version']}.tar.gz", b["source"]


def valkey_report(pinned, hashes=None):
    """Lines for check(): newer versions of the pinned series, with the SHA-256 to pin, and the newest
    version of a newer series. valkey-hashes lists every release, and its rc's, which do not count."""
    if hashes is None:
        hashes = get("https://raw.githubusercontent.com/valkey-io/valkey-hashes/main/README", accept="*/*").decode()
    sums = dict(re.findall(r"^hash valkey-(\d+\.\d+\.\d+)\.tar\.gz sha256 ([0-9a-f]{64}) ", hashes, re.M))
    if not sums:
        raise SystemExit("valkey-hashes has no release that this script can read")
    lines = []
    for s, b in pinned.items():
        newest = max((v for v in sums if series_of("valkey", v) == s), key=vtuple, default=b["version"])
        if vtuple(newest) > vtuple(b["version"]):
            lines += [f"- Valkey {s}: {b['version']} -> **{newest}**", f"  - source: `{sums[newest]}`"]
    newest = max(sums, key=vtuple)
    if vtuple(series_of("valkey", newest)) > max(map(vtuple, pinned)):
        lines.append(f"- newer Valkey series **{series_of('valkey', newest)}** ({newest}): Devid has one series, "
                     "and moves to a newer one once it has settled (Devid D-073)")
    return lines


# Upstream report ------------------------------------------------------------------------------

def postgresql_upstream():
    """{major: newest version} for every major postgresql.org still supports."""
    return {str(v["major"]): f"{v['major']}.{v['latestMinor']}"
            for v in json.loads(get("https://www.postgresql.org/versions.json"))
            if v.get("supported") and int(str(v["major"]).split(".")[0]) >= 10}


def mysql_url(version, os_name, arch):
    series = series_of("mysql", version)
    name = {
        ("darwin", "x86_64"): f"mysql-{version}-macos15-x86_64.tar.gz",
        ("darwin", "arm64"): f"mysql-{version}-macos15-arm64.tar.gz",
        ("linux", "x86_64"): f"mysql-{version}-linux-glibc2.28-x86_64-minimal.tar.xz",
        ("windows", "x86_64"): f"mysql-{version}-winx64.zip",
    }[(os_name, arch)]
    return f"https://cdn.mysql.com/Downloads/MySQL-{series}/{name}"


def mysql_newer(version, os_name, arch, probe=exists, look_ahead=4):
    """The newest release after <version> that Oracle's CDN serves for one platform, or None.
    Oracle publishes no machine-readable release list, so the next few patch numbers are probed, and
    hotfix releases with them: Oracle re-released 8.4.13 and 9.7.4 as 8.4.13.1 and 9.7.4.1 (2026-11),
    which a probe of patch numbers alone never saw."""
    parts = vtuple(version)
    major, minor, patch = parts[:3]
    hotfix = parts[3] if len(parts) > 3 else 0
    candidates = [f"{major}.{minor}.{patch}.{h}" for h in range(hotfix + 1, hotfix + 3)]
    for p in range(patch + 1, patch + 1 + look_ahead):
        candidates += [f"{major}.{minor}.{p}", f"{major}.{minor}.{p}.1"]
    newest = None
    for candidate in candidates:
        if probe(mysql_url(candidate, os_name, arch)) and (newest is None or vtuple(candidate) > vtuple(newest)):
            newest = candidate
    return newest


def digests(p):
    """The SHA-256 and MD5 of every MySQL archive db/versions.json lists without a SHA-256, downloaded
    from Oracle's CDN: the SHA-256 to pin, the MD5 to compare with Oracle's download page first."""
    lines = []
    for s, builds in p["mysql"].items():
        for os_arch, b in builds.items():
            if b.get("sha256"):
                continue
            os_name, arch = os_arch.split("-", 1)
            url = mysql_url(b["version"], os_name, arch)
            sha, md5 = hashlib.sha256(), hashlib.md5()
            req = urllib.request.Request(url, headers={"User-Agent": "devid-binaries"})
            with urllib.request.urlopen(req, timeout=600) as r:
                for chunk in iter(lambda: r.read(1 << 20), b""):
                    sha.update(chunk)
                    md5.update(chunk)
            lines.append(f"- mysql {s} {os_arch} {b['version']}: sha256 `{sha.hexdigest()}`, md5 `{md5.hexdigest()}` ({url})")
    return "\n".join(lines or ["- every MySQL archive is pinned"]) + "\n"


def check():
    p = pins()
    lines = ["## Database binaries (Devid D-058): upstream check, nothing changes", ""]
    up = postgresql_upstream()
    for major, want in sorted(up.items(), key=lambda kv: int(kv[0])):
        have = p["postgresql"].get(major)
        if not have:
            lines.append(f"- new PostgreSQL series **{major}** ({want}): add it to `db/versions.json`")
        elif vtuple(want) > vtuple(have):
            lines.append(f"- PostgreSQL {major}: {have} -> **{want}**")
    for major in p["postgresql"]:
        if major not in up:
            lines.append(f"- PostgreSQL {major} is no longer supported upstream: consider dropping it")
    latest = mongodb_latest(mongodb_full())
    for s, have in p["mongodb"].items():
        want = latest.get(s)
        if want and vtuple(want) > vtuple(have):
            lines.append(f"- MongoDB {s}: {have} -> **{want}**")
    newest_series = max(latest, key=vtuple)
    if newest_series not in p["mongodb"] and newest_series.endswith(".0"):
        lines.append(f"- new MongoDB major **{newest_series}** ({latest[newest_series]}): add it to `db/versions.json`")
    mongosh = json.loads(get("https://api.github.com/repos/mongodb-js/mongosh/releases/latest"))["tag_name"].removeprefix("v")
    if vtuple(mongosh) > vtuple(p["mongosh"]):
        lines.append(f"- mongosh: {p['mongosh']} -> **{mongosh}**")
    for s, builds in p["mysql"].items():
        for os_name, arch in [*((t["os"], t["arch"]) for t in TARGETS), ("windows", "x86_64")]:
            have = builds[f"{os_name}-{arch}"]["version"]
            newer = mysql_newer(have, os_name, arch)
            if newer:
                lines.append(f"- MySQL {s} on {os_name}-{arch}: {have} -> **{newer}** (pin its SHA-256; "
                             "compare its MD5 with Oracle's download page)")
    lines += mariadb_report(p["mariadb"])
    lines += valkey_report(p["valkey"])
    if len(lines) == 2:
        lines.append("- every pinned database is on its newest release")
    lines += ["", "MySQL series are not discovered automatically: check Oracle's LTS and Innovation releases by hand."]
    return "\n".join(lines) + "\n"


# Release --------------------------------------------------------------------------------------

def matrix(p):
    """The release workflow's jobs: per target, one for every MySQL series, one for mongosh and every
    MongoDB series (mongosh then queries each server), and one per PostgreSQL, MariaDB and Valkey series
    (builds, though MariaDB's Linux archive is a mirror)."""
    include = []
    for t in TARGETS:
        include.append({**t, "engine": "mysql", "series": ""})
        include.append({**t, "engine": "mongodb", "series": ""})
        for engine in ("postgresql", "mariadb", "valkey"):
            for s in p[engine]:
                include.append({**t, "engine": engine, "series": s})
    return {"include": include}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def build_manifest(dist, tag, repo, p):
    """{"schema": 1, "tag", "repo", "generated",
        "mysql": {"8.4": {"version": "8.4.13", "arch": {"arm64": {"version": "8.4.13", "url", "sha256", "size"},
                                                        "x86_64": {"version": "8.4.11", ...}}}},
        "mariadb": {...}, "postgresql": {...}, "mongodb": {...}, "valkey": {...}, "mongosh": {"version", "arch": {...}}}
    Every arch entry has its own "version"; only MySQL's may differ from the series' newest."""
    manifest = {"schema": 1, "tag": tag, "repo": repo,
                "generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    sums = []
    for path in sorted(pathlib.Path(dist).glob("*.tar.gz")):
        m = NAME.match(path.name)
        if not m:
            sys.exit(f"unexpected artifact name: {path.name}")
        tool, version = m["tool"], m["version"]
        key = m["arch"] if m["os"] == "darwin" else f"{m['os']}-{m['arch']}"
        digest = sha256(path)
        sums.append(f"{digest}  {path.name}")
        entry = {"version": version, "url": f"https://github.com/{repo}/releases/download/{tag}/{path.name}",
                 "sha256": digest, "size": path.stat().st_size}
        if tool == "mongosh":
            slot = manifest.setdefault("mongosh", {"version": version, "arch": {}})
        else:
            s = series_of(tool, version)
            if s not in p[tool]:
                sys.exit(f"{path.name}: series {s} is not in db/versions.json")
            slot = manifest.setdefault(tool, {}).setdefault(s, {"version": version, "arch": {}})
        os_arch = f"{m['os']}-{m['arch']}"
        if pinned_version(p, tool, None if tool == "mongosh" else series_of(tool, version), os_arch) != version:
            sys.exit(f"{path.name}: db/versions.json pins another version")
        if key in slot["arch"]:
            sys.exit(f"two {tool} builds for {key}: {slot['arch'][key]['version']} / {version}")
        if tool == "mysql":
            # Per platform: the entry's "version" is the newest; each arch entry has its own.
            if vtuple(version) > vtuple(slot["version"]):
                slot["version"] = version
        elif slot["version"] != version:
            sys.exit(f"two versions of {tool} {slot['version']} / {version} in one release")
        slot["arch"][key] = entry
    if not sums:
        sys.exit(f"no artifacts in {dist}")
    want = {t["key"] for t in TARGETS} | {WINDOWS}
    for tool in ENGINES:
        for s in p[tool]:
            have = set(manifest.get(tool, {}).get(s, {}).get("arch", {}))
            if have != want:
                sys.exit(f"{tool} {s}: builds for {sorted(have)}, expected {sorted(want)}")
    have = set(manifest.get("mongosh", {}).get("arch", {}))
    if have != want:
        sys.exit(f"mongosh: builds for {sorted(have)}, expected {sorted(want)}")
    return manifest, "\n".join(sums) + "\n"


# Self-test ------------------------------------------------------------------------------------

def self_test():
    import tempfile

    p = pins()
    assert set(p) >= set(ENGINES) | {"mongosh", "sources", "postgresql-windows"}
    for s, builds in p["mysql"].items():
        assert set(builds) == {"darwin-x86_64", "darwin-arm64", "linux-x86_64", WINDOWS}, s
        for b in builds.values():
            assert series_of("mysql", b["version"]) == s and re.fullmatch(r"[0-9a-f]{64}", b.get("sha256", "")), b
    for engine in ("postgresql", "mongodb"):
        for s, v in p[engine].items():
            assert series_of(engine, v) == s, (engine, s, v)
    for s, b in p["mariadb"].items():
        assert series_of("mariadb", b["version"]) == s and set(b) == {"version", "source", "linux-x86_64", WINDOWS}, (s, b)
        assert all(re.fullmatch(r"[0-9a-f]{64}", b[k]) for k in b if k != "version"), (s, b)
    assert set(p["postgresql-windows"]) == set(p["postgresql"]), "an EDB build for every PostgreSQL series"
    for s, b in p["valkey"].items():
        assert series_of("valkey", b["version"]) == s and set(b) == {"version", "source"}, (s, b)
        assert re.fullmatch(r"[0-9a-f]{64}", b["source"]), (s, b)
    files = [url.rsplit("/", 1)[1] for url, _ in release_sources(p)]
    assert len(set(files)) == len(p["mariadb"]) + len(COMPILED) and not any(NAME.match(f) for f in files), files
    gnutls = re.findall(r"^dep (\S+)", (ROOT / "scripts" / "build-gnutls.sh").read_text(), re.M)
    assert gnutls and set(gnutls) <= set(COMPILED), "COMPILED lacks a library of build-gnutls.sh"
    for s, b in p["postgresql-windows"].items():
        assert b["build"].startswith(p["postgresql"][s] + "-") and re.fullmatch(r"[0-9a-f]{64}", b["sha256"]), (s, b)
    for src in p["sources"].values():
        assert re.fullmatch(r"[0-9a-f]{64}", src["sha256"]) and src["url"].startswith("https://")
    assert series_of("postgresql", "17.12") == "17" and series_of("mysql", "9.7.4") == "9.7"
    assert NAME.match("postgresql-17.12-linux-x86_64.tar.gz")["version"] == "17.12"
    assert NAME.match("mongodb-9.0.8-darwin-arm64.tar.gz")["tool"] == "mongodb"
    assert NAME.match("mysql-9.7.4-windows-x86_64.tar.gz")["os"] == "windows" and not NAME.match("php-8.4.1-darwin-arm64.tar.gz")
    assert not NAME.match("mysql-9.7.4-freebsd-x86_64.tar.gz")
    assert NAME.match("mariadb-11.8.10-darwin-arm64.tar.gz")["version"] == "11.8.10"
    assert mariadb_url("12.3.4", WINDOWS).endswith("/mariadb-12.3.4/winx64-packages/mariadb-12.3.4-winx64.zip")

    def file(name, os_name, h):
        return {"file_name": name, "os": os_name, "checksum": {"sha256sum": h * 64}}
    api = {"": {"major_releases": [{"release_id": i, "release_status": st, "release_support_type": ty} for i, st, ty in [
                ("14.3", "RC", "Long Term Support"), ("13.3", "Stable", "Long Term Support"), ("13.1", "Stable", "Rolling"),
                ("11.4", "Stable", "Long Term Support")]]},
           "11.8": {"releases": {"11.8.9": {"files": []}, "11.8.10": {"files": [
                {"file_name": "galera-26/", "os": None}, file("mariadb-11.8.10.tar.gz", "Source", "a"),
                file("mariadb-11.8.10-linux-systemd-x86_64.tar.gz", "Linux", "b"), file("mariadb-11.8.10-macos-arm64.tar.gz", "macOS", "c")]}}},
           "12.3": {"releases": {"12.3.4": {"files": [file("mariadb-12.3.4-winx64.zip", "Windows", "d")]}}}}
    report = mariadb_report({"11.8": {"version": "11.8.9"}, "12.3": {"version": "12.3.4"}}, api.get)
    assert report == ["- MariaDB 11.8: 11.8.9 -> **11.8.10**", f"  - source: `{'a' * 64}`", f"  - linux-x86_64: `{'b' * 64}`",
                      f"  - {WINDOWS}: `not listed`",
                      "- MariaDB 11.8.10 has files for macOS: they may replace `scripts/build-mariadb.sh`",
                      "- new MariaDB LTS series **13.3**: add it to `db/versions.json`"], report
    hashes = "\n".join(f"hash valkey-{v}.tar.gz sha256 {h * 64} https://x/{v}.tar.gz" for v, h in [
        ("9.1.9", "a"), ("9.1.10", "b"), ("9.2.0-rc1", "c"), ("9.0.12", "d")])
    assert valkey_report({"9.1": {"version": "9.1.9"}}, hashes) == ["- Valkey 9.1: 9.1.9 -> **9.1.10**", f"  - source: `{'b' * 64}`"]
    assert valkey_report({"9.1": {"version": "9.1.10"}}, hashes) == []
    newer = valkey_report({"9.0": {"version": "9.0.12"}}, hashes)
    assert len(newer) == 1 and "**9.1** (9.1.10)" in newer[0], newer
    assert valkey_source({"valkey": {"9.1": {"version": "9.1.5", "source": "e"}}}, "9.1") == (
        "9.1.5", "https://github.com/valkey-io/valkey/archive/refs/tags/9.1.5.tar.gz", "e")
    assert mysql_url("8.4.13", "windows", "x86_64").endswith("/MySQL-8.4/mysql-8.4.13-winx64.zip")
    assert mysql_url("9.7.4", "linux", "x86_64").endswith("/MySQL-9.7/mysql-9.7.4-linux-glibc2.28-x86_64-minimal.tar.xz")
    assert mysql_newer("9.7.4", "darwin", "arm64", probe=lambda u: "9.7.5-macos15-arm64" in u or "9.7.7-" in u) == "9.7.7"
    assert mysql_newer("9.7.4", "darwin", "x86_64", probe=lambda u: "9.7.5-macos15-arm64" in u) is None
    assert mysql_newer("9.7.4", "linux", "x86_64", probe=lambda u: False) is None
    assert mysql_newer("8.4.13", "linux", "x86_64", probe=lambda u: "/mysql-8.4.13.1-" in u) == "8.4.13.1"
    assert mysql_newer("8.4.13.1", "windows", "x86_64", probe=lambda u: "/mysql-8.4.14-" in u or "/mysql-8.4.13.1-" in u) == "8.4.14"
    assert NAME.match("mysql-8.4.13.1-linux-x86_64.tar.gz")["version"] == "8.4.13.1"
    assert series_of("mysql", "8.4.13.1") == "8.4" and vtuple("8.4.13.1") > vtuple("8.4.13")

    def dl(target, edition, arch, h="a" * 64):
        return {"target": target, "edition": edition, "arch": arch,
                "archive": {"url": f"https://x/{target}-{arch}.tgz", "sha256": h}}
    full = {"versions": [
        {"version": "9.0.9", "production_release": True, "downloads": [
            dl("macos", "base", "arm64"), dl("macos", "base", "x86_64", "b" * 64), dl("ubuntu2204", "targeted", "x86_64"),
            dl("windows", "enterprise", "x86_64", "f" * 64), dl("windows", "base", "x86_64", "d" * 64)]},
        {"version": "9.0.8", "production_release": True, "downloads": [
            dl("macos", "enterprise", "arm64", "e" * 64), dl("macos", "base", "arm64", "c" * 64),
            dl("ubuntu2204", "targeted", "x86_64")]},
        {"version": "9.1.0-rc0", "production_release": False, "downloads": []},
    ]}
    assert mongodb_pick(full, "9.0.8", "darwin", "arm64") == ("https://x/macos-arm64.tgz", "c" * 64)
    assert mongodb_pick(full, "9.0.9", "darwin", "x86_64")[1] == "b" * 64
    assert mongodb_pick(full, "9.0.9", "windows", "x86_64")[1] == "d" * 64
    assert mongodb_latest(full) == {"9.0": "9.0.9"}
    for bad in [("9.0.8", "darwin", "x86_64"), ("8.0.1", "darwin", "arm64")]:
        try:
            mongodb_pick(full, *bad)
            raise AssertionError(f"mongodb_pick accepted {bad}")
        except SystemExit:
            pass

    m = matrix(p)["include"]
    assert len(m) == 3 * (2 + len(p["postgresql"]) + len(p["mariadb"]) + len(p["valkey"])) and {j["key"] for j in m} == {"x86_64", "arm64", "linux-x86_64"}

    small = {"mysql": {"8.4": {"darwin-x86_64": {"version": "8.4.11"}, "darwin-arm64": {"version": "8.4.13"},
                               "linux-x86_64": {"version": "8.4.13"}, WINDOWS: {"version": "8.4.13"}},
                       "9.7": {k: {"version": "9.7.4"} for k in ["darwin-x86_64", "darwin-arm64", "linux-x86_64", WINDOWS]}},
             "mariadb": {"11.8": {"version": "11.8.10"}}, "postgresql": {"17": "17.12"}, "mongodb": {}, "mongosh": "2.14.3",
             "valkey": {"9.1": {"version": "9.1.5"}}}
    with tempfile.TemporaryDirectory() as d:
        names = [f"{tool}-{v}-{os_arch}.tar.gz" for tool, v in [("mysql", "9.7.4"), ("mariadb", "11.8.10"), ("postgresql", "17.12"), ("mongosh", "2.14.3"), ("valkey", "9.1.5")]
                 for os_arch in ["darwin-x86_64", "darwin-arm64", "linux-x86_64", WINDOWS]]
        names += ["mysql-8.4.11-darwin-x86_64.tar.gz", "mysql-8.4.13-darwin-arm64.tar.gz", "mysql-8.4.13-linux-x86_64.tar.gz",
                  f"mysql-8.4.13-{WINDOWS}.tar.gz"]
        for n_ in names:
            (pathlib.Path(d) / n_).write_bytes(n_.encode())
        man, sums = build_manifest(d, "db-t1", "o/r", small)
        assert set(man["mysql"]["9.7"]["arch"]) == {"x86_64", "arm64", "linux-x86_64", WINDOWS}
        assert man["postgresql"]["17"]["version"] == "17.12" and man["mongosh"]["version"] == "2.14.3"
        e = man["mysql"]["9.7"]["arch"]["linux-x86_64"]
        assert e["url"] == "https://github.com/o/r/releases/download/db-t1/mysql-9.7.4-linux-x86_64.tar.gz"
        assert e["sha256"] == hashlib.sha256(b"mysql-9.7.4-linux-x86_64.tar.gz").hexdigest()
        assert sums.count("\n") == 24
        assert man["valkey"]["9.1"]["version"] == "9.1.5" and set(man["valkey"]["9.1"]["arch"]) == {"x86_64", "arm64", "linux-x86_64", WINDOWS}
        assert set(man["mariadb"]["11.8"]["arch"]) == {"x86_64", "arm64", "linux-x86_64", WINDOWS}
        assert man["mongosh"]["arch"][WINDOWS]["url"].endswith(f"/mongosh-2.14.3-{WINDOWS}.tar.gz")
        for tool in ["mysql-9.7.4", "mariadb-11.8.10", "postgresql-17.12", "mongosh-2.14.3", "valkey-9.1.5"]:
            archive = pathlib.Path(d) / f"{tool}-{WINDOWS}.tar.gz"
            archive.rename(archive.with_suffix(".away"))
            try:
                build_manifest(d, "db-t1", "o/r", small)  # Windows is as required as the others
                raise AssertionError(f"a release without {archive.name} was accepted")
            except SystemExit as e:
                assert str(e).startswith(tool.split("-")[0]) and "expected" in str(e), e
            archive.with_suffix(".away").rename(archive)
        m84 = man["mysql"]["8.4"]
        assert m84["version"] == "8.4.13" and m84["arch"]["x86_64"]["version"] == "8.4.11"
        assert m84["arch"]["arm64"]["url"].endswith("/mysql-8.4.13-darwin-arm64.tar.gz")
        assert man["postgresql"]["17"]["arch"]["arm64"]["version"] == "17.12"
        (pathlib.Path(d) / "mysql-8.4.12-darwin-arm64.tar.gz").write_bytes(b"x")
        try:
            build_manifest(d, "db-t1", "o/r", small)  # not the pinned version, and a second arm64 build
            raise AssertionError("an unpinned MySQL version was accepted")
        except SystemExit:
            pass
        (pathlib.Path(d) / "mysql-8.4.12-darwin-arm64.tar.gz").unlink()
        (pathlib.Path(d) / "postgresql-17.12-linux-x86_64.tar.gz").unlink()
        try:
            build_manifest(d, "db-t1", "o/r", small)  # a target is missing
            raise AssertionError("a missing target was accepted")
        except SystemExit:
            pass
        (pathlib.Path(d) / "postgresql-17.12-linux-x86_64.tar.gz").write_bytes(b"x")
        (pathlib.Path(d) / "postgresql-16.4-linux-x86_64.tar.gz").write_bytes(b"x")
        try:
            build_manifest(d, "db-t1", "o/r", small)  # series 16 is not pinned
            raise AssertionError("an unpinned series was accepted")
        except SystemExit:
            pass
    print("db.py self-test ok")


def main():
    args = sys.argv[1:]
    if args == ["--self-test"]:
        return self_test()
    p = pins()
    if len(args) == 2 and args[0] == "series":
        print("\n".join(p[args[1]]))
    elif len(args) in (2, 3, 4) and args[0] == "version":
        print(pinned_version(p, *args[1:]))
    elif len(args) == 3 and args[0] == "mysql-sha256":
        print(p["mysql"][args[1]][args[2]]["sha256"])
    elif len(args) == 3 and args[0] == "mariadb-asset":
        build = p["mariadb"][args[1]]
        print(mariadb_url(build["version"], args[2]), build[args[2]])
    elif len(args) == 2 and args[0] == "valkey-source":
        print(*valkey_source(p, args[1]))
    elif len(args) == 2 and args[0] == "source-sha256":
        print(next((s["sha256"] for s in p["sources"].values() if s["url"] == args[1]), ""))
    elif len(args) == 2 and args[0] == "source":
        s = p["sources"][args[1]]
        print(s["version"], s["url"], s["sha256"])
    elif args == ["sources"]:
        print("\n".join(" ".join(s) for s in release_sources(p)))
    elif len(args) == 4 and args[0] == "mongodb-asset":
        print(*mongodb_pick(mongodb_full(), *args[1:]))
    elif args == ["matrix"]:
        out = json.dumps(matrix(p))
        print(out)
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a") as f:
                f.write(f"matrix={out}\n")
    elif args and args[0] == "manifest":
        ap = argparse.ArgumentParser(prog="db.py manifest")
        ap.add_argument("--tag", required=True)
        ap.add_argument("--dist", default="dist")
        ap.add_argument("--repo", default="hadziqmtqn/devid-binaries")
        a = ap.parse_args(args[1:])
        manifest, sums = build_manifest(a.dist, a.tag, a.repo, p)
        pathlib.Path(a.dist, "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        pathlib.Path(a.dist, "checksums.txt").write_text(sums)
        print(json.dumps(manifest, indent=2))
    elif args == ["digests"]:
        report = digests(p)
        print(report, end="")
        if os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
                f.write("## MySQL archives to pin\n\n" + report)
    elif args == ["check"]:
        report = check()
        print(report, end="")
        if os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
                f.write(report)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
