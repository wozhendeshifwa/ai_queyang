"""Only synthetic profiles. No game process or real player directory."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from oni_ai.local_session import prepare, restore


class LocalSession(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.profile = root / "profile"
        self.game = root / "game"
        self.build = root / "build"
        self.mods = self.profile / "mods"
        self.local = self.mods / "Local"
        self.local.mkdir(parents=True)
        self.config = self.mods / "mods.json"
        self.original = json.dumps({
            "version": 1, "mod_load_in_progress": False,
            "mods": [{"label": {"distribution_platform": 1, "id": "123"},
                      "enabled": False, "enabledForDlc": ["EXPANSION1_ID"],
                      "staticID": "other"}],
        }).encode()
        self.config.write_bytes(self.original)
        self.prefs = self.profile / "kplayerprefs.yaml"
        self.prefs.write_bytes(b"strings:\n  SaveFilenameKey/: initial")
        self.game.mkdir()
        (self.game / "OxygenNotIncluded.exe").write_bytes(b"exe")
        managed = self.game / "OxygenNotIncluded_Data/Managed"
        managed.mkdir(parents=True)
        (managed / "Assembly-CSharp.dll").write_bytes(b"game")
        (self.profile / "save_files").mkdir()
        self.build.mkdir()
        self.dll = self.build / "OniBridge.dll"
        self.dll.write_bytes(b"ordinary")
        (self.build / "mod.yaml").write_text('title: "Oni AI local bridge"\nstaticID: OniAI.LocalBridge\n')
        (self.build / "mod_info.yaml").write_text("APIVersion: 2\nminimumSupportedBuild: 766861\n")
        # The Windows process/PE probe is the only external boundary.
        self.probe = self.enterContext(patch("subprocess.run"))
        self.probe.return_value.stdout = '{"pid":0,"build":766861}'
        self.enterContext(patch("tempfile.gettempdir", return_value=temp.name))

    def start(self, **updates):
        options = dict(profile=self.profile, game=self.game, build=self.build,
                       mode="ordinary", disposable=True, new=True)
        return prepare(**{**options, **updates})

    def test_windowed_lab_only_changes_backed_up_screen_preferences(self):
        self.dll.rename(self.build / "OniAiLab.dll")
        (self.build / "mod.yaml").write_text('title: "Oni AI disposable laboratory"\nstaticID: OniAI.DisposableLab\n')
        original = (b"ints:\r\n  FullScreen: 1\r\n  ResolutionWidth: 2560\r\n"
                    b"  ResolutionHeight: 1440\r\n  unrelated: 1\r\n")
        self.prefs.write_bytes(original)
        session = self.start(mode="lab", windowed=True)
        self.assertEqual((self.profile / ".oni-ai-session/kplayerprefs.yaml").read_bytes(), original)
        self.assertEqual(self.prefs.read_bytes(),
                         b"ints:\r\n  FullScreen: 0\r\n  ResolutionWidth: 1366\r\n"
                         b"  ResolutionHeight: 768\r\n  unrelated: 1\r\n")
        restore(self.profile, session["session"])
        self.assertEqual(self.prefs.read_bytes(), original)
        self.prefs.write_bytes(original + b"  FullScreen: 0\r\n")
        with self.assertRaisesRegex(ValueError, "ambiguous_display_preferences"):
            self.start(mode="lab", windowed=True)
        self.assertFalse((self.profile / ".oni-ai-session").exists())

    def test_local_session_keeps_backups_and_restores_previous_mods_after_exit(self):
        session = self.start()
        self.assertFalse(session["guest_verified"])
        self.assertFalse(session["cloud_verified"])
        config = json.loads(self.config.read_bytes())
        self.assertEqual([], config["mods"][0]["enabledForDlc"])
        # KMod.Local.Subscribe observed on 766861. Zero triggers a pending reinstall.
        self.assertEqual(1448576279, config["mods"][1]["label"]["version"])
        self.assertEqual(["", "EXPANSION1_ID"], config["mods"][1]["enabledForDlc"])
        self.assertEqual(b"ordinary", (self.local / "OniAiBridge/OniBridge.dll").read_bytes())
        self.assertTrue((self.profile.parent / ("oni-ai-" + session["session"])).is_dir())
        previous = self.prefs.read_bytes()
        self.prefs.write_bytes(b"game changed")
        keep = self.local / "unrelated"
        keep.write_bytes(b"kept")
        report = restore(self.profile, session["session"])
        self.assertEqual(self.original, self.config.read_bytes())
        self.assertEqual(previous, self.prefs.read_bytes())
        self.assertEqual(b"kept", keep.read_bytes())
        self.assertFalse((self.local / "OniAiBridge").exists())
        self.assertEqual("restored", report["reason"])
        archive = self.profile / (".oni-ai-restored-" + session["session"])
        self.assertEqual(self.original, (archive / "mods.json").read_bytes())
        self.assertEqual(b"game changed", (archive / "after-kplayerprefs.yaml").read_bytes())

    def test_refuses_to_replace_either_bridge_or_prepare_again(self):
        other = self.local / "OniAiLab"
        other.mkdir()
        with self.assertRaisesRegex(ValueError, "bridge_exists"):
            self.start()
        self.assertEqual(self.original, self.config.read_bytes())
        other.rmdir()
        session = self.start()
        with self.assertRaisesRegex(ValueError, "session_active"):
            self.start()
        with self.assertRaisesRegex(ValueError, "wrong_session"):
            restore(self.profile, "c" * 32)
        restore(self.profile, session["session"])

    def test_unknown_process_and_wrong_build_do_not_alter_any_profile_file(self):
        self.probe.return_value.stdout = '{"pid":42}'
        with self.assertRaisesRegex(ValueError, "game_running"):
            self.start()
        self.probe.return_value.stdout = '{"pid":0,"build":766861}'
        for update in ({"mode": "lab"}, {"new": False}, {"disposable": False}):
            with self.assertRaises(ValueError):
                self.start(**update)
        (self.build / "Unrelated.dll").write_bytes(b"extra")
        with self.assertRaisesRegex(ValueError, "wrong_build"):
            self.start()
        self.assertFalse((self.profile / ".oni-ai-session").exists())
        self.assertEqual(self.original, self.config.read_bytes())

    def test_restore_stops_if_modified_executable_or_damaged_backup(self):
        session = self.start()["session"]
        mod = self.local / "OniAiBridge/OniBridge.dll"
        mod.write_bytes(b"other")
        with self.assertRaisesRegex(ValueError, "changed_mod"):
            restore(self.profile, session)
        self.assertEqual(b"other", mod.read_bytes())
        mod.write_bytes(b"ordinary")
        backup = self.profile / ".oni-ai-session/mods.json"
        backup.write_bytes(b"damaged")
        with self.assertRaisesRegex(ValueError, "damaged_backup"):
            restore(self.profile, session)
        backup.write_bytes(self.original)
        restore(self.profile, session)

    def test_lab_uses_only_verified_paired_copy_and_same_source_lineage(self):
        from oni_ai.isolation import prepare_experiment
        source = self.profile.parent / "export.sav"
        source.write_bytes(b"completed")
        pair = prepare_experiment(self.profile.parent / "pair", run_id="a", mode="branch", source=source)
        self.dll.rename(self.build / "OniAiLab.dll")
        (self.build / "mod.yaml").write_text('title: "Oni AI disposable laboratory"\nstaticID: OniAI.DisposableLab\n')
        variant = Path(pair["variant_dir"]) / "snapshot.sav"
        def lab(path):
            return self.start(mode="lab", new=False, copy=path, lineage="f" * 32)
        with self.assertRaises(ValueError):
            lab(source)
        with self.assertRaises(ValueError):
            lab(self.profile / "cloud_save_files/123.sav")
        session = lab(variant)
        self.assertEqual("f" * 32, session["lineage"])
        self.assertEqual(316492735, json.loads(self.config.read_bytes())["mods"][-1]["label"]["version"])
        self.assertEqual(pair["source_sha256"], session["copy_sha256"])
        self.assertFalse((self.local / "OniAiBridge").exists())
        self.assertTrue((self.local / "OniAiLab/OniAiLab.dll").is_file())
        self.assertFalse((self.profile.parent / ("oni-ai-" + session["session"])).exists())
        restore(self.profile, session["session"])
        variant.write_bytes(b"overwritten")
        with self.assertRaises(ValueError):
            lab(variant)

    def test_running_check_requires_matching_process_and_fresh_local_file(self):
        from oni_ai.local_session import check
        import time
        old = self.profile / "save_files/old.sav"
        old.write_bytes(b"old")
        session = self.start()
        started = time.time_ns()
        fresh = self.profile / "save_files/new.sav"
        fresh.write_bytes(b"fresh")
        self.probe.return_value.stdout = json.dumps({"pid": 42, "build": 766861, "started_ns": started})
        def audit(path, pid=42):
            return check(self.profile, session["session"], game=self.game, pid=pid, save=path)
        with self.assertRaisesRegex(ValueError, "wrong_process"):
            audit(fresh, 41)
        with self.assertRaisesRegex(ValueError, "not_local_save"):
            audit(self.profile / "cloud_save_files/c.sav")
        with self.assertRaisesRegex(ValueError, "stale_save"):
            audit(old)
        result = audit(fresh)
        self.assertEqual("local_file_only", result["reason"])
        self.assertFalse(result["cloud_verified"])
        self.assertNotIn(str(self.profile), json.dumps(result))
        self.assertTrue(list((self.profile / ".oni-ai-session").glob("check-*.json")))
        active = json.loads(self.config.read_bytes())
        bridge = active["mods"][-1]
        bridge.update(status=3, reinstall_path=str(self.local / "OniAiBridge"))
        self.config.write_text(json.dumps(active))
        with self.assertRaisesRegex(ValueError, "unexpected_mod_config"):
            audit(fresh)
        with self.assertRaisesRegex(ValueError, "game_running"):
            restore(self.profile, session["session"])

    def test_same_bytes_at_a_different_directory_are_not_our_installation(self):
        import shutil
        session = self.start()["session"]
        mod = self.local / "OniAiBridge"
        moved = self.profile / "held"
        mod.rename(moved)
        shutil.copytree(moved, mod)
        with self.assertRaisesRegex(ValueError, "changed_mod"):
            restore(self.profile, session)
        self.assertTrue((mod / "OniBridge.dll").is_file())

    def test_save_root_must_be_real_local_directory(self):
        saves = self.profile / "save_files"
        saves.rmdir()
        saves.write_bytes(b"unexpected")
        with self.assertRaisesRegex(ValueError, "unknown_save_directory"):
            self.start()
        self.assertEqual(self.original, self.config.read_bytes())
        self.assertEqual(b"unexpected", saves.read_bytes())

    def test_resume_after_an_interrupted_restore_keeps_original_evidence(self):
        import hashlib
        import subprocess
        import sys
        session = self.start()["session"]
        generated_hash = hashlib.sha256(self.config.read_bytes()).hexdigest()
        self.prefs.write_bytes(b"changed at exit")
        # Stop a real child at the filesystem boundary before the second atomic replacement.
        script = """
import os
import sys
from unittest.mock import patch
from oni_ai.local_session import restore

def stop_at_preferences(event, args):
    if event == 'os.rename' and args[1].endswith('kplayerprefs.yaml'):
        os._exit(61)

sys.addaudithook(stop_at_preferences)
with patch('subprocess.run') as probe:
    probe.return_value.stdout = '{"pid":0}'
    restore(sys.argv[1], sys.argv[2])
"""
        with subprocess.Popen([sys.executable, "-B", "-c", script, self.profile, session]) as child:
            self.assertEqual(61, child.wait(timeout=30))
        self.assertEqual(self.original, self.config.read_bytes())
        report = restore(self.profile, session)
        self.assertEqual(generated_hash, report["after"]["mods.json"])
        self.assertEqual(self.original, self.config.read_bytes())
        self.assertEqual(b"strings:\n  SaveFilenameKey/: initial", self.prefs.read_bytes())
