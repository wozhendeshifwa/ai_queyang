"""Temporary filesystem acceptance for the disposable colony observer."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from oni_ai.rotation import watch


class RotationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.profile = self.root / "Klei/OxygenNotIncluded"
        self.save = self.profile / "save_files/私有测试档/起点.sav"
        self.save.parent.mkdir(parents=True)
        self.save.write_bytes(b"abc")
        self.autos = self.save.parent / "auto_save"
        self.log = self.root / "timeline.jsonl"

    def cli(self, *args, save=None, log=None):
        return subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-m", "oni_ai.rotation",
             "--save", str(save or self.save), "--log", str(log or self.log), *args],
            capture_output=True, encoding="utf8", timeout=10,
        )

    def timeline(self):
        return [json.loads(line) for line in self.log.read_text("utf8").splitlines()]

    def test_stable_baseline_and_repeat_are_not_new_saves(self):
        result = self.cli("--samples", "2", "--interval", "0.1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("私有测试档", result.stdout)
        first, second = self.timeline()
        self.assertEqual(first["status"], "baseline")
        self.assertEqual(first["files"]["main"]["sha256"],
                         "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
        self.assertEqual(first["files"]["main"]["bytes"], 3)
        self.assertEqual(second["status"], "unchanged")
        self.assertGreater(second["time_ns"], first["time_ns"])
        self.assertEqual(self.save.read_bytes(), b"abc")

    def test_rewrites_additions_and_turnover_after_the_initial_baseline(self):
        self.autos.mkdir()
        old = self.autos / "Day 1.sav"
        old.write_bytes(b"old")
        (self.autos / "Day 1.png").write_bytes(b"png")
        other = self.profile / "save_files/unrelated.sav"
        other.write_bytes(b"other")
        rows = watch(self.save, self.log, samples=4, interval=0.01)
        self.addCleanup(rows.close)
        first = next(rows)
        self.assertEqual(len(first["files"]), 2)
        self.assertNotIn("added", first)
        stamp = self.save.stat().st_mtime_ns
        self.save.write_bytes(b"xyz")
        os.utime(self.save, ns=(stamp, stamp))
        second = next(rows)
        self.assertEqual(second["rewritten"], ["main"])
        (self.autos / "Day 2.sav").write_bytes(b"two")
        third = next(rows)
        self.assertEqual(third["added"], ["auto_save/Day 2.sav"])
        self.assertFalse(third["turnover"])
        old.unlink()
        (self.autos / "Day 3.sav").write_bytes(b"three")
        fourth = next(rows)
        self.assertTrue(fourth["turnover"])
        self.assertEqual(fourth["removed"], ["auto_save/Day 1.sav"])
        self.assertEqual(fourth["added"], ["auto_save/Day 3.sav"])
        self.assertEqual(other.read_bytes(), b"other")

    def test_restart_persists_history_and_marks_the_gap_even_if_files_look_rotated(self):
        self.autos.mkdir()
        old = self.autos / "first.sav"
        old.write_bytes(b"first")
        self.assertEqual(self.cli().returncode, 0)
        initial = self.log.read_bytes()
        old.unlink()
        (self.autos / "next.sav").write_bytes(b"next")
        result = self.cli("--samples", "2", "--interval", "0.01")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertTrue(self.log.read_bytes().startswith(initial))
        first, resumed, again = self.timeline()
        self.assertNotEqual(first["run"], resumed["run"])
        self.assertEqual(resumed["gap"], "restart")
        self.assertEqual(resumed["status"], "baseline")
        self.assertIn("auto_save/next.sav", resumed["files"])
        self.assertFalse(resumed.get("turnover"))
        self.assertEqual(again["status"], "unchanged")

    def test_unreadable_sample_breaks_continuity_until_next_stable_baseline(self):
        self.autos.mkdir()
        old = self.autos / "first.sav"
        old.write_bytes(b"old")
        rows = watch(self.save, self.log, samples=4, interval=0.01)
        self.addCleanup(rows.close)
        next(rows)
        old.unlink()
        new = self.autos / "next.sav"
        new.touch()
        gap = next(rows)
        self.assertEqual(gap["status"], "gap")
        self.assertNotIn("files", gap)
        new.write_bytes(b"complete")
        resumed = next(rows)
        self.assertEqual(resumed["status"], "baseline")
        self.assertFalse(resumed.get("turnover"))
        self.assertEqual(next(rows)["status"], "unchanged")
        self.assertEqual(len(self.timeline()), 4)

    def test_out_of_scope_paths_are_refused_without_creating_evidence(self):
        for path in ("cloud_save_files/1/base.sav", "save_files/cloud_save_files/base.sav",
                     "save_files/test/auto_save/day.sav", "save_files/test/extra.png"):
            with self.subTest(path=path):
                target = self.profile / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"other")
                result = self.cli(save=target)
                self.assertEqual(result.returncode, 2)
                self.assertFalse(self.log.exists())
                self.assertNotIn(path, result.stdout + result.stderr)
        for directory in (self.profile, self.save.parent, self.profile / "cloud_save_files"):
            location = directory / "bad.jsonl"
            self.assertEqual(self.cli(log=location).returncode, 2)
            self.assertFalse(location.exists())

    def test_invalid_history_and_concurrent_writer_leave_existing_log_untouched(self):
        rows = watch(self.save, self.log)
        next(rows)
        try:
            initial = self.log.read_bytes()
            self.assertEqual(self.cli().returncode, 2)
        finally:
            rows.close()
        other = self.profile / "save_files/other/other.sav"
        other.parent.mkdir()
        other.write_bytes(b"abc")
        self.assertEqual(self.cli(save=other).returncode, 2)
        self.assertEqual(self.log.read_bytes(), initial)
        broken = initial + b'{"target":'
        self.log.write_bytes(broken)
        self.assertEqual(self.cli().returncode, 2)
        self.assertEqual(self.log.read_bytes(), broken)

    def test_invalid_hard_links_are_refused(self):
        self.autos.mkdir()
        disguised = self.autos / "link.sav"
        try:
            disguised.hardlink_to(self.save)
        except PermissionError:
            self.skipTest("fixture requires permission to create a temporary hard link")
        self.assertEqual(self.cli().returncode, 2)
        self.assertFalse(self.log.exists())

    def test_invalid_disguised_directories_are_refused(self):
        folder = self.save.parent / "folder.sav"
        folder.mkdir()
        self.assertEqual(self.cli(save=folder).returncode, 2)
        self.assertFalse(self.log.exists())

    def test_invalid_replaced_colony_directory_cannot_inherit_a_timeline(self):
        self.assertEqual(self.cli().returncode, 0)
        initial = self.log.read_bytes()
        self.save.parent.rename(self.save.parent.with_name("moved"))
        self.save.parent.mkdir()
        self.save.write_bytes(b"abc")
        self.assertEqual(self.cli().returncode, 2)
        self.assertEqual(self.log.read_bytes(), initial)

    def test_replaced_autos_directory_is_a_gap_even_when_two_files_appear_swapped(self):
        self.autos.mkdir()
        (self.autos / "first.sav").write_bytes(b"old")
        rows = watch(self.save, self.log, samples=2, interval=0.01)
        self.addCleanup(rows.close)
        next(rows)
        self.autos.rename(self.autos.with_name("moved"))
        self.autos.mkdir()
        (self.autos / "second.sav").write_bytes(b"new")
        row = next(rows)
        self.assertEqual(row["gap"], "auto_directory_changed")
        self.assertFalse(row.get("turnover"))

    def test_renaming_an_auto_save_does_not_demonstrate_a_new_save(self):
        self.autos.mkdir()
        old = self.autos / "first.sav"
        old.write_bytes(b"same file")
        rows = watch(self.save, self.log, samples=2, interval=0.01)
        self.addCleanup(rows.close)
        next(rows)
        old.rename(self.autos / "renamed.sav")
        row = next(rows)
        self.assertEqual(row["added"], ["auto_save/renamed.sav"])
        self.assertEqual(row["removed"], ["auto_save/first.sav"])
        self.assertFalse(row["turnover"])
