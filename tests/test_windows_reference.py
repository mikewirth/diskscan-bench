"""Allocated file data complements the existing Windows logical-size check."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "bench"), str(ROOT / "site")]
import build
import run


class WindowsReferenceTests(unittest.TestCase):
    def test_secondary_reference_keeps_verdict_and_logical_bytes(self):
        ref = dict.fromkeys(("logical_dedup", "logical", "logical_with_dirs", "logical_with_dirs_dedup"), 1234)
        tool = dict(metric="allocated", precision="exact")
        before = run.judge(tool, 4096, ref)
        with patch.object(run, "PLAT", "windows"), patch.object(run.resources, "windows_allocation", object()), \
                patch.object(run.resources, "allocated", return_value=4096) as measure:
            run.record_windows_allocation("fixture", ref)
            measure.assert_called_once_with("fixture")
        self.assertEqual(ref["windows_allocated_files"], 4096)
        self.assertEqual(run.judge(tool, 4096, ref), before)
        self.assertEqual(before["status"], "disagrees")

    def test_zero_and_unavailable_are_distinct(self):
        with patch.object(run, "PLAT", "windows"), patch.object(run.resources, "windows_allocation", object()), \
                patch.object(run.resources, "allocated", side_effect=[0, PermissionError()]):
            zero, denied = {}, {}
            run.record_windows_allocation("resident", zero)
            run.record_windows_allocation("denied", denied)
        self.assertEqual(zero["windows_allocated_files"], 0)
        self.assertNotIn("windows_allocated_files", denied)

    def test_directory_size_is_added_only_once(self):
        ref = dict(windows_allocated_files=4096, logical=57, logical_dedup=19,
                   logical_with_dirs=1081, logical_with_dirs_dedup=1043)
        self.assertEqual(build.windows_files_and_dirs(ref), 5120)
        ref["windows_allocated_files"] = 0
        self.assertEqual(build.windows_files_and_dirs(ref), 1024)
        ref["logical_with_dirs_dedup"] = 19
        self.assertEqual(build.windows_files_and_dirs(ref), 0)
        ref.pop("logical_with_dirs_dedup")
        self.assertIsNone(build.windows_files_and_dirs(ref))
        ref["logical_with_dirs_dedup"] = 0
        self.assertIsNone(build.windows_files_and_dirs(ref))

    def test_old_runs_still_render_and_scores_do_not_change(self):
        site = build.Site()
        run_data = site.by_plat["windows"][1]
        scores = build.scores(run_data, "cli")
        with patch.object(site, "write") as write:
            for d in run_data["datasets"].values():
                d.pop("windows_allocated_files", None)
            site.tool_pages()
            self.assertFalse(any("Diff vs logical" in call.args[1] for call in write.call_args_list))
            write.reset_mock()
            for d in run_data["datasets"].values():
                d["windows_allocated_files"] = 0
            site.tool_pages()
            self.assertTrue(any("Diff vs logical" in call.args[1] and "Files + dirs" in call.args[1]
                                and '<td title="0 bytes">0 B</td>' in call.args[1]
                                for call in write.call_args_list))
            self.assertEqual(build.scores(run_data, "cli"), scores)
