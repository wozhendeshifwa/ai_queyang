import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from oni_ai.memory import Memory


def prediction(**changes):
    return dict({
        "trial_id": "t1", "topic": "airflow",
        "context": {"passage": "closed", "lower_co2": "low"},
        "lineage": "alpha", "version": "v1", "source": "offline",
        "mode": "branch", "start_hash": "1" * 64, "horizon": 60,
        "metric": "co2_fraction", "direction": "lower", "min_delta": 0.1,
        "reason": "观察换砖后床边的二氧化碳占比", "sources": ["guide:airflow"],
    }, **changes)


def pair(plan, control=0.3, variant=0.2, **changes):
    def arm(value):
        return dict(start_hash=plan["start_hash"], horizon=plan["horizon"], value=value)

    return dict(control=arm(control), variant=arm(variant),
                source=plan["source"], version=plan["version"],
                lineage=plan["lineage"]) | changes


def assess(memory, plan, **filters):
    query = {key: plan[key] for key in ("topic", "version", "source", "context")}
    return memory.assess(**(query | filters))


def observe(memory, plan, **measurements):
    memory.predict(plan)
    return memory.record(plan["trial_id"], pair(plan, **measurements))


class MemoryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "memory.db"

    def test_prediction_survives_restart_before_any_measurement(self):
        plan = prediction()
        with Memory(self.path) as memory:
            entry = memory.predict(plan)
            plan["context"]["passage"] = "open"
        with Memory(str(self.path)) as reopened:
            self.assertEqual(reopened.history(), [entry])
            self.assertEqual(entry["plan"], prediction())
            self.assertEqual(entry["outcome"], "pending")
            self.assertIsNone(entry["result"])

    def test_replay_does_not_replace_a_frozen_plan_or_issue_a_new_id(self):
        with Memory(self.path) as first, Memory(self.path) as second:
            entry = first.predict(prediction())
            self.assertEqual(second.predict(prediction()), entry)
            with self.assertRaises(ValueError):
                second.predict(prediction(context={"passage": "open"}))
            self.assertEqual(first.history(), [entry])

    def test_only_complete_falsifiable_predictions_can_be_frozen(self):
        plan = prediction()
        invalid = [{key: value for key, value in plan.items() if key != field}
                   for field in plan if field != "sources"]
        invalid += [prediction(**{field: value}) for field, value in [
            ("trial_id", "  "), ("lineage", ""), ("version", "unknown"),
            ("topic", "other"), ("source", "external"), ("mode", "copy"),
            ("context", {}), ("context", {"passage": "unknown"}),
            ("context", {"passage": 1}), ("context", {"oxygen": None}),
            ("metric", "oxygen_g"), ("direction", "higher"),
            ("horizon", 0), ("horizon", True), ("horizon", 60.0),
            ("min_delta", 0), ("min_delta", 1.1), ("min_delta", float("inf")),
            ("min_delta", float("nan")), ("min_delta", True), ("min_delta", "0.1"),
            ("start_hash", "A" * 64), ("start_hash", "abc"),
            ("sources", [""]), ("sources", "guide"), ("reason", " "),
            ("result", {"value": 1}), ("extra", {1: "not a JSON key"}),
        ]]
        with Memory(self.path) as memory:
            for bad in invalid:
                with self.subTest(plan=bad), self.assertRaises(ValueError):
                    memory.predict(bad)
            self.assertEqual(memory.history(), [])

    def test_only_one_measurement_per_prediction_even_across_restarts(self):
        plan = prediction()
        result = pair(plan)
        with Memory(self.path) as memory:
            with self.assertRaises(ValueError):
                memory.record("t1", result)
            memory.predict(plan)
            entry = memory.record("t1", result)
            self.assertEqual(entry["outcome"], "support")  # 0.3 - 0.2 meets 0.1 exactly
            self.assertEqual(entry["result"], result)
        with Memory(self.path) as memory:
            self.assertEqual(memory.record("t1", result), entry)
            with self.assertRaises(ValueError):
                memory.record("t1", pair(plan, variant=0.1))
            self.assertEqual(memory.history(), [entry])

    def test_bad_observations_leave_the_prediction_pending(self):
        plan = prediction()
        good = pair(plan)
        bad_pairs = [{k: v for k, v in good.items() if k != field} for field in good]
        bad_pairs.extend(good | {field: value} for field, value in [
            ("source", "game"), ("version", "v2"), ("lineage", "beta"),
            ("trial_id", "other"), ("topic", "oxygen"), ("mode", "sandbox"),
            ("context", {"passage": "open"}), ("direction", "higher"),
            ("completed", False), ("status", "interrupted"), ("horizon", 1),
        ])
        for arm in ("control", "variant"):
            bad_pairs.extend(good | {arm: good[arm] | {field: value}} for field, value in [
                ("value", None), ("value", True), ("value", -0.1), ("value", 1.1),
                ("value", float("inf")), ("value", float("nan")), ("value", "0.3"),
                ("start_hash", "2" * 64), ("horizon", 61), ("horizon", 60.0),
                ("source", "game"), ("context", {"passage": "open"}),
                ("lineage", "beta"), ("completed", False), ("evidence_id", "one-only"),
            ])
        bad_pairs.extend([None, {}, good | {"control": {}}, good | {"variant": good["control"]},
                          good | {arm: good[arm] | {"evidence_id": "same"}
                                  for arm in ("control", "variant")}])
        with Memory(self.path) as memory:
            for i, bad in enumerate(bad_pairs):
                trial_id = f"t{i}"
                memory.predict(prediction(trial_id=trial_id))
                with self.subTest(case=i), self.assertRaises(ValueError):
                    memory.record(trial_id, bad)
            self.assertEqual({e["outcome"] for e in memory.history()}, {"pending"})

    def test_an_observation_can_only_be_used_once_even_with_a_new_trial_id(self):
        plan = prediction()
        result = pair(plan)
        result["control"]["evidence_id"] = "run1-a"
        result["variant"]["evidence_id"] = "run1-b"
        with Memory(self.path) as memory:
            memory.predict(plan)
            saved = memory.record("t1", result)
            memory.predict(prediction(trial_id="t2"))
            retry = pair(plan)
            retry["control"]["evidence_id"] = "run2-a"
            retry["variant"]["evidence_id"] = "run1-a"
            with self.assertRaises(ValueError):
                memory.record("t2", retry)
            self.assertEqual(memory.record("t1", result), saved)
            retry["variant"]["evidence_id"] = "run2-b"
            self.assertEqual(memory.record("t2", retry)["outcome"], "support")

    def test_game_results_require_independently_verified_pairs(self):
        plan = prediction(source="game")
        result = pair(plan)
        result["control"]["evidence_id"] = "run-c"
        result["variant"]["evidence_id"] = "run-v"

        def verify(measured_plan, measured_result):
            return measured_plan == plan and measured_result == result

        with Memory(self.path) as memory:
            memory.predict(plan)
            with self.assertRaises(ValueError):
                memory.record("t1", result)
        with Memory(self.path, game_verifier=verify) as lab:
            with self.assertRaises(ValueError):
                lab.record("t1", pair(plan))
            with self.assertRaises(ValueError):
                lab.record("t1", result | {"variant": result["variant"] | {"value": 0.1}})
            saved = lab.record("t1", result)
        with Memory(self.path) as reopened:
            self.assertEqual(reopened.history(), [saved])
            self.assertEqual(reopened.record("t1", result), saved)

    def test_only_independent_colonies_upgrade_matching_evidence(self):
        plan = prediction()
        with Memory(self.path) as memory:
            self.assertEqual(assess(memory, plan)["status"], "unknown")
            observe(memory, plan)
            observe(memory, prediction(trial_id="copy", start_hash="2" * 64))
            first = assess(memory, plan)
            self.assertEqual((first["status"], first["lineages"]), ("candidate", 1))
            self.assertEqual(first["evidence"], ["t1", "copy"])
            observe(memory, prediction(trial_id="t2", lineage="beta", start_hash="3" * 64))
            decision = assess(memory, plan)
            self.assertEqual((decision["status"], decision["lineages"]), ("supported", 2))
            self.assertEqual(decision["evidence"], ["t1", "copy", "t2"])
            self.assertTrue(decision["reason"])
        with Memory(self.path) as memory:
            self.assertEqual(assess(memory, plan), decision)

    def test_renaming_a_copy_does_not_create_an_independent_origin(self):
        plan = prediction()
        with Memory(self.path) as memory:
            observe(memory, plan)
            with self.assertRaises(ValueError):
                memory.predict(prediction(trial_id="renamed", lineage="beta"))
            observe(memory, prediction(trial_id="alternate", lineage="ALPHA", start_hash="2" * 64))
            self.assertEqual(assess(memory, plan)["lineages"], 1)

    def test_equal_or_insufficient_improvement_suspends_even_after_more_success(self):
        plan = prediction(topic="oxygen", metric="oxygen_g", direction="higher", min_delta=100)
        with Memory(self.path) as memory:
            observe(memory, plan, control=800, variant=900)
            observe(memory, plan | dict(trial_id="beta", lineage="beta", start_hash="2" * 64),
                    control=500, variant=650)
            self.assertEqual(assess(memory, plan)["status"], "supported")
            for trial_id, value in [("tie", 800), ("small", 899.99), ("worse", 780)]:
                entry = observe(memory, plan | dict(trial_id=trial_id), control=800, variant=value)
                self.assertEqual(entry["outcome"], "counterexample")
            observe(memory, plan | dict(trial_id="gamma", lineage="gamma", start_hash="3" * 64),
                    control=800, variant=950)
            current = assess(memory, plan)
            self.assertEqual(current["status"], "suspended")
            self.assertEqual(current["counterexamples"], ["tie", "small", "worse"])
            self.assertIn("tie", current["evidence"])

    def test_interruption_is_traceable_and_never_treated_as_a_counterexample(self):
        plan = prediction()
        with Memory(self.path) as memory:
            memory.predict(plan)
            with self.assertRaises(ValueError):
                memory.interrupt("t1", " ")
            entry = memory.interrupt("t1", "未完工就发生人工接管")
            self.assertEqual(entry["outcome"], "incomplete")
            self.assertIsNone(entry["result"])
            self.assertEqual(entry["reason"], "未完工就发生人工接管")
            self.assertEqual(memory.interrupt("t1", entry["reason"]), entry)
            with self.assertRaises(ValueError):
                memory.record("t1", pair(plan))
            observe(memory, plan | dict(trial_id="valid"))
            with self.assertRaises(ValueError):
                memory.interrupt("valid", "已回执后重送")
        with Memory(self.path) as memory:
            self.assertEqual(memory.review(), [entry])
            self.assertEqual(assess(memory, plan)["evidence"], ["valid"])

    def test_withdrawal_restores_prior_judgment_without_erasing_the_failure(self):
        plan = prediction()
        with Memory(self.path) as memory:
            observe(memory, plan)
            observe(memory, prediction(trial_id="beta", lineage="beta", start_hash="2" * 64))
            before = assess(memory, plan)
            failure = observe(memory, prediction(trial_id="bad"), variant=0.4)
            self.assertEqual(assess(memory, plan)["status"], "suspended")
            withdrawn = memory.withdraw("bad", "采集时误选了目标格")
            self.assertEqual(memory.withdraw("bad", "采集时误选了目标格"), withdrawn)
            with self.assertRaises(ValueError):
                memory.withdraw("bad", "另一个原因")
            self.assertEqual(assess(memory, plan), before)
        with Memory(self.path) as memory:
            audit = memory.history()[-1]
            self.assertEqual(audit["result"], failure["result"])
            self.assertEqual(audit["outcome"], "counterexample")
            self.assertEqual(audit["withdrawal"]["reason"], "采集时误选了目标格")
            with self.assertRaises(ValueError):
                memory.record("bad", pair(plan))
            memory.withdraw("beta", "采集时误选了地图")
            self.assertEqual(assess(memory, plan)["status"], "candidate")
            memory.withdraw("t1", "测量有误")
            self.assertEqual(assess(memory, plan)["status"], "unknown")
            memory.predict(prediction(trial_id="cancelled"))
            memory.withdraw("cancelled", "预测条件有误")
            with self.assertRaises(ValueError):
                memory.record("cancelled", pair(plan))

    def test_exact_context_and_protocol_required_to_pool_evidence(self):
        plan = prediction()
        with Memory(self.path) as memory:
            observe(memory, plan)
            for i, changes in enumerate([
                dict(mode="sandbox"), dict(horizon=30), dict(min_delta=0.01),
                dict(intervention="airflow_tile_pair"),
            ], start=2):
                other = prediction(trial_id=f"t{i}", lineage=f"other{i}", start_hash=str(i) * 64)
                observe(memory, other | changes)
                mixed = assess(memory, plan)
                self.assertEqual(mixed["status"], "unknown")
                self.assertEqual(mixed["lineages"], 0)
                self.assertEqual(len(mixed["protocols"]), i)
                self.assertEqual(assess(memory, plan, **changes)["evidence"], [f"t{i}"])
            selected = assess(memory, plan, mode="branch", horizon=60, min_delta=0.1,
                              intervention="airflow_tile")
            self.assertEqual(selected["status"], "candidate")
            self.assertEqual(selected["evidence"], ["t1"])
            observe(memory, prediction(trial_id="failure", mode="sandbox"), variant=0.5)
            self.assertEqual(assess(memory, plan)["status"], "suspended")
            self.assertEqual(assess(memory, plan, mode="sandbox")["status"], "suspended")

    def test_strict_version_context_and_source_separation(self):
        plan = prediction(context={"power_ok": True}, horizon=1)
        with Memory(self.path) as memory:
            observe(memory, plan)
            for differences in [
                dict(version="v2"), dict(source="game"), dict(context={"power_ok": 1}),
                dict(context={"power_ok": True, "passage": "closed"}),
                dict(context={"power_ok": "unknown"}), dict(context={}),
            ]:
                self.assertEqual(assess(memory, plan, **differences)["evidence"], [])
            with self.assertRaises(ValueError):
                memory.predict(prediction(trial_id="bogus", intervention=""))
            for filters in [dict(horizon=True), dict(horizon=1.0), dict(min_delta=True),
                            dict(min_delta=float("nan")), dict(intervention=" "), dict(mode="bad")]:
                with self.subTest(filters=filters), self.assertRaises(ValueError):
                    assess(memory, plan, **filters)

    def test_interleaved_trials_can_be_audited_as_of_each_completed_event(self):
        plan = prediction()
        other = prediction(trial_id="beta", lineage="beta", start_hash="2" * 64)
        with Memory(self.path) as memory:
            memory.predict(plan)
            memory.predict(other)
            memory.predict(plan)  # a replay must not advance the sequence
            first = memory.record("beta", pair(other))
            self.assertEqual(first["sequence"], {"plan": 2, "result": 3})
            memory.record("t1", pair(plan))
            memory.withdraw("t1", "来源不可信")
        with Memory(self.path) as memory:
            self.assertEqual(memory.history(through=3)[0]["outcome"], "pending")
            self.assertEqual(assess(memory, plan, through=2)["status"], "unknown")
            self.assertEqual(assess(memory, plan, through=3)["status"], "candidate")
            self.assertEqual(assess(memory, plan, through=4)["status"], "supported")
            self.assertEqual(assess(memory, plan, through=5)["status"], "candidate")
            self.assertEqual(memory.history()[0]["sequence"]["withdrawal"], 5)

    def test_cli_reviews_without_creating_a_missing_database_or_writing_an_existing_one(self):
        def review():
            return subprocess.run(
                [sys.executable, "-B", "-m", "oni_ai.memory", str(self.path), "--review"],
                capture_output=True, encoding="utf-8", check=False,
            )

        missing = review()
        self.assertNotEqual(missing.returncode, 0)
        self.assertNotIn(str(self.path), missing.stderr)
        self.assertFalse(self.path.exists())
        with Memory(self.path) as memory:
            observe(memory, prediction())
            expected = memory.predict(prediction(trial_id="等待"))
        before = self.path.read_bytes()
        inspected = review()
        self.assertEqual(inspected.returncode, 0, inspected.stderr)
        self.assertEqual(json.loads(inspected.stdout), [expected])
        self.assertEqual(self.path.read_bytes(), before)

    def test_refuse_non_memory_databases_and_save_files(self):
        save = self.path.with_suffix(".sav")
        with self.assertRaises(ValueError):
            with Memory(save):
                pass
        self.assertFalse(save.exists())
        with sqlite3.connect(self.path) as foreign:
            foreign.execute("CREATE TABLE unrelated (id INTEGER PRIMARY KEY)")
        foreign.close()
        before = self.path.read_bytes()
        with self.assertRaises(ValueError):
            with Memory(self.path):
                pass
        self.assertEqual(self.path.read_bytes(), before)

    def test_refuse_hard_link_aliases(self):
        db = self.path.with_name("learning.sqlite")
        with Memory(db) as memory:
            memory.predict(prediction())
        alias = self.path.with_name("alias.sqlite")
        try:
            os.link(db, alias)
        except PermissionError:
            self.skipTest("该临时目录禁止创建硬链接，须在允许硬链接的目录复验")
        with self.assertRaises(ValueError):
            with Memory(alias):
                pass

    def test_correcting_mistyped_lineage_requires_an_audited_withdrawal(self):
        plan = prediction(lineage="typo")
        corrected = prediction(trial_id="correction", lineage="alpha")
        with Memory(self.path) as memory:
            observe(memory, plan)
            with self.assertRaises(ValueError):
                memory.predict(corrected)
            memory.withdraw("t1", "殖民地代号录入有误")
            observe(memory, corrected)
            self.assertEqual(assess(memory, plan)["evidence"], ["correction"])
            self.assertEqual(memory.history()[0]["plan"]["lineage"], "typo")

    def test_explicit_intervention_must_match_the_frozen_intervention(self):
        plan = prediction(intervention="paired_tiles")
        with Memory(self.path) as memory:
            memory.predict(plan)
            with self.assertRaises(ValueError):
                memory.record("t1", pair(plan, intervention="single_tile"))
            matching = pair(plan, intervention="paired_tiles")
            self.assertEqual(memory.record("t1", matching)["outcome"], "support")

    def test_new_memory_does_not_replace_an_existing_neighbouring_file(self):
        journal = self.path.with_name("memory.db-journal")
        journal.write_bytes(b"belongs to another project")
        with self.assertRaises(ValueError):
            with Memory(self.path):
                pass
        self.assertEqual(journal.read_bytes(), b"belongs to another project")
        self.assertFalse(self.path.exists())
