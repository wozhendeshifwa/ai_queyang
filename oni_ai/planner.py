"""One read-only decision over a current observation. Never sends a command."""

import argparse
import json
import re
import sqlite3
import sys

from oni_ai.knowledge import Knowledge
from oni_ai.memory import Memory
from oni_ai.proposals import preferred_action


def _number(value, maximum=sys.float_info.max):
    return type(value) in (float, int) and 0 <= value <= maximum


def _known(value):
    return (type(value) is str and value and value == value.strip()
            and value.casefold() != "unknown" and "\x00" not in value)


def _complete(context):
    return (context.get("passage") in ("open", "closed")
            and context.get("lower_co2") in ("high", "low")
            and all(_known(k) and (_known(v) or type(v) is bool
                                   or (type(v) in (float, int) and _number(abs(v))))
                    for k, v in context.items()))


def _assess(memory, through, obs, plan):
    protocol = dict(topic=plan["topic"], source=obs["source"], version=obs["version"],
                    context=obs["context"], min_delta=plan["min_delta"],
                    intervention=plan["intervention"], horizon=60)
    # Switching environments cannot clear a veto or create a new lineage.
    # Only the mode-specific assessment can supply positive evidence.
    assessment = memory.assess(**protocol, mode=plan["mode"], through=through)
    caution = memory.assess(**protocol, through=through)
    if caution["status"] == "suspended":
        return caution
    history = memory.history(through=through)
    same_origin = [row for row in history if not row["withdrawal"]
                   and row["plan"]["lineage"].casefold() == obs["lineage"].casefold()]
    for row in same_origin:
        trial = row["plan"]
        if (row["outcome"] in ("pending", "incomplete")
                and all(trial.get(k, plan["intervention"] if k == "intervention" else None) == v
                        for k, v in protocol.items())):
            return dict(assessment, status="pending", reason="先核对同源未决或中断实验",
                        evidence=[row["trial_id"]])
    matching_ids = set(caution["evidence"])
    repeated = [row["trial_id"] for row in same_origin if row["trial_id"] in matching_ids]
    if repeated and assessment["status"] != "supported":
        return dict(assessment, status="repeat", reason="同源复验不能增加独立证据",
                    evidence=repeated)
    return assessment


def _available(obs):
    raw = obs.get("actions", [])
    tasks = obs.get("tasks", [])
    count = obs.get("cell_count", 2**31)
    if type(raw) is not list or type(count) is not int:
        return []
    target = obs.get("target")
    result = []
    identifiers = set()
    for a in raw:
        if type(a) is not dict or not _known(a.get("id")):
            continue
        if a["id"] in identifiers:
            return []
        identifiers.add(a["id"])
        if (a.get("status") != "planned" or type(a.get("cell")) is not int
                or not 0 <= a["cell"] < count
                or any(a["cell"] == t.get("cell") and not (
                    t["status"] == "completed" and t.get("kind") == "dig"
                    and a.get("kind") == "build" and a.get("building") == "Bed") for t in tasks)
                or target is not None and (a["cell"] != target["cell"]
                                           or target.get("reachable", True) is not True)):
            continue
        if (a.get("kind") == "dig" and a.keys() == {"id", "kind", "status", "cell"}
                and type(obs.get("dig_targets")) is list
                and any(type(c) is int and c == a["cell"] for c in obs["dig_targets"])):
            result.append(a)
        if (a.get("kind") == "build"
                and a.get("building") in ("Bed", "MineralDeoxidizer", "GasPermeableMembrane")
                and _known(a.get("material")) and re.fullmatch(r"[a-zA-Z0-9._-]+", a["material"])
                and not any(t.get("building") == a["building"]
                            and (t["status"] == "blocked" or a["building"] != "Bed")
                            for t in tasks)
                and a.keys() == {"id", "kind", "status", "cell", "building", "material"}):
            result.append(a)
    return result


def _construction(action, reason, expected):
    return dict(kind="act", action=action.copy(), reason=reason, expected=expected,
                cost=dict(actions=1), sources=["observation:actions"],
                stop_if="仅提交一次，等待施工回读，遇接管、失联或受阻即停")


def _safety(obs):
    if (type(obs) is not dict or obs.get("takeover") is not False
            or obs.get("connected", True) is not True or obs.get("stale", False) is not False):
        return "stop", "人工接管、失联或观测过期，不发令"
    if obs.get("emergency") is True:
        return "pause", "观测到紧急情况，请求暂停"
    if (obs.get("emergency") is not False or type(obs.get("paused")) is not bool
            or not all(_known(obs.get(k)) for k in ("world_id", "version", "lineage"))
            or obs.get("source") not in ("game", "offline", "controlled")
            or type(obs.get("tick")) is not int or obs["tick"] < 0):
        return "stop", "观测身份、时序或状态未知"
    metrics = obs.get("metrics")
    if type(metrics) is not dict:
        return "wait", "缺少观测指标"
    # A target scan reports the gas at one cell (none at all for a solid).
    # It says nothing about the breathing conditions of the colony.
    if obs.get("target") is not None:
        target = obs["target"]
        if type(target) is not dict or type(target.get("cell")) is not int or target["cell"] < 0:
            return "stop", "目标格观测无效"
        return None
    if not _number(metrics.get("oxygen_g")):
        return "wait", "缺少有效的氧气读数"
    if metrics["oxygen_g"] < 100:
        return "pause", "氧气读数极低，请求暂停"
    return None


def decide(observation: dict, *, memory: Memory, budget: dict, knowledge=None,
           proposal=None, through: int | None = None) -> dict:
    if safety := _safety(observation):
        return dict(kind=safety[0], reason=safety[1], sources=[])
    tasks = observation.get("tasks", [])
    if type(tasks) is not list or any(type(t) is not dict or t.get("status") not in (
            "accepted", "blocked", "completed") for t in tasks):
        return dict(kind="stop", reason="施工回读不明，等待核实", sources=[])
    if any(t["status"] == "accepted" for t in tasks):
        return dict(kind="wait", reason="已有任务受理，等待施工回读", sources=[])
    metrics = observation["metrics"]
    if type(budget) is not dict or any(type(budget.get(k)) is not int or budget[k] < 0
                                       for k in ("actions_left", "experiments_left", "ticks_left")):
        return dict(kind="wait", reason="缺少有效的剩余预算", sources=[])
    if not budget["ticks_left"]:
        return dict(kind="wait", reason="时间预算已耗尽", sources=[])
    actions = _available(observation) if budget["actions_left"] else []
    preferred = preferred_action(proposal, observation, actions)
    if preferred:
        actions.sort(key=lambda action: action["id"] != preferred)
    context = observation.get("context")
    if type(context) is not dict:
        context = {}
    source = observation["source"]
    modes = budget.get("modes", ["sandbox", "branch"] if source == "offline" else [])
    cannot_test = ""
    if not _complete(context):
        cannot_test = "实验条件未知，继续观察"
    elif budget["ticks_left"] < 120 or not budget["experiments_left"]:
        cannot_test = "预算不足以完成成对实验"
    elif (source == "controlled" or type(modes) is not list or not modes
          or any(m not in ("sandbox", "branch") for m in modes)):
        cannot_test = "没有可用的实验环境"
    candidates = []
    co2 = metrics.get("co2_fraction")
    oxygen = metrics.get("oxygen_g")
    if context.get("passage") == "closed" and _number(co2, 1) and co2 >= 0.2:
        candidates.append((co2, dict(
            topic="airflow", mode="sandbox", metric="co2_fraction", direction="lower",
            min_delta=0.1, intervention="airflow_tile",
            reason="封闭通道积聚二氧化碳",
            expected="相对维持原样，二氧化碳占比降低至少 0.1")))
    algae_cap = budget.get("max_algae_kg", 33)
    fuel = (_number(algae_cap) and algae_cap >= 33 and _number(metrics.get("algae_kg"))
            and metrics["algae_kg"] >= 33)
    needs_supply = type(observation.get("target")) is not dict and _number(oxygen) and oxygen <= 950
    if needs_supply and metrics.get("power_ok") is True and fuel:
        candidates.append((1 - oxygen / 1000, dict(
            topic="oxygen", mode="branch", metric="oxygen_g", direction="higher",
            min_delta=50.0, intervention="oxygen_diffuser",
            reason="氧气不足，需供电与足量藻类",
            expected="相对维持原样，目标区域平均氧气增加至少 50 克/格")))
    research = []
    library = knowledge if knowledge is not None else Knowledge()
    for urgency, idea in candidates:
        evidence = library.search(idea["topic"], version=observation["version"])
        refs = [r["source"] for r in evidence["records"] if r["match"] != "other"]
        if not refs:
            continue
        idea["sources"] = refs
        idea["guidance"] = evidence["status"]
        if evidence["status"] in ("opposed", "conflict"):
            idea["mode"] = "sandbox"
            idea["reason"] += "，资料有异议，需先核对机制"
            urgency += 0.2
        if not cannot_test and idea["mode"] not in modes:
            idea["mode"] = modes[0]
        if _complete(context) and source != "controlled":
            assessment = _assess(memory, through, observation, idea)
        else:
            assessment = dict(status="unknown", reason="无完整可比条件", evidence=[])
        # Score competing needs using a uniform prior. Only verified independent
        # support can improve the ordinary-action ranking. A counterexample vetoes.
        n = assessment["lineages"] if assessment["status"] == "supported" else 0
        idea["priority"] = urgency * (n + 1) / (n + 2)
        idea["assessment"] = assessment
        research.append(idea)
    skipped = {}
    for best in sorted(research, key=lambda idea: idea["priority"], reverse=True):
        assessment = dict(best["assessment"], guidance=best["guidance"], sources=best["sources"])
        topic = best["topic"]
        if assessment["status"] in ("suspended", "pending"):
            skipped[topic] = assessment
            continue
        if ((cannot_test or assessment["status"] == "supported")
                and best["guidance"] not in ("opposed", "conflict")):
            building = "MineralDeoxidizer" if topic == "oxygen" else "GasPermeableMembrane"
            for action in actions:
                if action.get("building") != building:
                    continue
                if topic == "airflow" and context.get("lower_co2") != "low":
                    continue
                step = _construction(action, best["reason"], best["expected"])
                step.update(topic=topic, priority=best["priority"], guidance=best["guidance"],
                            assessment=assessment, skipped=skipped)
                if assessment["status"] == "supported":
                    step["reason"] += "，有同条件的独立复验支持"
                step["sources"].extend(best["sources"])
                return step
        if cannot_test or assessment["status"] not in ("unknown", "candidate"):
            skipped[topic] = assessment
            continue
        best["skipped"] = skipped
        if best["mode"] == "branch":
            best["reason"] += "，分支预演保留本局地形、供料和排程"
        else:
            best["reason"] += "，独立沙盒单独改变一个因素以检查机制"
        cost = dict(ticks=120, experiments=1)
        if best["topic"] == "oxygen":
            cost.update(algae_kg=33, requires_power=True)
        return dict(kind="experiment", **best, horizon=60, context=context.copy(), cost=cost,
                    stop_if="两组各观察 60 秒或遇危险、接管、失联、隔离失效、预算耗尽即停")
    if (type(metrics.get("beds")) is int and type(metrics.get("dupes")) is int
            and 0 <= metrics["beds"] < metrics["dupes"]):
        for action in actions:
            if action.get("building") == "Bed":
                return _construction(action, "已观测到床铺不足", "完工后增加一个床位")
    for action in actions:
        if action["kind"] == "dig":
            return _construction(action, "目标格在本次可挖候选内", "完工后移除目标格障碍")
    reason = "，".join(item["reason"] for item in skipped.values()
                       if item["status"] in ("supported", "suspended", "pending", "repeat"))
    if not reason and needs_supply and (not fuel or metrics.get("power_ok") is not True):
        reason = "制氧需要可核对的供电和至少 33 kg 藻类库存及额度"
    reason = reason or cannot_test
    if any(item["guidance"] in ("opposed", "conflict") for item in skipped.values()):
        reason = "资料有异议，暂缓相关施工。" + reason
    refs = [ref for item in skipped.values() for ref in item["sources"]]
    return dict(kind="wait", reason=reason or "未发现可行且值得验证的假设，继续观察",
                skipped=skipped, sources=refs)


def _demo(name):
    metrics = dict(oxygen_g=650, algae_kg=95, power_ok=True, co2_fraction=0.5,
                   beds=3, dupes=3, food_kcal=6000)
    actions = []
    if name in ("airflow", "bed"):
        metrics["oxygen_g"] = 1300
    if name in ("oxygen", "bed"):
        metrics["co2_fraction"] = 0.05
    if name == "bed":
        metrics["beds"] = 2
        actions = [dict(kind="build", id=f"bed-{cell}", status="planned", cell=cell,
                        building="Bed", material="SandStone") for cell in (8, 16)]
    return dict(world_id="demo", lineage="demo", source="offline", version="demo-v1",
                tick=11, cycle=1, paused=False, emergency=False, takeover=name == "takeover",
                metrics=metrics, context=dict(passage="closed", lower_co2="low"), actions=actions)


def main() -> int:
    parser = argparse.ArgumentParser(description="在合成观测上选择一步，或检索机制资料。默认离线。")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--demo", choices=["mixed", "airflow", "oxygen", "bed", "takeover"],
                      default="mixed", help="离线演示场景，默认 mixed")
    mode.add_argument("--lookup", help="查询通风、供氧或对应英文名")
    parser.add_argument("--local", action="append", default=[], help="本地 UTF-8 txt/srt/vtt")
    parser.add_argument("--local-version", default="unknown", help="本地资料适用版本")
    parser.add_argument("--refresh", action="store_true", help="仅更新本次使用的固定公开资料")
    parser.add_argument("--database", help="只读已有经验库，省略时使用空库")
    parser.add_argument("--proposal", help="可选的限权 JSON 提案")
    parser.add_argument("--ticks", type=int, default=120)
    parser.add_argument("--experiments", type=int, default=1)
    parser.add_argument("--actions", type=int, default=1)
    args = parser.parse_args()
    try:
        if min(args.ticks, args.experiments, args.actions) < 0:
            raise ValueError("预算无效")
        library = Knowledge()
        for path in args.local:
            library.add_local(path, version=args.local_version)
        # Keep network traffic independent of the current situation.
        updates = {topic: library.refresh(topic) for topic in ("airflow", "oxygen")} if args.refresh else {}
        scenario = _demo(args.demo)
        if args.lookup is not None:
            output = library.search(args.lookup, version=scenario["version"])
        else:
            budget = dict(actions_left=args.actions, experiments_left=args.experiments,
                          ticks_left=args.ticks)
            with Memory(args.database or ":memory:", read_only=bool(args.database)) as memory:
                output = decide(scenario, memory=memory, budget=budget, knowledge=library,
                                proposal=args.proposal)
        if updates:
            output["refresh"] = updates
        sys.stdout.buffer.write((json.dumps(output, ensure_ascii=False, allow_nan=False)
                                 + "\n").encode("utf-8"))
        return 0
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
        sys.stderr.buffer.write("资料、预算或经验库无效，请核对输入。\n".encode("utf-8"))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
