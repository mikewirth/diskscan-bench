import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "bench"), str(ROOT / "site")]
import build
import resources
import run


def measure(script, parse=lambda stdout, out: int(stdout), **tool):
    return resources.measure({"id": "test", "track": "cli", **tool},
                             lambda out: [sys.executable, "-c", script, out], parse)


class ResourceTests(unittest.TestCase):
    def test_sysinternals_redirected_csv_with_unicode_and_commas(self):
        csv = ('Path,CurrentFileCount,CurrentFileSize,FileCount,DirectoryCount,DirectorySize,DirectorySizeOnDisk\r\n'
               '"C:\\資料,folder",1,100,2,4,12345,16384\r\n')
        for encoding in ("utf-16-le", "utf-16", "utf-8", "utf-8-sig"):
            with self.subTest(encoding=encoding):
                out = resources.decode_stdout(csv.encode(encoding))
                self.assertEqual(out, csv)
                self.assertEqual(run.parse_total({"parse": "sysinternals_csv"}, out, "", ""), 12345)

    @unittest.skipUnless(hasattr(os.stat_result, "st_blocks"), "POSIX allocated blocks")
    def test_sparse_hard_links_and_symlinks(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            data = root / "data"
            data.write_bytes(b"x" * 4096)
            with data.open("ab") as f:
                f.truncate(1 << 26)
            os.link(data, root / "link")
            (root / "loop").symlink_to(root)
            self.assertEqual(resources.allocated(root), data.stat().st_blocks * 512)
            self.assertLess(resources.allocated(root), data.stat().st_size)

    def test_tree_sum_and_gui_wrapper_exclusion(self):
        root, child, grandchild = Mock(), Mock(), Mock()
        for p, n in zip((root, child, grandchild), (3, 5, 7)):
            p.memory_info.return_value.rss = n
        root.children.return_value = [child]
        child.name.return_value = "scanner"
        child.ppid.return_value = root.pid
        with patch.object(resources, "descendants", side_effect=lambda p: [child, grandchild] if p is root else [grandchild]):
            self.assertEqual(resources.tree_rss(root), 15)
            self.assertEqual(resources.tree_rss(root, "scanner"), 12)
            self.assertIsNone(resources.tree_rss(root, "unrelated"))

    def test_bad_harness_output_has_no_memory_fallback(self):
        for stdout in ("", "noise", "[]", '{"error":"failed","peak_rss_bytes":42}'):
            self.assertIsNone(run.harness_report(stdout).get("peak_rss_bytes"))
        self.assertEqual(run.harness_report('{"peak_rss_bytes":7}')["peak_rss_bytes"], 7)
        times = run.harness_timing({"peak_rss_median_bytes": 99}, [], 1, 0)
        self.assertIsNone(times["peak_rss_median_bytes"])

    @unittest.skipUnless(resources.psutil, "psutil required")
    def test_child_process_and_large_stdout(self):
        result = measure("""
import subprocess, sys
subprocess.run([sys.executable, "-c", "import time; data = b'x' * (32 << 20); time.sleep(.25)"], check=True)
print("x" * 500000)
""", lambda stdout, _: len(stdout.strip()), timing="harness", requires=resources.psutil.Process().name())
        self.assertEqual(result["reported_bytes"], 500000)
        self.assertGreater(result["peak_tree_rss_bytes"], 25 << 20)
        self.assertGreater(result["rss_samples"], 0)

    @unittest.skipUnless(os.name == "nt", "requires Windows FileStandardInfo")
    def test_windows_allocation_and_hard_links(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            first = root / "export-Δ"
            first.write_bytes(os.urandom(65537))
            # The NTFS smoke runner allocates whole clusters for this nonresident stream.
            allocated = resources.windows_allocation(str(first))
            self.assertGreater(allocated, first.stat().st_size)
            os.link(first, root / "alias")
            second = root / "journal"
            second.write_bytes(os.urandom(32769))
            self.assertEqual(resources.allocated(root), allocated + resources.windows_allocation(str(second)))
            first.unlink()
            with self.assertRaises(FileNotFoundError):
                resources.windows_allocation(str(first))

    def test_peak_retained_and_cleanup(self):
        paths = []
        def parse(stdout, out):
            paths.append(Path(out).parent)
            return int(Path(out).read_text())
        result = measure("""
import os, sys, time, tempfile
from pathlib import Path
assert os.environ.get("DSB_GUI_TIMES") is None
assert Path.home().resolve().parent == Path.cwd().resolve()
p = Path(tempfile.gettempdir()) / "journal"
p.write_bytes(os.urandom(1 << 20))
Path(sys.argv[1]).write_text("123")
Path("catalog").write_bytes(os.urandom(65537))
time.sleep(.15)
p.unlink()
""", parse)
        self.assertEqual(result["reported_bytes"], 123)
        self.assertGreater(result["retained_disk_bytes"], 0)
        self.assertGreater(result["peak_disk_bytes"], result["retained_disk_bytes"])
        self.assertFalse(paths[0].exists())

    def test_missing_support_is_not_zero(self):
        with (patch.object(resources, "psutil", None), patch.object(resources, "windows_allocation", None),
              patch.object(resources.os, "stat_result", object)):
            result = measure('import time; time.sleep(.05); print(123)')
        for k in ("peak_tree_rss_bytes", "peak_disk_bytes", "retained_disk_bytes"):
            self.assertIsNone(result[k])
        self.assertIn("rss_unavailable", result)
        self.assertIn("disk_unavailable", result)

    def test_locked_file_invalidates_peak_but_retained_is_retried(self):
        with patch.object(resources, "allocated", side_effect=[PermissionError(), 4096]):
            result = measure('import time; time.sleep(.15); print(123)')
        self.assertIsNone(result["peak_disk_bytes"])
        self.assertEqual(result["retained_disk_bytes"], 4096)
        self.assertIn("disk_unavailable", result)

    def test_failure_does_not_replace_timing(self):
        self.assertIn("error", measure("raise SystemExit(4)"))
        self.assertIn("error", measure("print(1)", lambda *_: "parse error"))
        with patch.object(resources, "observe", side_effect=subprocess.TimeoutExpired("test", 0.1)):
            self.assertIn("error", measure("print(1)"))

    def test_indexed_requires_catalog_and_complete_result(self):
        self.assertIn("error", measure("print(123)", id="nulldisk-indexed"))
        tool = {"parse": "indexed_ndjson"}
        def parse(event):
            return run.parse_total(tool, '{}\n' + json.dumps(event), "", "")
        self.assertEqual(parse({"type": "complete", "tree": {"size": 42}}), 42)
        self.assertNotIsInstance(parse({"type": "snapshot", "tree": {"size": 42}}), int)
        self.assertNotIsInstance(parse({"type": "complete", "tree": {"size": 42, "isIncomplete": True}}), int)

    def test_historical_rss_never_used_for_tree(self):
        site = build.Site.__new__(build.Site)
        site.by_plat = {"macos": ("test", {"results": [{"peak_rss_bytes": 1000}]})}
        with patch.object(build.glob, "glob", return_value=[]), patch.object(site, "write") as write:
            site.resources()
        self.assertIn("No process-tree", write.call_args.args[1])
        self.assertNotIn("1000 B", write.call_args.args[1])

    def test_single_startup_sample_and_same_day_runner_label(self):
        site = build.Site.__new__(build.Site)
        run = dict(_path="results/2026-12-28/gh-arm64/123-1/results.json", generated_utc="2026-12-28",
                   runner={"os": "macOS"}, tools={"du": {"name": "du", "track": "cli"}},
                   datasets={"small": {"files": 1000, "dirs": 1}},
                   results=[dict(tool="du", dataset="small", peak_rss_bytes=7000000,
                                 resources=dict(rss_samples=1, disk_samples=2, peak_tree_rss_bytes=131072))])
        site.by_plat = {"macos": ("gh-arm64", run)}
        with patch.object(build.glob, "glob", return_value=[]), patch.object(site, "write") as write:
            site.resources()
        page = write.call_args.args[1]
        self.assertIn("<h2>gh-arm64 ", page)
        self.assertIn(build.fmt_b(7000000), page)
        self.assertIn("Only one live measurement", page)
        self.assertNotIn(build.fmt_b(131072), page)

    def test_standalone_results_never_enter_scores(self):
        runs, _ = build.load()
        self.assertTrue(all(r["_path"].endswith("results.json") for r in runs))
        self.assertFalse(any(x["tool"] == "nulldisk-indexed" for r in runs for x in r["results"]))
        site = build.Site()
        with patch.object(site, "write") as write:
            site.resources()
        page = write.call_args.args[1]
        self.assertIn("NullDisk indexed Mac helper", page)
        self.assertIn("NullDisk CLI", page)
        self.assertIn("0 B", page)
        self.assertIn("resource run exited -6", page)
        self.assertIn("disagrees", page)


if __name__ == "__main__":
    unittest.main()
