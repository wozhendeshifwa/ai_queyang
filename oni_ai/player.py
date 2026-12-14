"""Observe, decide and verify one ordinary game order at a time."""

import argparse
import json
import sqlite3
import sys
import time

from oni_ai._bridge import budget, connect, Halt, identifier, prepare, status, takeover
from oni_ai.memory import Memory
from oni_ai.planner import decide


def emit(event):
    line = json.dumps(event, ensure_ascii=False, allow_nan=False)
    sys.stdout.buffer.write((line + "\n").encode())
    sys.stdout.buffer.flush()


def _expansion_cells(obs):
    metrics = obs["metrics"]
    if (type(metrics.get("beds")) is not int or type(metrics.get("dupes")) is not int
            or not 0 <= metrics["beds"] < metrics["dupes"]
            or any(t["kind"] == "dig" for t in obs["tasks"])
            or any(a.get("building") == "Bed" for a in obs["actions"])):
        return []
    return obs.get("bed_clearance", [])


def _verify_site(bridge, action, colony, observed_at, expanding):
    obs = bridge.observe(cell=action["cell"])
    if obs["tick"] - colony["tick"] > 25 or time.monotonic() - observed_at > 5:
        raise Halt("stale_colony_observation")
    metrics = colony["metrics"]
    target = obs["target"]
    if (target["cell"] != action["cell"] or target["world_index"] != obs["active_world"]
            or target["visible"] <= 0 or target.get("reachable", True) is not True
            or target["solid"] is not (action["kind"] == "dig")
            or action not in obs["actions"] or obs["emergency"] or obs["paused"]
            or metrics["dupes"] != obs["metrics"]["dupes"]
            or metrics["beds"] != obs["metrics"]["beds"]):
        raise Halt("site_changed")
    if action["kind"] == "build" and obs["resources_kg"].get(action["material"], 0) <= 0:
        raise Halt("short_material")
    if expanding and (target["element"] != "SandStone" or target["foundation"] is not False
                      or action["cell"] not in _expansion_cells(obs)):
        raise Halt("unsafe_clearance")
    return target


def _follow(state, obs):
    previous = state["task"]
    matches = [t for t in obs["tasks"] if t["task_id"] == previous["task_id"]]
    keys = ("id", "kind", "cell", "material", "building")
    if len(matches) != 1 or any(matches[0].get(k) != previous.get(k) for k in keys):
        raise Halt("unknown_task")
    task = matches[0]
    if task["status"] == "completed":
        state["task"] = None
        return "completed", task, "已核实完工，按新局势重新规划"
    if task["status"] not in ("accepted", "blocked"):
        raise Halt("unknown_task")
    state["task"] = task
    if (task["status"] != previous["status"] or
            any(task.get(k, 0) > previous.get(k, 0) for k in ("progress", "delivered_kg"))):
        state["since"] = obs["tick"]
    if task["status"] == "blocked":
        if task.get("reason") == "short_material":
            return "await_material", task, "等候补货并复核材料送达量，保留原蓝图"
        if task.get("reason") == "unreachable":
            return "check_route", task, "检查工位通路，等候可达后再观察进度"
        raise Halt("unknown_block")
    if obs["tick"] - state["since"] >= state["stall_ticks"]:
        return "stalled", task, "施工和送达量无进展，停止排单，核查工人和优先级"
    return "working", task, "等待下一次施工回读"


def _pause(bridge, obs, op):
    owned = bridge.state["owns_pause"]
    if op == "resume":
        if not owned or not obs["paused"] or obs["emergency"] or obs["metrics"].get("oxygen_g", 0) < 100:
            return "resume_denied"
    elif obs["paused"]:
        return "paused" if owned else "player_pause"
    elif bridge.state["status"] == "idle":
        bridge.send("arm")
    bridge.send(op)
    if bridge.observe()["paused"] is not (op == "pause"):
        raise Halt("pause_not_verified")
    return "paused" if op == "pause" else "resumed"


def step(bridge, memory, args, scan):
    state = bridge.state
    observed_at = time.monotonic()
    obs = bridge.observe()
    state.setdefault("stall_ticks", args.stall_ticks)
    state.setdefault("start_tick", obs["tick"])
    state.setdefault("start_time", time.monotonic())
    for key, amount, default in (("seconds", args.seconds, 120), ("actions_left", args.actions, 1)):
        previous = state.get(key, default if amount is None else amount)
        state[key] = previous if amount is None else min(amount, previous)
    record = dict(source=obs["source"], world_id=obs["world_id"], version=obs["version"])
    while True:
        obs["dig_targets"] = _expansion_cells(obs) if args.expand_bed else args.dig_target
        remaining = budget(state)
        choice = decide(obs, memory=memory, budget=remaining)
        if (not scan or state["task"] or obs["paused"] or not remaining["ticks_left"]
                or choice["kind"] in ("stop", "pause")):
            break
        record["map"] = bridge.scan_map()
        scan = False
        observed_at = time.monotonic()
        obs = bridge.observe()
    record.update(metrics=obs["metrics"])
    if args.expand_bed:
        record.update(dig_candidates=sum(a["kind"] == "dig" for a in obs["actions"]),
                      bed_clearance=obs.get("bed_clearance", []))
    if choice["kind"] == "stop":
        raise Halt(choice["reason"])
    if obs["paused"]:
        return dict(record, event=_pause(bridge, obs, "pause"), next="保留现有暂停，不派发任务")
    if choice["kind"] == "pause":
        return dict(record, event=_pause(bridge, obs, "pause"), decision=choice)
    if state["task"]:
        event, task, follow = _follow(state, obs)
        return dict(record, event=event, task=task, decision=state["decision"], next=follow)

    if not remaining["actions_left"] or not remaining["ticks_left"]:
        return dict(record, event="budget_exhausted", next="经营预算已耗尽，不再派发任务")
    record.update(decision=choice)
    if choice["kind"] != "act":
        return dict(record, event="wait")
    if state["status"] == "idle":
        bridge.send("arm")
    action = choice["action"]
    expanding = args.expand_bed and action["kind"] == "dig"
    site = _verify_site(bridge, action, obs, observed_at, expanding)
    fields = {key: action[key] for key in ("cell", "building", "material") if key in action}
    if expanding:
        fields["purpose"] = "bed"
        choice["reason"] = "缺床且暂时没有建床候选，挖开邻近的单格砂岩"
        choice["expected"] = "腾出两格宽的空间，回读后复核建材与床铺位置"
        choice["sources"].append("observation:bed_clearance")
    state["decision"] = choice
    bridge.send(action["kind"], **fields)
    return dict(record, event="accepted", task=state["task"], site=site)


def main(argv=None):
    parser = argparse.ArgumentParser(description="连接本机普通游玩桥，按游戏规则施工并核对结果。")
    commands = parser.add_subparsers(dest="op", required=True)
    commands.add_parser("prepare").add_argument("--lineage", type=identifier)
    for op in ("status", "takeover"):
        commands.add_parser(op).add_argument("--session", type=identifier, required=True)
    endpoint = argparse.ArgumentParser(add_help=False)
    endpoint.add_argument("--session", type=identifier, required=True)
    endpoint.add_argument("--lineage", type=identifier, required=True)
    endpoint.add_argument("--source", choices=("game", "controlled"), required=True)
    endpoint.add_argument("--timeout", type=float, default=2)
    for op in ("map", "pause", "resume"):
        commands.add_parser(op, parents=[endpoint])
    run = commands.add_parser("run", parents=[endpoint])
    digging = run.add_mutually_exclusive_group()
    digging.add_argument("--dig-target", type=int, action="append", default=[])
    digging.add_argument("--expand-bed", action="store_true", help="缺床时最多尝试一次安全扩建")
    run.add_argument("--map", action="store_true")
    run.add_argument("--actions", type=int)
    run.add_argument("--seconds", type=int)
    run.add_argument("--interval", type=float, default=0.5)
    run.add_argument("--steps", type=int, default=1)
    run.add_argument("--database")
    run.add_argument("--stall-ticks", type=int, default=300)
    args = parser.parse_args(argv)
    if hasattr(args, "timeout") and not 0 < args.timeout < 10:
        parser.error("等待回执秒数必须介于 0 和 10 之间")
    if args.op == "run" and (not 0 <= args.interval < 10
                             or args.steps <= 0 or args.stall_ticks <= 0
                             or args.actions is not None and args.actions < 0
                             or args.seconds is not None and args.seconds < 0):
        parser.error("预算或等待时间无效")
    try:
        if args.op == "prepare":
            emit(prepare(args.lineage))
            return 0
        if args.op in ("status", "takeover"):
            emit(status(args.session) if args.op == "status" else takeover(args.session))
            return 0
        if args.op != "run":
            with connect(args) as bridge:
                obs = bridge.observe()
                if args.op == "map":
                    report = dict(event="map", map=bridge.scan_map())
                else:
                    report = dict(event=_pause(bridge, obs, args.op))
                bridge.save()
                emit(dict(report, source=obs["source"], tick=bridge.state["tick"],
                          world_id=obs["world_id"], version=obs["version"]))
                return 0
        with (Memory(args.database or ":memory:", read_only=bool(args.database)) as memory,
              connect(args) as bridge):
            for index in range(args.steps):
                if index:
                    time.sleep(args.interval)
                report = step(bridge, memory, args, args.map and not index)
                report.update(seq=bridge.state["seq"], tick=bridge.state["tick"])
                report["budget"] = budget(bridge.state)
                bridge.state["last"] = report
                bridge.save()
                emit(report)
                if (report["event"] in ("budget_exhausted", "stalled", "paused", "player_pause")
                        or not report["budget"]["ticks_left"]):
                    break
        return 0
    except Halt as error:
        emit(dict(event="stop", reason=str(error)))
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError):
        emit(dict(event="stop", reason="invalid_state_or_channel"))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
