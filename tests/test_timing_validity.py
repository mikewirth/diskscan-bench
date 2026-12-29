"""Failed trials are never speed measurements, even in old result files."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "bench"), str(ROOT / "site")]
import build
from tools import mark_failed_timings


class TimingValidityTests(unittest.TestCase):
    def test_abort_after_failed_reference_is_invalid(self):
        for code in (-6, 0):
            with self.subTest(code=code):
                row = dict(exit_code=code, warm=dict(exit_codes=[134], median_s=0.1),
                           cold=dict(exit_codes=[0, 134], median_s=0.2))
                mark_failed_timings(row, [0])
                self.assertFalse(build.valid(row["warm"]))
                self.assertFalse(build.valid(row["cold"]))

    def test_accepted_exits_and_prior_harness_failures(self):
        row = dict(warm=dict(exit_codes=[0, 3], median_s=1),
                   cold=dict(exit_codes=[134], median_s=2, invalid="missing completion"))
        mark_failed_timings(row, [0, 3])
        self.assertTrue(build.valid(row["warm"]))
        self.assertEqual(row["cold"]["invalid"], "missing completion")
        mark_failed_timings(dict(warm=dict(error="timeout"), cold=None), [0])

    def test_archive_replay_keeps_raw_data_and_uses_recorded_policy(self):
        with tempfile.TemporaryDirectory() as work, patch.object(build, "ROOT", work):
            folder = Path(work) / "results" / "2026-12-29" / "gh-macos-26-arm64"
            folder.mkdir(parents=True)
            raw = folder / "results.json"
            record = dict(profile="full", generated_utc="2026-12-29T00:00:00Z",
                          runner=dict(platform="macos"), datasets={"deep": {}},
                          cache_modes=dict(warm=True, cold=True),
                          tools={"du": {}, "example": dict(ok_exit=[0, 8]), "nulldisk": {}},
                          results=[
                              dict(tool="du", dataset="deep", warm=dict(median_s=2), cold=dict(median_s=4)),
                              dict(tool="example", dataset="deep", exit_code=-6,
                                   warm=dict(median_s=0.001, exit_codes=[134]),
                                   cold=dict(median_s=2, exit_codes=[8])),
                              dict(tool="nulldisk", dataset="deep", warm=dict(median_s=2, exit_codes=[3])),
                          ])
            encoded = json.dumps(record)
            raw.write_text(encoded)
            runs, _ = build.load()
            table = {row["tool"]: row for row in build.scores(runs[0], "cli")[0]}
            self.assertEqual(table["example"]["score"], 2.0)
            self.assertEqual(table["example"]["n"], 1)
            self.assertIsNone(table["example"]["warm"])
            self.assertEqual(table["nulldisk"]["n"], 1)
            self.assertEqual(raw.read_text(), encoded)
