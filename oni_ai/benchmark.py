"""Evaluate a fixed decision rule with empty or trained, read-only experience."""

import argparse
import hashlib
import json
import sqlite3
import sys
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

from oni_ai.memory import Memory, measured_gain
from oni_ai.simulate import PROTOCOLS, observe, scenario, trial


def frozen_worlds(*, cohort: int = 0) -> dict:
    """Versioned, public regression fixtures. Never split copies of a seed."""
    if type(cohort) is not int or not 0 <= cohort < 2**55:
        raise ValueError("组号须为零至 2**55 之间的整数，不含上限")
    offset = cohort * 256

    def air(seed, **changes):
        return dict(topic="airflow", state=scenario(offset + seed, **changes))

    def oxygen(seed, **changes):
        return dict(topic="oxygen", state=scenario(offset + seed, co2_fraction=0.05, oxygen_g=700, **changes))

    return dict(
        train=[air(101), air(102), air(103, lower_co2="high"), oxygen(104), oxygen(105)],
        unseen=[air(201), air(202, conductance=0), air(203, lower_co2="high"),
                oxygen(204), oxygen(205, passage="open"), oxygen(206, material_kg=0),
                oxygen(207, sensor_ticks=8)],
    )


BUILDING = {"airflow": "GasPermeableMembrane", "oxygen": "MineralDeoxidizer"}
BUDGET = dict(experiments_left=0, ticks_left=60, actions_left=1)


def _predict(case: dict, memory: Memory, policy) -> dict:
    observation = observe(case["state"])
    topic = case["topic"]
    action = next(a for a in observation["actions"] if a.get("building") == BUILDING[topic])
    observation["actions"] = [action.copy()]
    protocol = PROTOCOLS[topic]
    evidence = memory.assess(topic=topic, context=observation["context"], source="offline",
                             version=observation["version"], mode=protocol["mode"], horizon=60,
                             min_delta=protocol["min_delta"], intervention=protocol["intervention"])
    if policy is None:
        kind = "act" if evidence["status"] == "supported" else "wait"
        reason = evidence["reason"]
    else:
        choice = policy(observation, memory=memory, budget=BUDGET.copy())
        kind, reason = choice["kind"], choice["reason"]
        if kind not in ("wait", "act") or (kind == "act" and choice.get("action") != action):
            raise ValueError("评测限于维持现状或执行本组指定的候选")
    return dict(kind=kind, reason=reason, evidence=evidence["evidence"], status=evidence["status"])


def _score(pair: dict, predictions: dict) -> dict:
    row = dict(topic=pair["plan"]["topic"], lineage=pair["plan"]["lineage"], pair=pair)
    complete = pair["outcome"] != "incomplete"
    selected = {}
    for name, choice in predictions.items():
        build = choice["kind"] == "act"
        arm = selected[name] = pair["variant"] if build else pair["control"]
        error = int(build != (pair["outcome"] == "support")) if complete else None
        row[name] = dict(choice, error=error, value=arm["value"], costs=arm["costs"])
    if complete:
        delta = measured_gain(pair["plan"], selected["baseline"], selected["learned"])
        row["gain"] = float(delta)
        threshold = Fraction(str(pair["plan"]["min_delta"]))
        row["comparison"] = "gain" if delta >= threshold else "loss" if delta <= -threshold else "no_gain"
    else:
        row.update(gain=None, comparison="incomplete")
    return row


def _totals(rows: list[dict]) -> dict:
    totals = {}
    for topic in PROTOCOLS:
        group = [r for r in rows if r["topic"] == topic]
        if not group:
            continue
        counts = {label: sum(r["comparison"] == label for r in group)
                  for label in ("gain", "loss", "no_gain", "incomplete")}
        counts["measured"] = len(group) - counts["incomplete"]
        for name in ("baseline", "learned"):
            errors = sum(r[name]["error"] for r in group if r[name]["error"] is not None)
            costs = {k: sum(r[name]["costs"][k] for r in group) for k in group[0][name]["costs"]}
            counts[name] = dict(errors=errors, costs=costs)
        totals[topic] = counts
    return totals


def benchmark(*, policy=None, worlds: dict | None = None) -> dict:
    split = json.loads(json.dumps(worlds if worlds is not None else frozen_worlds(), allow_nan=False))
    seen = set()
    for group in ("train", "unseen"):
        if not split.get(group):
            raise ValueError("训练组与未见组均不可为空")
        for case in split[group]:
            if case["topic"] not in PROTOCOLS:
                raise ValueError("未知评测课题")
            lineage = observe(case["state"])["lineage"]
            if lineage in seen:
                raise ValueError("同源世界不可重复参评或跨组")
            seen.add(lineage)
    fingerprint = hashlib.sha256(json.dumps(split, sort_keys=True).encode()).hexdigest()
    training, unseen = [], []
    with TemporaryDirectory() as work:
        empty, learned = Path(work) / "empty.db", Path(work) / "trained.db"
        with Memory(empty), Memory(learned) as memory:
            for case in split["train"]:
                pair = trial(case["state"], {"topic": case["topic"]}, memory)
                training.append(dict(lineage=pair["plan"]["lineage"], trial_id=pair["trial_id"],
                                     topic=case["topic"], mode=pair["plan"]["mode"],
                                     outcome=pair["outcome"], failure=pair["failure"],
                                     costs=pair["variant"]["costs"], elapsed_ns=pair["elapsed_ns"]))
        # Freeze every choice before running even the first held-out pair.
        with Memory(empty, read_only=True) as base, Memory(learned, read_only=True) as updated:
            predictions = [
                dict(baseline=_predict(case, base, policy), learned=_predict(case, updated, policy))
                for case in split["unseen"]
            ]
        with Memory(Path(work) / "evaluation.db") as evaluation:
            for case, choices in zip(split["unseen"], predictions, strict=True):
                # Evaluate ordinary construction, even when a sandbox informed the decision.
                decision = dict(topic=case["topic"], mode="branch", predictions=choices)
                pair = trial(case["state"], decision, evaluation)
                unseen.append(_score(pair, choices))
    return dict(source="offline", split_hash=fingerprint, budget=BUDGET.copy(),
                policy="supported_only" if policy is None else "custom",
                training=training, unseen=unseen, totals=_totals(unseen),
                limitations=["合成小样本，仅比较指定单步干预与维持现状",
                             "公开固定世界只作回归，不能证明原生表现或泛化能力"])


def main() -> int:
    parser = argparse.ArgumentParser(description="在冻结的离线世界上比较空库与仅采用复验建议的策略")
    parser.add_argument("--cohort", type=int, default=0, help="复核组号，默认 0")
    args = parser.parse_args()
    try:
        report = benchmark(worlds=frozen_worlds(cohort=args.cohort))
        sys.stdout.buffer.write((json.dumps(report, ensure_ascii=False) + "\n").encode())
    except (ValueError, sqlite3.Error, OSError):
        sys.stderr.buffer.write("离线评测未完成，请核对输入与临时经验库。\n".encode())
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
