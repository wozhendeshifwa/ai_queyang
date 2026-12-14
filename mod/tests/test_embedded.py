"""Exercise Exchange.Open under the game's standalone Mono runtime without starting Unity."""

import argparse
import ctypes
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import unittest


def embedded(game, harness):
    # A fresh child embeds only the installed runtime and our own managed host.
    # No managed Main and no mono_runtime_set_main_args: unlike mono_jit_exec,
    # the host command line is not automatically imported by this embedding API.
    runtime = game / "MonoBleedingEdge"
    managed = game / "OxygenNotIncluded_Data/Managed"
    mono = ctypes.CDLL(str(runtime / "EmbedRuntime/mono-2.0-bdwgc.dll"))
    text, ptr, number = ctypes.c_char_p, ctypes.c_void_p, ctypes.c_int

    def call(name, result, types, *args):
        function = getattr(mono, name)
        function.restype = result
        function.argtypes = types
        return function(*args)

    call("mono_set_dirs", None, [text, text], str(runtime).encode(), str(runtime / "etc").encode())
    call("mono_set_assemblies_path", None, [text], str(managed).encode())
    call("mono_config_parse", None, [text], None)
    domain = call("mono_jit_init_version", ptr, [text, text], b"bridge-test", b"v4.0.30319")
    if not domain:
        return 2
    try:
        assembly = call("mono_domain_assembly_open", ptr, [ptr, text], domain, str(harness).encode())
        if not assembly:
            return 3
        image = call("mono_assembly_get_image", ptr, [ptr], assembly)
        host = call("mono_class_from_name", ptr, [ptr, text, text], image, b"", b"Controlled")
        if not host:
            return 4
        method = call("mono_class_get_method_from_name", ptr, [ptr, text, number], host, b"Run", 0)
        if not method:
            return 5
        error = ptr()
        call("mono_runtime_invoke", ptr, [ptr, ptr, ptr, ctypes.POINTER(ptr)], method, None, None,
             ctypes.byref(error))
        return 6 if error.value else 0
    finally:
        call("mono_jit_cleanup", None, [ptr], domain)


class EmbeddedTests(unittest.TestCase):
    def setUp(self):
        self.token = secrets.token_hex(16)
        self.lineage = secrets.token_hex(16)
        self.root = Path(tempfile.gettempdir()) / ("oni-ai-" + self.token)
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)

    def launch(self, extra=()):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ONI_AI_", "ONI_LAB_"))}
        with tempfile.TemporaryDirectory() as work:
            response = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve()), "--embedded",
                 str(options.game_dir.resolve()), str(options.harness.resolve()),
                 "-oniAiSession", self.token, "-oniAiLineage", self.lineage, *extra],
                cwd=work, stdin=subprocess.DEVNULL, capture_output=True, env=env, timeout=10)
        self.assertEqual(response.returncode, 0)
        self.assertNotIn(self.token.encode(), response.stderr)
        self.assertNotIn(self.lineage.encode(), response.stderr)
        return response.stderr

    def test_valid_launch_opens_exact_private_directory(self):
        report = self.launch()
        self.assertTrue((self.root / "ready").is_file(), report)
        self.assertIn(b"[OniBridge] channel_ready", report)

    def test_duplicate_stays_rejected(self):
        self.assertIn(b"[OniBridge] session_duplicate", self.launch(["-oniAiSession", self.token]))
        self.assertFalse((self.root / "ready").exists())

    def test_mixed_session_stays_rejected(self):
        self.assertIn(b"[OniBridge] lab_conflict", self.launch(["-oniLabSession", self.token]))
        self.assertFalse((self.root / "ready").exists())


if __name__ == "__main__":
    if sys.argv[1:2] == ["--embedded"]:
        raise SystemExit(embedded(Path(sys.argv[2]), Path(sys.argv[3])))
    parser = argparse.ArgumentParser()
    parser.add_argument("--game-dir", type=Path, required=True)
    parser.add_argument("--harness", type=Path, required=True)
    options, cases = parser.parse_known_args()
    unittest.main(argv=[__file__, *cases], verbosity=2)
