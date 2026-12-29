"""Read-only native acceptance for a staged or public NullDisk ZIP."""
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
import install
import run
import tools
from windows_allocation import allocation

BASE = "https://assets.nulldisk.app/releases/cli"
KEY = "windows-x86_64"


def download(root, version, candidate):
    assert re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version)
    name = f"nulldisk-{version}-{KEY}.zip"
    if candidate:
        assert re.fullmatch("[a-f0-9]{64}", candidate)
        url = f"{BASE}/candidates/{candidate}/{name}"
        asset = dict(file=name, url=url, sha256=candidate)
        # Exercise the normal manifest installer before the candidate goes live.
        manifest = root / "latest.json"
        manifest.write_text(json.dumps(dict(version=version, assets={KEY: asset})))
        os.environ["NULLDISK_CLI_MANIFEST"] = manifest.as_uri()
    else:
        os.environ.pop("NULLDISK_CLI_MANIFEST", None)
        manifest = json.loads(install.fetch(f"{BASE}/latest.json"))
        assert manifest["version"] == version
        asset = manifest["assets"][KEY]
        url = f"{BASE}/{version}/{name}"
        assert asset["file"] == name and asset["url"] == url
    sha = asset["sha256"]
    assert re.fullmatch("[a-f0-9]{64}", sha)
    assert install.fetch(url + ".sha256").decode().split() == [sha, name]
    data = install.fetch(url, sha)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert sorted(archive.namelist()) == ["LICENSE", "install-cli.ps1", "nulldisk.exe"]
        archive.extractall(root)
    install.BIN = str(root / "benchmark")
    Path(install.BIN).mkdir()
    status = install.install_nulldisk()
    assert status == f"installed {version}", status
    exe = Path(install.BIN) / "nulldisk.exe"
    assert exe.read_bytes() == (root / "nulldisk.exe").read_bytes()
    print(f"Verified {url} SHA-256 {sha}", flush=True)
    return exe


def check_install(root, version):
    dest = root / "installed CLI"
    command = ["pwsh", "-NoProfile", "-File", root / "install-cli.ps1", "-Directory", dest]
    subprocess.run(command, check=True)
    subprocess.run([*command, "-Replace"], check=True)
    target = dest / "nulldisk.exe"
    assert subprocess.check_output([target, "--version"], text=True).strip() == f"nulldisk {version}"
    (dest / "unrelated").touch()
    subprocess.run([*command, "-Uninstall"], check=True)
    assert sorted(p.name for p in dest.iterdir()) == ["unrelated"]
    print("Install, update and uninstall passed", flush=True)


def check_ntfs(root, exe):
    tree = root / "tree with spaces"
    tree.mkdir()
    first, second = tree / "data-Δ", tree / "second"
    first.write_bytes(os.urandom(65537))
    os.link(first, tree / "hardlink")
    second.write_bytes(os.urandom(32769))
    expected = allocation(str(first)) + allocation(str(second))
    assert expected > first.stat().st_size + second.stat().st_size
    sparse = tree / "sparse"
    sparse.touch()
    subprocess.run(["fsutil", "sparse", "setflag", sparse], check=True)
    with sparse.open("r+b") as f:
        f.truncate(64 << 20)
        os.fsync(f.fileno())
    tool, = (t for t in tools.for_platform() if t["id"] == "nulldisk")
    argv = run.fill(tool["cmd"], str(tree), "")

    def compare(case):
        subprocess.run(["fsutil", "sparse", "queryrange", sparse], check=True)
        allocated = allocation(str(sparse))
        stdout = subprocess.check_output([exe, *argv[1:]], encoding="utf-8")
        after = allocation(str(sparse))
        assert allocated == after, (case, "allocation changed during scan", allocated, after)
        measured = run.parse_total(tool, stdout, "", str(tree))
        report = json.loads(stdout)
        stats = report["stats"]
        print(f"{case}: sparse allocation {allocated}, NTFS total {expected + allocated}, "
              f"scan {measured}, hard-link savings {stats['hardlinkBytesSaved']}", flush=True)
        assert not report["incomplete"] and stats["bytesScanned"] == measured
        assert stats["filesScanned"] == 4 and stats["hardlinkBytesSaved"] == allocation(str(first))
        assert stats["unreadableItems"] == 0 and sparse.stat().st_size == 64 << 20
        assert measured == expected + allocated, (expected, allocated, measured, stdout)
        return allocated

    # A sparse attribute allows holes. It does not prove that the runtime's
    # truncate left all clusters unallocated. Check the original file too.
    compare("After truncate")
    # Truncate may have allocated the entire stream. Establish a known
    # empty extent before testing a nonzero region surrounded by holes.
    clear = ["fsutil", "sparse", "setrange", sparse, "0", str(64 << 20)]
    subprocess.run(clear, check=True)
    assert compare("Initial hole") == 0
    with sparse.open("r+b") as f:
        f.seek(16 << 20)
        f.write(os.urandom(65536))
        f.flush()
        os.fsync(f.fileno())
    assert 65536 <= compare("With data") < (64 << 20)
    subprocess.run(clear, check=True)
    assert compare("Explicit hole") == 0


if __name__ == "__main__":
    version = os.environ["CLI_VERSION"]
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        exe = download(root, version, os.environ.get("CLI_CANDIDATE"))
        check_install(root, version)
        check_ntfs(root, exe)
