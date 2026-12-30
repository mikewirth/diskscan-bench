"""APFS allocation must settle before the reference and stay fixed across tools."""
import json
import os
from pathlib import Path
import plistlib
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bench"))
import macos_image
import refwalk
import run


class ImageTests(unittest.TestCase):
    def test_setup_only_remounts_the_configured_image(self):
        with tempfile.TemporaryDirectory() as mount:
            image = mount + ".sparseimage"
            disk = {"image-path": image, "system-entities": [{"mount-point": mount}]}
            with (patch.dict(os.environ, DSB_MNT=mount, DSB_DMG=image),
                  patch.object(subprocess, "check_output", return_value=plistlib.dumps({"images": [disk]})),
                  patch.object(subprocess, "run") as command):
                macos_image.remount(mount)
                self.assertEqual([c.args[0][:2] for c in command.call_args_list],
                                 [["hdiutil", "detach"], ["hdiutil", "attach"]])
                self.assertTrue(all(c.kwargs["check"] for c in command.call_args_list))
                command.reset_mock()
                os.environ["DSB_DMG"] = image + ".other"
                with self.assertRaisesRegex(RuntimeError, "DSB_DMG"):
                    macos_image.remount(mount)
                command.assert_not_called()

    def test_partial_walk_cannot_confirm_allocation(self):
        with tempfile.TemporaryDirectory() as work, patch.object(os, "scandir", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                refwalk.walk(work, manifest=True, allocation_manifest=True)

    @unittest.skipUnless(hasattr(os.stat_result, "st_blocks"), "POSIX allocated blocks")
    def test_offsetting_block_changes_leave_the_original_manifest_intact(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            a, b = root / "a", root / "b"
            a.write_bytes(os.urandom(65536))
            with b.open("wb") as stream:
                stream.truncate(a.stat().st_size)
            original = refwalk.walk(root, manifest=True)
            ref = refwalk.walk(root, manifest=True, allocation_manifest=True)
            self.assertEqual(original, {k: v for k, v in ref.items() if k != "allocation_sha256"})
            a.rename(root / "swap")
            b.rename(a)
            (root / "swap").rename(b)
            self.assertEqual(original, refwalk.walk(root, manifest=True))
            with self.assertRaisesRegex(RuntimeError, "allocation_sha256"):
                macos_image.verify(root, ref, "tool")


class RunnerTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.events = []
        self.allocated = 143630336

    def benchmark(self, *args, platform="macos", image="test.sparseimage", drift=None, timeout_first=False):
        def build(name, root):
            self.events.append("build")
            return self.root

        def remount(path):
            self.events.append("remount")
            self.allocated = 141627392

        def walk(path, manifest, *, allocation_manifest=False):
            self.events.append("verify" if allocation_manifest else "walk")
            if self.events.count("verify") == drift:
                self.allocated -= 4096
            return dict.fromkeys(("alloc_du", "alloc_files_dedup", "alloc_nodedup",
                                  "alloc_files_nodedup"), self.allocated)

        def scan(argv, timeout):
            self.events.append(argv[1])
            if argv[1] == "first" and timeout_first:
                raise subprocess.TimeoutExpired(argv, timeout)
            return str(self.allocated), 0, 0, 0

        def timing(argv, runs, warmup, prepare, output):
            self.events.append((runs, warmup, prepare))
            return {"exit_codes": [0]}

        def resources(tool, path, ref):
            self.events.append("resource " + tool["id"])
            return {"reported_bytes": self.allocated}

        tools = [dict(id=name, name=name, homepage="", track="cli", status="active",
                      cmd=[sys.executable, name, "{path}"], metric="allocated", precision="exact",
                      parse="first_int") for name in ("first", "second")]
        argv = ["run.py", "--data-root", str(self.root), "--out", str(self.root),
                "--datasets", "node_modules", "--profile", "full", *args]
        with (patch.dict(os.environ, DSB_DMG=image), patch.object(sys, "argv", argv),
              patch.object(run, "PLAT", platform), patch.object(run, "for_platform", return_value=tools),
              patch.object(run, "runner_info", return_value={}), patch.object(run, "record_windows_allocation"),
              patch.object(tempfile, "mkdtemp", return_value=str(self.root)),
              patch.object(run, "build_dataset", side_effect=build),
              patch.object(macos_image, "remount", side_effect=remount), patch.object(refwalk, "walk", side_effect=walk),
              patch.object(run, "instrumented", side_effect=scan), patch.object(run, "hyperfine", side_effect=timing),
              patch.object(run, "resource_pass", side_effect=resources), patch("builtins.print")):
            run.main()
        filename = "resources.json" if "--resources-only" in args else "results.json"
        return json.loads((self.root / filename).read_text())

    def test_first_and_last_tool_share_settled_input_and_original_timing(self):
        result = self.benchmark()
        cold = "bash " + shlex.quote(str(ROOT / "bench" / "macos_remount.sh"))
        timings = [(10, 2, None), (5, 0, cold)]
        self.assertEqual(self.events, ["build", "remount", "verify", "remount", "verify",
                                       "first", *timings, "verify", "second", *timings, "verify",
                                       "resource first", "verify", "resource second", "verify"])
        self.assertEqual(result["datasets"]["node_modules"]["alloc_du"], 141627392)
        for row in result["results"]:
            self.assertEqual(row["reported_bytes"], 141627392)
            self.assertEqual(row["correctness"]["status"], "agrees")
            self.assertEqual(row["resources"]["reported_bytes"], 141627392)

    def test_drift_stops_before_next_tool_or_output(self):
        for walk, next_tool in [(2, "first"), (3, "second"), (4, "resource first"), (5, "resource second"), (6, None)]:
            with self.subTest(walk=walk):
                self.events.clear()
                with self.assertRaisesRegex(RuntimeError, "APFS input changed.*alloc_du"):
                    self.benchmark(drift=walk)
                self.assertNotIn(next_tool, self.events)
                self.assertFalse((self.root / "results.json").exists())

    def test_timeout_does_not_skip_the_input_check(self):
        with self.assertRaisesRegex(RuntimeError, "APFS input changed after first timeout"):
            self.benchmark(timeout_first=True, drift=3)
        self.assertNotIn("second", self.events)

    def test_resource_only_on_image(self):
        self.benchmark("--resources-only")
        self.assertEqual(self.events, ["build", "remount", "verify", "remount", "verify",
                                       "resource first", "verify", "resource second", "verify"])

    def test_no_remount_or_extra_walk_elsewhere(self):
        for platform, image in [("macos", ""), ("linux", "ignored"), ("windows", "ignored")]:
            with self.subTest(platform=platform):
                self.events.clear()
                self.benchmark("--resources-only", platform=platform, image=image)
                self.assertEqual(self.events, ["build", "walk", "resource first", "resource second"])
