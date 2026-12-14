import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from oni_ai.memory import Memory
from oni_ai.simulate import observe, scenario, trial


class OfflineTrials(unittest.TestCase):
    def setUp(self):
        self.memory = self.enterContext(Memory(":memory:"))

    def test_seeded_snapshot_observes_two_research_options_without_aliasing(self):
        state = scenario(72, oxygen_g=700, lower_co2="high")
        view = observe(json.loads(json.dumps(state)))
        self.assertEqual(view["source"], "offline")
        self.assertEqual(view["metrics"]["oxygen_g"], 700)
        self.assertEqual(view["context"], {"passage": "closed", "lower_co2": "high"})
        self.assertTrue({"MineralDeoxidizer", "GasPermeableMembrane"} <= {
            a.get("building") for a in view["actions"] if a["status"] == "planned"
        })
        view["metrics"]["oxygen_g"] = 0
        self.assertEqual(observe(state), observe(scenario(72, oxygen_g=700, lower_co2="high")))
        self.assertNotEqual(view["lineage"], observe(scenario(73))["lineage"])

    def test_sandbox_pair_starts_together_and_records_measured_benefit(self):
        state = scenario(72)
        pair = trial(state, {"topic": "airflow"}, self.memory)
        self.assertEqual(pair["outcome"], "support")
        self.assertEqual(pair["source"], "offline")
        self.assertEqual(pair["plan"]["mode"], "sandbox")
        self.assertGreaterEqual(pair["control"]["value"] - pair["variant"]["value"], 0.1)
        for arm in (pair["control"], pair["variant"]):
            self.assertEqual(arm["start_hash"], pair["plan"]["start_hash"])
            self.assertEqual(arm["horizon"], 60)
            self.assertEqual(arm["measurements"]["samples"], 60)
            self.assertEqual(arm["value"], arm["measurements"]["co2_ticks"] / 60)
        self.assertGreaterEqual(pair["elapsed_ns"], 0)
        self.assertEqual(state, scenario(72))
        self.assertEqual(self.memory.history()[0]["result"]["variant"], pair["variant"])
        self.assertLess(pair["sequence"]["plan"], pair["sequence"]["result"])

    def test_offline_counted_reading_must_match_both_its_samples_and_value(self):
        pair = trial(scenario(72), {"topic": "airflow"}, self.memory)
        result = self.memory.history()[0]["result"]
        with Memory(":memory:") as replay:
            replay.predict(pair["plan"])
            for changes in ({"samples": 59}, {"co2_ticks": 0}, {"co2_ticks": True}):
                arm = result["control"]
                changed_arm = dict(arm, measurements=arm["measurements"] | changes)
                with self.subTest(changes=changes), self.assertRaises(ValueError):
                    replay.record(pair["trial_id"], dict(result, control=changed_arm))
                self.assertEqual(replay.history()[0]["outcome"], "pending")
            self.assertEqual(replay.record(pair["trial_id"], result)["outcome"], "support")

    def test_equal_or_adverse_gradient_and_unseen_obstruction_can_refute_airflow(self):
        for changed, expected in (({"passage": "open"}, "equal"),
                                  ({"lower_co2": "high"}, "worse"),
                                  ({"conductance": 0.0}, "equal")):
            with self.subTest(changed=changed):
                pair = trial(scenario(7, **changed), {"topic": "airflow"}, self.memory)
                self.assertEqual(pair["outcome"], "counterexample")
                compare = self.assertEqual if expected == "equal" else self.assertGreater
                compare(pair["variant"]["value"], pair["control"]["value"])
        advice = self.memory.assess(topic="airflow", context=observe(scenario(7))["context"],
                                    version=pair["plan"]["version"], source="offline")
        self.assertEqual(advice["status"], "suspended")

    def test_branch_charges_only_the_built_route_and_samples_actual_oxygen(self):
        state = scenario(101, oxygen_g=700, co2_fraction=0.04)
        plan = dict(kind="experiment", topic="oxygen", mode="branch", horizon=60,
                    context=observe(state)["context"], direction="higher", metric="oxygen_g",
                    min_delta=50.0, intervention="oxygen_diffuser", reason="低氧验证",
                    sources=["example:diffuser"])
        pair = trial(state, plan, self.memory, trial_id="oxygen-101")
        self.assertEqual(pair["outcome"], "support")
        self.assertEqual(pair["plan"]["sources"], plan["sources"])
        self.assertGreater(pair["variant"]["value"], pair["control"]["value"] + 50)
        for arm in (pair["control"], pair["variant"]):
            self.assertEqual(arm["start_hash"], pair["plan"]["start_hash"])
            self.assertEqual(arm["horizon"], 60)
            self.assertEqual(arm["measurements"]["samples"], 60)
        self.assertEqual(pair["control"]["costs"]["algae_kg"], 0)
        self.assertEqual(pair["control"]["costs"]["material_kg"], 0)
        self.assertGreater(pair["variant"]["costs"]["material_kg"], 0)
        self.assertGreater(pair["variant"]["costs"]["energy_j"], 0)
        self.assertEqual(pair["variant"]["measurements"]["running_ticks"], 55)
        self.assertAlmostEqual(pair["variant"]["costs"]["algae_kg"], 30.25)
        self.assertEqual(state, scenario(101, oxygen_g=700, co2_fraction=0.04))

    def test_branch_ending_at_completion_spends_material_but_has_no_followup_sample(self):
        pair = trial(scenario(33), dict(topic="oxygen", horizon=5), self.memory)
        self.assertEqual(pair["variant"]["costs"]["build_ticks"], 5)
        self.assertEqual(pair["variant"]["costs"]["material_kg"], 100)
        self.assertEqual(pair["variant"]["costs"]["energy_j"], 0)
        self.assertTrue(pair["variant"]["measurements"]["completed"])
        self.assertIsNone(pair["variant"]["value"])
        self.assertEqual((pair["outcome"], pair["failure"]), ("incomplete", "missing"))
        self.assertIn("建成后", pair["reason"])

    def test_sandbox_oxygen_exactly_at_prediction_threshold_is_support(self):
        # Over five ticks the diffuser adds 500, 1000, ..., 2500 g across 30 cells.
        pair = trial(scenario(1, oxygen_g=700), dict(topic="oxygen", mode="sandbox", horizon=5),
                     self.memory)
        self.assertEqual(pair["control"]["value"], 670)
        self.assertEqual(pair["variant"]["value"], 720)
        self.assertEqual(pair["outcome"], "support")

    def test_exact_algae_supply_pays_for_the_last_whole_second(self):
        pair = trial(scenario(1, oxygen_g=700, algae_kg=64.35),
                     dict(topic="oxygen", mode="sandbox", horizon=120), self.memory)
        self.assertEqual(pair["variant"]["measurements"]["running_ticks"], 117)
        self.assertEqual(pair["variant"]["costs"]["algae_kg"], 64.35)

    def test_completed_diffuser_can_be_idle_or_run_out_of_feed(self):
        for changed, expected in (({"power_ok": False}, 0), ({"algae_kg": 0.54}, 0),
                                  ({"algae_kg": 1.10}, 2), ({"oxygen_g": 3000}, 0)):
            with self.subTest(changed=changed):
                pair = trial(scenario(0, **changed), {"topic": "oxygen"}, self.memory)
                self.assertEqual(pair["variant"]["measurements"]["running_ticks"], expected)
                self.assertEqual(pair["outcome"], "counterexample")
                self.assertEqual(pair["variant"]["costs"]["energy_j"], 120 * expected)
                self.assertLessEqual(pair["variant"]["costs"]["algae_kg"],
                                     changed.get("algae_kg", 55))

    def test_interrupted_pair_reports_resource_costs_without_disproving_a_mechanism(self):
        for changed, failure in (({"material_kg": 0}, "construction"),
                                 ({"sensor_ticks": 7}, "missing")):
            with self.subTest(changed=changed):
                state = scenario(23, **changed)
                pair = trial(state, {"topic": "oxygen"}, self.memory)
                self.assertEqual((pair["outcome"], pair["failure"]), ("incomplete", failure))
                self.assertTrue(pair["reason"])
                self.assertIsNone(pair["variant"]["value"])
                if failure == "construction":
                    self.assertEqual(pair["variant"]["costs"]["material_kg"], 0)
                else:
                    self.assertEqual(pair["control"]["measurements"]["samples"], 7)
                    self.assertEqual(pair["variant"]["measurements"]["samples"], 7)
                    self.assertGreater(pair["variant"]["costs"]["algae_kg"], 0)
                self.assertEqual(pair["control"]["horizon"], pair["variant"]["horizon"])
                self.assertEqual(self.memory.review()[-1]["outcome"], "incomplete")
                self.assertEqual(self.memory.assess(topic="oxygen", context=state["context"],
                                                    version=state["version"], source="offline")["status"],
                                 "unknown")

    def test_restart_replays_the_frozen_pair_or_interruption_not_another_sample(self):
        with TemporaryDirectory() as work:
            db = Path(work) / "offline.db"
            states = [scenario(13), scenario(13, sensor_ticks=0)]
            with Memory(db) as db1:
                pairs = [trial(s, {"topic": "airflow"}, db1) for s in states]
                self.assertEqual(db1.history(through=1)[0]["outcome"], "pending")
            with Memory(db) as db2:
                for s, pair in zip(states, pairs):
                    self.assertEqual(trial(s, {"topic": "airflow"}, db2), pair)
                self.assertEqual(len(db2.history()), 2)
                with self.assertRaises(ValueError):
                    trial(scenario(99), {"topic": "airflow"}, db2, trial_id=pairs[0]["trial_id"])
                self.assertEqual(len(db2.history()), 2)

    def test_refuses_stale_or_relabelled_trials_before_recording_a_prediction(self):
        state = scenario(3)
        for override in ({"source": "game"}, {"lineage": "synthetic-8"},
                         {"version": "game-v3"}, {"context": {"passage": "open"}},
                         {"kind": "act"}, {"metric": "oxygen_g"}, {"horizon": 601},
                         {"intervention": "oxygen_diffuser"}, {"direction": "higher"},
                         {"start_hash": "0" * 64}, {"result": {}}, {"topic": "other"}):
            with self.subTest(override=override), self.assertRaises(ValueError):
                trial(state, {"topic": "airflow", **override}, self.memory)
        for changed in ({"source": "game"}, {"version": "renamed"}, {"seed": True},
                        {"conductance": -1}, {"conductance": float("inf")},
                        {"sensor_ticks": -1}, {"metrics": {"oxygen_g": 500}},
                        {"context": {"lower_co2": "unknown", "passage": "closed"}}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                trial(dict(state, **changed), {"topic": "airflow"}, self.memory)
        self.assertEqual(self.memory.history(), [])

    def test_cli_prints_offline_json_and_rejects_bad_inputs(self):
        cmd = [sys.executable, "-B", "-X", "utf8", "-m", "oni_ai.simulate"]
        result = subprocess.run(cmd + ["--topic", "oxygen", "--seed", "5"],
                                capture_output=True, check=True)
        pair = json.loads(result.stdout)
        self.assertEqual(pair["source"], "offline")
        self.assertEqual(pair["plan"]["topic"], "oxygen")
        bad = subprocess.run(cmd + ["--seed", "-1"], capture_output=True)
        self.assertNotEqual(bad.returncode, 0)
        self.assertNotIn(b"Traceback", bad.stderr)
