#!/usr/bin/env python3
"""Node.js, Bun, pnpm and Corepack for Devid (Devid D-072): pins of ours, files of their makers.

The rolling release `node-latest` holds one file, manifest.json: for each program and platform its
version, its URL at its maker, and the SHA-256 that Devid checks before it unpacks the download.
Nothing is built or mirrored here.

  {"schema": 1, "generated": "2026-12-29T01:30:00Z",
   "node": {"26": {"version": "26.15.1",
                   "arch": {"arm64": {"url": ..., "sha256": ..., "size": ..., "macos_min": "13.5"}, ...}}},
   "bun": {"version": "1.5.0", "arch": {...}}, "pnpm": {...}, "corepack": {...}}

"arch" has the keys of the other manifests: "x86_64" and "arm64" are macOS, then "linux-x86_64" and
"windows-x86_64". "macos_min" is the oldest macOS that the program starts on. Corepack, which fetches
the Yarn a project names, is JavaScript: every platform gets the same file.

Each checksum comes from somewhere other than the file itself: Node's from its SHASUMS256.txt, signed
by one of its releasers, Bun's and pnpm's from the digest GitHub records for a release file, and
Corepack's from npm's SHA-512.

.github/workflows/node.yml runs `find` every day and, when something is newer, `test` on every
platform. Only when every program passed on every one of them does it publish the manifest.

  scripts/node.py find [--out manifest.json]    the newest versions as a manifest, and what that changes
                                                in the published one (in $GITHUB_OUTPUT: manifest, changed)
  scripts/node.py test manifest.json <arch key> [--work work/node]
                                                download, verify, unpack and run a platform's programs
  scripts/node.py --self-test
"""

import argparse
import base64
import hashlib
import http.client
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

# Node's series, and the day Node ends each one (nodejs/Release's schedule.json).
NODE = {"22": "2027-04-30", "24": "2028-04-30", "26": "2029-04-30"}
# {"bun": "1.5.0"} keeps Bun at 1.5.0 while the others go on: for a new version that fails here, one
# its maker withdrew, or a file its maker replaced.
HOLD = {}
# The oldest macOS that each program needs, on either chip, for the manifest's "macos_min". `test`
# refuses a program that needs a newer one.
MACOS = {"node-22": "11.0", "node-24": "13.5", "node-26": "13.5", "bun": "13.0", "pnpm": "11.0"}
# The only places Devid downloads these programs from.
URLS = ("https://nodejs.org/dist/", "https://github.com/oven-sh/bun/releases/download/",
        "https://github.com/pnpm/pnpm/releases/download/", "https://registry.npmjs.org/corepack/-/")
# Devid's arch keys: the files of Node, Bun and pnpm, and Node's process.platform and process.arch.
PLATFORMS = {
    "x86_64": ("node-v{}-darwin-x64.tar.xz", "bun-darwin-x64.zip", "pnpm-darwin-x64.tar.gz", "darwin x64"),
    "arm64": ("node-v{}-darwin-arm64.tar.xz", "bun-darwin-aarch64.zip", "pnpm-darwin-arm64.tar.gz", "darwin arm64"),
    "linux-x86_64": ("node-v{}-linux-x64.tar.xz", "bun-linux-x64.zip", "pnpm-linux-x64.tar.gz", "linux x64"),
    "windows-x86_64": ("node-v{}-win-x64.zip", "bun-windows-x64.zip", "pnpm-win32-x64.zip", "win32 x64"),
}
VERSION = r"\d+\.\d+\.\d+"
# Yarn Classic comes from npm, whose signature Corepack checks, and newer ones from Yarn's own site.
YARNS = ("1.22.22", "4.19.0")
# What each program must manage: a package from npm, a web server, fetch, gzip and a hash.
APP = """
const http = require("node:http"), zlib = require("node:zlib"), crypto = require("node:crypto");
const server = http.createServer((_, reply) => {
  reply.setHeader("content-encoding", "gzip");
  reply.end(zlib.gzipSync("devid"));
});
server.listen(0, "127.0.0.1", async () => {
  const text = await (await fetch(`http://127.0.0.1:${server.address().port}/`)).text();
  const hash = crypto.createHash("sha256").update(text).digest("hex");
  console.log(process.platform, process.arch, require("is-number")("5"), hash);
  server.close();
});
"""


def say(text):
    print(text, flush=True)


def fail(text):
    sys.exit(f"FAIL: {text}")


def vtuple(v):
    return tuple(int(p) for p in v.split("."))


def get(url, head=False):
    """The body of `url`, or its size in bytes with `head`. Three tries: networks fail for a moment."""
    request = urllib.request.Request(url, method="HEAD" if head else "GET", headers={"User-Agent": "devid-binaries"})
    if url.startswith("https://api.github.com/") and os.environ.get("GITHUB_TOKEN"):
        request.add_unredirected_header("Authorization", f"Bearer {os.environ['GITHUB_TOKEN']}")
    for pause in (2, 10, None):
        try:
            with urllib.request.urlopen(request, timeout=60) as r:
                return int(r.headers["Content-Length"]) if head else r.read()
        except (OSError, http.client.HTTPException) as e:
            refused = isinstance(e, urllib.error.HTTPError) and e.code < 500 and e.code != 429
            if refused or pause is None:
                raise
        time.sleep(pause)


# The newest versions --------------------------------------------------------------------------

def entry(url, sha256, size):
    if not url.startswith(URLS):
        fail(f"{url} is not a place Devid downloads from")
    if not re.fullmatch(r"[0-9a-f]{64}", sha256):
        fail(f"{url} has no SHA-256")
    return {"url": url, "sha256": sha256, "size": size}


def signed(url):
    """The text of a file that one of Node's releasers signed. As Node's README says, gpgv checks it
    with the keys that the nodejs organization keeps on GitHub, away from nodejs.org."""
    with tempfile.TemporaryDirectory() as folder:
        keys, text = pathlib.Path(folder, "keys.kbx"), pathlib.Path(folder, "text")
        keys.write_bytes(get("https://github.com/nodejs/release-keys/raw/HEAD/gpg/pubring.kbx"))
        r = subprocess.run(["gpgv", "--keyring", str(keys), "--output", str(text)], input=get(url), capture_output=True)
        if r.returncode:
            fail(f"{url} is not signed by a releaser of Node: {r.stderr.decode(errors='replace').strip()}")
        return text.read_text()


def newest_node(series, index):
    return max((r["version"][1:] for r in index if re.fullmatch(rf"v{series}\.\d+\.\d+", r["version"])), key=vtuple)


def node(series, index):
    version = HOLD.get(f"node-{series}") or newest_node(series, index)
    base, arch = f"https://nodejs.org/dist/v{version}/", {}
    sums = dict(reversed(line.split()) for line in signed(base + "SHASUMS256.txt.asc").splitlines() if line)
    for key, files in PLATFORMS.items():
        name = files[0].format(version)
        arch[key] = entry(base + name, sums.get(name, ""), get(base + name, head=True))
    return {"version": version, "arch": arch}


def github(name, repo, prefix, column):
    held = HOLD.get(name)
    release = json.loads(get(f"https://api.github.com/repos/{repo}/releases/" + (f"tags/{prefix}{held}" if held else "latest")))
    tag, arch = release["tag_name"], {}
    if not re.fullmatch(re.escape(prefix) + VERSION, tag):
        fail(f"the newest release of {repo} is {tag}, which is no version of {name}")
    assets = {a["name"]: a for a in release["assets"]}
    for key, files in PLATFORMS.items():
        asset = assets.get(files[column], {})
        arch[key] = entry(f"https://github.com/{repo}/releases/download/{tag}/{files[column]}",
                          (asset.get("digest") or "").removeprefix("sha256:"), asset.get("size"))
    return {"version": tag.removeprefix(prefix), "arch": arch}


def corepack():
    info = json.loads(get(f"https://registry.npmjs.org/corepack/{HOLD.get('corepack', 'latest')}"))
    version = info["version"]
    if not re.fullmatch(VERSION, version):
        fail(f"npm's newest corepack is {version}")
    url = f"https://registry.npmjs.org/corepack/-/corepack-{version}.tgz"
    data = get(url)
    if info["dist"]["integrity"] != "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode():
        fail(f"{url} does not match npm's SHA-512")
    same = entry(url, hashlib.sha256(data).hexdigest(), len(data))
    return {"version": version, "arch": {key: same for key in PLATFORMS}}


def slots(manifest):
    """{"node-22": ..., "bun": ..., ...}: every program of a manifest under one name, Nodes first."""
    return {**{f"node-{s}": slot for s, slot in manifest.get("node", {}).items()},
            **{name: manifest[name] for name in ("bun", "pnpm", "corepack") if name in manifest}}


def published():
    """node-latest's manifest, or None before the first one. Any other failure stops the run: without
    the old manifest, `compare` could not refuse anything."""
    repo = os.environ.get("GITHUB_REPOSITORY", "hadziqmtqn/devid-binaries")
    try:
        release = json.loads(get(f"https://api.github.com/repos/{repo}/releases/tags/node-latest"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    urls = [a["browser_download_url"] for a in release["assets"] if a["name"] == "manifest.json"]
    return json.loads(get(urls[0])) if urls else None


def compare(old, new):
    """What `new` changes in the published manifest, a line per program. A version that goes down and
    a file that changed under the same URL are for a person to look at: HOLD then says what to pin."""
    before, lines = slots(old or {}), []
    for name, slot in slots(new).items():
        was = before.pop(name, None)
        if slot == was:
            continue
        if was and name not in HOLD:
            if vtuple(slot["version"]) < vtuple(was["version"]):
                fail(f"{name} went down from {was['version']} to {slot['version']}")
            for key, e in slot["arch"].items():
                w = was["arch"].get(key, {})
                if w.get("url") == e["url"] and w["sha256"] != e["sha256"]:
                    fail(f"{e['url']} is not the file it was when it was pinned")
        lines.append(f"{name} {was['version'] + ' to ' if was else ''}{slot['version']}")
    return lines + [f"{name} leaves" for name in before]


def reminders(index, today):
    """Node's series come and go by a pull request to NODE; these say when one is due."""
    due = [f"Node {s} ended on {end}: take it out of NODE" for s, end in NODE.items() if today > end]
    lts = {int(r["version"][1:].split(".")[0]) for r in index if r["lts"]}
    return due + [f"Node {s} is LTS now: add it to NODE" for s in sorted(lts) if s > max(map(int, NODE))]


def find(out):
    now = datetime.now(timezone.utc)
    index = json.loads(get("https://nodejs.org/dist/index.json"))
    manifest = {
        "schema": 1,
        "generated": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "node": {series: node(series, index) for series in NODE},
        "bun": github("bun", "oven-sh/bun", "bun-v", 1),
        "pnpm": github("pnpm", "pnpm/pnpm", "v", 2),
        "corepack": corepack(),
    }
    for name, oldest in MACOS.items():
        for key in ("x86_64", "arm64"):
            slots(manifest)[name]["arch"][key]["macos_min"] = oldest
    for name, slot in slots(manifest).items():
        say(f"{name:9} {slot['version']}{' (held)' if name in HOLD else ''}")
    changes = compare(published(), manifest)
    say("changes: " + (", ".join(changes) or "none"))
    due = reminders(index, now.strftime("%Y-%m-%d"))
    for line in due:
        say(f"::warning::{line}")
    if out:
        pathlib.Path(out).write_text(json.dumps(manifest, indent=2) + "\n")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"manifest={json.dumps(manifest, separators=(',', ':'))}\nchanged={'true' if changes else 'false'}\n")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write("### node-latest\n\n" + "".join(f"- {line}\n" for line in (changes or ["nothing new"]) + due))


# The test on one platform ---------------------------------------------------------------------

def unpack(pin, folder):
    """Download, verify and only then unpack, as Devid does. Returns the program's own folder."""
    data = get(pin["url"])
    sha256 = hashlib.sha256(data).hexdigest()
    if (sha256, len(data)) != (pin["sha256"], pin["size"]):
        fail(f"{pin['url']}: SHA-256 {sha256} and {len(data)} bytes, not {pin['sha256']} and {pin['size']}")
    folder.mkdir(parents=True)
    archive = folder.parent / pin["url"].rsplit("/", 1)[1]
    archive.write_bytes(data)
    if os.name == "nt":  # bsdtar, which reads zip files too; Git's tar may come first on PATH
        command = [pathlib.Path(os.environ["SystemRoot"], "System32", "tar.exe"), "-xf", archive, "-C", folder]
    elif archive.suffix == ".zip" and sys.platform == "linux":  # GNU tar reads none
        command = ["unzip", "-q", archive, "-d", folder]
    else:
        command = ["tar", "-xf", archive, "-C", folder]
    subprocess.run([str(c) for c in command], check=True)
    archive.unlink()
    top = list(folder.iterdir())  # pnpm's archive has no folder of its own at the top
    return top[0] if len(top) == 1 and top[0].is_dir() else folder


def run(args, folder):
    """What a program prints. It gets a HOME of its own beside `folder` and a PATH with the system only."""
    env = {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "TMPDIR")}
    env.update({k: str(folder.parent / "home") for k in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA")})
    env["PATH"] = str(pathlib.Path(os.environ["SystemRoot"], "System32")) if os.name == "nt" else "/usr/bin:/bin"
    env["COREPACK_ENABLE_DOWNLOAD_PROMPT"] = "0"
    args = [str(a) for a in args]
    r = subprocess.run(args, cwd=folder, env=env, stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace", timeout=180)
    if r.returncode:
        fail(f"{' '.join(args)}: exit status {r.returncode}: {(r.stderr or r.stdout).strip()[-800:]}")
    return r.stdout.strip()


def expect(args, folder, want):
    got = run(args, folder)
    if got != want:
        fail(f"{' '.join(map(str, args))} printed {got!r}, not {want!r}")


def oldest_macos(shown):
    """The oldest macOS in what `vtool -show-build` prints. pnpm's program for Intel has the older of
    the two load commands."""
    found = re.search(r"minos (\S+)|LC_VERSION_MIN_MACOSX\s+cmdsize \d+\s+version (\S+)", shown)
    return found and (found[1] or found[2])


def fits_system(name, root, program):
    """What the runner would hide: it has a newer macOS than some users, and the Visual C++ runtime,
    which a fresh Windows lacks. For Linux, node.yml looks at the libraries of plain systems."""
    if sys.platform == "darwin":
        oldest = oldest_macos(subprocess.run(["vtool", "-show-build", str(program)], capture_output=True, text=True, check=True).stdout)
        if not oldest or vtuple(oldest) > vtuple(MACOS[name]):
            fail(f"{program} needs macOS {oldest}, not {MACOS[name]} as in MACOS")
    elif os.name == "nt":
        import vcredist
        vcredist.check(root)


def test(manifest, key, work):
    """Every program of a platform. One that is refused does not keep the others from their turn."""
    for mine in ("home", *slots(manifest), *(f"{name}-project" for name in slots(manifest))):
        shutil.rmtree(work / mine, ignore_errors=True)
    (work / "home").mkdir(parents=True)
    windows, nodes, refused = key == "windows-x86_64", [], []
    printed = f"{PLATFORMS[key][3]} true {hashlib.sha256(b'devid').hexdigest()}"
    for name, slot in slots(manifest).items():
        tool, version, folder = name.split("-")[0], slot["version"], work / f"{name}-project"
        folder.mkdir()
        try:
            root = unpack(slot["arch"][key], work / name)
            if tool == "corepack":
                for yarn in YARNS:
                    (folder / "package.json").write_text(json.dumps({"packageManager": f"yarn@{yarn}"}))
                    for n in nodes:
                        expect([n, root / "dist" / "corepack.js", "yarn", "--version"], folder, yarn)
            else:
                program = root / ("bin" if tool == "node" and not windows else "") / (tool + (".exe" if windows else ""))
                expect([program, "--version"], folder, ("v" if tool == "node" else "") + version)
                fits_system(name, root, program)
                npm = root / ("" if windows else "lib") / "node_modules" / "npm" / "bin" / "npm-cli.js"
                (folder / "package.json").write_text(json.dumps({"private": True, "dependencies": {"is-number": "7.0.0"}}))
                (folder / "app.js").write_text(APP)
                run([program, *([npm] if tool == "node" else []), "install"], folder)
                expect([nodes[-1] if tool == "pnpm" else program, "app.js"], folder, printed)
                if tool == "node":
                    nodes.append(program)
            say(f"ok: {name} {version}")
        except (SystemExit, OSError, LookupError, subprocess.SubprocessError, http.client.HTTPException) as e:
            refused.append(name)
            say(f"refused: {name} {version}: {e}")
    if refused:
        fail(f"{key}: {', '.join(refused)}")


# ----------------------------------------------------------------------------------------------

def self_test():
    global get
    key = {"darwin": "arm64", "win32": "windows-x86_64"}.get(sys.platform, "linux-x86_64")

    def refused(f, *args):
        try:
            f(*args)
        except SystemExit as e:
            return str(e)
        return ""

    def pins(sha="0", node=("22", "24", "26"), **versions):
        """A manifest in which every program is 1.0.0, but for `versions`."""
        def slot(name):
            v = versions.get(name, "1.0.0")
            return {"version": v, "arch": {k: entry(f"{URLS[1]}{name}-{v}-{k}", sha * 64, 1) for k in PLATFORMS}}
        return {"node": {s: slot(f"node{s}") for s in node}, **{n: slot(n) for n in ("bun", "pnpm", "corepack")}}

    index = [{"version": v, "lts": lts} for v, lts in (
        ("v28.0.0-alpha.1", False), ("v27.1.0", "New"), ("v26.11.0-rc.1", False), ("v26.9.1", "Lithium"), ("v26.10.0", "Lithium"),
        ("v22.24.0", "Jod"))]
    assert newest_node("26", index) == "26.10.0" and newest_node("22", index) == "22.24.0"
    assert reminders(index, "2027-04-30") == ["Node 27 is LTS now: add it to NODE"]
    assert reminders(index[2:], "2027-05-01") == ["Node 22 ended on 2027-04-30: take it out of NODE"]

    assert oldest_macos("cmd LC_BUILD_VERSION\n cmdsize 32\n platform MACOS\n minos 13.5\n sdk 26.5\n version 1267.0\n") == "13.5"
    assert oldest_macos("cmd LC_VERSION_MIN_MACOSX\n cmdsize 16\n version 10.12\n sdk 26.5\n") == "10.12"
    assert oldest_macos("") is None

    assert "not a place" in refused(entry, "https://example.com/node.tar.xz", "0" * 64, 1)
    assert "no SHA-256" in refused(entry, URLS[0] + "node.tar.xz", "", 1)

    assert len(compare(None, pins())) == 6 and compare(pins(), pins()) == []
    assert compare(pins(bun="1.9.0"), pins(bun="1.10.0")) == ["bun 1.9.0 to 1.10.0"]
    assert compare(pins(node=("20", "22", "24", "26")), pins()) == ["node-20 leaves"]
    assert "went down" in refused(compare, pins(bun="1.10.0"), pins(bun="1.9.0"))
    assert "not the file" in refused(compare, pins(), pins(sha="1"))
    HOLD["bun"] = "1.9.0"
    assert compare(pins(bun="1.10.0"), pins(bun="1.9.0")) == ["bun 1.10.0 to 1.9.0"]
    assert "went down" in refused(compare, pins(pnpm="1.10.0"), pins(pnpm="1.9.0"))
    HOLD.clear()

    def archive(program):
        """A Node.js download whose program is these bytes."""
        packed = io.BytesIO()
        with tarfile.open(fileobj=packed, mode="w:gz") as tar:
            for name in ("node-v1.0.0/bin/node", "node-v1.0.0/node.exe"):
                member = tarfile.TarInfo(name)
                member.size, member.mode = len(program), 0o755
                tar.addfile(member, io.BytesIO(program))
        return packed.getvalue()

    # A download with a wrong checksum is refused before it is unpacked, and a program that does not
    # start, fails or is another version after that.
    broken = [(b"no program", "")]
    if os.name != "nt":
        broken += [(b"#!/bin/sh\nexit 3\n", "exit status 3"), (b"#!/bin/sh\necho v0.9.0\n", "printed 'v0.9.0'")]
    fetch = get
    if sys.platform == "linux" and shutil.which("gpg"):  # where `find` runs: a signature, a changed text and none
        with tempfile.TemporaryDirectory() as home:
            def gpg(*args, text=b""):
                command = ["gpg", "--homedir", home, "--batch", "--passphrase", "", *args]
                return subprocess.run(command, input=text, capture_output=True, check=True).stdout
            gpg("--quick-generate-key", "releaser", "ed25519", "sign", "never")
            text = b"00  node.tar.xz\n"
            keys, sums = gpg("--export"), gpg("--clearsign", text=text)
        for body, good in ((sums, True), (sums.replace(b"00", b"01"), False), (text, False)):
            get = lambda url, body=body: keys if "release-keys" in url else body
            assert ("not signed by a releaser" in refused(signed, "SHASUMS256.txt.asc")) != good
    with tempfile.TemporaryDirectory() as folder:
        work = pathlib.Path(folder, "work")
        for program, why in broken:
            data = archive(program)
            get = lambda url, data=data: data
            pin = entry(URLS[0] + "node.tar.gz", hashlib.sha256(data).hexdigest(), len(data))
            for wrong in (False, True):
                if wrong:
                    pin["sha256"] = "0" * 64
                printed, sys.stdout = sys.stdout, io.StringIO()
                try:
                    result = refused(test, {"node": {"26": {"version": "1.0.0", "arch": {key: pin}}}}, key, work)
                    log = sys.stdout.getvalue()
                finally:
                    sys.stdout = printed
                assert result == f"FAIL: {key}: node-26", result
                assert (work / "node-26").exists() != wrong, log
                assert ("SHA-256" in log) == wrong and (wrong or why in log), log
    get = fetch
    say("node.py self-test ok")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--self-test", action="store_true")
    commands = ap.add_subparsers(dest="command")
    commands.add_parser("find").add_argument("--out")
    one = commands.add_parser("test")
    one.add_argument("manifest")
    one.add_argument("arch", choices=PLATFORMS)
    one.add_argument("--work", default="work/node")
    args = ap.parse_args()
    if args.self_test:
        self_test()
    elif args.command == "find":
        find(args.out)
    elif args.command == "test":
        test(json.loads(pathlib.Path(args.manifest).read_text()), args.arch, pathlib.Path(args.work).resolve())
    else:
        ap.error("say what to do: find, test or --self-test")


if __name__ == "__main__":
    main()
