"""Public learning entry, local data only. No game, service or credentials."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


def invoke(*arguments, code=0):
    result = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", "-m", "oni_ai.loop", *arguments],
        capture_output=True, cwd=Path(__file__).resolve().parents[1], timeout=15,
    )
    if result.returncode != code:
        raise AssertionError(result.stderr.decode() + result.stdout.decode())
    return json.loads(result.stdout)


class DemoTests(unittest.TestCase):
    def test_autonomous_topics_evidence_and_replanning_on_a_fixed_unseen_colony(self):
        report = invoke("demo", "--json")
        self.assertEqual(report["source"], "offline")
        results = report["trials"]
        self.assertEqual({(r["plan"]["topic"], r["plan"]["mode"]) for r in results},
                         {("airflow", "sandbox"), ("oxygen", "branch")})
        self.assertTrue(all(r["plan"]["sources"] and r["plan"]["start_hash"] for r in results))
        self.assertTrue(any(d["decision"]["kind"] == "wait" and "同源" in d["decision"]["reason"]
                            for d in report["decisions"]))
        self.assertIn("incomplete", [r["outcome"] for r in results])
        self.assertEqual(results[-1]["outcome"], "counterexample")
        checks = report["replanning"]
        self.assertEqual([p["decision"]["topic"] for p in (checks[0], checks[-2], checks[-1])],
                         ["oxygen", "airflow", "oxygen"])
        self.assertEqual(checks[-2]["decision"]["assessment"]["lineages"], 2)
        self.assertEqual(checks[-1]["airflow"]["status"], "suspended")
        self.assertNotIn(report["unseen"]["lineage"], [r["plan"]["lineage"] for r in results])
        self.assertEqual(report["decisions"][-1]["decision"]["kind"], "stop")

    def test_a_new_process_recovers_predeclared_blind_checks_without_recharging_them(self):
        from oni_ai.memory import Memory

        with TemporaryDirectory() as work:
            db = Path(work) / "learning.db"
            args = ["demo", "--json", "--database", db]
            pause = invoke(*args, "--steps", "3")
            self.assertEqual(pause["status"], "pending")
            self.assertEqual(len(pause["trials"]), 3)
            self.assertEqual(len(pause["pending"]), 2)
            self.assertEqual(pause["budget"], dict(actions_left=0, ticks_left=120, experiments_left=1))
            with Memory(db, read_only=True) as memory:
                self.assertEqual([item["plan"] for item in memory.history()[-2:]], pause["pending"])
                self.assertEqual(memory.history()[-1]["outcome"], "pending")
            after = invoke(*args)
            self.assertEqual(after["budget"], pause["budget"])
            self.assertEqual(after["status"], "stopped")
            self.assertEqual(after["trials"][:3], pause["trials"])
            self.assertEqual(after["replanning"], invoke("demo", "--json")["replanning"])
            replay = invoke(*args)
            self.assertEqual(replay["trials"], after["trials"])
            with Memory(db, read_only=True) as memory:
                self.assertEqual(len(memory.history()), 5)
                self.assertLess(memory.history()[-1]["sequence"]["plan"],
                                memory.history()[-2]["sequence"]["result"])

    def test_a_checkpoint_requires_a_persistent_database(self):
        result = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-m", "oni_ai.loop", "demo",
             "--database", ":memory:", "--steps", "0"],
            cwd=Path(__file__).resolve().parents[1], capture_output=True)
        self.assertNotEqual(result.returncode, 0)

    def test_public_report_separates_decision_changes_from_any_actual_improvement(self):
        proc = subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "oni_ai.loop", "demo"],
                              cwd=Path(__file__).resolve().parents[1], capture_output=True, check=True)
        text = proc.stdout.decode()
        for phrase in ("离线推演", "独立沙盒", "分支预演", "同源", "事前预测", "未完成", "复验",
                       "反例", "独立来源", "https://", "未见", "无提升", "相同选择", "接管", "预算"):
            self.assertIn(phrase, text[:3000])
        comparison = invoke("demo", "--json")["comparison"]
        self.assertEqual(comparison["totals"]["airflow"]["no_gain"], 3)
        self.assertEqual(comparison["totals"]["oxygen"]["incomplete"], 2)
        self.assertEqual(comparison["totals"]["oxygen"]["gain"], 0)
        self.assertEqual(len(comparison["unseen"]), 7)
        self.assertIn("相同选择", comparison["explanation"])


class LabTests(unittest.TestCase):
    def test_probe_can_only_suggest_a_site_without_a_supervised_host(self):
        from oni_ai.loop import research

        with TemporaryDirectory() as work:
            options = dict(db_path=Path(work) / "memory.db", trial_id="one", lineage="ab" * 16)
            sample = dict(source="game", version="766861+", mode="sandbox", world_id="cd" * 16,
                          tick=115, start_hash="e" * 64, state=dict(
                              version="766861+", missing=[], metrics=dict(oxygen_g=650),
                              sites=[dict(site=dict(gas_cell=25, barrier_cell=15, lower_cell=5),
                                          gas=dict(element="CarbonDioxide", gas=True, cell=25),
                                          context=dict(passage="closed", lower_co2="low"))]))
            proposal = research(sample, **options)
            self.assertEqual(proposal["status"], "blocked")
            self.assertEqual(proposal["reason"], "independent_host_required")
            self.assertEqual(proposal["decision"]["topic"], "airflow")
            self.assertEqual(proposal["decision"]["mode"], "sandbox")
            self.assertNotIn("result", proposal)
            sample["state"]["sites"][0]["gas"]["element"] = "Oxygen"
            self.assertEqual(research(sample, **options)["status"], "skipped")
            sample["mode"] = "branch"
            place = sample["state"]["sites"][0]
            place["site"].update(build_cell=15, material="Cuprite", barrier_cell=26, lower_cell=16)
            sample["state"]["metrics"].update(power_ok=True, algae_kg=55)
            branch = research(sample, **options)
            self.assertEqual(branch["status"], "blocked")
            self.assertEqual(branch["decision"]["topic"], "oxygen")
            self.assertEqual(branch["decision"]["mode"], "branch")
            self.assertIn("终点", branch["decision"]["expected"])
            self.assertEqual(research(dict(sample, source="controlled"), **options)["status"], "blocked")
            sample["state"]["missing"] = ["no_power"]
            self.assertIn("no_power", research(sample, **options)["reason"])
            self.assertEqual(research(dict(status="incomplete", reason="timeout"), **options)["status"],
                             "incomplete")
            self.assertEqual(list(Path(work).iterdir()), [])
            sample["state"]["missing"] = []
            for flag in ("takeover", "stale", "emergency", "paused"):
                stopped = research(dict(sample, **{flag: True}), **options)
                self.assertEqual(stopped["reason"], "unsafe_survey")
                self.assertNotIn("decision", stopped)
            invoke("demo", "--database", options["db_path"], "--steps", "0", "--json")
            self.assertEqual(research(sample, **options)["reason"], "separate_game_database_required")


class ReviewTests(unittest.TestCase):
    def test_read_only_review_distinguishes_pending_incomplete_and_game_predictions(self):
        from oni_ai.memory import Memory

        with TemporaryDirectory() as work:
            db = Path(work) / "learning.db"
            invoke("demo", "--database", db, "--steps", "1", "--json")
            with Memory(db) as memory:
                plan = dict(memory.history()[0]["plan"], trial_id="separate", source="game",
                            version="766861+", lineage="test", start_hash="0" * 64)
                memory.predict(plan)
            before = db.read_bytes()
            rows = invoke("review", "--database", db, "--json")
            self.assertEqual([r["outcome"] for r in rows], ["incomplete", "pending", "pending"])
            self.assertEqual(rows[-1]["source"], "game")
            self.assertEqual(rows[-1]["assessment"]["lineages"], 0)
            self.assertIsNone(rows[-1]["readings"])
            self.assertFalse(rows[-1]["verified_game_pair"])
            rejected = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", "-m", "oni_ai.loop", "demo", "--database", db],
                cwd=Path(__file__).resolve().parents[1], capture_output=True)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertEqual(before, db.read_bytes())
