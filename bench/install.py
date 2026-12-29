#!/usr/bin/env python3
"""Install pinned tool versions into .tools/bin (prepend it to PATH).

Release binaries are used where upstream publishes them; otherwise
`cargo install --locked` with an exact version / git rev. Versions live here and
in tools.py `pin` – bump both in one PR.
"""
import io
from pathlib import Path
import urllib.error
import os, sys, platform, shutil, subprocess, tarfile, zipfile, urllib.request, json, hashlib, stat, tempfile
from tools import PLAT

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.path.join(ROOT, ".tools", "bin")
ARCH = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x86_64"
GH = "https://github.com"

T = {  # (platform, arch) -> url ; {exe} names the binary inside the archive
 "hyperfine": {("linux","x86_64"): f"{GH}/sharkdp/hyperfine/releases/download/v2.0.0/hyperfine-v2.0.0-x86_64-unknown-linux-musl.tar.gz",
               ("macos","arm64"): f"{GH}/sharkdp/hyperfine/releases/download/v2.0.0/hyperfine-v2.0.0-aarch64-apple-darwin.tar.gz",
               ("macos","x86_64"): f"{GH}/sharkdp/hyperfine/releases/download/v2.0.0/hyperfine-v2.0.0-x86_64-apple-darwin.tar.gz",
               ("windows","x86_64"): f"{GH}/sharkdp/hyperfine/releases/download/v2.0.0/hyperfine-v2.0.0-x86_64-pc-windows-msvc.zip"},
 "diskus": {("linux","x86_64"): f"{GH}/sharkdp/diskus/releases/download/v0.9.0/diskus-v0.9.0-x86_64-unknown-linux-musl.tar.gz",
            ("macos","arm64"): f"{GH}/sharkdp/diskus/releases/download/v0.9.0/diskus-v0.9.0-aarch64-apple-darwin.tar.gz",
            ("macos","x86_64"): f"{GH}/sharkdp/diskus/releases/download/v0.9.0/diskus-v0.9.0-x86_64-apple-darwin.tar.gz",
            ("windows","x86_64"): f"{GH}/sharkdp/diskus/releases/download/v0.9.0/diskus-v0.9.0-x86_64-pc-windows-msvc.zip"},
 "dust": {("linux","x86_64"): f"{GH}/bootandy/dust/releases/download/v1.2.6/dust-v1.2.6-x86_64-unknown-linux-musl.tar.gz",
          ("macos","arm64"): f"{GH}/bootandy/dust/releases/download/v1.2.6/dust-v1.2.6-aarch64-apple-darwin.tar.gz",
          ("macos","x86_64"): f"{GH}/bootandy/dust/releases/download/v1.2.6/dust-v1.2.6-x86_64-apple-darwin.tar.gz",
          ("windows","x86_64"): f"{GH}/bootandy/dust/releases/download/v1.2.6/dust-v1.2.6-x86_64-pc-windows-msvc.zip"},
 "dua": {("linux","x86_64"): f"{GH}/Byron/dua-cli/releases/download/v2.45.1/dua-v2.45.1-x86_64-unknown-linux-musl.tar.gz",
         ("macos","arm64"): f"{GH}/Byron/dua-cli/releases/download/v2.45.1/dua-v2.45.1-aarch64-apple-darwin.tar.gz",
         ("macos","x86_64"): f"{GH}/Byron/dua-cli/releases/download/v2.45.1/dua-v2.45.1-x86_64-apple-darwin.tar.gz",
         ("windows","x86_64"): f"{GH}/Byron/dua-cli/releases/download/v2.45.1/dua-v2.45.1-x86_64-pc-windows-msvc.zip"},
 "gdu": {("linux","x86_64"): (f"{GH}/dundee/gdu/releases/download/v5.38.0/gdu_linux_amd64_static.tgz", "gdu_linux_amd64_static"),
         ("macos","arm64"): (f"{GH}/dundee/gdu/releases/download/v5.38.0/gdu_darwin_arm64.tgz", "gdu_darwin_arm64"),
         ("macos","x86_64"): (f"{GH}/dundee/gdu/releases/download/v5.38.0/gdu_darwin_amd64.tgz", "gdu_darwin_amd64"),
         ("windows","x86_64"): (f"{GH}/dundee/gdu/releases/download/v5.38.0/gdu_windows_amd64.exe.zip", "gdu_windows_amd64.exe")},
 "pdu": {("linux","x86_64"): f"{GH}/KSXGitHub/parallel-disk-usage/releases/download/0.24.0/pdu-x86_64-unknown-linux-musl",
         ("macos","x86_64"): f"{GH}/KSXGitHub/parallel-disk-usage/releases/download/0.24.0/pdu-x86_64-apple-darwin",
         ("macos","arm64"): ("cargo", ["parallel-disk-usage", "--version", "0.24.0", "--bin", "pdu"]),
         ("windows","x86_64"): f"{GH}/KSXGitHub/parallel-disk-usage/releases/download/0.24.0/pdu-x86_64-pc-windows-msvc.exe"},
 "erd": {("linux","x86_64"): f"{GH}/solidiquis/erdtree/releases/download/v3.1.2/erd-v3.1.2-x86_64-unknown-linux-musl.tar.gz",
         ("macos","arm64"): f"{GH}/solidiquis/erdtree/releases/download/v3.1.2/erd-v3.1.2-aarch64-apple-darwin.tar.gz",
         ("macos","x86_64"): f"{GH}/solidiquis/erdtree/releases/download/v3.1.2/erd-v3.1.2-x86_64-apple-darwin.tar.gz",
         ("windows","x86_64"): f"{GH}/solidiquis/erdtree/releases/download/v3.1.2/erd-v3.1.2-x86_64-pc-windows-msvc.exe"},
 "ncdu": {("linux","x86_64"): ("https://dev.yorhel.nl/download/ncdu-2.9.1-linux-x86_64.tar.gz", "ncdu",
                               "0c6c84b3f763c33baa051c8327f0e736f46f33a8cc061bb951d24517a8c5d73e"),
          ("macos","arm64"): ("brew", "ncdu"), ("macos","x86_64"): ("brew", "ncdu")},
 "dumac": {("macos","arm64"): ("cargo", ["--git", "https://github.com/healeycodes/dumac", "--rev", "1ffbe3c38d1066c45cac9b4ec1e31eb74edc1076"]),
           ("macos","x86_64"): ("cargo", ["--git", "https://github.com/healeycodes/dumac", "--rev", "1ffbe3c38d1066c45cac9b4ec1e31eb74edc1076"])},
 "du64": {("windows","x86_64"): ("https://download.sysinternals.com/files/DU.zip", "du64.exe")},
 "WinDirStat": {("windows","x86_64"): (f"{GH}/windirstat/windirstat/releases/download/release/v2.9.3/WinDirStat.zip", "WinDirStat.exe")},
 # macOS GUI apps: ("dmg", url, sha256, bundle) -> .tools/apps/<bundle>
 "GrandPerspective": {("macos","arm64"): ("dmg", "https://downloads.sourceforge.net/project/grandperspectiv/grandperspective/3.8.0/GrandPerspective-3_8_0.dmg",
                                         "32f04ad4d3a84511a9a9cfa2752d85a98ba365d462f80a7201635c8e249e09d3", "GrandPerspective.app")},
 "OmniDiskSweeper": {("macos","arm64"): ("dmg", "https://downloads.omnigroup.com/software/macOS/11/OmniDiskSweeper-1.16.dmg",
                                        "cea5153769290a17c11c58696ac9e32423e4128cec6565ef9a9b5f2c73b0df5c", "OmniDiskSweeper.app")},
 "DiskInventoryX": {("macos","arm64"): ("dmg", "https://www.derlien.com/diskinventoryx/downloads/Disk%20Inventory%20X%201.3.dmg",
                                       "78af3506435adaa53d8cc2ce601cac2e13b56e708358eb3bde2c3aa322bad8e5", "Disk Inventory X.app")},
 "SpaceSniffer": {("windows","x86_64"): ("http://www.uderzo.it/main_products/space_sniffer/files/spacesniffer_1_3_0_2.zip", "SpaceSniffer.exe",
                                         "156c45cb53a283d0b919ca8b1e0faf3b967c896b8a580b962e493a27c7f465c2")},
}

def fetch(url, sha=None):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "diskscan-bench/1 (+https://github.com/mikewirth/diskscan-bench)"})
        with urllib.request.urlopen(req, timeout=120) as response:
            data = response.read()
    except urllib.error.HTTPError as e:
        if e.code != 403:
            raise
        data = subprocess.run(["curl", "-sSfL", url], capture_output=True, check=True).stdout  # CDN bot filter fallback
    if sha and hashlib.sha256(data).hexdigest() != sha:
        raise SystemExit(f"sha256 mismatch for {url}")
    return data

def place(name, url, inner=None, sha=None):
    exe = name + (".exe" if PLAT == "windows" and not name.endswith(".exe") else "")
    data = fetch(url, sha)
    tmp = tempfile.mkdtemp()
    fn = os.path.join(tmp, url.rsplit("/", 1)[1])
    open(fn, "wb").write(data)
    if fn.endswith((".tar.gz", ".tgz")):
        tarfile.open(fn).extractall(tmp)
    elif fn.endswith(".zip"):
        zipfile.ZipFile(fn).extractall(tmp)
    else:
        shutil.copy(fn, os.path.join(BIN, exe)); os.chmod(os.path.join(BIN, exe), 0o755); return
    want = inner or exe
    cands = sorted(os.walk(tmp), key=lambda w: ("x64" not in w[0] and "amd64" not in w[0], "arm64" in w[0]))
    for d, _, fs in cands:
        if want in fs:
            src = d
            # GUI apps: copy the whole folder content (dlls, resources)
            if name in ("WinDirStat", "SpaceSniffer"):
                for f in fs:
                    p = os.path.join(d, f)
                    if os.path.isfile(p): shutil.copy(p, BIN)
                if want != exe: shutil.copy(os.path.join(d, want), os.path.join(BIN, exe))
            else:
                shutil.copy(os.path.join(d, want), os.path.join(BIN, exe))
            os.chmod(os.path.join(BIN, exe), 0o755)
            return
    raise SystemExit(f"{want} not found in {url}")

def install_dmg(url, sha, bundle):
    """Copy <bundle> out of a sha256-verified disk image into .tools/apps (no quarantine attribute: fetched by us)."""
    apps = os.path.join(ROOT, ".tools", "apps"); os.makedirs(apps, exist_ok=True)
    tmp = tempfile.mkdtemp(); dmg = os.path.join(tmp, "app.dmg"); mnt = os.path.join(tmp, "mnt")
    open(dmg, "wb").write(fetch(url, sha))
    # 'yes' accepts a licence agreement embedded in the image (OmniDiskSweeper)
    subprocess.run(f"yes | hdiutil attach -nobrowse -noverify -noautoopen -mountpoint '{mnt}' '{dmg}' >/dev/null", shell=True, check=True)
    try:
        shutil.rmtree(os.path.join(apps, bundle), ignore_errors=True)
        subprocess.run(["ditto", os.path.join(mnt, bundle), os.path.join(apps, bundle)], check=True)
    finally:
        subprocess.run(["hdiutil", "detach", mnt], capture_output=True)

def install_nulldisk():
    manifest = os.environ.get("NULLDISK_CLI_MANIFEST") or "https://assets.nulldisk.app/releases/cli/latest.json"  # empty CI var -> default
    if PLAT not in ("macos", "linux", "windows") or (PLAT == "windows" and ARCH != "x86_64"):
        return "unsupported platform"
    key = f"{PLAT}-{ARCH}"
    if PLAT == "windows":
        # A pending download must not leave a previous run's binary active.
        exe = Path(BIN) / "nulldisk.exe"
        exe.unlink(missing_ok=True)
    try:
        m = json.loads(fetch(manifest))
        a = m["assets"][key]
        if not a.get("sha256"):
            raise ValueError("manifest has no sha256")
        if PLAT == "windows":
            # Only install the executable. Never run an installer from a manifest.
            with zipfile.ZipFile(io.BytesIO(fetch(a["url"], a["sha256"]))) as archive:
                if archive.namelist().count("nulldisk.exe") != 1:
                    raise ValueError("expected one nulldisk.exe at the ZIP root")
                exe.write_bytes(archive.read("nulldisk.exe"))
        else:
            place("nulldisk", a["url"], "nulldisk", a["sha256"])
        return f"installed {m.get('version')}"
    except Exception as e:  # 404 until the download is published: skip gracefully
        return f"pending ({type(e).__name__}: {e})"

def main():
    os.makedirs(BIN, exist_ok=True)
    report = {}
    for name, m in T.items():
        spec = m.get((PLAT, ARCH))
        if spec is None:
            continue
        try:
            if isinstance(spec, str):
                place(name, spec)
            elif spec[0] == "cargo":
                subprocess.run(["cargo", "install", "--locked", "--root", os.path.dirname(BIN)] + spec[1], check=True)
            elif spec[0] == "dmg":
                install_dmg(*spec[1:])
            elif spec[0] == "brew":
                subprocess.run(["brew", "install", spec[1]], check=True)
            else:
                place(name, *spec)
            if name == "SpaceSniffer":  # app defaults + the "diskscan-bench total" export configuration
                shutil.copy(os.path.join(ROOT, "bench", "gui", "SpaceSnifferConfig.xml"), os.path.join(BIN, "SpaceSnifferConfig.xml"))
            report[name] = "ok"
        except Exception as e:
            report[name] = f"FAILED: {e}"
    report["nulldisk"] = install_nulldisk()
    json.dump(report, open(os.path.join(ROOT, ".tools", "install-report.json"), "w"), indent=1)
    print(json.dumps(report, indent=1))

if __name__ == "__main__":
    main()
