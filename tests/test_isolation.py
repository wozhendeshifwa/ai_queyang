"""只使用临时假档，检查磁盘上可见的结果。"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from oni_ai import isolation


class IsolationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "lab"
        self.source = self.base / "export.sav"
        self.source.write_bytes(b"abc")

    def branch(self, **kw):
        return isolation.prepare_experiment(
            self.root, mode="branch", source=self.source, run_id="exp1", **kw
        )

    def test_branch_copies_start_identically_and_can_change_independently(self):
        run = self.branch()
        self.assertEqual(run["source_sha256"],
                         "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
        self.assertTrue(isolation.verify_experiment(run["manifest"])["ok"])
        control = Path(run["control_dir"]) / "snapshot.sav"
        variant = Path(run["variant_dir"]) / "snapshot.sav"
        self.assertEqual(control.read_bytes(), b"abc")
        self.assertEqual(variant.read_bytes(), b"abc")
        variant.write_bytes(b"other")
        self.assertEqual(control.read_bytes(), b"abc")
        control.write_bytes(b"control")
        self.assertEqual(variant.read_bytes(), b"other")
        self.assertEqual(self.source.read_bytes(), b"abc")
        self.assertFalse(isolation.verify_experiment(run["manifest"])["ok"])

    def test_sandbox_is_an_empty_pair_and_does_not_consume_a_snapshot(self):
        run = isolation.prepare_experiment(self.root, mode="sandbox", run_id="blank")
        self.assertEqual(run["source_sha256"], "")
        for key in ("control_dir", "variant_dir"):
            self.assertEqual(list(Path(run[key]).iterdir()), [])
        self.assertTrue(isolation.verify_experiment(run["manifest"])["ok"])
        (Path(run["variant_dir"]) / "extra").write_bytes(b"unknown")
        self.assertFalse(isolation.verify_experiment(run["manifest"])["ok"])
        for mode, source in [("sandbox", self.source), ("branch", None), ("other", None)]:
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                isolation.prepare_experiment(self.root, run_id="bad", mode=mode, source=source)
            self.assertFalse((self.root / "bad").exists())

    def test_bad_inputs_leave_no_directory_even_for_windows_aliases(self):
        for run_id in ("../escape", r"a\b", "c:relative", "x:stream",
                       ".hidden", "dup.", "dup ", "NUL", "com1", "S~1", "",
                       "Steam", "OneDrive", "KLEI"):
            with self.subTest(run_id=run_id), self.assertRaises(ValueError):
                isolation.prepare_experiment(self.root, mode="sandbox", run_id=run_id)
            self.assertFalse(self.root.exists())
        self.source.unlink()
        for data in (None, b""):
            if data is not None:
                self.source.write_bytes(data)
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.branch()
            self.assertFalse(self.root.exists())

    def test_explicit_and_known_player_locations_are_rejected_before_writing(self):
        protected = self.base / "protected"
        protected.mkdir()
        original = protected / "export.sav"
        original.write_bytes(b"keep")
        for root, source in (
            (protected / "lab", self.source), (self.base / "PROTECTED" / "lab", self.source),
            (self.base / "other" / ".." / "protected" / "lab", self.source),
            (self.root, original), (self.base, self.source),
            (self.base / "save_files" / "lab", self.source),
            (self.base / "OneDrive - Office" / "lab", self.source),
            (self.base / "Steam" / "lab", self.source),
        ):
            with self.subTest(root=root, source=source), self.assertRaises(ValueError):
                isolation.prepare_experiment(root, mode="branch", source=source,
                                             run_id="exp1", protected=[protected])
        self.assertEqual(list(protected.iterdir()), [original])
        self.assertEqual(original.read_bytes(), b"keep")
        self.assertFalse(self.root.exists())

    def test_junction_or_symlink_ancestor_cannot_redirect_a_new_run(self):
        target = self.base / "protected"
        target.mkdir()
        link = self.base / "redirect"
        if os.name == "nt":
            import _winapi
            try:
                _winapi.CreateJunction(str(target), str(link))
            except PermissionError:
                self.skipTest("fixture requires permission to create a temporary junction")
        else:
            link.symlink_to(target, target_is_directory=True)
        self.root = link / "lab"
        with self.assertRaises(ValueError):
            self.branch(protected=[target])
        self.assertEqual(list(target.iterdir()), [])
        self.root = self.base / "workspace"
        with self.assertRaises(ValueError):
            self.branch(protected=[link])
        self.assertFalse(self.root.exists())

    def test_source_with_any_hard_link_is_refused(self):
        original = self.base / "important.sav"
        try:
            original.hardlink_to(self.source)
        except PermissionError:
            self.skipTest("fixture requires permission to create a temporary hard link")
        with self.assertRaises(ValueError):
            self.branch(protected=[original])
        self.assertEqual(original.read_bytes(), b"abc")
        self.assertFalse(self.root.exists())

    def test_existing_unowned_and_interrupted_targets_are_preserved(self):
        foreign = self.base / "foreign"
        foreign.mkdir()
        note = foreign / "note"
        note.write_bytes(b"keep")
        with self.assertRaises(ValueError):
            isolation.prepare_experiment(foreign, mode="sandbox", run_id="exp1")
        self.assertEqual(list(foreign.iterdir()), [note])
        self.assertEqual(note.read_bytes(), b"keep")

        child = subprocess.run(
            [sys.executable, "-B", "-c", """
import os, sys
from pathlib import Path
from oni_ai.isolation import prepare_experiment
def interrupt(event, args):
    if event == 'os.mkdir' and Path(args[0]).name == 'variant':
        os._exit(79)
sys.addaudithook(interrupt)
prepare_experiment(sys.argv[1], mode='branch', run_id='exp1', source=sys.argv[2])
""", str(self.root), str(self.source)], timeout=15, check=False,
        )
        self.assertEqual(child.returncode, 79)
        incomplete = self.root / "exp1"
        half = incomplete / "control" / "snapshot.sav"
        self.assertFalse(isolation.verify_experiment(incomplete / "manifest.json")["ok"])
        self.assertEqual(half.read_bytes(), b"abc")
        half.write_bytes(b"do not replace")
        with self.assertRaises(ValueError):
            self.branch()
        fresh = isolation.prepare_experiment(self.root, mode="branch", run_id="exp2",
                                              source=self.source)
        with self.assertRaises(ValueError):
            isolation.prepare_experiment(self.root, mode="sandbox", run_id="EXP2")
        self.assertTrue(isolation.verify_experiment(fresh["manifest"])["ok"])
        self.assertEqual(half.read_bytes(), b"do not replace")
        self.assertEqual(self.source.read_bytes(), b"abc")

    def test_change_during_copy_is_detected_even_when_length_is_unchanged(self):
        child = subprocess.run(
            [sys.executable, "-B", "-c", """
import os, sys
from pathlib import Path
from oni_ai.isolation import prepare_experiment
source = Path(sys.argv[2])
def change(event, args):
    if event == 'os.mkdir' and Path(args[0]).name == 'variant':
        source.write_bytes(b'xyz')
sys.addaudithook(change)
try:
    prepare_experiment(sys.argv[1], mode='branch', run_id='exp1', source=source)
except ValueError as exc:
    print(exc)
""", str(self.root), str(self.source)], timeout=15, check=True, capture_output=True,
        )
        self.assertIn(b"source_changed", child.stdout)
        self.assertEqual(self.source.read_bytes(), b"xyz")
        self.assertFalse((self.root / "exp1" / "manifest.json").exists())

    def test_verify_refuses_incomplete_redirected_or_forged_records(self):
        run = self.branch()
        manifest = Path(run["manifest"])
        raw = manifest.read_bytes()
        record = json.loads(raw)
        self.assertNotIn(str(self.base), json.dumps(record))
        self.assertEqual(record["files"], ["control/snapshot.sav", "variant/snapshot.sav"])
        for bad in (b"{}", b"[", b"[]", b"null", b'{"ok":true}',
                    json.dumps({**record, "native_ok": True}).encode(),
                    json.dumps({**record, "run_id": "elsewhere"}).encode(),
                    json.dumps({**record, "files": ["../export.sav"]}).encode()):
            with self.subTest(bad=bad):
                manifest.write_bytes(bad)
                self.assertFalse(isolation.verify_experiment(manifest)["ok"])
        manifest.write_bytes(raw)
        self.assertTrue(isolation.verify_experiment(manifest, source=self.source)["ok"])
        self.source.write_bytes(b"new")
        self.assertFalse(isolation.verify_experiment(manifest, source=self.source)["ok"])
        variant = Path(run["variant_dir"]) / "snapshot.sav"
        variant.unlink()
        self.assertFalse(isolation.verify_experiment(manifest)["ok"])

    def test_verify_requires_two_separate_files_even_for_identical_payloads(self):
        run = self.branch()
        manifest = Path(run["manifest"])
        variant = Path(run["variant_dir"]) / "snapshot.sav"
        variant.unlink()
        try:
            variant.hardlink_to(Path(run["control_dir"]) / "snapshot.sav")
        except PermissionError:
            self.skipTest("fixture requires permission to create a temporary hard link")
        self.assertFalse(isolation.verify_experiment(manifest)["ok"])

    def test_protected_fingerprints_cover_rotation_preferences_and_resume_without_path_leaks(self):
        profile = self.base / "private-player-name"
        autos = profile / "save_files" / "auto_save"
        autos.mkdir(parents=True)
        old = autos / "old.sav"
        old.write_bytes(b"old")
        preferences = profile / "kplayerprefs.yaml"
        preferences.write_bytes(b"private-setting")
        resume = self.base / "resume"
        resume.write_bytes(b"old.sav")
        scope = [profile, resume]
        before = isolation.fingerprint_protected(scope)
        self.assertEqual(before["files"], 3)
        self.assertEqual(before["directories"], 3)
        for private in (profile.name, old.name, "private-setting", str(self.base)):
            self.assertNotIn(private, json.dumps(before))
        self.branch(protected=scope)
        self.assertTrue(isolation.compare_protected(before, list(reversed(scope)))["ok"])
        for target in (preferences, resume):
            current = isolation.fingerprint_protected(scope)
            target.write_bytes(b"modified")
            self.assertFalse(isolation.compare_protected(current, scope)["ok"])
        current = isolation.fingerprint_protected(scope)
        old.rename(autos / "next.sav")
        self.assertFalse(isolation.compare_protected(current, scope)["ok"])
        current = isolation.fingerprint_protected(scope)
        (profile / "empty").mkdir()
        self.assertFalse(isolation.compare_protected(current, scope)["ok"])
        resume.unlink()
        self.assertFalse(isolation.compare_protected(before, scope)["ok"])
        with self.assertRaises(ValueError):
            isolation.fingerprint_protected([])

    def test_native_preflight_distinguishes_file_facts_from_host_authority(self):
        protected = self.base / "reference"
        protected.mkdir()
        (protected / "snapshot.sav").write_bytes(b"untouched")
        before = isolation.fingerprint_protected([protected])
        run = self.branch(protected=[protected])
        manifest = run["manifest"]
        missing = isolation.native_preflight(manifest)
        self.assertFalse(missing["ok"])
        self.assertFalse(missing["can_launch"])
        for claim in (True, {"offline": True, "isolated": True, "renamed": True}):
            unproved = isolation.native_preflight(manifest, protected=[protected], before=claim)
            self.assertFalse(unproved["ok"])
            self.assertFalse(unproved["can_launch"])
        facts = isolation.native_preflight(manifest, protected=[protected], before=before,
                                           source=self.source)
        self.assertTrue(facts["ok"], facts)
        self.assertFalse(facts["can_launch"])
        self.assertIn("host_mounts", facts["requires_host_checks"])
        self.assertIn("cloud_sync", facts["requires_host_checks"])
        self.assertEqual(facts["scope"]["after"], before)
        self.assertEqual(facts["experiment"]["source_sha256"], run["source_sha256"])
        self.assertFalse(isolation.native_preflight(
            manifest, protected=[self.root], before=isolation.fingerprint_protected(self.root)
        )["ok"])
        (protected / "new.sav").write_bytes(b"updated")
        changed = isolation.native_preflight(manifest, protected=[protected], before=before)
        self.assertFalse(changed["ok"])
        self.assertEqual(changed["reason"], "protected_state_changed")

    @unittest.skipUnless(os.name == "nt", "Windows junction race")
    def test_windows_run_directory_cannot_be_swapped_after_its_initial_check(self):
        target = self.base / "protected"
        target.mkdir()
        child = subprocess.run(
            [sys.executable, "-B", "-c", """
import _winapi, sys
from pathlib import Path
from oni_ai.isolation import prepare_experiment
root, source, target = map(Path, sys.argv[1:])
def try_redirect(event, args):
    if event == 'os.mkdir' and Path(args[0]).name == 'control':
        print('attempted')
        run = root / 'exp1'
        try:
            run.rename(root / 'moved')
            _winapi.CreateJunction(str(target), str(run))
        except OSError:
            pass
sys.addaudithook(try_redirect)
try:
    prepare_experiment(root, mode='branch', run_id='exp1', source=source, protected=[target])
except (ValueError, OSError):
    pass
""", str(self.root), str(self.source), str(target)], timeout=15, check=True, capture_output=True,
        )
        self.assertIn(b"attempted", child.stdout)
        self.assertEqual(list(target.iterdir()), [])
        self.assertFalse((self.root / "moved").exists())

    @unittest.skipUnless(os.name == "nt", "Windows share modes")
    def test_a_save_still_open_for_writing_is_not_a_completed_snapshot(self):
        with self.source.open("ab"):
            with self.assertRaises(ValueError):
                self.branch()
        self.assertFalse(self.root.exists())
        self.assertEqual(self.source.read_bytes(), b"abc")

    @unittest.skipUnless(os.name == "nt", "Windows short names")
    def test_real_short_name_does_not_bypass_the_protected_scope(self):
        import ctypes
        directory = self.base / "long folder for protection"
        directory.mkdir()
        short = ctypes.create_unicode_buffer(32768)
        length = ctypes.windll.kernel32.GetShortPathNameW(str(directory), short, len(short))
        if not length or Path(short.value).name == directory.name:
            self.skipTest("volume does not provide short names")
        self.root = Path(short.value) / "lab"
        with self.assertRaises(ValueError):
            self.branch(protected=[directory])
        self.assertEqual(list(directory.iterdir()), [])
