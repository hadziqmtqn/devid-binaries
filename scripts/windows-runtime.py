#!/usr/bin/env python3
"""Windows x86_64 builds for Devid (Phase 17 W2, D-066): mirrors, not builds. Runs on a Windows
runner, which checks each archive before it is packed.

  python scripts/windows-runtime.py php 8.4
      -> dist/php-8.4.x-windows-x86_64.tar.gz, and dist/ext-<name>-<ver>-php8.4-windows-x86_64.tar.gz
         for each catalog recipe (extensions/*.sh) that has a Windows DLL
  python scripts/windows-runtime.py nginx
      -> dist/nginx-<ver>-windows-x86_64.tar.gz
  python scripts/windows-runtime.py --self-test

PHP is the PHP project's own NTS x64 build (downloads.php.net/~windows), checked against the
SHA-256 in its releases.json. It loads DLL extensions, which a static build on Windows cannot, so
Xdebug and the catalog work (Devid phase-17.md, "W1 results"). The archive root holds the zip's
files (php.exe, php-cgi.exe, php8.dll, ext\\, the libraries they load), plus:
- ext\\php_redis.dll: redis is compiled into the macOS and Linux builds, and is a PECL DLL here;
- modules\\php_xdebug.dll and modules\\php_pcov.dll, as modules/*.so are elsewhere;
- the Visual C++ runtime's DLLs beside php.exe (scripts/vcredist.py): the ones PHP imports, and
  vcomp140.dll, which imagick's DLLs load from the program's folder; a fresh Windows 11 has none;
- LICENSES\\ and BUILDINFO.
There is no php-fpm on Windows; Devid runs php-cgi.exe (D-066).

Catalog DLLs come from the PHP Foundation's builds on downloads.php.net/~windows/pecl, at the
version the recipe pins, so every platform ships the same version. A recipe with no DLL there
(memcached, swoole), or one that skips this PHP version, is left out of Windows, which the
manifest allows. ldap is part of PHP's own Windows build; its archive takes php_ldap.dll from it.

PHP's version is the one upstream.py names, as on the other platforms: if the Windows build of
that version is not published yet, this stops, and a rerun later picks it up.

nginx is nginx.org's Windows zip of the version upstream.py names, the one build-nginx.sh builds.
"""

import hashlib
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from datetime import datetime, timezone

import vcredist

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORK = pathlib.Path(os.environ.get("WORK", ROOT / "work")) / "windows"
DIST = pathlib.Path(os.environ.get("DIST", ROOT / "dist"))
RELEASES = "https://downloads.php.net/~windows/releases/"
PECL = "https://downloads.php.net/~windows/pecl/releases/"
XDEBUG = "https://xdebug.org"
OS, ARCH = "windows", "x86_64"
# Devid's PHP on macOS and Linux (build-php.sh EXT), less pcntl and posix, which are Unix-only.
DEVID_EXT = (
    "bcmath ctype curl dom exif fileinfo filter gd iconv intl mbstring mysqli opcache openssl pdo pdo_mysql "
    "pdo_pgsql pdo_sqlite pgsql phar readline redis session simplexml soap sockets sodium sqlite3 tokenizer xml "
    "xmlreader xmlwriter zip zlib"
).split()
NOT_ON_WINDOWS = {"memcached": "no Windows build (libmemcached)", "swoole": "no native Windows support"}
# Windows smoke tests where a recipe's own one checks what only Devid's own builds have. The PHP
# Foundation's imagick DLL brings its own ImageMagick, without Devid's SVG patch and font config;
# its formats are listed in BUILDINFO. Its mongodb DLL may use Windows' TLS rather than OpenSSL.
WINDOWS_SMOKE = {
    "imagick": """
$formats = Imagick::queryFormats();
foreach (["JPEG", "PNG", "GIF", "WEBP", "TIFF"] as $f) check(in_array($f, $formats), "format $f");
$src = new Imagick(); $src->newPseudoImage(120, 80, "gradient:orange-navy");
foreach (["jpeg", "png", "gif", "webp", "tiff"] as $fmt) {
    $im = clone $src; $im->setImageFormat($fmt);
    $back = new Imagick(); $back->readImageBlob($im->getImageBlob()); $back->thumbnailImage(60, 0);
    check($back->getImageWidth() === 60, "$fmt write, read, thumbnail");
}
""",
    "mongodb": """
$d = MongoDB\\BSON\\Document::fromPHP(["a" => 1]);
check($d->toPHP()->a === 1, "BSON round trip");
new MongoDB\\Driver\\Manager("mongodb://127.0.0.1:1");
ob_start(); phpinfo(INFO_MODULES); $info = ob_get_clean();
check(preg_match("/libmongoc SSL => enabled/", $info) === 1, "TLS");
""",
}
SMOKE_PRELUDE = 'function check($ok, $what) { if (!$ok) { fwrite(STDERR, "smoke test failed: $what\\n"); exit(1); } }'
UA = {"User-Agent": "devid-binaries"}


def say(text):
    print(text, flush=True)


def get(url):
    headers = dict(UA)
    token = os.environ.get("GITHUB_TOKEN")
    if token and url.startswith("https://api.github.com/"):
        headers["Authorization"] = f"Bearer {token}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=120) as r:
        return r.read()


def hrefs(url):
    html = get(url).decode("utf-8", "replace")
    return [h.rstrip("/").rsplit("/", 1)[-1] for h in re.findall(r"""href=["']([^"']+)["']""", html)]


def vkey(v):
    return tuple(int(x) for x in re.findall(r"\d+", v))


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def fetch(url, sha=None):
    """Download into WORK/downloads, once; check the SHA-256 when given. Returns (path, sha256)."""
    path = WORK / "downloads" / url.rsplit("/", 1)[-1]
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        say(f"download {url}")
        path.write_bytes(get(url))
    digest = sha256(path.read_bytes())
    if sha and digest.lower() != sha.lower():
        path.unlink()
        sys.exit(f"FAIL: {url}: SHA-256 {digest} does not match {sha}")
    return path, digest


def run(cmd, env=None, check=True):
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, errors="replace", env=env)
    if check and r.returncode != 0:
        sys.exit(f"FAIL: {' '.join(str(c) for c in cmd)} exited {r.returncode:#x}\n{r.stdout}\n{r.stderr}")
    return r


def upstream(what):
    return run([sys.executable, ROOT / "scripts" / "upstream.py", what]).stdout.strip()


def pack(stage, name):
    """stage/ -> dist/<name>.tar.gz with ./-prefixed members, like `tar -C stage -czf ... .`"""
    DIST.mkdir(parents=True, exist_ok=True)
    out = DIST / f"{name}.tar.gz"
    with tarfile.open(out, "w:gz") as tar:
        tar.add(stage, arcname=".")
    say(f"packed {out.name} ({out.stat().st_size >> 10} KB)")
    return out


def buildinfo(stage, lines):
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    (stage / "BUILDINFO").write_text("\n".join([*lines, f"mirrored {stamp}"]) + "\n", encoding="utf-8")


def fresh(path):
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True)
    return path


def unzip(path, dest):
    with zipfile.ZipFile(path) as z:
        z.extractall(dest)
    return dest


# PECL DLLs and Xdebug.
def pecl_zip(ext, series, version=None, prerelease=False):
    """URL of php_<ext>-<version>-<series>-nts-vs*-x64.zip, at `version` or the newest stable one (or a
    prerelease when `prerelease`), or None."""
    base = f"{PECL}{ext}/"
    names = set(hrefs(base))
    if version:
        candidates = [version] if version in names else []
    else:
        pattern = r"\d+\.\d+\.\d+" + (r"(?:RC\d+|beta\d+|alpha\d+)?" if prerelease else "")
        candidates = sorted((v for v in names if re.fullmatch(pattern, v)), key=vkey, reverse=True)[:10]
    for v in candidates:
        for name in hrefs(f"{base}{v}/"):
            # The folder says 6.4.0RC2 and the file 6.4.0rc2.
            if re.fullmatch(rf"php_{re.escape(ext)}-{re.escape(v)}-{re.escape(series)}-nts-vs\d+-x64\.zip", name, re.I):
                return f"{base}{v}/{name}", v
    return None, None


def xdebug_dll(series):
    html = get(f"{XDEBUG}/download").decode("utf-8", "replace")
    for path in re.findall(r"/files/php_xdebug-[^\"'\s<>]+\.dll", html):
        name = path.rsplit("/", 1)[-1]
        if f"-{series}-" in name and "-nts-" in name and "x86_64" in name:
            return XDEBUG + path, name.split("-")[1]
    return None, None


def license_files(folder, stage, prefix):
    """Copy every LICENSE/COPYING/NOTICE-like file at `folder`'s top into LICENSES/<prefix>-<name>."""
    (stage / "LICENSES").mkdir(exist_ok=True)
    found = []
    for f in sorted(folder.iterdir()):
        if f.is_file() and re.search(r"licen[cs]e|copying|notice", f.name, re.I):
            shutil.copy2(f, stage / "LICENSES" / f"{prefix}-{f.name}")
            found.append(f.name)
    return found


# PHP.
def php_zip(series, version):
    rel = json.loads(get(RELEASES + "releases.json"))
    entry = rel.get(series) or {}
    if entry.get("version") != version:
        sys.exit(f"FAIL: PHP {version}'s Windows build is not published yet (releases.json has {entry.get('version')}); rerun later")
    for key, val in entry.items():
        if key.startswith("nts-") and key.endswith("-x64") and isinstance(val, dict) and "zip" in val:
            return RELEASES + val["zip"]["path"], val["zip"]["sha256"]
    sys.exit(f"FAIL: no NTS x64 zip for PHP {version} in releases.json")


def php_env(stage):
    env = dict(os.environ)
    env["PATH"] = f"{stage};{env.get('PATH', '')}"
    return env


def build_php(series):
    version = upstream(f"php-{series}")
    url, sha = php_zip(series, version)
    zp, _ = fetch(url, sha)
    name = f"php-{version}-{OS}-{ARCH}"
    stage = fresh(WORK / "stage" / name)
    unzip(zp, stage)
    (stage / "modules").mkdir()
    info = [f"php {version}", f"os {OS}", f"arch {ARCH}", f"source {url} (official NTS build, not modified)", f"sha256 {sha}"]
    license_files(stage, stage, "php")

    # redis: compiled in elsewhere, a PECL DLL here. PHP 8.6 takes a prerelease, as D-062 did.
    rurl, rver = pecl_zip("redis", series, prerelease=(series == "8.6"))
    if not rurl:
        sys.exit(f"FAIL: no php_redis DLL for PHP {series}")
    rzip, rsha = fetch(rurl)
    rdir = unzip(rzip, fresh(WORK / f"redis-{series}"))
    shutil.copy2(rdir / "php_redis.dll", stage / "ext" / "php_redis.dll")
    license_files(rdir, stage, "redis")
    info.append(f"redis {rver} from {rurl} (sha256 {rsha})")

    # Xdebug and pcov, loaded on demand as modules/*.so are elsewhere.
    xurl, xver = xdebug_dll(series)
    if xurl:
        xdll, xsha = fetch(xurl)
        shutil.copy2(xdll, stage / "modules" / "php_xdebug.dll")
        info.append(f"xdebug {xver} from {xurl} (sha256 {xsha})")
    else:
        info.append(f"xdebug none: xdebug.org publishes no DLL for PHP {series} yet")
    purl, pver = pecl_zip("pcov", series)
    if purl:
        pzip, psha = fetch(purl)
        pdir = unzip(pzip, fresh(WORK / f"pcov-{series}"))
        shutil.copy2(pdir / "php_pcov.dll", stage / "modules" / "php_pcov.dll")
        license_files(pdir, stage, "pcov")
        info.append(f"pcov {pver} from {purl} (sha256 {psha})")
    else:
        info.append(f"pcov none: no DLL for PHP {series} on downloads.php.net yet")

    # The Visual C++ runtime beside php.exe, then a check that no import needs the system's.
    # vcomp140 (OpenMP) is for the catalog's imagick, whose DLLs load it from php.exe's folder.
    info += vcredist.bundle(stage, WORK, also=("vcomp140.dll",))
    vcredist.check(stage)

    # Checks: php-cgi runs; every extension Devid's PHP has elsewhere loads; Xdebug and pcov load.
    env = php_env(stage)
    out = run([stage / "php-cgi.exe", "-v"], env=env).stdout
    if version not in out or "cgi-fcgi" not in out:
        sys.exit(f"FAIL: php-cgi -v: {out}")
    load = []
    for ext in DEVID_EXT:
        if (stage / "ext" / f"php_{ext}.dll").exists():
            load += ["-d", f"{'zend_extension' if ext == 'opcache' else 'extension'}={ext}"]
    base = [stage / "php.exe", "-n", "-d", f"extension_dir={stage / 'ext'}"]
    modules = {m.strip().lower() for m in run([*base, *load, "-m"], env=env).stdout.splitlines()}
    if "zend opcache" in modules:
        modules.add("opcache")
    missing = [e for e in DEVID_EXT if e not in modules]
    if missing:
        sys.exit(f"FAIL: PHP {version} lacks {', '.join(missing)}")
    say(f"ok: PHP {version} has {len(DEVID_EXT)} of Devid's extensions ({len(load) // 2} as DLLs)")
    if (stage / "modules" / "php_xdebug.dll").exists():
        out = run([*base, "-d", f"zend_extension={stage / 'modules' / 'php_xdebug.dll'}", "-v"], env=env).stdout
        if "Xdebug" not in out:
            sys.exit(f"FAIL: php_xdebug.dll does not load: {out}")
        say("ok: Xdebug loads")
    if (stage / "modules" / "php_pcov.dll").exists():
        out = run([*base, "-d", f"extension={stage / 'modules' / 'php_pcov.dll'}", "-m"], env=env).stdout
        if "pcov" not in out.lower().split():
            sys.exit(f"FAIL: php_pcov.dll does not load: {out}")
        say("ok: pcov loads")
    api = re.search(r"PHP API => (\d+)", run([*base, "-i"], env=env).stdout)
    buildinfo(stage, info + [f"extensions {' '.join(sorted(modules))}"])
    pack(stage, name)
    return stage, version, api.group(1) if api else ""


# The catalog.
def git_bash():
    """Git's bash. A bare "bash" from Python is System32's WSL launcher: Windows searches its system
    folder before PATH, and that launcher printed an error that read as "skip" for every recipe
    (devid-binaries#27's first run)."""
    git = shutil.which("git")
    if git:
        for candidate in (pathlib.Path(git).parent.parent / "bin" / "bash.exe", pathlib.Path(git).parent / "bash.exe"):
            if candidate.exists():
                return str(candidate)
    fallback = pathlib.Path(r"C:\Program Files\Git\bin\bash.exe")
    if fallback.exists():
        return str(fallback)
    sys.exit("FAIL: Git's bash.exe not found; the recipes need it")


def recipe(name, series, version):
    """A recipe's settings, read by Git's bash the way build-ext.sh sources it."""
    script = (
        'set +eu; VERSION="" TYPE=extension LICENSE="" SKIP="" SMOKE="" INI=(); '
        f'source "extensions/{name}.sh" >/dev/null 2>&1; '
        'printf "%s\\0" "$VERSION" "$TYPE" "$LICENSE" "$SKIP" "$SMOKE" "${INI[*]}"'
    )
    env = {**os.environ, "PHP_VER": series, "FULL": version, "OS": OS, "ARCH": ARCH,
           "WORK": str(WORK), "BR": str(WORK / "br"), "RECIPES": str(ROOT / "extensions")}
    bash = git_bash() if os.name == "nt" else "bash"
    r = subprocess.run([bash, "-c", script], capture_output=True, cwd=ROOT, env=env)
    fields = r.stdout.decode("utf-8", "replace").split("\0")
    keys = ("version", "type", "license", "skip", "smoke", "ini")
    if r.returncode != 0 or len(fields) != len(keys) + 1:
        sys.exit(f"FAIL: could not read extensions/{name}.sh ({bash}, exit {r.returncode}): {r.stderr[-300:]!r}")
    out = dict(zip(keys, fields))
    if out["type"] not in ("extension", "zend_extension") or (name != "ldap" and not out["skip"] and not out["version"]):
        sys.exit(f"FAIL: extensions/{name}.sh read as {out}")
    return out


def build_catalog(series, php, version, api):
    env = php_env(php)
    for path in sorted((ROOT / "extensions").glob("*.sh")):
        name = path.stem
        if name in NOT_ON_WINDOWS:
            say(f"skip {name}: {NOT_ON_WINDOWS[name]}")
            continue
        r = recipe(name, series, version)
        if r["skip"]:
            say(f"skip {name} for PHP {series}: {r['skip']}")
            continue
        ext_version = version if name == "ldap" else r["version"]
        stage = fresh(WORK / "stage" / f"ext-{name}-{ext_version}-php{series}-{OS}-{ARCH}")
        (stage / "LICENSES").mkdir()
        dlls = []
        if name == "ldap":
            shutil.copy2(php / "ext" / "php_ldap.dll", stage / "php_ldap.dll")
            for f in (php / "LICENSES").glob("php-*"):
                shutil.copy2(f, stage / "LICENSES" / f.name.replace("php-", "ldap-", 1))
            source, source_sha = f"PHP {version}'s own Windows build (ext\\php_ldap.dll)", ""
        else:
            url, _ = pecl_zip(name, series, version=r["version"])
            if not url:
                say(f"skip {name} {r['version']} for PHP {series}: no Windows DLL on downloads.php.net")
                continue
            zp, source_sha = fetch(url)
            folder = unzip(zp, fresh(WORK / f"x-{name}-{series}"))
            dll = folder / f"php_{name}.dll"
            if not dll.exists():
                sys.exit(f"FAIL: {url} has no php_{name}.dll")
            shutil.copy2(dll, stage / dll.name)
            for other in sorted(folder.glob("*.dll")):
                if other.name != dll.name:
                    shutil.copy2(other, stage / other.name)
                    dlls.append(other.name)
            license_files(folder, stage, name)
            source = url
        # Every import resolves to this archive, PHP's folder or Windows, as Devid loads it (its
        # folder on PATH); then load it, and run the recipe's smoke test, with its DLLs on PATH.
        vcredist.check(stage, search=[php])
        file = f"php_{name}.dll"
        load_env = {**env, "PATH": f"{stage};{env['PATH']}"}
        directive = "zend_extension" if r["type"] == "zend_extension" else "extension"
        base = [php / "php.exe", "-n", "-d", f"extension_dir={php / 'ext'}", "-d", f"{directive}={stage / file}"]
        ini = r["ini"].split() if r["ini"] else []
        modules = run([*base, *ini, "-m"], env=load_env).stdout.lower().split()
        if name not in modules:
            sys.exit(f"FAIL: {file} does not load in PHP {version}")
        smoke = WINDOWS_SMOKE.get(name, r["smoke"])
        if smoke:
            run([*base, *ini, "-r", f"{SMOKE_PRELUDE} {smoke}"], env=load_env)
        say(f"ok: {name} {ext_version} loads in PHP {version}" + (" and passes its smoke test" if smoke else ""))
        notes = []
        if name == "imagick":
            formats = run([*base, "-r", "echo implode(' ', Imagick::queryFormats());"], env=load_env).stdout.split()
            lacking = [f for f in ("AVIF", "HEIC", "JXL", "SVG") if f not in formats]
            notes.append(f"formats {len(formats)}; lacks {' '.join(lacking) or 'none'} of AVIF HEIC JXL SVG")
        info = {
            "name": name, "version": ext_version, "php": series, "php_api": api, "type": r["type"] or "extension",
            "file": file, "license": r["license"], "source": source, "source_sha256": source_sha, "env": {}, "dlls": dlls,
        }
        (stage / "ext.json").write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
        buildinfo(stage, [f"{name} {ext_version}", f"php {version}", f"os {OS}", f"arch {ARCH}",
                          f"source {source}" + (f" (sha256 {source_sha})" if source_sha else ""),
                          f"dlls {' '.join(dlls) or 'none'}", *notes])
        pack(stage, stage.name)


# nginx.
def build_nginx():
    version = upstream("nginx")
    url = f"https://nginx.org/download/nginx-{version}.zip"
    zp, digest = fetch(url)
    name = f"nginx-{version}-{OS}-{ARCH}"
    stage = fresh(WORK / "stage" / name)
    folder = unzip(zp, fresh(WORK / "nginx-zip")) / f"nginx-{version}"
    shutil.copytree(folder, stage, dirs_exist_ok=True)
    (stage / "LICENSES").mkdir(exist_ok=True)
    for f in ("docs/LICENSE", "docs/PCRE.LICENCE", "docs/OpenSSL.LICENSE", "docs/zlib.LICENSE"):
        if (stage / f).exists():
            shutil.copy2(stage / f, stage / "LICENSES" / f"nginx-{pathlib.Path(f).name}")
    info = vcredist.bundle(stage, WORK)
    if os.name == "nt":
        vcredist.check(stage)
        out = run([stage / "nginx.exe", "-V"], check=False)
        if f"nginx/{version}" not in out.stdout + out.stderr:
            sys.exit(f"FAIL: nginx -V: {out.stdout}{out.stderr}")
        say(f"ok: nginx {version} runs")
    buildinfo(stage, [f"nginx {version}", f"os {OS}", f"arch {ARCH}", f"source {url} (official build, not modified)", f"sha256 {digest}", *info])
    pack(stage, name)


def self_test():
    assert vkey("6.4.0RC2") == (6, 4, 0, 2)
    assert sorted(["6.3.0", "6.10.0", "6.4.0"], key=vkey) == ["6.3.0", "6.4.0", "6.10.0"]
    assert re.fullmatch(r"\d+\.\d+\.\d+(?:RC\d+|beta\d+|alpha\d+)?", "6.4.0RC2")
    assert "pcntl" not in DEVID_EXT and "posix" not in DEVID_EXT and "redis" in DEVID_EXT
    with tarfile.open(fileobj=io.BytesIO(), mode="w:gz"):
        pass
    say("self-test ok")


def main():
    args = sys.argv[1:]
    if args == ["--self-test"]:
        self_test()
    elif len(args) == 2 and args[0] == "php":
        stage, version, api = build_php(args[1])
        build_catalog(args[1], stage, version, api)
    elif args == ["nginx"]:
        build_nginx()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
