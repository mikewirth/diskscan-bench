"""Regression tests for hosted image changes and same-day workflow runs."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "bench"), str(ROOT / "site")]
import archive_results
import build


class HistoryTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.results = self.root / "results"
        self.old = "gh-macos-14-arm64"
        self.new = "gh-macos-26-arm64"

    def store(self, label, hour, run_id, profile="full", tool="du", attempt="1"):
        record = dict(profile=profile, generated_utc=f"2026-12-28T{hour:02d}:00:00+00:00",
                      runner=dict(platform="macos", label=label, github_run=run_id),
                      tools={tool: dict(name=tool, track="cli")}, datasets={"tiny": {}},
                      results=[dict(tool=tool, dataset="tiny", warm={"median_s": 1.0})])
        source = self.root / "_artifacts" / f"results-{label}" / "results.json"
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text(json.dumps(record))
        return archive_results.archive(source, self.results, run_id, attempt)

    def site(self):
        with patch.object(build, "ROOT", str(self.root)):
            return build.Site()

    def test_latest_full_across_labels_and_catalog(self):
        self.store(self.old, 10, "101", tool="dust")
        self.store(self.new, 11, "102")
        self.store(self.old, 12, "103", profile="smoke", tool="dust")
        site = self.site()
        self.assertEqual(site.by_plat["macos"][0], self.new)
        self.assertEqual(site.rank["macos", "du"]["label"], self.new)
        self.assertEqual(site.cat_by_tool["du"]["status"]["macos"]["state"], "bench")
        self.assertNotEqual(site.cat_by_tool["dust"]["status"]["macos"]["state"], "bench")
        self.assertIn(self.old, site.os_radios())
        self.assertEqual(len(site.runs), 3)
        self.assertEqual(site.latest[self.old]["runner"]["github_run"], "101")

    def test_smoke_fallback_until_full_is_available(self):
        self.store(self.new, 10, "201", "smoke")
        self.store(self.old, 11, "202", "smoke")
        self.assertEqual(self.site().by_plat["macos"][0], self.old)
        self.store(self.new, 9, "203")
        self.assertEqual(self.site().by_plat["macos"][0], self.new)

    def test_same_day_history_and_latest(self):
        first = self.store(self.new, 11, "301")
        before = first.read_bytes()
        self.assertEqual(first, self.store(self.new, 11, "301"))
        later = self.store(self.new, 16, "302")
        self.assertEqual(first.read_bytes(), before)
        self.assertEqual(later, first.parent / "302-1" / "results.json")
        site = self.site()
        self.assertEqual(len(site.runs), 2)
        self.assertEqual(site.by_plat["macos"][1]["_path"], later.relative_to(self.root).as_posix())
        self.assertEqual(site.latest[self.new]["runner"]["github_run"], "302")
        with self.assertRaises(FileExistsError):
            self.store(self.new, 17, "302")

    def test_retried_platform_keeps_other_results_once(self):
        self.store(self.new, 11, "401")
        original = self.store(self.new, 15, "402")
        self.assertEqual(self.store(self.new, 15, "402", attempt="2"), original)
        updated = self.store(self.new, 16, "402", attempt="3")
        self.assertEqual(updated.parent.name, "402-3")
        self.assertEqual(self.store(self.new, 16, "402", attempt="4"), updated)
        self.assertEqual(len(self.site().runs), 3)

    def test_reject_foreign_artifact(self):
        self.store(self.old, 11, "501")
        source = next((self.root / "_artifacts").glob("*/results.json"))
        with self.assertRaises(ValueError):
            archive_results.archive(source, self.results, "502", "1")


if __name__ == "__main__":
    unittest.main()
