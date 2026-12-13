#!/usr/bin/env python3
"""The Visual C++ runtime beside Windows programs (Devid Phase 17 W2, D-066).

PHP's Windows builds, MySQL, PostgreSQL and MongoDB are built with Visual Studio and load
vcruntime140.dll and its kin, which a fresh Windows 11 does not have: on the owner's VM (Devid
phase-17.md, "W1 results on the VM") php.exe ended at once with 0xC0000135. Microsoft lets an app
ship these DLLs in its own folder, so every Windows archive carries the ones its files import,
beside each of its programs, and Devid's setup installs nothing system-wide.

The DLLs come from Microsoft's own redistributable, vc_redist.x64.exe, Authenticode-checked. It is
a WiX Burn bundle: its cabinets are appended to the program, so they are cut out, mapped through
the bundle's manifest, and the runtime's cabinet expanded with Windows' expand.exe. Nothing is
installed.

GitHub's Windows runners have the runtime in System32, which would hide a missing DLL in any
smoke test, so `check` reads every file's imports and fails when a runtime DLL that one imports is
not in the archive (or in PHP's folder, for an extension).

  python scripts/vcredist.py --self-test
"""

import hashlib
import os
import pathlib
import re
import shutil
import struct
import subprocess
import sys
import urllib.request
import xml.etree.ElementTree as ET

# The newest Visual C++ 2015-2026 redistributable. PHP 8.6's VS18 build needs 14.51 or newer.
URL = "https://aka.ms/vc14/vc_redist.x64.exe"
MINIMUM = (14, 51)
# The redistributable's DLLs (vcRuntimeMinimum's cabinet). The Universal CRT (ucrtbase.dll and the
# api-ms-win-crt-* sets) is part of Windows 10 and 11, so it is not among them.
RUNTIME = re.compile(r"^(vcruntime140(_1|_threads)?|msvcp140(_1|_2|_atomic_wait|_codecvt_ids)?|vcomp140|concrt140|vccorlib140|vcamp140)\.dll$", re.I)
NOTICE = """\
vcruntime140.dll, vcruntime140_1.dll, msvcp140.dll, vcomp140.dll and any other *140*.dll beside a
program in this archive are files of the Microsoft Visual C++ Redistributable {version}, copied
unmodified from Microsoft's vc_redist.x64.exe ({url}, sha256 {sha}). They are "Distributable Code"
under the Microsoft Software License Terms for Visual Studio, which let an application ship them
in its own folder: https://learn.microsoft.com/cpp/windows/redistributing-visual-cpp-files
"""
UA = {"User-Agent": "devid-binaries"}


def say(text):
    print(text, flush=True)


def fail(text):
    sys.exit(f"FAIL: {text}")


# Portable Executable imports.
def pe_imports(path):
    """The DLL names a PE file imports, directly or delay-loaded, lowercased; [] if it is no PE file."""
    data = pathlib.Path(path).read_bytes()
    if len(data) < 0x40 or data[:2] != b"MZ":
        return []
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe:pe + 4] != b"PE\0\0":
        return []
    sections, optional_size = struct.unpack_from("<H", data, pe + 6)[0], struct.unpack_from("<H", data, pe + 20)[0]
    optional = pe + 24
    directories = optional + (112 if struct.unpack_from("<H", data, optional)[0] == 0x20B else 96)
    import_rva = struct.unpack_from("<I", data, directories + 1 * 8)[0]
    delay_rva = struct.unpack_from("<I", data, directories + 13 * 8)[0]
    table = []
    for i in range(sections):
        virtual_size, va, raw_size, raw = struct.unpack_from("<IIII", data, optional + optional_size + i * 40 + 8)
        table.append((va, max(virtual_size, raw_size), raw))

    def offset(rva):
        for va, size, raw in table:
            if va <= rva < va + size:
                return rva - va + raw
        return None

    def name_at(rva):
        o = offset(rva)
        return data[o:data.index(b"\0", o)].decode("ascii", "replace").lower() if o is not None else None

    names = []
    for start, stride, field in ((import_rva, 20, 12), (delay_rva, 32, 4)):
        o = offset(start) if start else None
        while o is not None and o + stride <= len(data):
            name_rva = struct.unpack_from("<I", data, o + field)[0]
            if name_rva == 0:
                break
            name = name_at(name_rva)
            if name:
                names.append(name)
            o += stride
    return names


def is_pe(path):
    return path.suffix.lower() in (".exe", ".dll")


# The redistributable.
def burn_cabinets(data):
    """The cabinets appended to a WiX Burn bundle: (offset, size) of each "MSCF" whose size fits."""
    found, at = [], data.find(b"MSCF\0\0\0\0")
    while at != -1:
        size = struct.unpack_from("<I", data, at + 8)[0]
        if size > 1000 and at + size <= len(data):
            found.append((at, size))
        at = data.find(b"MSCF\0\0\0\0", at + 8)
    return found


def manifest_payloads(xml_text):
    """{payload id in the cabinet: path in the bundle} from a BurnManifest."""
    root = ET.fromstring(xml_text)
    return {p.get("SourcePath"): p.get("FilePath") for p in root.iter() if p.tag.endswith("}Payload") or p.tag == "Payload"}


def file_version(path):
    """A PE file's version from its VS_FIXEDFILEINFO, as a tuple of four numbers, or ()."""
    data = pathlib.Path(path).read_bytes()
    at = data.find(struct.pack("<I", 0xFEEF04BD))
    if at == -1:
        return ()
    ms, ls = struct.unpack_from("<II", data, at + 8)
    return (ms >> 16, ms & 0xFFFF, ls >> 16, ls & 0xFFFF)


def microsoft_signed(path):
    script = (
        f"$s = Get-AuthenticodeSignature -LiteralPath '{path}'; "
        "if ($s.Status -eq 'Valid' -and $s.SignerCertificate.Subject -match 'O=Microsoft Corporation') { 'ok' } else { $s.Status }"
    )
    # Windows PowerShell started from pwsh 7 (Actions' default shell) inherits pwsh's PSModulePath and
    # then cannot load its own Microsoft.PowerShell.Security, which has Get-AuthenticodeSignature.
    env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
    r = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True, env=env)
    out = r.stdout.strip()
    return out == "ok", out or r.stderr.strip()[-300:]


def fetch(work):
    """Download and unpack the redistributable's runtime DLLs into work/vcredist once.
    Returns (folder, version string, sha256 of vc_redist.x64.exe)."""
    folder = pathlib.Path(work) / "vcredist"
    marker = folder / "VERSION"
    if marker.exists():
        version, sha = marker.read_text().split()
        return folder / "dlls", version, sha
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    exe = folder / "vc_redist.x64.exe"
    say(f"download {URL}")
    with urllib.request.urlopen(urllib.request.Request(URL, headers=UA), timeout=300) as r:
        exe.write_bytes(r.read())
    signed, status = microsoft_signed(exe)
    if not signed:
        fail(f"vc_redist.x64.exe is not validly signed by Microsoft ({status})")
    data = exe.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    cabinets = burn_cabinets(data)
    if len(cabinets) < 2:
        fail(f"vc_redist.x64.exe: expected the bundle's two cabinets, found {len(cabinets)}")
    for n, (at, size) in enumerate(cabinets[:2]):
        cab, out = folder / f"c{n}.cab", folder / f"x{n}"
        cab.write_bytes(data[at:at + size])
        out.mkdir()
        subprocess.run(["expand.exe", "-F:*", str(cab), str(out)], check=True, capture_output=True)
    # The first cabinet is the bundle's own (its manifest is the file "0"), the second its packages.
    payloads = manifest_payloads((folder / "x0" / "0").read_text(encoding="utf-8"))
    runtime = [k for k, v in payloads.items() if v and re.search(r"vcRuntimeMinimum_amd64[\\/]cab1\.cab$", v, re.I)]
    if len(runtime) != 1 or not (folder / "x1" / runtime[0]).exists():
        fail(f"vc_redist.x64.exe: no single vcRuntimeMinimum_amd64 cabinet in its manifest ({runtime})")
    dlls = folder / "dlls"
    dlls.mkdir()
    staged = folder / "staged"
    staged.mkdir()
    subprocess.run(["expand.exe", "-F:*", str(folder / "x1" / runtime[0]), str(staged)], check=True, capture_output=True)
    for f in staged.iterdir():
        name = f.name.removesuffix("_amd64")  # the cabinet names them vcruntime140.dll_amd64
        if RUNTIME.match(name):
            f.rename(dlls / name)
    if not (dlls / "vcruntime140.dll").exists():
        fail("vc_redist.x64.exe: its runtime cabinet has no vcruntime140.dll")
    version = file_version(dlls / "vcruntime140.dll")
    if version[:2] < MINIMUM:
        fail(f"the redistributable's vcruntime140.dll is {'.'.join(map(str, version))}; PHP 8.6 needs {MINIMUM[0]}.{MINIMUM[1]} or newer")
    for f in dlls.iterdir():
        ok, status = microsoft_signed(f)
        if not ok:
            fail(f"{f.name} from the redistributable is not validly signed by Microsoft ({status})")
    text = ".".join(map(str, version))
    marker.write_text(f"{text} {sha}\n")
    say(f"ok: Visual C++ runtime {text}: {' '.join(sorted(p.name for p in dlls.iterdir()))}")
    return dlls, text, sha


# Bundling and the check.
def needed(stage):
    """The runtime DLLs that the PE files under `stage` import."""
    names = set()
    for f in pathlib.Path(stage).rglob("*"):
        if f.is_file() and is_pe(f):
            names.update(n for n in pe_imports(f) if RUNTIME.match(n))
    return names


def bundle(stage, work, also=()):
    """Copy the runtime DLLs that `stage`'s files import beside each program in it (every folder
    that holds an .exe), and the license notice into LICENSES. `also` names more of them, for
    files that load into these programs from other archives. Returns BUILDINFO lines."""
    stage = pathlib.Path(stage)
    want = needed(stage) | {n.lower() for n in also}
    if not want:
        return ["vcredist none: nothing here imports the Visual C++ runtime"]
    dlls, version, sha = fetch(work)
    missing = [n for n in sorted(want) if not (dlls / n).exists()]
    if missing:
        fail(f"{stage.name} imports {', '.join(missing)}, which the redistributable does not have")
    programs = sorted({f.parent for f in stage.rglob("*.exe")})
    if not programs:
        fail(f"{stage.name} imports the Visual C++ runtime but holds no program to put it beside")
    for folder in programs:
        for name in sorted(want):
            shutil.copy2(dlls / name, folder / name)
    (stage / "LICENSES").mkdir(exist_ok=True)
    (stage / "LICENSES" / "vcredist-NOTICE.txt").write_text(NOTICE.format(version=version, url=URL, sha=sha), encoding="utf-8")
    where = ", ".join(str(p.relative_to(stage)) or "." for p in programs)
    say(f"ok: {stage.name}: Visual C++ runtime {version} ({', '.join(sorted(want))}) beside the programs in {where}")
    return [f"vcredist {version} ({' '.join(sorted(want))}) beside the programs in {where}, from {URL} (sha256 {sha})"]


def check(stage, search=()):
    """Fail unless every import of the Visual C++ runtime by a PE file under `stage` resolves without
    the system's copy: to a file in the importer's own folder, in a folder of `stage` that holds a
    program, or in one of `search` (folders Devid puts on PHP's PATH, or PHP's own). Other imports
    that resolve nowhere in the archive are only named: Windows has most of them, and some of PHP's
    own extensions need a client library the user installs (pdo_firebird's fbclient.dll)."""
    stage = pathlib.Path(stage)
    files = [f for f in stage.rglob("*") if f.is_file() and is_pe(f)]
    folders = {f.parent for f in files if f.suffix.lower() == ".exe"} | {pathlib.Path(s) for s in search}
    have = {d: {f.name.lower() for f in d.iterdir() if f.is_file()} for d in {*folders, *(f.parent for f in files)}}
    missing, elsewhere = {}, set()
    for f in files:
        for name in pe_imports(f):
            if name in have[f.parent] or any(name in have[d] for d in folders):
                continue
            if RUNTIME.match(name):
                missing.setdefault(name, []).append(str(f.relative_to(stage)))
            elif not name.startswith(("api-ms-", "ext-ms-")):
                elsewhere.add(name)
    if missing:
        lines = [f"{n} (imported by {', '.join(sorted(set(by))[:3])})" for n, by in sorted(missing.items())]
        fail(f"{stage.name}: the Visual C++ runtime is missing from the archive:\n  " + "\n  ".join(lines))
    say(f"ok: {stage.name}: the Visual C++ runtime its {len(files)} PE files import is in the archive"
        + (f"; from Windows or the user: {' '.join(sorted(elsewhere))}" if elsewhere else ""))


def self_test():
    assert RUNTIME.match("VCRUNTIME140.dll") and RUNTIME.match("vcruntime140_1.dll") and RUNTIME.match("msvcp140_2.dll")
    assert RUNTIME.match("vcomp140.dll") and not RUNTIME.match("ucrtbase.dll") and not RUNTIME.match("api-ms-win-crt-heap-l1-1-0.dll")
    blob = b"x" * 100 + b"MSCF\0\0\0\0" + struct.pack("<I", 2000) + b"y" * 1988 + b"MSCF\0\0\0\0" + struct.pack("<I", 9)
    assert burn_cabinets(blob) == [(100, 2000)], burn_cabinets(blob)
    xml = ('<BurnManifest xmlns="http://wixtoolset.org/schemas/v4/2008/Burn"><Payload Id="a" FilePath="packages\\'
           'vcRuntimeMinimum_amd64\\cab1.cab" SourcePath="a12"/></BurnManifest>')
    assert manifest_payloads(xml) == {"a12": "packages\\vcRuntimeMinimum_amd64\\cab1.cab"}
    # A minimal PE32+ image that imports one DLL: headers, then one section holding the import table.
    image = bytearray(0x400)
    image[0:2] = b"MZ"
    struct.pack_into("<I", image, 0x3C, 0x80)
    image[0x80:0x84] = b"PE\0\0"
    struct.pack_into("<HH", image, 0x84, 0x8664, 1)
    struct.pack_into("<H", image, 0x94, 240)
    struct.pack_into("<H", image, 0x98, 0x20B)
    struct.pack_into("<II", image, 0x98 + 112 + 8, 0x1000, 40)
    struct.pack_into("<8sIIII", image, 0x98 + 240, b".idata", 0x200, 0x1000, 0x200, 0x200)
    struct.pack_into("<IIIII", image, 0x200, 0, 0, 0, 0x1100, 0)
    image[0x300:0x311] = b"VCRUNTIME140.dll\0"
    image[0x320:0x324] = struct.pack("<I", 0xFEEF04BD)
    struct.pack_into("<II", image, 0x328, (14 << 16) | 52, (37025 << 16) | 0)
    probe = pathlib.Path(os.environ.get("TMPDIR", "/tmp")) / "vcredist-self-test.dll"
    probe.write_bytes(bytes(image))
    try:
        assert pe_imports(probe) == ["vcruntime140.dll"], pe_imports(probe)
        assert file_version(probe) == (14, 52, 37025, 0), file_version(probe)
    finally:
        probe.unlink()
    say("vcredist self-test ok")


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        self_test()
    else:
        sys.exit(__doc__)
