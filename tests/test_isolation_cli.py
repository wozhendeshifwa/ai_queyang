"""Exercise the documented shell workflow as separate Python processes."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class IsolationCliTests(unittest.TestCase):
    def command(self, *args, success=True):
        result = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-m", "oni_ai.isolation", *args],
            capture_output=True, timeout=15, check=False,
        )
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        self.assertEqual(result.stderr, b"")
        self.assertNotIn(b"secret-folder", result.stdout)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["ok"], success)
        return payload

    def test_round_trip_only_reports_relative_lab_names_and_hashes(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "secret-folder"
            folder.mkdir()
            source = folder / "export.sav"
            source.write_bytes(b"abc")
            reference = folder / "guest"
            reference.mkdir()
            root = folder / "lab"
            before = self.command("fingerprint", "--protected", reference)
            prepared = self.command("prepare", root, "--run-id", "trial", "--mode", "branch",
                                    "--source", source, "--protected", reference)
            manifest = root / prepared["manifest"]
            audit = self.command("verify", manifest, "--source", source)
            self.assertEqual(audit["source_sha256"], prepared["source_sha256"])
            self.command("compare", "--protected", reference, "--before", before["sha256"])
            checks = self.command("preflight", manifest, "--protected", reference,
                                  "--source", source, "--before", before["sha256"])
            self.assertFalse(checks["can_launch"])
            self.command("prepare", root, "--run-id", "trial", "--mode", "sandbox", success=False)
            self.command("verify", folder / "absent", success=False)
            (reference / "new").write_bytes(b"changed")
            self.command("compare", "--protected", reference, "--before", before["sha256"],
                         success=False)
