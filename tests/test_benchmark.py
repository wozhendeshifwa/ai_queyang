import json
import subprocess
import sys
import unittest

from oni_ai.benchmark import benchmark, frozen_worlds
from oni_ai.simulate import observe


class OfflineBenchmark(unittest.TestCase):
    def test_rejects_relabelled_siblings_before_training_or_consulting_a_policy(self):
        worlds = frozen_worlds()
        self.assertEqual(worlds, frozen_worlds())
        first = worlds["train"][0]
        sibling = dict(first["state"], conductance=0.25)
        worlds["unseen"].append(dict(topic="oxygen", state=sibling))
        with self.assertRaisesRegex(ValueError, "同源"):
            benchmark(worlds=worlds, policy=lambda *a, **k: self.fail("已泄露评测组"))

    def test_decisions_are_frozen_before_observation_and_measured_on_both_topics(self):
        report = benchmark()
        self.assertEqual(report["source"], "offline")
        self.assertTrue(report["limitations"])
        rows = report["unseen"]
        self.assertEqual(len(rows), len(frozen_worlds()["unseen"]))
        self.assertEqual({row["topic"] for row in rows}, {"airflow", "oxygen"})
        training = {row["lineage"] for row in report["training"]}
        self.assertTrue(training.isdisjoint(row["lineage"] for row in rows))
        gains = [r for r in rows if r["comparison"] == "gain"]
        self.assertEqual({r["topic"] for r in gains}, {"airflow", "oxygen"})
        for row in gains:
            pair = row["pair"]
            self.assertLess(pair["sequence"]["plan"], pair["sequence"]["result"])
            self.assertEqual(pair["plan"]["predictions"]["baseline"]["kind"], "wait")
            self.assertEqual(pair["plan"]["predictions"]["learned"]["kind"], "act")
            self.assertEqual(row["baseline"]["error"], 1)
            self.assertEqual(row["learned"]["error"], 0)
            self.assertEqual(row["baseline"]["costs"], pair["control"]["costs"])
            self.assertEqual(row["learned"]["costs"], pair["variant"]["costs"])
        self.assertTrue(any(r["learned"]["error"] == 1 for r in rows))
        self.assertTrue(any(r["comparison"] == "no_gain" for r in rows))
        for failure in ("construction", "missing"):
            failed = next(r for r in rows if r["pair"]["failure"] == failure)
            self.assertEqual(failed["comparison"], "incomplete")
            self.assertIsNone(failed["learned"]["error"])

    def test_training_costs_and_failure_are_visible_without_charging_the_unseen_group(self):
        cases = frozen_worlds()
        cases["train"][-1]["state"]["material_kg"] = 0
        report = benchmark(worlds=cases)
        sandbox, _, _, built, blocked = report["training"]
        self.assertEqual(sandbox["mode"], "sandbox")
        self.assertEqual(sandbox["costs"]["material_kg"], 0)
        self.assertEqual(built["mode"], "branch")
        self.assertEqual(built["costs"]["material_kg"], 100)
        self.assertEqual(blocked["failure"], "construction")
        self.assertEqual(blocked["costs"]["material_kg"], 0)
        self.assertEqual(report["totals"]["oxygen"]["learned"]["costs"]["material_kg"], 0)

    def test_unseen_airflow_actions_pay_for_construction_even_after_sandbox_training(self):
        cases = frozen_worlds()
        cases["unseen"][0]["state"]["material_kg"] = 0
        report = benchmark(worlds=cases)
        blocked, built = report["unseen"][:2]
        self.assertEqual(blocked["learned"]["kind"], "act")
        self.assertEqual(blocked["pair"]["failure"], "construction")
        self.assertEqual(built["pair"]["plan"]["mode"], "branch")
        self.assertEqual(built["learned"]["costs"]["material_kg"], 100)
        self.assertEqual(built["learned"]["costs"]["build_ticks"], 5)
        self.assertEqual(report["totals"]["airflow"]["learned"]["costs"]["material_kg"], 100)

    def test_six_fewer_co2_readings_out_of_sixty_meet_the_exact_threshold(self):
        cases = frozen_worlds()
        state = cases["unseen"][0]["state"]
        state["metrics"]["co2_fraction"] = 0.33
        state["conductance"] = 0.11
        row = benchmark(worlds=cases)["unseen"][0]
        pair = row["pair"]
        self.assertEqual(pair["control"]["measurements"]["co2_ticks"], 20)
        self.assertEqual(pair["variant"]["measurements"]["co2_ticks"], 14)
        self.assertEqual(pair["outcome"], "support")
        self.assertEqual(row["learned"]["error"], 0)
        self.assertEqual((row["comparison"], row["gain"]), ("gain", 0.1))

    def test_external_policy_sees_only_fixed_training_data_and_can_regress(self):
        worlds = frozen_worlds()
        train = {observe(c["state"])["lineage"] for c in worlds["train"]}
        seen = {}

        def policy(observation, *, memory, budget):
            history = memory.history()
            lineages = {r["plan"]["lineage"] for r in history}
            self.assertIn(lineages, [set(), train])
            self.assertEqual(budget, {"actions_left": 1, "experiments_left": 0, "ticks_left": 60})
            self.assertEqual(len(observation["actions"]), 1)
            key = observation["lineage"]
            if key in seen:
                self.assertEqual(observation, seen[key])
            seen[key] = observation.copy()
            budget["ticks_left"] = 0
            if history:
                return dict(kind="wait", reason="受控回退")
            return dict(kind="act", action=observation["actions"][0], reason="试验基线")

        report = benchmark(policy=policy, worlds=worlds)
        self.assertEqual(len(seen), len(worlds["unseen"]))
        self.assertEqual(report["policy"], "custom")
        # Two measured oxygen cases (closed and open) both benefit from supply.
        self.assertEqual(report["totals"]["oxygen"]["loss"], 2)
        self.assertEqual(report["totals"]["oxygen"]["incomplete"], 2)
        self.assertEqual(report["totals"]["airflow"]["gain"], 1)
        self.assertEqual(report["totals"]["oxygen"]["learned"]["costs"]["energy_j"], 0)
        self.assertGreater(report["totals"]["oxygen"]["baseline"]["costs"]["energy_j"], 0)

    def test_command_reports_reproducible_split_and_zero_data_leakage(self):
        proc = subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "oni_ai.benchmark"],
                              capture_output=True, check=True)
        report = json.loads(proc.stdout)
        other = benchmark()
        self.assertEqual(report["split_hash"], other["split_hash"])
        self.assertEqual(report["totals"], other["totals"])
        allowed = {r["trial_id"] for r in report["training"]}
        for row in report["unseen"]:
            self.assertEqual(row["baseline"]["evidence"], [])
            self.assertTrue(set(row["learned"]["evidence"]).issubset(allowed))

    def test_no_gain_can_still_spend_an_action_and_missing_data_keeps_costs(self):
        rows = benchmark()["unseen"]
        same = next(r for r in rows if r["comparison"] == "no_gain"
                    and r["learned"]["kind"] == "act")
        self.assertEqual(same["baseline"]["costs"]["actions"], 0)
        self.assertEqual(same["learned"]["costs"]["actions"], 1)
        self.assertEqual(same["learned"]["error"], 1)
        missed = next(r for r in rows if r["learned"]["status"] == "unknown")
        self.assertEqual(missed["learned"]["error"], 1)
        self.assertEqual(missed["learned"]["costs"]["actions"], 0)
        missing = next(r for r in rows if r["pair"]["failure"] == "missing")
        self.assertGreater(missing["learned"]["costs"]["energy_j"], 0)
        self.assertIsNone(missing["baseline"]["error"])

    def test_new_cohort_is_repeatable_and_keeps_all_original_seeds_out(self):
        def seeds(worlds):
            return {case["state"]["seed"] for group in worlds.values() for case in group}

        original = frozen_worlds()
        self.assertEqual(original, frozen_worlds(cohort=0))
        other = frozen_worlds(cohort=1)
        self.assertTrue(seeds(original).isdisjoint(seeds(other)))
        self.assertEqual(other, frozen_worlds(cohort=1))
        self.assertNotEqual(benchmark(worlds=other)["split_hash"], benchmark()["split_hash"])
        with self.assertRaises(ValueError):
            frozen_worlds(cohort=True)
