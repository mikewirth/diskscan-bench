"""Public CLI download contract. No network or executable required."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
import install
import tools


class NullDiskTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.zip = self.root / "nulldisk-1.2.7-windows-x86_64.zip"
        with zipfile.ZipFile(self.zip, "w") as archive:
            archive.writestr("nulldisk.exe", b"fixture")
            archive.writestr("install-cli.ps1", "throw 'never run'")
        self.manifest = self.root / "latest.json"
        self.exe = self.root / "nulldisk.exe"
        for p in (patch.dict(os.environ, NULLDISK_CLI_MANIFEST=self.manifest.as_uri()),
                  patch.multiple(install, PLAT="windows", ARCH="x86_64", BIN=str(self.root))):
            p.start()
            self.addCleanup(p.stop)

    def publish(self, key="windows-x86_64", sha=None):
        asset = dict(file=self.zip.name, url=self.zip.as_uri(),
                     sha256=hashlib.sha256(self.zip.read_bytes()).hexdigest() if sha is None else sha)
        self.manifest.write_text(json.dumps(dict(version="1.2.7", assets={key: asset})))
        return asset

    def test_windows_installs_only_the_verified_root_executable(self):
        self.publish()
        self.assertEqual(install.install_nulldisk(), "installed 1.2.7")
        self.assertEqual(self.exe.read_bytes(), b"fixture")
        self.assertFalse((self.root / "install-cli.ps1").exists())

    def test_pending_or_unusable_assets_do_not_leave_a_stale_tool(self):
        for key, sha in (("macos-arm64", None), ("windows-x86_64", "")):
            self.publish(key, sha)
            self.exe.write_bytes(b"old")
            self.assertIn("pending", install.install_nulldisk())
            self.assertFalse(self.exe.exists())
        with zipfile.ZipFile(self.zip, "w") as archive:
            archive.writestr("folder/nulldisk.exe", b"wrong")
        self.publish()
        self.assertIn("pending", install.install_nulldisk())
        self.assertFalse(self.exe.exists())

    def test_mismatch_fails_before_extraction(self):
        self.publish(sha="0" * 64)
        with self.assertRaisesRegex(SystemExit, "sha256 mismatch"):
            install.install_nulldisk()
        self.assertFalse(self.exe.exists())

    def test_other_platforms_keep_the_unix_archive_contract(self):
        for plat, arch in (("linux", "x86_64"), ("macos", "arm64")):
            asset = self.publish(f"{plat}-{arch}")
            with patch.multiple(install, PLAT=plat, ARCH=arch), patch.object(install, "place") as place:
                self.assertEqual(install.install_nulldisk(), "installed 1.2.7")
                place.assert_called_once_with("nulldisk", asset["url"], "nulldisk", asset["sha256"])
        with patch.object(install, "ARCH", "arm64"):
            self.assertEqual(install.install_nulldisk(), "unsupported platform")

    def test_same_allocated_byte_invocation_on_all_three_platforms(self):
        for plat in ("windows", "linux", "macos"):
            tool, = (t for t in tools.for_platform(plat) if t["id"] == "nulldisk")
            self.assertEqual(tool["cmd"], ["nulldisk", "scan", "{path}", "--json", "--depth", "0"])
            self.assertEqual((tool["metric"], tool["parse"], tool["precision"]),
                             ("allocated", "nulldisk_json", "exact"))
            self.assertEqual(tool["ok_exit"], [0, 3])
            self.assertTrue(tool["optional"])
