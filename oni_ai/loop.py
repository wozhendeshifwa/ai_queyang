"""One local entry for the offline learning demonstration and ordinary player."""

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from oni_ai.benchmark import benchmark
from oni_ai.learning_report import describe, describe_review, review
from oni_ai.memory import Memory
from oni_ai.planner import decide
from oni_ai.simulate import PROTOCOLS, observe, predict_trial, scenario, trial


def _rounds():
    # Only the observations and their grouping are fixed. The planner sees
    # neither material_kg nor conductance when it chooses whether to test.
    supply = scenario(11, oxygen_g=700, co2_fraction=0.05, material_kg=0)
    ventilation = scenario(13)
    return [
        [supply],
        [supply, scenario(12, oxygen_g=700, co2_fraction=0.05)],
        [ventilation],
        [ventilation, scenario(14), scenario(15, conductance=0)],
        [scenario(16)],
    ]


def _replan(memory, unseen, through):
    # This is a decision comparison, never a dispatched construction order.
    options = dict(actions_left=1, experiments_left=0, ticks_left=60)
    result = dict(decision=decide(unseen, memory=memory, budget=options, through=through),
                  budget=options, through=through)
    for topic, protocol in PROTOCOLS.items():
        result[topic] = memory.assess(
            topic=topic, context=unseen["context"], version=unseen["version"], source="offline",
            mode=protocol["mode"], horizon=60, min_delta=protocol["min_delta"],
            intervention=protocol["intervention"], through=through,
        )
    return result


def demo(memory, steps=None):
    """Reconstruct the original choices from the prefix visible at each turn."""
    saved = memory.history()
    if any(not item["trial_id"].startswith("demo-v1-") or item["withdrawal"]
           or item["plan"]["source"] != "offline" for item in saved):
        raise ValueError("需要本演示的独立经验库")
    unseen = observe(scenario(90, oxygen_g=500, co2_fraction=0.4))
    remaining = dict(actions_left=0, experiments_left=6, ticks_left=720)
    report = dict(source="offline", status="pending", decisions=[], trials=[], pending=[],
                  budget=remaining, unseen=unseen, replanning=[_replan(memory, unseen, 0)])
    through = 0
    for group in _rounds():
        # Predeclare the entire round before reading any result. This makes
        # both replications blind even if we restart after the first one.
        selected = []
        for state in group:
            obs = observe(state)
            choice = decide(obs, memory=memory, budget=remaining, through=through)
            turn = dict(lineage=obs["lineage"], metrics=obs["metrics"], through=through,
                        budget=remaining.copy(), decision=choice)
            report["decisions"].append(turn)
            if choice["kind"] == "experiment":
                turn["trial_id"] = f"demo-v1-{state['seed']}"
                position = len(report["trials"]) + len(selected)
                if position < len(saved) and saved[position]["trial_id"] != turn["trial_id"]:
                    raise ValueError("档案与演示不符")
                entry = predict_trial(state, choice, memory, trial_id=turn["trial_id"])
                if entry["sequence"]["plan"] != through + len(selected) + 1:
                    raise ValueError("预测顺序与演示不符")
                remaining["experiments_left"] -= choice["cost"]["experiments"]
                remaining["ticks_left"] -= choice["cost"]["ticks"]
                selected.append((state, choice, entry))
        through += len(selected)
        for state, choice, entry in selected:
            if entry["outcome"] == "pending" and steps is not None:
                if not steps:
                    report["pending"] = [row["plan"] for row in memory.history()
                                         if row["outcome"] == "pending"]
                    return report
                steps -= 1
            pair = trial(state, choice, memory, trial_id=entry["trial_id"])
            through += 1
            if max(pair["sequence"].values()) != through:
                raise ValueError("回读顺序与演示不符")
            report["trials"].append(pair)
            report["replanning"].append(_replan(memory, unseen, through))
    stop = decide(dict(unseen, takeover=True), memory=memory, budget=remaining)
    report["decisions"].append(dict(lineage=unseen["lineage"], budget=remaining.copy(), decision=stop))
    report["status"] = "stopped"
    report["comparison"] = _compare()
    return report


def _compare():
    # Keep the public regression split and all its costs out of the demo ledger.
    result = benchmark(policy=decide)
    identical = all(r["baseline"]["kind"] == r["learned"]["kind"] for r in result["unseen"])
    result["explanation"] = ("空库和学习后在所有未见世界做出相同选择，已有局势和候选足以决定行动。"
                             if identical else "两组选择有差异，需逐项核对指标、阈值、误差和成本。")
    return result


def _site_decision(probe, lineage, memory):
    state, mode = probe["state"], probe["mode"]
    budget = dict(actions_left=0, experiments_left=1, ticks_left=120, modes=[mode])
    expected_topic = "airflow" if mode == "sandbox" else "oxygen"
    reason = "没有符合条件的观测点"
    for place in state["sites"]:
        metrics = state["metrics"].copy()
        site = place["site"]
        if mode == "sandbox":
            # A single binary reading is a reason to investigate, never a
            # measurement of the 300-tick outcome.
            gas = place["gas"]
            if (gas["gas"] is not True or gas["cell"] != site["gas_cell"]
                    or gas["element"] != "CarbonDioxide"):
                continue
            metrics.update(co2_fraction=1.0)
        observation = dict(metrics=metrics, context=place["context"], world_id=probe["world_id"],
                           version=probe["version"], lineage=lineage, source="game",
                           tick=probe["tick"], paused=False, emergency=False, takeover=False)
        choice = decide(observation, memory=memory, budget=budget)
        if choice["kind"] in ("pause", "stop"):
            return dict(status="blocked", decision=choice, reason=choice["reason"])
        if choice["kind"] != "experiment" or choice["topic"] != expected_topic:
            reason = choice["reason"] if choice["kind"] == "wait" else "当前实验权限不适合该课题"
            continue
        if mode == "sandbox":
            choice["sources"].append("probe:single_co2_reading")
            choice["reason"] = "通道封闭，上格一次读到二氧化碳，需用成对观察核对持续影响"
        else:
            choice["sources"].append("probe:oxygen_and_supply")
            choice["expected"] = "相对维持原样，目标格终点纯氧增加至少 50 克"
        return dict(status="proposed", decision=choice, site=site)
    return dict(status="skipped", reason=reason)


def research(probe, *, db_path, trial_id, lineage, host=None):
    """Select at most one real pair from a lab survey. Only lab can admit or verify a run."""
    from oni_ai._isolation_paths import local_path
    from oni_ai.lab import LocalHost, inspect_trial, run_pair

    if probe.get("status") in ("blocked", "incomplete"):
        return dict(status=probe["status"], reason=probe["reason"])
    if (probe.get("source") != "game" or probe.get("mode") not in ("branch", "sandbox")
            or not probe.get("state") or probe["state"].get("version") != probe.get("version")):
        return dict(status="blocked", reason="game_survey_required")
    if probe.get("status") is not None or any(
        row.get("connected", True) is not True or row.get(flag, False) is not False
        for row in (probe, probe["state"]) for flag in ("paused", "emergency", "takeover", "stale")
    ):
        return dict(status="blocked", reason="unsafe_survey")
    if probe["state"]["missing"]:
        return dict(status="blocked", reason=probe["state"]["missing"])
    db_path = local_path(db_path, experiment=True)
    exists = db_path.exists()
    with Memory(db_path if exists else ":memory:", read_only=exists) as memory:
        entries = memory.history()
        if any(item["plan"]["source"] != "game" for item in entries):
            return dict(status="blocked", reason="separate_game_database_required")
        for item in entries:
            if item["trial_id"] == trial_id:
                plan = item["plan"]
                if (plan["lineage"] != lineage
                        or any(plan[k] != probe[k] for k in ("version", "start_hash", "mode"))):
                    return dict(status="blocked", reason="trial_conflict")
                return inspect_trial(db_path, trial_id, source="game")
        proposal = _site_decision(probe, lineage, memory)
    if proposal["status"] != "proposed":
        return proposal
    if type(host) is not LocalHost:
        return dict(proposal, status="blocked", reason="independent_host_required")
    start = (probe["tick"] // 300 + 2) * 300 if probe["mode"] == "sandbox" else None
    return run_pair(proposal["decision"], trial_id=trial_id, lineage=lineage, version=probe["version"],
                    site=proposal["site"], start_hash=probe["start_hash"], start_tick=start,
                    db_path=db_path, host=host)


def main():
    if sys.argv[1:2] == ["player"]:
        from oni_ai.player import main as player
        return player(sys.argv[2:])
    parser = argparse.ArgumentParser(description="在本机演示学习、经营殖民地或复盘经验。")
    commands = parser.add_subparsers(dest="mode", required=True)
    commands.add_parser("player", help="普通桥会话、经营、回读和接管")
    run = commands.add_parser("demo", help="离线演示，无需游戏或模型")
    run.add_argument("--database", type=Path, help="专用离线经验库，沿用原路径可恢复")
    run.add_argument("--steps", type=int, help="本次最多新增的成对结果数量，0 只登记下一轮预测")
    audit = commands.add_parser("review", help="只读复盘已有经验库")
    audit.add_argument("--database", type=Path, required=True)
    for command in (run, audit):
        command.add_argument("--json", action="store_true", help="输出 UTF-8 JSON")
    args = parser.parse_args()
    try:
        if args.mode == "review":
            report = review(args.database)
            render = describe_review
        else:
            if args.steps is not None and (args.steps < 0 or not args.database
                                           or str(args.database) == ":memory:"):
                parser.error("--steps 需要非负整数及 --database")
            with Memory(args.database or ":memory:") as memory:
                report = demo(memory, args.steps)
            render = describe
        output = json.dumps(report, ensure_ascii=False, allow_nan=False) if args.json else render(report)
        sys.stdout.buffer.write((output + "\n").encode())
        return 0
    except (ValueError, OSError, sqlite3.Error, KeyError, TypeError):
        sys.stderr.buffer.write("操作未完成，请核对专用经验库、参数和运行环境。\n".encode())
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
