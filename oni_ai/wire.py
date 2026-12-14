"""Inspect one short existing wire run. Explicitly opt into one ordinary connection."""

import argparse
import time

from oni_ai._bridge import Halt, budget, connect, identifier
from oni_ai.player import emit


def _survey(bridge, args):
    obs = bridge.observe(cell=args.cell, end_cell=args.end_cell)
    wire = obs["wire"]
    parts = wire["segments"]
    if (wire["cell"] != args.cell or wire["end_cell"] != args.end_cell
            or [p["cell"] for p in parts] != list(range(args.cell, args.end_cell + 1))):
        raise Halt("wrong_span")
    devices = [p["device"] for p in parts if p["device"] and p["device"]["power_cell"] == p["cell"]]
    loads = [d for d in devices if d["building"] == "MineralDeoxidizer"]
    report = {k: obs[k] for k in ("source", "world_id", "version", "active_world", "tick", "wire")}
    report["load"] = loads[0] if len(loads) == 1 else None
    report["ports_present"] = (len(loads) == 1 and any(d["building"] == "ManualGenerator" for d in devices)
                               and any(d["building"].startswith("Battery") for d in devices))
    report["ports_connected"] = (report["ports_present"] and wire["reason"] == "connected"
                                 and wire["linked"] is True and wire["same_circuit"] is True
                                 and parts[0]["circuit"] is not None
                                 and all(d["circuit"] == parts[0]["circuit"] for d in devices))
    return obs, report


def _read_task(state, obs):
    task = state["task"]
    if not task:
        return None
    matches = [t for t in obs["tasks"] if t["task_id"] == task["task_id"]]
    if (task["kind"] != "connect_wire" or len(matches) != 1 or
            any(matches[0].get(k) != task[k] for k in ("kind", "cell", "end_cell", "material", "id"))):
        raise Halt("other_or_unknown_task")
    result = matches[0]
    if result["status"] == "completed":
        state["task"] = None
    elif result["status"] != "accepted":
        raise Halt("wire_unconfirmed")
    return result


def inspect(bridge, args):
    state = bridge.state
    bridge.observe()
    obs, report = _survey(bridge, args)
    emit(dict(report, event="survey"))
    if args.connect is None:
        return
    if args.at and [report["wire"]["segments"][0][k] for k in ("x", "y")] != args.at:
        raise Halt("wrong_start")
    if obs["active_world"] != args.world or obs["emergency"] or obs["paused"] or not report["ports_present"]:
        raise Halt("unsafe_world_or_missing_ports")
    task = _read_task(state, obs)
    if not task and report["wire"]["reason"] == "connected":
        bridge.save()
        return
    if not task:
        fields = dict(cell=args.cell, end_cell=args.end_cell, material=args.connect)
        actions = [a for a in obs["actions"] if a["kind"] == "connect_wire" and
                   all(a[k] == v for k, v in fields.items()) and a["status"] == "planned"]
        if len(actions) != 1 or report["wire"]["reason"] != "disconnected":
            raise Halt("no_wire_candidate:" + report["wire"]["reason"])
        state.setdefault("start_tick", obs["tick"])
        state.setdefault("start_time", time.monotonic())
        state.setdefault("actions_left", 1)
        state.setdefault("stall_ticks", 25)
        state["seconds"] = min(state.get("seconds", args.seconds), args.seconds)
        if not budget(state)["ticks_left"] or not state["actions_left"]:
            raise Halt("no_order_permit")
        if state["status"] == "idle":
            bridge.send("arm")
        state["decision"] = dict(kind="act", action=actions[0], reason="接通明确指定的已有普通电线")
        bridge.send("connect_wire", **fields)
        emit(dict(event="accepted", task=state["task"], budget=budget(state),
                  source=state["source"], world_id=state["world_id"], tick=state["tick"]))
    elif (task["cell"], task["end_cell"], task["material"]) != (args.cell, args.end_cell, args.connect):
        raise Halt("other_wire_task")
    last_phase, last_report = None, 0
    while True:
        obs, report = _survey(bridge, args)
        task = _read_task(state, obs)
        report.update(task=task, budget=budget(state))
        bridge.save()
        load = report["load"]
        if obs["emergency"] or obs["paused"]:
            raise Halt("emergency_or_pause")
        phase = "connected" if report["ports_connected"] else "await_network"
        if phase != last_phase or obs["tick"] - last_report >= 25 or not report["budget"]["ticks_left"]:
            emit(dict(report, event=phase))
            last_phase, last_report = phase, obs["tick"]
        if (report["ports_connected"] and load["powered"] is True and load["active"] is True
                and load["operational"] is True and load["watts_used"] > 0):
            emit(dict(report, event="powered"))
            return
        if not report["budget"]["ticks_left"]:
            raise Halt("power_unconfirmed" if report["ports_connected"] else "network_unconfirmed")
        time.sleep(0.5)


def main():
    parser = argparse.ArgumentParser(description="只读核对普通供氧线，显式指定 --connect 材料后才提交")
    parser.add_argument("--session", type=identifier, required=True)
    parser.add_argument("--lineage", type=identifier, required=True)
    parser.add_argument("--source", choices=("game", "controlled"), required=True)
    parser.add_argument("--cell", type=int, required=True)
    parser.add_argument("--end-cell", type=int, required=True)
    parser.add_argument("--connect", metavar="MATERIAL")
    parser.add_argument("--world", type=int, default=0)
    parser.add_argument("--at", nargs=2, type=int, metavar=("X", "Y"))
    parser.add_argument("--seconds", type=int, default=120)
    parser.add_argument("--timeout", type=float, default=3)
    args = parser.parse_args()
    if (not 0 < args.timeout < 10 or args.seconds <= 0 or args.cell < 0
            or not 1 <= args.end_cell - args.cell <= 5):
        parser.error("只允许从左至右的二至六格，等待期限和预算必须有效")
    try:
        with connect(args) as bridge:
            inspect(bridge, args)
        return 0
    except Halt as error:
        emit(dict(event="stop", reason=str(error)))
    except (OSError, ValueError, TypeError, KeyError):
        emit(dict(event="stop", reason="invalid_state_or_channel"))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
