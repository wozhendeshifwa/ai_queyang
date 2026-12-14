"""Human-readable views of local learning evidence. Do not infer native success."""

TOPIC = {"airflow": "通风", "oxygen": "供氧"}
MODE = {"branch": "分支预演", "sandbox": "独立沙盒"}
OUTCOME = {"incomplete": "未完成", "support": "支持", "counterexample": "反例", "pending": "待回读"}


def _readings(pair):
    if pair["outcome"] == "incomplete":
        return pair["reason"]
    unit = " 克/格" if pair["plan"]["topic"] == "oxygen" else ""
    return f"对照 {pair['control']['value']:.3f}，候选 {pair['variant']['value']:.3f}{unit}"


def describe(report):
    lines = [
        f"离线推演 · {report['unseen']['version']} · 合成殖民地，无游戏、玩家数据或模型调用",
        "资料仅供提出假设，适用游戏版本待核实。每次事前预测冻结两路各 60 模拟秒。",
    ]
    pairs = {pair["trial_id"]: pair for pair in report["trials"]}
    for turn in report["decisions"]:
        choice = turn["decision"]
        if choice["kind"] != "experiment":
            action = "停手" if choice["kind"] == "stop" else "跳过"
            lines.append(f"{turn['lineage']}  {action}。{choice['reason']}")
            continue
        label = TOPIC[choice["topic"]] + " · " + MODE[choice["mode"]]
        lines.append(f"{turn['lineage']}  {label}。{choice['reason']}。{choice['expected']}。")
        lines.append("  资料  " + "  ".join(choice["sources"]))
        pair = pairs.get(turn["trial_id"])
        if pair:
            lines.append(f"  {OUTCOME[pair['outcome']]}  {_readings(pair)}")
        else:
            lines.append("  待回读  已扣预算，同一数据库可继续。")
    budget = report["budget"]
    lines.append(f"研究预算剩余 {budget['experiments_left']} 组、{budget['ticks_left']} 模拟秒。")
    lines.extend(["", f"跨存档复验 · 固定未见殖民地 {report['unseen']['lineage']}，只比较建议"])
    for i, check in enumerate(report["replanning"]):
        when = report["trials"][i - 1]["plan"]["lineage"] + " 后" if i else "空库"
        chosen = TOPIC.get(check["decision"].get("topic"), "暂缓")
        air = check["airflow"]
        lines.append(f"{when}  优先{chosen}，通风有 {air['lineages']} 个支持的独立来源。{air['reason']}。")
    if "comparison" in report:
        comparison = report["comparison"]
        lines.extend(["", "单独评测 · 冻结训练组和未见组，使用同一规划器"])
        for topic, counts in comparison["totals"].items():
            lines.append(f"{TOPIC[topic]}  提升 {counts['gain']}，退化 {counts['loss']}，"
                         f"无提升 {counts['no_gain']}，未完成 {counts['incomplete']}，"
                         f"决策错误 {counts['baseline']['errors']} → {counts['learned']['errors']}")
        lines.append(comparison["explanation"] + "未完成不计为反例。离线结果不能证明游戏内收益。")
    return "\n".join(lines)


def review(db_path):
    """Read a private ledger and independently cross-check archived game pairs."""
    from oni_ai.lab import inspect_trial
    from oni_ai.memory import Memory

    rows = []
    with Memory(db_path, read_only=True) as memory:
        for entry in memory.history():
            plan = entry["plan"]
            protocol = {key: plan[key] for key in ("topic", "source", "context", "version",
                                                   "mode", "horizon", "min_delta")}
            assessment = memory.assess(**protocol, intervention=plan.get("intervention"))
            result = entry["result"]
            readings = {arm: result[arm]["value"] for arm in ("control", "variant")} if result else None
            verified = False
            if plan["source"] == "game" and result:
                try:
                    audit = inspect_trial(db_path, entry["trial_id"], source="game")
                    verified = audit["status"] == "completed" and audit["result"] == result
                except (OSError, ValueError, KeyError, TypeError):
                    # A database copied without its trial archive is insufficient.
                    pass
            rows.append(dict(**protocol, trial_id=entry["trial_id"], lineage=plan["lineage"],
                             outcome=entry["outcome"], reason=entry["reason"].splitlines()[0],
                             sources=plan.get("sources", []), withdrawal=entry["withdrawal"],
                             readings=readings, verified_game_pair=verified, assessment=assessment))
    return rows


def describe_review(rows):
    lines = ["经验复盘 · 按预测顺序列出，独立来源数按当前有效记录重算"]
    if not rows:
        lines.append("暂无预测或成对观测。")
    for row in rows:
        evidence = "离线推演"
        if row["source"] == "game":
            evidence = "游戏成对记录已核对" if row["verified_game_pair"] else "游戏成对记录未核实"
        status = "已撤回" if row["withdrawal"] else OUTCOME[row["outcome"]]
        lines.append(f"{row['trial_id']}  {evidence} · {row['version']} · {TOPIC[row['topic']]} · "
                     f"{MODE[row['mode']]} · {status}  {row['reason']}")
        if row["readings"]:
            lines.append(f"  对照 {row['readings']['control']:.3f}，候选 {row['readings']['variant']:.3f}")
        summary = row["assessment"]
        lines.append(f"  库内同条件独立支持 {summary['lineages']}，{summary['reason']}。")
    return "\n".join(lines)
