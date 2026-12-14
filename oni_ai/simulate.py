"""Paired, synthetic gas experiments. No game files or network required."""

import argparse
import hashlib
import json
import random
import sqlite3
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from oni_ai.memory import Memory

VERSION = "offline-gas-v2"
PROTOCOLS = {
    "airflow": dict(mode="sandbox", metric="co2_fraction", direction="lower", min_delta=0.1,
                    aggregation="co2_ticks_per_sample", intervention="airflow_tile",
                    reason="换透气砖应降低床边二氧化碳占比"),
    "oxygen": dict(mode="branch", metric="oxygen_g", direction="higher", min_delta=50.0,
                   intervention="oxygen_diffuser", reason="新增制氧设备应提高目标区平均氧气质量"),
}


def scenario(seed: int, *, lower_co2="low", passage="closed", co2_fraction=0.55,
             oxygen_g=1300, algae_kg=55, power_ok=True, conductance=1.0,
             material_kg=200, sensor_ticks=600) -> dict:
    """A serializable synthetic snapshot. Copies share the original seed."""
    state = dict(seed=seed, conductance=conductance, source="offline", version=VERSION,
                material_kg=material_kg, sensor_ticks=sensor_ticks,
                context=dict(lower_co2=lower_co2, passage=passage),
                metrics=dict(co2_fraction=co2_fraction, oxygen_g=oxygen_g,
                             algae_kg=algae_kg, power_ok=power_ok, food_kcal=12000,
                             dupes=3, beds=3))
    _validate(state)
    return state


def _validate(state: dict) -> None:
    def bounded(value, limit=1_000_000):
        return type(value) in (float, int) and 0 <= value <= limit

    if (type(state) is not dict or set(state) != {
            "seed", "conductance", "material_kg", "sensor_ticks", "context",
            "source", "version", "metrics"}
            or state["source"] != "offline" or state["version"] != VERSION
            or type(state["seed"]) is not int or not 0 <= state["seed"] < 2**63
            or type(state["sensor_ticks"]) is not int or not bounded(state["sensor_ticks"])
            or not bounded(state["material_kg"]) or not bounded(state["conductance"], 1)):
        raise ValueError("需要有效的离线快照、来源与模型版本")
    context = state["context"]
    if (type(context) is not dict or set(context) != {"lower_co2", "passage"}
            or context["lower_co2"] not in ("low", "high")
            or context["passage"] not in ("closed", "open")):
        raise ValueError("未知通路或气体条件")
    m = state["metrics"]
    if (type(m) is not dict or set(m) != {"co2_fraction", "oxygen_g", "algae_kg",
                                        "power_ok", "food_kcal", "dupes", "beds"}
            or type(m["power_ok"]) is not bool or not bounded(m["co2_fraction"], 1)
            or not all(bounded(m[k]) for k in ("oxygen_g", "algae_kg", "food_kcal"))
            or any(type(m[k]) is not int or not bounded(m[k]) for k in ("dupes", "beds"))):
        raise ValueError("离线快照的观测缺失或越界")


def observe(state: dict) -> dict:
    _validate(state)
    lineage = f"synthetic-{state['seed']}"
    actions = [dict(id="dig", kind="dig", cell=40, status="planned")]
    for cell, building in enumerate(("Bed", "GasPermeableMembrane", "MineralDeoxidizer"), 41):
        actions.append(dict(id=building, kind="build", cell=cell, status="planned",
                            building=building, material="SandStone" if cell == 41 else "Cuprite"))
    return dict(world_id=lineage, lineage=lineage, version=VERSION, source="offline",
                tick=0, cycle=1, paused=False, takeover=False, emergency=False,
                context=state["context"].copy(), metrics=state["metrics"].copy(), actions=actions)


def _digest(obj: dict) -> str:
    data = json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def _run(snapshot: str, plan: dict, variant: bool) -> dict:
    state = json.loads(snapshot)
    horizon = plan["horizon"]
    rng = random.Random(state["seed"])
    context = state["context"]
    local = state["metrics"]["co2_fraction"]
    lower = rng.uniform(0, 0.06) if context["lower_co2"] == "low" else rng.uniform(0.9, 1)
    # A fractional accumulator yields a binary sensor reading per simulated second.
    phase = rng.random()
    co2_ticks = 0
    # Accumulate whole-zone mass. Dividing every tick can flip a 50 g/cell threshold.
    cells = 30
    oxygen_mass = state["metrics"]["oxygen_g"] * cells
    mass_sum = 0
    oxygen_route = plan["topic"] == "oxygen"
    construction = variant and plan["mode"] == "branch"
    delay = 5 if construction else 0
    funded = not construction or state["material_kg"] >= 100
    completed = funded and horizon >= delay
    samples = min(horizon, state["sensor_ticks"])
    running = 0
    for tick in range(horizon):
        active = variant and funded and tick >= delay
        if context["passage"] == "open" or (active and not oxygen_route):
            local += (lower - local) * 0.12 * state["conductance"]
        phase += local
        if phase >= 1:
            phase -= 1
            co2_ticks += int(tick < samples)
        output = 0
        if (active and oxygen_route and oxygen_mass < 1800 * cells and state["metrics"]["power_ok"]
                and (running + 1) * 550 / 1000 <= state["metrics"]["algae_kg"]):
            running += 1
            output = 500
        oxygen_mass = max(0, oxygen_mass + output - 100 * state["metrics"]["dupes"])
        if tick < samples:
            mass_sum += oxygen_mass
    value = mass_sum / (cells * horizon) if oxygen_route else co2_ticks / horizon
    if not completed or samples < horizon or samples <= delay:
        value = None
    return dict(start_hash=_digest(state), horizon=horizon, value=value,
                costs=dict(actions=int(variant), material_kg=100 if construction and completed else 0,
                           build_ticks=min(delay, horizon) if funded else 0,
                           energy_j=120 * running, algae_kg=550 * running / 1000),
                measurements=dict(samples=samples, completed=completed, co2_ticks=co2_ticks,
                                  oxygen_sum_g=mass_sum / cells, running_ticks=running))


def _report(entry: dict) -> dict:
    result = entry.pop("result")
    if result is not None:
        return dict(entry, source="offline", failure=None, elapsed_ns=result["costs"]["elapsed_ns"],
                    control=result["control"], variant=result["variant"])
    # Only decode our own interruption format. Other interruptions are terminal too.
    reason, marker, payload = entry["reason"].partition("\noffline-v1 ")
    if marker:
        summary = json.loads(payload)
        entry["reason"] = reason
        return dict(entry, source="offline", failure=summary["failure"],
                    control=summary["control"], variant=summary["variant"],
                    elapsed_ns=summary["elapsed_ns"])
    return dict(entry, source="offline", failure="interrupted", control=None,
                variant=None, elapsed_ns=None)


def predict_trial(state: dict, decision: dict, memory: Memory, *, trial_id: str | None = None) -> dict:
    """Commit the prediction without observing either arm."""
    obs = observe(state)

    if (type(decision) is not dict or decision.get("kind", "experiment") != "experiment"
            or decision.get("topic") not in ("airflow", "oxygen")
            or decision.keys() & {"control", "variant", "result", "outcome", "withdrawal"}):
        raise ValueError("需要明确的离线试验方案")
    topic = decision["topic"]
    plan = dict(PROTOCOLS[topic], source="offline", version=VERSION, lineage=obs["lineage"],
                context=obs["context"], start_hash=_digest(state), topic=topic, horizon=60)
    for field in ("mode", "reason", "sources", "horizon", "min_delta", "predictions"):
        if field in decision:
            plan[field] = decision[field]
    if type(plan["horizon"]) is not int or not 1 <= plan["horizon"] <= 600:
        raise ValueError("试验期限应在 1 至 600 秒以内")
    if trial_id is None:
        trial_id = decision.get("trial_id", _digest(plan))
    plan["trial_id"] = trial_id
    for field in plan.keys() & decision.keys():
        if plan[field] != decision[field]:
            raise ValueError(f"{field} 与起点或试验方案不符")
    return memory.predict(plan)


def trial(state: dict, decision: dict, memory: Memory, *, trial_id: str | None = None) -> dict:
    existing = predict_trial(state, decision, memory, trial_id=trial_id)
    plan = existing["plan"]
    if existing["withdrawal"]:
        raise ValueError("已撤回的预测不可重新执行")
    if existing["outcome"] != "pending":
        return _report(existing)
    snapshot = json.dumps(state, allow_nan=False)
    start = perf_counter_ns()
    control = _run(snapshot, plan, False)
    variant = _run(snapshot, plan, True)
    elapsed_ns = perf_counter_ns() - start
    result = dict(source="offline", version=VERSION, lineage=plan["lineage"],
                  control=control, variant=variant, costs=dict(elapsed_ns=elapsed_ns))
    if variant["value"] is None:
        if not variant["measurements"]["completed"]:
            failure, reason = "construction", "材料不足或观察期内未完成施工"
        else:
            failure = "missing"
            reason = ("缺少建成后的观测" if variant["costs"]["build_ticks"] == plan["horizon"]
                      else "传感器缺测，观察期不完整")
        # Memory.interrupt accepts text only. Keep the bounded summary for audit.
        details = dict(failure=failure, control=control, variant=variant, elapsed_ns=elapsed_ns)
        entry = memory.interrupt(plan["trial_id"], reason + "\noffline-v1 " + json.dumps(details))
    else:
        entry = memory.record(plan["trial_id"], result)
    return _report(entry)


def main() -> int:
    parser = argparse.ArgumentParser(description="在临时经验库中运行一次离线成对推演")
    parser.add_argument("--topic", choices=PROTOCOLS, default="airflow")
    parser.add_argument("--mode", choices=("sandbox", "branch"))
    parser.add_argument("--seed", type=int, default=13)
    parser.add_argument("--lower-co2", choices=("low", "high"), default="low")
    parser.add_argument("--passage", choices=("open", "closed"), default="closed")
    parser.add_argument("--oxygen-g", type=float, default=700)
    parser.add_argument("--algae-kg", type=float, default=55)
    parser.add_argument("--no-power", action="store_true")
    parser.add_argument("--material-kg", type=float, default=200)
    parser.add_argument("--sensor-ticks", type=int, default=600)
    args = parser.parse_args()
    try:
        state = scenario(args.seed, lower_co2=args.lower_co2, passage=args.passage,
                         oxygen_g=args.oxygen_g, algae_kg=args.algae_kg, power_ok=not args.no_power,
                         material_kg=args.material_kg, sensor_ticks=args.sensor_ticks)
        plan = dict(topic=args.topic, mode=args.mode or PROTOCOLS[args.topic]["mode"])
        with TemporaryDirectory() as work, Memory(Path(work) / "trial.db") as memory:
            pair = trial(state, plan, memory)
        sys.stdout.buffer.write((json.dumps(pair, ensure_ascii=False) + "\n").encode())
    except (ValueError, sqlite3.Error, OSError):
        sys.stderr.buffer.write("离线输入越界或临时经验库不可用。\n".encode())
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
