"""Exercise the actual C# protocol and two independent processes per pair."""
from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from test_lab import request
from oni_ai.isolation import prepare_experiment, fingerprint_protected
from oni_ai.lab import ControlledHost, Workspace, run_pair

@unittest.skipUnless(__name__ == "__main__", "Run mod/lab/build.ps1 -Test")
class ProcessTests(unittest.TestCase):
    def prepare(self, topic, event=""):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.args = request(root, topic)
        self.scope = root / "resume"
        self.scope.write_bytes(b"old")
        export = None
        if topic == "oxygen":
            export = root / "export.sav"
            export.write_bytes(b"snapshot")
        manifest = prepare_experiment(root / "lab", run_id="alpha",
                                      mode=self.args["decision"]["mode"],
                                      protected=[self.scope], source=export)["manifest"]
        workspace = Workspace(manifest, [self.scope], fingerprint_protected([self.scope]), export)
        self.launched = []
        self.copies = []
        self.acknowledged = []

        @contextmanager
        def launch(spec, deadline):
            self.launched.append(spec["arm"])
            if topic == "oxygen":
                copy = Path(spec["env"]["ONI_LAB_COPY"])
                self.assertEqual(copy.parent, spec["arm_dir"])
                self.assertEqual(copy.read_bytes(), b"snapshot")
                self.copies.append(copy)
            args = [harness, managed, event]
            env = {**os.environ, **spec["env"]}
            if event in ("steam", "embedded", "mixed", "duplicate"):
                if event == "embedded":
                    entry = Path(__file__).resolve().parents[1] / "tests/test_embedded.py"
                    args = [sys.executable, "-B", "-X", "utf8", entry, "--embedded", game, harness]
                session = spec["env"]["ONI_LAB_SESSION"]
                args.extend(["-oniLabSession", session])
                if event != "mixed":
                    del env["ONI_LAB_SESSION"]
                if event == "duplicate":
                    args.extend(["-oniLabSession", session])
            child = subprocess.Popen(args, env=env)
            try:
                if event == "forged_source":
                    import json
                    channel = Path(tempfile.gettempdir()) / ("oni-lab-" + spec["env"]["ONI_LAB_SESSION"])
                    (channel / "ready.json").write_text(json.dumps({
                        "world_id": "0" * 32, "source": "game", "pid": child.pid
                    }), encoding="utf-8")
                yield child
            finally:
                try:
                    child.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
                channel = Path(tempfile.gettempdir()) / ("oni-lab-" + spec["env"]["ONI_LAB_SESSION"])
                self.acknowledged.append((channel / "ack").is_file())
                if event == "protection":
                    self.scope.write_bytes(b"changed")

        self.args["host"] = ControlledHost(launch, workspace)

    def test_menu_blocks_resume_before_pid_and_binds_once_unless_cancelled(self):
        import secrets
        import shutil

        for case in ("menu_ordinary", "menu_invalid", "menu_late", "menu_takeover"):
            with self.subTest(case=case):
                token = secrets.token_hex(16)
                path = Path(tempfile.gettempdir()) / ("oni-lab-" + token)
                path.mkdir()
                self.addCleanup(shutil.rmtree, path)
                (path / "plan").write_bytes(b"placeholder")
                args = [harness, managed, case]
                if case != "menu_ordinary":
                    args += ["-oniLabSession", token]
                if case == "menu_invalid":
                    args += ["-oniLabSession", token]
                proc = subprocess.run(args, timeout=10)
                self.assertEqual(proc.returncode, 0)

    def test_process_interruptions_and_wrong_origins_leave_no_pair(self):
        for event, reason in [
            ("disconnect", "disconnected"),
            ("intervention", "takeover_or_isolation_lost"),
            ("tick_gap", "incomplete_window"),
            ("missing", "missing_metric"),
            ("wrong_origin", "origin_mismatch"),
            ("wrong_conditions", "conditions_mismatch"),
            ("unequal", "unequal_start"),
            ("protection", "protected_state_changed"),
            ("same_world", "reused_world"),
            ("forged_source", "identity_mismatch"),
        ]:
            with self.subTest(event=event):
                self.prepare("airflow", event)
                result = run_pair(**self.args)
                self.assertEqual((result["status"], result.get("reason")), ("incomplete", reason))
                if event == "intervention":
                    self.assertEqual(self.acknowledged, [False])
                self.assertNotIn("result", result)
                self.assertEqual(result, run_pair(**self.args))
                self.assertFalse(self.args["db_path"].exists())

    def test_native_host_cannot_promote_a_controlled_child(self):
        from oni_ai.lab import LocalHost
        from oni_ai.memory import Memory

        self.prepare("airflow")
        simulation = self.args["host"]
        self.args["host"] = LocalHost(simulation.open, simulation.workspace, game, build)
        report = run_pair(**self.args)
        self.assertEqual(report["status"], "incomplete", report)
        with Memory(self.args["db_path"], read_only=True) as memory:
            self.assertIsNone(memory.history()[0]["result"])
        self.assertEqual(self.launched, ["control"])

    def test_paired_sandbox_waits_for_exact_tick_and_rejects_late_arrival(self):
        self.prepare("airflow")
        pair = run_pair(**self.args, start_tick=120)
        self.assertEqual(pair["status"], "completed", pair)
        for arm in ("control", "variant"):
            obs = pair["result"][arm]["measurements"]
            self.assertEqual((obs["initial"]["tick"], obs["final"]["tick"]), (120, 420))
        self.prepare("airflow")
        late = run_pair(**self.args, start_tick=99)
        self.assertEqual(late.get("reason"), "missed_start")
        self.assertEqual(self.launched, ["control"])

    def test_steam_in_embedded_mono(self):
        self.prepare("airflow", "embedded")
        pair = run_pair(**self.args)
        self.assertEqual(pair["status"], "completed", pair)

    def test_renewal_while_the_game_holds_its_lease_open_for_read(self):
        self.prepare("airflow", "reading_lease")
        pair = run_pair(**self.args)
        self.assertEqual(pair["status"], "completed", pair)
        self.assertEqual(self.launched, ["control", "variant"])

    def test_steam_accepts_exactly_one_session(self):
        for event in ("steam", "mixed", "duplicate"):
            with self.subTest(event=event):
                self.prepare("airflow", event)
                result = run_pair(**self.args)
                self.assertEqual(result["status"], "completed" if event == "steam" else "incomplete")

    def test_probe_preserves_abnormal_exit_as_incomplete(self):
        from oni_ai.lab import probe

        self.prepare("airflow", "abnormal_exit")
        report = probe(self.args["host"], mode="sandbox")
        self.assertEqual(report.get("reason"), "unclean_exit")

    def test_probe_returns_measured_coordinates_and_candidates_without_an_order(self):
        from oni_ai.lab import probe

        self.prepare("airflow")
        report = probe(self.args["host"], mode="sandbox")
        self.assertEqual(report["source"], "controlled")
        self.assertEqual(report["state"]["sites"][0]["site"], self.args["site"])
        self.assertEqual(report["start_hash"], self.args["start_hash"])
        self.assertFalse(self.args["db_path"].exists())

    def test_incomplete_build_cannot_turn_into_a_counterexample(self):
        self.prepare("oxygen", "unfinished")
        result = run_pair(**self.args)
        self.assertEqual(result.get("reason"), "unfinished")
        self.assertNotIn("result", result)

    def test_rejects_an_unpowered_or_overloaded_worksite_before_the_variant(self):
        for event in ("unwired_site", "overload", "empty_battery"):
            with self.subTest(event=event):
                self.prepare("oxygen", event)
                result = run_pair(**self.args)
                self.assertEqual(result.get("reason"), "no_powered_diffuser_site")
                self.assertEqual(self.launched, ["control"])
                self.assertEqual(self.acknowledged, [False])

    def test_construction_alone_does_not_prove_oxygen_delivery(self):
        for event, reason in (("unwired", "diffuser_disconnected"),
                              ("unpowered", "diffuser_unpowered"),
                              ("lost_power", "diffuser_unpowered"),
                              ("idle", "diffuser_idle"),
                              ("zero_rate", "no_oxygen_output")):
            with self.subTest(event=event):
                self.prepare("oxygen", event)
                result = run_pair(**self.args)
                self.assertEqual(result.get("reason"), reason, result)
                self.assertNotIn("result", result)
                self.assertEqual(self.acknowledged, [True, True])

    def test_branch_uses_separate_snapshots_and_requires_ordinary_completion(self):
        self.prepare("oxygen")
        result = run_pair(**self.args)
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual(result["result"]["control"]["value"], 0)
        self.assertEqual(result["result"]["variant"]["value"], 1250)
        output = result["result"]["variant"]["measurements"]["final"]["production"]
        self.assertEqual(output["oxygen_kg_s"], 0.5)
        self.assertEqual(output["output_cell"], self.args["site"]["gas_cell"])
        self.assertEqual(len(set(self.copies)), 2)
        self.assertFalse(self.args["db_path"].exists())

    def test_airflow_control_and_variant_sample_exactly_sixty_seconds(self):
        self.prepare("airflow")
        result = run_pair(**self.args)
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual(result["source"], "controlled")
        self.assertEqual(result["result"]["control"]["value"], 1)
        self.assertEqual(result["result"]["variant"]["value"], 0.2)
        self.assertEqual(result, run_pair(**self.args))
        self.assertEqual(self.launched, ["control", "variant"])
        self.assertFalse(self.args["db_path"].exists())


if __name__ == "__main__":
    harness, managed, game, build = sys.argv[1:5]
    del sys.argv[1:5]
    unittest.main(verbosity=2)
