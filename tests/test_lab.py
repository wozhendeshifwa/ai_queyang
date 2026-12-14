"""Paired experiments are only admitted using an independent supervisor."""

from contextlib import contextmanager
import hashlib
from pathlib import Path
import tempfile
import unittest

from oni_ai.lab import ControlledHost, inspect_trial, run_pair


def request(root, topic="airflow"):
    if topic == "airflow":
        site = {"gas_cell": 25, "barrier_cell": 15, "lower_cell": 5}
        details = dict(metric="co2_fraction", direction="lower", min_delta=0.1,
                       mode="sandbox", intervention="airflow_tile",
                       context={"passage": "closed", "lower_co2": "low"})
    else:
        site = {"gas_cell": 34, "barrier_cell": 35, "lower_cell": 25,
                "build_cell": 24, "material": "Cuprite"}
        details = dict(metric="oxygen_g", direction="higher", min_delta=50.0,
                       mode="branch", intervention="oxygen_diffuser", context={"passage": "closed", "lower_co2": "low"})
    decision = dict(kind="experiment", topic=topic, reason="paired test", horizon=60,
                    sources=["fixture"], **details)
    return dict(decision=decision, trial_id="alpha", lineage="colony01", version="766861+",
                site=site, start_hash=hashlib.sha256(b"snapshot").hexdigest(),
                db_path=root / "memory.db")


class AdmissionTests(unittest.TestCase):
    def test_caller_cannot_enable_game_by_claiming_an_isolated_environment(self):
        with tempfile.TemporaryDirectory() as work:
            for host in (None, True, {"source": "game", "verified": True}):
                answer = run_pair(**request(Path(work)), host=host)
                self.assertEqual((answer["status"], answer["reason"]),
                                 ("blocked", "independent_host_required"))
            self.assertEqual(list(Path(work).iterdir()), [])


    def test_disconnect_seals_preexisting_prediction_and_never_redispatches(self):
        with tempfile.TemporaryDirectory() as work:
            args = request(Path(work))
            opened = []
            seen = []

            @contextmanager
            def unavailable(spec, deadline):
                seen.append(inspect_trial(args["db_path"], "alpha", source="controlled"))
                opened.append(spec["arm"])
                raise TimeoutError
                yield

            for _ in range(2):
                result = run_pair(**args, host=ControlledHost(unavailable))
                self.assertEqual((result["status"], result["reason"]), ("incomplete", "timeout"))
            self.assertEqual(opened, ["control"])
            self.assertEqual(seen[0]["status"], "pending")
            self.assertEqual(seen[0]["plan"]["start_hash"], args["start_hash"])
            self.assertEqual(seen[0]["plan"]["source"], "controlled")
            self.assertFalse(args["db_path"].exists())


    def test_illegal_geometry_and_crossed_protocols_cannot_reach_a_guest(self):
        with tempfile.TemporaryDirectory() as work:
            for field, change in (
                ("site", {"barrier_cell": 25}), ("site", {"gas_cell": True}),
                ("decision", {"mode": "branch"}), ("decision", {"horizon": 300}),
                ("decision", {"intervention": "shell"}), ("decision", {"source": "game"}),
                ("decision", {"min_delta": float("nan")}),
            ):
                args = request(Path(work))
                args[field].update(change)
                with self.subTest(change=change), self.assertRaises(ValueError):
                    run_pair(**args, host=ControlledHost(None))
            self.assertEqual(list(Path(work).iterdir()), [])

    def test_branch_measurements_must_be_at_the_diffuser_outlet(self):
        with tempfile.TemporaryDirectory() as work:
            args = request(Path(work), "oxygen")
            args["site"] = dict(build_cell=24, material="Cuprite", gas_cell=25,
                                barrier_cell=15, lower_cell=5)
            with self.assertRaisesRegex(ValueError, "invalid_site"):
                run_pair(**args, host=ControlledHost(self.fail))

    def test_mismatched_origin_and_protection_fail_before_guest_opens(self):
        from oni_ai.isolation import fingerprint_protected, prepare_experiment
        from oni_ai.lab import Workspace

        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            args = request(root, "oxygen")
            protected = root / "resume"
            protected.write_bytes(b"first")
            export = root / "export.sav"
            export.write_bytes(b"snapshot")
            pair = prepare_experiment(root / "lab", run_id="alpha", mode="branch",
                                      protected=[protected], source=export)
            workspace = Workspace(pair["manifest"], [protected], fingerprint_protected([protected]), export)
            host = ControlledHost(self.fail, workspace)
            wrong = dict(args, start_hash="f" * 64)
            self.assertEqual(run_pair(**wrong, host=host)["reason"], "origin_mismatch")
            protected.write_bytes(b"altered")
            self.assertEqual(run_pair(**args, host=host)["reason"], "protected_state_changed")
            self.assertFalse(args["db_path"].exists())

    def test_recovered_trial_keeps_its_prediction_even_if_host_disappears(self):
        with tempfile.TemporaryDirectory() as work:
            args = request(Path(work))

            @contextmanager
            def killed(spec, deadline):
                raise KeyboardInterrupt
                yield

            with self.assertRaises(KeyboardInterrupt):
                run_pair(**args, host=ControlledHost(killed))
            recovered = run_pair(**args, host=ControlledHost(self.fail))
            self.assertEqual(recovered["status"], "pending")
            self.assertEqual(recovered["plan"]["intervention"], "airflow_tile")
            args["decision"]["min_delta"] = 0.5
            with self.assertRaisesRegex(ValueError, "trial_conflict"):
                run_pair(**args, host=ControlledHost(self.fail))

    def test_relabelled_controlled_journal_cannot_become_native_evidence(self):
        import json

        with tempfile.TemporaryDirectory() as work:
            args = request(Path(work))

            @contextmanager
            def simulated(spec, deadline):
                raise TimeoutError
                yield

            run_pair(**args, host=ControlledHost(simulated))
            journal = next(Path(work).glob("oni-controlled-*"))
            fake = journal.with_name(journal.name.replace("controlled", "game"))
            fake.mkdir()
            plan = json.loads((journal / "plan.json").read_bytes())
            plan["source"] = "game"
            (fake / "plan.json").write_text(json.dumps(plan))
            (fake / "status.json").write_text('{"status":"completed","result":{"source":"game"}}')
            with self.assertRaisesRegex(ValueError, "unverified_evidence"):
                inspect_trial(args["db_path"], "alpha", source="game")

    def test_steam_client_can_be_in_a_different_library_without_launching_it(self):
        from oni_ai.lab import disposable_host

        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            game = root / "library/steamapps/common/OxygenNotIncluded"
            game.mkdir(parents=True)
            client = root / "client/Steam.exe"
            client.parent.mkdir()
            client.write_bytes(b"inert fixture")
            options = dict(workspace=None, game_dir=game, build=root, profile=root, lineage="a" * 32)
            host = disposable_host(**options, steam_exe=client, windowed=True)
            self.assertEqual(host.game_dir, game)
            with self.assertRaises(ValueError):
                disposable_host(**options, steam_exe=game / "steam.exe")
            with self.assertRaises(ValueError):
                disposable_host(**options, steam_exe=root / "other.exe")

    def test_exit_and_restore_failures_do_not_mask_the_original_refusal(self):
        from unittest.mock import patch
        from oni_ai.lab import disposable_host

        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            client = root / "Steam.exe"
            client.write_bytes(b"inert fixture")
            host = disposable_host(workspace=None, game_dir=root, build=root, profile=root,
                                   lineage="a" * 32, steam_exe=client)
            spec = dict(env={"ONI_LAB_SESSION": "b" * 32}, cleanup={})
            with (patch("oni_ai.local_session.prepare", return_value={"session": "s"}),
                  patch("oni_ai.local_session.restore", side_effect=ValueError("process_running")),
                  patch("oni_ai.lab_steam.subprocess.Popen"),
                  patch("oni_ai.lab_steam._find", return_value=1),
                  patch("oni_ai.lab_steam.SteamGame") as fake):
                fake.return_value.close.side_effect = TimeoutError("exit_timeout")
                with self.assertRaisesRegex(ValueError, "diffuser_idle"):
                    with host.open(spec, 9999):
                        raise ValueError("diffuser_idle")
                self.assertEqual(spec["cleanup"]["exit"], "exit_timeout")
                self.assertEqual(spec["cleanup"]["restore"], "process_running")
                with self.assertRaisesRegex(TimeoutError, "exit_timeout"):
                    with host.open(spec, 9999):
                        pass
                fake.return_value.close.side_effect = None
                with self.assertRaisesRegex(ValueError, "process_running"):
                    with host.open(spec, 9999):
                        pass

    def test_exactly_thirty_fewer_samples_meets_the_game_threshold(self):
        from fractions import Fraction
        from oni_ai.memory import measured_gain

        plan = dict(source="game", horizon=60, direction="lower", metric="co2_fraction",
                    aggregation="co2_ticks_per_sample")
        control = dict(value=31 / 300, measurements=dict(co2_ticks=31, samples=300))
        variant = dict(value=1 / 300, measurements=dict(co2_ticks=1, samples=300))
        self.assertEqual(measured_gain(plan, control, variant), Fraction(1, 10))
        variant["measurements"]["samples"] = 299
        with self.assertRaises(ValueError):
            measured_gain(plan, control, variant)
