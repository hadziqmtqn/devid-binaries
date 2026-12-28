#!/usr/bin/env python3
"""Write manifest.json and checksums.txt for the artifacts in dist/.

Devid reads manifest.json to find, download and verify binaries:

  {"schema": 1, "tag": "2026.11.02", "repo": "hadziqmtqn/devid-binaries",
   "php":   {"8.4": {"version": "8.4.27", "arch": {"x86_64": {"url": ..., "sha256": ..., "size": ...}}}},
   "nginx": {"version": "1.30.6", "arch": {...}},
   "caddy": {...}, "mailpit": {...},
   "extensions": {"8.4": {"apcu": {"version": "5.1.28", "type": "extension", "file": "apcu.so",
                                   "php_api": "20240924", "license": ..., "source": ..., "env": {},
                                   "arch": {"x86_64": {"url": ..., "sha256": ..., "size": ...}}}}}}

Extension archives (scripts/build-ext.sh) carry ext.json, which must agree with their file name.

"arch" keys: "x86_64" and "arm64" are macOS builds, the keys every Devid release reads; Linux builds
(Devid D-057) are "linux-x86_64" and Windows builds (Devid D-066) "windows-x86_64", keys Devid on
macOS never looks up.

A release needs a Windows build of each PHP series in it, nginx, Caddy and Mailpit: Devid reads them
since 0.25.0, and runtime-latest's manifest replaces the one before it, so a program left out could
no longer be installed on Windows. An extension may lack one: some have no Windows DLL.

An extension's fields come from the first archive in name order (darwin, then linux, then
windows). When another platform's ext.json differs in one of them, as a Windows DLL's "file"
(php_<name>.dll), "source" and "env" do, its "arch" entry carries the field too, along with its
"dlls", the DLLs it needs beside it. Devid reads the "arch" entry's field when it has one.

Usage: scripts/manifest.py --tag 2026.11.02 [--dist dist] [--repo owner/name]
       scripts/manifest.py --self-test
"""

import argparse
import hashlib
import json
import pathlib
import re
import sys
import tarfile
from datetime import datetime, timezone

# php-8.4.27-darwin-x86_64.tar.gz / nginx-1.30.6-darwin-x86_64.tar.gz / caddy-2.11.7-darwin-x86_64.tar.gz
# / mailpit-1.33.1-darwin-arm64.tar.gz / php-8.4.28-linux-x86_64.tar.gz
NAME = re.compile(r"^(?P<tool>php|nginx|caddy|mailpit)-(?P<version>\d+\.\d+\.\d+)-(?P<os>darwin|linux|windows)-(?P<arch>x86_64|arm64)\.tar\.gz$")
# ext-apcu-5.1.28-php8.4-darwin-x86_64.tar.gz
EXT = re.compile(r"^ext-(?P<name>[a-z0-9_]+)-(?P<version>\d[\w.+]*(?:-\d[\w.+]*)*?)-php(?P<php>\d+\.\d+)-(?P<os>darwin|linux|windows)-(?P<arch>x86_64|arm64)\.tar\.gz$")
WINDOWS = "windows-x86_64"
EXT_FIELDS = ("version", "type", "file", "php_api", "license", "source", "source_sha256", "env")


def key(m):
    """The manifest's "arch" key: the bare arch for macOS, which every Devid reads; os-arch otherwise."""
    return m["arch"] if m["os"] == "darwin" else f"{m['os']}-{m['arch']}"


def parse(name):
    m = NAME.match(name)
    return (m["tool"], m["version"], key(m)) if m else None


def parse_ext(name):
    m = EXT.match(name)
    return (m["name"], m["version"], m["php"], key(m)) if m else None


def ext_file(name, arch):
    """The extension's file: <name>.so, or php_<name>.dll on Windows."""
    return f"php_{name}.dll" if arch.startswith("windows-") else f"{name}.so"


def ext_info(path, name, version, php, arch="x86_64"):
    """ext.json from the archive, checked against the file name."""
    with tarfile.open(path, "r:gz") as tar:
        member = tar.extractfile("./ext.json")
        if member is None:
            sys.exit(f"{path.name}: no ext.json")
        info = json.load(member)
    want = {"name": name, "version": version, "php": php, "file": ext_file(name, arch)}
    for key, value in want.items():
        if info.get(key) != value:
            sys.exit(f"{path.name}: ext.json {key} is {info.get(key)!r}, expected {value!r}")
    if info.get("type") not in ("extension", "zend_extension"):
        sys.exit(f"{path.name}: ext.json type is {info.get('type')!r}")
    return info


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def build(dist, tag, repo):
    manifest = {
        "schema": 1,
        "tag": tag,
        "repo": repo,
        "generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "php": {},
    }
    sums = []
    for path in sorted(pathlib.Path(dist).glob("*.tar.gz")):
        parsed, ext = parse(path.name), parse_ext(path.name)
        if not parsed and not ext:
            sys.exit(f"unexpected artifact name: {path.name}")
        digest = sha256(path)
        sums.append(f"{digest}  {path.name}")
        entry = {
            "url": f"https://github.com/{repo}/releases/download/{tag}/{path.name}",
            "sha256": digest,
            "size": path.stat().st_size,
        }
        if ext:
            name, version, php, arch = ext
            info = ext_info(path, name, version, php, arch)
            slot = manifest.setdefault("extensions", {}).setdefault(php, {}).setdefault(
                name, {**{k: info.get(k) for k in EXT_FIELDS}, "arch": {}})
            if slot["version"] != version:
                sys.exit(f"two versions of extension {name} for PHP {php}: {slot['version']} / {version}")
            for field in ("file", "source", "source_sha256", "env"):
                if info.get(field) != slot.get(field):
                    entry[field] = info.get(field)
            if info.get("dlls"):
                entry["dlls"] = info["dlls"]
            slot["arch"][arch] = entry
            continue
        tool, version, arch = parsed
        if tool == "php":
            minor = ".".join(version.split(".")[:2])
            slot = manifest["php"].setdefault(minor, {"version": version, "arch": {}})
        else:
            slot = manifest.setdefault(tool, {"version": version, "arch": {}})
        if slot["version"] != version:
            sys.exit(f"two versions of {tool} {slot['version']} / {version} in one release")
        slot["arch"][arch] = entry
    if not sums:
        sys.exit(f"no artifacts in {dist}")
    for php in manifest.get("extensions", {}):
        if php not in manifest["php"]:
            sys.exit(f"extensions built for PHP {php}, but the release has no PHP {php}")
    return manifest, "\n".join(sums) + "\n"


def without_windows(manifest):
    """The programs of a release that have no Windows build. Extensions don't count."""
    slots = {f"PHP {minor}": slot for minor, slot in manifest["php"].items()}
    slots.update({tool: manifest.get(tool, {}) for tool in ("nginx", "caddy", "mailpit")})
    return [name for name, slot in slots.items() if WINDOWS not in slot.get("arch", {})]


def self_test():
    import tempfile

    assert parse("php-8.4.27-darwin-x86_64.tar.gz") == ("php", "8.4.27", "x86_64")
    assert parse("nginx-1.30.6-darwin-arm64.tar.gz") == ("nginx", "1.30.6", "arm64")
    assert parse("mailpit-1.33.1-darwin-arm64.tar.gz") == ("mailpit", "1.33.1", "arm64")
    assert parse("php-8.4.28-linux-x86_64.tar.gz") == ("php", "8.4.28", "linux-x86_64")
    assert parse("php-8.4.28-windows-x86_64.tar.gz") == ("php", "8.4.28", "windows-x86_64")
    assert parse("nginx-1.30.8-windows-x86_64.tar.gz") == ("nginx", "1.30.8", "windows-x86_64")
    assert parse_ext("ext-apcu-5.1.28-php8.4-windows-x86_64.tar.gz") == ("apcu", "5.1.28", "8.4", "windows-x86_64")
    assert ext_file("apcu", "windows-x86_64") == "php_apcu.dll" and ext_file("apcu", "linux-x86_64") == "apcu.so"
    assert parse("php-8.4.28-freebsd-x86_64.tar.gz") is None
    assert parse_ext("ext-apcu-5.1.28-php8.4-linux-x86_64.tar.gz") == ("apcu", "5.1.28", "8.4", "linux-x86_64")
    assert parse("evil-1.0.0-darwin-x86_64.tar.gz") is None
    assert parse_ext("ext-apcu-5.1.28-php8.4-darwin-x86_64.tar.gz") == ("apcu", "5.1.28", "8.4", "x86_64")
    assert parse_ext("ext-ldap-8.4.27-php8.4-darwin-arm64.tar.gz") == ("ldap", "8.4.27", "8.4", "arm64")
    assert parse_ext("ext-pdo_sqlsrv-5.12.0-php8.3-darwin-x86_64.tar.gz")[0] == "pdo_sqlsrv"
    assert parse_ext("ext-Evil-1.0-php8.4-darwin-x86_64.tar.gz") is None
    assert parse_ext("ext-apcu-5.1.28-darwin-x86_64.tar.gz") is None
    assert parse("ext-apcu-5.1.28-php8.4-darwin-x86_64.tar.gz") is None

    def ext_archive(d, file_name, info):
        import io

        data = json.dumps(info).encode()
        with tarfile.open(pathlib.Path(d) / file_name, "w:gz") as tar:
            member = tarfile.TarInfo("./ext.json")
            member.size = len(data)
            tar.addfile(member, io.BytesIO(data))

    good = {"name": "apcu", "version": "5.1.28", "php": "8.4", "php_api": "20240924", "type": "extension",
            "file": "apcu.so", "license": "PHP-3.01", "source": "https://pecl.php.net/get/apcu-5.1.28.tgz",
            "source_sha256": "ab", "env": {}}
    with tempfile.TemporaryDirectory() as d:
        for n in ["php-8.4.27-darwin-x86_64.tar.gz", "php-8.5.12-darwin-x86_64.tar.gz", "nginx-1.30.6-darwin-x86_64.tar.gz"]:
            (pathlib.Path(d) / n).write_bytes(n.encode())
        m, sums = build(d, "t1", "o/r")
        assert set(m["php"]) == {"8.4", "8.5"} and m["php"]["8.4"]["version"] == "8.4.27"
        e = m["nginx"]["arch"]["x86_64"]
        assert e["url"] == "https://github.com/o/r/releases/download/t1/nginx-1.30.6-darwin-x86_64.tar.gz"
        assert e["sha256"] == hashlib.sha256(b"nginx-1.30.6-darwin-x86_64.tar.gz").hexdigest()
        assert sums.count("\n") == 3 and "  php-8.5.12-darwin-x86_64.tar.gz" in sums
        assert "extensions" not in m and "mailpit" not in m
        for arch in ["x86_64", "arm64"]:
            (pathlib.Path(d) / f"mailpit-1.33.1-darwin-{arch}.tar.gz").write_bytes(arch.encode())
        m, sums = build(d, "t1", "o/r")
        assert m["mailpit"]["version"] == "1.33.1" and set(m["mailpit"]["arch"]) == {"x86_64", "arm64"}
        assert m["mailpit"]["arch"]["arm64"]["url"].endswith("/t1/mailpit-1.33.1-darwin-arm64.tar.gz")
        for arch in ["x86_64", "arm64"]:
            (pathlib.Path(d) / f"mailpit-1.33.1-darwin-{arch}.tar.gz").unlink()
        ext_archive(d, "ext-apcu-5.1.28-php8.4-darwin-x86_64.tar.gz", good)
        m, sums = build(d, "t1", "o/r")
        a = m["extensions"]["8.4"]["apcu"]
        assert a["version"] == "5.1.28" and a["type"] == "extension" and a["php_api"] == "20240924"
        assert a["arch"]["x86_64"]["url"].endswith("/t1/ext-apcu-5.1.28-php8.4-darwin-x86_64.tar.gz")
        assert sums.count("\n") == 4
        # Linux builds join the same entries under "linux-x86_64"; the macOS keys stay as they were.
        (pathlib.Path(d) / "php-8.4.27-linux-x86_64.tar.gz").write_bytes(b"linux php")
        (pathlib.Path(d) / "nginx-1.30.6-linux-x86_64.tar.gz").write_bytes(b"linux nginx")
        ext_archive(d, "ext-apcu-5.1.28-php8.4-linux-x86_64.tar.gz", good)
        m, sums = build(d, "t1", "o/r")
        assert set(m["php"]["8.4"]["arch"]) == {"x86_64", "linux-x86_64"}
        assert m["php"]["8.4"]["arch"]["x86_64"]["url"].endswith("/php-8.4.27-darwin-x86_64.tar.gz")
        assert m["php"]["8.4"]["arch"]["linux-x86_64"]["url"].endswith("/php-8.4.27-linux-x86_64.tar.gz")
        assert set(m["nginx"]["arch"]) == {"x86_64", "linux-x86_64"}
        assert set(m["extensions"]["8.4"]["apcu"]["arch"]) == {"x86_64", "linux-x86_64"}
        assert sums.count("\n") == 7
        # Windows builds join under "windows-x86_64"; a DLL's own fields ride in its "arch" entry.
        (pathlib.Path(d) / "php-8.4.27-windows-x86_64.tar.gz").write_bytes(b"windows php")
        win = {**good, "file": "php_apcu.dll", "source": "https://downloads.php.net/~windows/pecl/x.zip",
               "source_sha256": "cd", "dlls": []}
        ext_archive(d, "ext-apcu-5.1.28-php8.4-windows-x86_64.tar.gz", win)
        m, sums = build(d, "t1", "o/r")
        a = m["extensions"]["8.4"]["apcu"]
        assert a["file"] == "apcu.so" and "file" not in a["arch"]["x86_64"] and "file" not in a["arch"]["linux-x86_64"]
        w = a["arch"]["windows-x86_64"]
        assert w["file"] == "php_apcu.dll" and w["source_sha256"] == "cd" and "env" not in w and "dlls" not in w
        assert set(m["php"]["8.4"]["arch"]) == {"x86_64", "linux-x86_64", "windows-x86_64"}
        win["dlls"] = ["CORE_RL_x.dll"]
        ext_archive(d, "ext-apcu-5.1.28-php8.4-windows-x86_64.tar.gz", win)
        assert build(d, "t1", "o/r")[0]["extensions"]["8.4"]["apcu"]["arch"]["windows-x86_64"]["dlls"] == ["CORE_RL_x.dll"]
        for n in ["php-8.4.27-windows-x86_64.tar.gz", "ext-apcu-5.1.28-php8.4-windows-x86_64.tar.gz"]:
            (pathlib.Path(d) / n).unlink()
        (pathlib.Path(d) / "php-8.5.13-linux-x86_64.tar.gz").write_bytes(b"newer linux php")
        try:
            build(d, "t1", "o/r")  # PHP 8.5 is 8.5.12 on macOS: one release, one version per minor
            raise AssertionError("two PHP 8.5 versions were accepted")
        except SystemExit:
            pass

    def refused(info, file_name="ext-apcu-5.1.28-php8.4-darwin-x86_64.tar.gz", php="php-8.4.27-darwin-x86_64.tar.gz"):
        with tempfile.TemporaryDirectory() as d:
            (pathlib.Path(d) / php).write_bytes(b"php")
            ext_archive(d, file_name, info)
            try:
                build(d, "t1", "o/r")
            except SystemExit:
                return True
            return False

    assert not refused(good)
    assert refused({**good, "version": "5.1.27"})            # ext.json disagrees with the file name
    assert refused({**good, "type": "module"})
    assert refused({**good, "file": "../../evil.so"})
    assert refused(good, php="php-8.5.12-darwin-x86_64.tar.gz")  # no PHP 8.4 in the release

    # Every program needs its Windows build; the extension here has none, which is allowed.
    programs = ["php-8.4.27", "php-8.5.12", "nginx-1.30.6", "caddy-2.11.7", "mailpit-1.33.1"]
    with tempfile.TemporaryDirectory() as d:
        for n in programs:
            for os_arch in ["darwin-arm64", WINDOWS]:
                (pathlib.Path(d) / f"{n}-{os_arch}.tar.gz").write_bytes(n.encode())
        ext_archive(d, "ext-apcu-5.1.28-php8.4-darwin-arm64.tar.gz", good)
        assert without_windows(build(d, "t1", "o/r")[0]) == []
        for n, name in zip(programs, ["PHP 8.4", "PHP 8.5", "nginx", "caddy", "mailpit"]):
            path = pathlib.Path(d) / f"{n}-{WINDOWS}.tar.gz"
            path.unlink()
            assert without_windows(build(d, "t1", "o/r")[0]) == [name]
            path.write_bytes(n.encode())
        (pathlib.Path(d) / "nginx-1.30.6-darwin-arm64.tar.gz").unlink()
        (pathlib.Path(d) / f"nginx-1.30.6-{WINDOWS}.tar.gz").unlink()
        assert without_windows(build(d, "t1", "o/r")[0]) == ["nginx"]  # on no platform at all
    print("manifest.py self-test ok")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag")
    ap.add_argument("--dist", default="dist")
    ap.add_argument("--repo", default="hadziqmtqn/devid-binaries")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        return self_test()
    if not args.tag:
        ap.error("--tag is required")
    manifest, sums = build(args.dist, args.tag, args.repo)
    missing = without_windows(manifest)
    if missing:
        sys.exit(f"no Windows build of {', '.join(missing)}: Devid on Windows could no longer install it from this release")
    pathlib.Path(args.dist, "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    pathlib.Path(args.dist, "checksums.txt").write_text(sums)
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
