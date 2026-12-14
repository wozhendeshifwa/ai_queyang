"""Local, append-only predictions and paired observations."""

import argparse
import json
import re
import sqlite3
import stat
import sys
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path


def _encode(data: object) -> str:
    try:
        text = json.dumps(data, sort_keys=True, allow_nan=False, ensure_ascii=False)
        if json.loads(text) != data:
            raise ValueError("只接受无损 JSON 数据")
        return text
    except (TypeError, RecursionError) as error:
        raise ValueError("需要有效的 JSON 对象") from error


_TOPICS = {"airflow": ("co2_fraction", "lower"), "oxygen": ("oxygen_g", "higher")}


def _known(value) -> bool:
    return (type(value) is str and bool(value.strip()) and value == value.strip()
            and value.casefold() != "unknown" and "\x00" not in value)


def _number(value) -> bool:
    return type(value) in (float, int) and abs(value) <= sys.float_info.max


def _context_known(context) -> bool:
    if type(context) is not dict or not context:
        return False
    options = {"lower_co2": ("low", "high"), "passage": ("open", "closed")}
    for key, value in context.items():
        if not _known(key) or not (_known(value) or _number(value) or type(value) is bool):
            return False
        if key in options and value not in options[key]:
            return False
    return True


def _validate_plan(plan: dict) -> None:
    if type(plan) is not dict:
        raise ValueError("需要事前预测对象")
    for field in ("trial_id", "topic", "version", "lineage", "reason", "start_hash"):
        if not _known(plan.get(field)):
            raise ValueError(f"{field} 缺失或未知")
    if _TOPICS.get(plan["topic"]) != (plan.get("metric"), plan.get("direction")):
        raise ValueError("课题、指标、方向不一致")
    if plan.get("source") not in ("offline", "game") or plan.get("mode") not in ("branch", "sandbox"):
        raise ValueError("来源或实验模式无效")
    if not _context_known(plan.get("context")):
        raise ValueError("缺少已知的适用条件")
    if not re.fullmatch("[0-9a-f]{64}", plan["start_hash"]):
        raise ValueError("起点需要小写 SHA-256")
    if type(plan.get("horizon")) is not int or plan["horizon"] <= 0:
        raise ValueError("观察期限必须是正整数")
    delta = plan.get("min_delta")
    if not _number(delta) or delta <= 0 or (plan["topic"] == "airflow" and delta > 1):
        raise ValueError("最小改善量超出指标范围")
    if "intervention" in plan and not _known(plan["intervention"]):
        raise ValueError("干预方案必须是非空标识")
    sources = plan.get("sources", [])
    if type(sources) is not list or not all(_known(item) for item in sources):
        raise ValueError("资料依据应为字符串列表")
    if plan.keys() & {"control", "variant", "result", "outcome", "withdrawal"}:
        raise ValueError("事前预测不能包含实验结果")


_COMPARABLE = {
    "trial_id", "topic", "context", "lineage", "version", "source", "mode",
    "start_hash", "horizon", "metric", "direction", "min_delta", "intervention",
}


def _intervention(plan: dict) -> str:
    default = "airflow_tile" if plan["topic"] == "airflow" else "oxygen_diffuser"
    return plan.get("intervention", default)


def _match_plan(plan: dict, data: dict, required: set, extra: set) -> None:
    if type(data) is not dict or not required <= data.keys():
        raise ValueError("缺少对照、候选或可比较的观测字段")
    if data.keys() - _COMPARABLE - extra:
        raise ValueError("包含未知字段或非完整观测，请用 interrupt 归档中断")
    for field in _COMPARABLE & data.keys():
        expected = _intervention(plan) if field == "intervention" else plan[field]
        if _encode(data[field]) != _encode(expected):
            raise ValueError(f"{field} 与事前预测不符")


def _reading(plan: dict, arm: dict) -> Fraction:
    if (plan["metric"] == "co2_fraction"
            and plan.get("aggregation") == "co2_ticks_per_sample"):
        measurements = arm.get("measurements")
        if type(measurements) is not dict:
            raise ValueError("缺少通风观测计数")
        count, samples = measurements.get("co2_ticks"), measurements.get("samples")
        # The offline model records one sample per second, the game bridge records five.
        expected = plan["horizon"] * (1 if plan["source"] == "offline" else 5)
        if (type(count) is not int or type(samples) is not int or samples != expected
                or not 0 <= count <= samples or count / samples != arm["value"]):
            raise ValueError("通风观测计数与期限或读数不一致")
        return Fraction(count, samples)
    return Fraction(str(arm["value"]))


def measured_gain(plan: dict, control: dict, variant: dict) -> Fraction:
    """Signed change in the predicted direction, before rounding or thresholding."""
    delta = _reading(plan, variant) - _reading(plan, control)
    return -delta if plan["direction"] == "lower" else delta


def _validate_pair(plan: dict, result: dict) -> None:
    _match_plan(plan, result, {"source", "version", "lineage", "control", "variant"},
                {"control", "variant", "costs", "measurements"})
    ids = []
    for arm in (result["control"], result["variant"]):
        _match_plan(plan, arm, {"start_hash", "horizon", "value"},
                    {"value", "evidence_id", "costs", "measurements"})
        value = arm["value"]
        if not _number(value) or value < 0 or (plan["topic"] == "airflow" and value > 1):
            raise ValueError("指标观测值越界")
        _reading(plan, arm)
        if "evidence_id" in arm:
            if not _known(arm["evidence_id"]):
                raise ValueError("观测编号无效")
            ids.append(arm["evidence_id"])
    if ids and (len(ids) != 2 or ids[0] == ids[1]):
        raise ValueError("需要两个不同的观测编号")


def _check_path(path: Path) -> None:
    """Check a dedicated local SQLite file and its SQLite-managed siblings."""
    if (".." in path.parts or path.anchor.startswith("\\\\")
            or path.suffix.casefold() == ".sav"
            or any(":" in part or part.endswith((" ", ".")) for part in path.parts[1:])):
        raise ValueError("需要专用本地经验库路径")
    for item in (*path.parents, path, *(Path(str(path) + suffix)
                                        for suffix in ("-journal", "-wal", "-shm"))):
        try:
            info = item.lstat()
        except FileNotFoundError:
            continue
        attributes = getattr(info, "st_file_attributes", 0)
        if stat.S_ISLNK(info.st_mode) or attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("经验库路径不能经过重定向")
        if item.parent == path.parent:
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("经验库和日志必须是独立普通文件")
            if item != path and not path.exists():
                raise ValueError("新经验库的日志路径已有其他文件")


class Memory:
    def __init__(self, db_path: str | Path, *,
                 game_verifier: Callable[[dict, dict], bool] | None = None,
                 read_only: bool = False):
        self._game_verifier = game_verifier
        if str(db_path) != ":memory:" or read_only:
            path = Path(db_path).absolute()
            _check_path(path)
            mode = "ro" if read_only else "rwc"
            self._db = sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True)
        else:
            self._db = sqlite3.connect(":memory:")
        try:
            self._open(read_only)
        except BaseException:
            self.close()
            raise

    def _open(self, read_only: bool) -> None:
        with self._db:
            if not read_only:
                self._db.execute("BEGIN IMMEDIATE")
            application = self._db.execute("PRAGMA application_id").fetchone()[0]
            if application == 0x4F4E494D:  # SQLite file tag ONIM
                return
            if read_only or application or self._db.execute("SELECT 1 FROM sqlite_schema").fetchone():
                raise ValueError("非本项目经验库")
            self._db.execute("PRAGMA application_id = 0x4F4E494D")
            self._db.execute("""
                CREATE TABLE events (
                    seq INTEGER PRIMARY KEY, trial_id TEXT NOT NULL,
                    kind TEXT NOT NULL, body TEXT NOT NULL, UNIQUE(trial_id, kind)
                )
            """)
            self._db.execute("""
                CREATE TABLE observations (
                    evidence_id TEXT PRIMARY KEY, trial_id TEXT NOT NULL
                )
            """)

    def close(self) -> None:
        self._db.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _check_origin(self, plan: dict) -> None:
        prior = self._db.execute("""
            SELECT json_extract(body, '$.lineage') FROM events AS prediction
            WHERE kind = 'plan' AND json_extract(body, '$.source') = ?
                AND json_extract(body, '$.start_hash') = ?
                AND NOT EXISTS (
                    SELECT 1 FROM events AS retraction
                    WHERE retraction.trial_id = prediction.trial_id
                        AND retraction.kind = 'withdrawal'
                )
        """, (plan["source"], plan["start_hash"]))
        if any(row[0].casefold() != plan["lineage"].casefold() for row in prior):
            raise ValueError("同一起点已经登记为其他殖民地")

    def _verify_and_claim(self, plan: dict, encoded: str) -> None:
        trial_id = plan["trial_id"]
        result = json.loads(encoded)
        _validate_pair(plan, result)
        if plan["source"] == "game":
            if ("evidence_id" not in result["control"]
                    or self._game_verifier is None
                    or self._game_verifier(plan, json.loads(encoded)) is not True):
                raise ValueError("游戏实测缺少隔离宿主核验或两条独立观测编号")
        if "evidence_id" in result["control"]:
            try:
                self._db.executemany(
                    "INSERT INTO observations VALUES(?, ?)",
                    [(result[arm]["evidence_id"], trial_id)
                     for arm in ("control", "variant")],
                )
            except sqlite3.IntegrityError as error:
                raise ValueError("观测已用于其他试验") from error

    def _append(self, trial_id: str, kind: str, body: dict) -> dict:
        if not _known(trial_id):
            raise ValueError("试验编号无效")
        encoded = _encode(body)
        with self._db:
            self._db.execute("BEGIN IMMEDIATE")
            events, sequence = {}, {}
            for key, data, seq in self._db.execute(
                "SELECT kind, body, seq FROM events WHERE trial_id = ?", (trial_id,)
            ):
                events[key] = data
                sequence[key] = seq
            if kind != "plan" and "plan" not in events:
                raise ValueError("缺少事前预测")
            if kind in events:
                if events[kind] != encoded:
                    raise ValueError(f"{kind} 与已有记录冲突")
                return self._entry(trial_id, events, sequence)
            if "withdrawal" in events:
                raise ValueError("已撤回的试验不能补写结果")
            if kind in ("result", "interruption") and {"result", "interruption"} & events.keys():
                raise ValueError("已归档的试验不能更改结果")
            if kind == "plan":
                self._check_origin(json.loads(encoded))
            elif kind == "result":
                self._verify_and_claim(json.loads(events["plan"]), encoded)
            cursor = self._db.execute(
                "INSERT INTO events(trial_id, kind, body) VALUES(?, ?, ?)",
                (trial_id, kind, encoded),
            )
            events[kind] = encoded
            sequence[kind] = cursor.lastrowid
            return self._entry(trial_id, events, sequence)

    def predict(self, plan: dict) -> dict:
        _validate_plan(plan)
        return self._append(plan["trial_id"], "plan", plan)

    def record(self, trial_id: str, result: dict) -> dict:
        if type(result) is not dict or result.get("control") is result.get("variant"):
            raise ValueError("对照与候选必须是两条独立观测")
        return self._append(trial_id, "result", result)

    def interrupt(self, trial_id: str, reason: str) -> dict:
        if not _known(reason):
            raise ValueError("需要具体的中断原因")
        return self._append(trial_id, "interruption", {"reason": reason})

    def withdraw(self, trial_id: str, reason: str) -> dict:
        if not _known(reason):
            raise ValueError("需要具体的撤回原因")
        return self._append(trial_id, "withdrawal", {"reason": reason})

    def review(self) -> list[dict]:
        """Pending, interrupted or disconfirming trials, in prediction order."""
        return [entry for entry in self.history() if entry["outcome"] != "support"]

    @staticmethod
    def _entry(trial_id: str, events: dict, sequence: dict) -> dict:
        plan = json.loads(events["plan"])
        result = json.loads(events["result"]) if "result" in events else None
        outcome, reason = "pending", "等待成对观测"
        if "interruption" in events:
            outcome, reason = "incomplete", json.loads(events["interruption"])["reason"]
        if result is not None:
            delta = measured_gain(plan, result["control"], result["variant"])
            if delta >= Fraction(str(plan["min_delta"])):
                outcome, reason = "support", "达到事前预测的最小改善量"
            else:
                outcome, reason = "counterexample", "未达到事前预测的最小改善量"
        return dict(trial_id=trial_id, plan=plan, result=result, sequence=sequence,
                    outcome=outcome, reason=reason,
                    withdrawal=json.loads(events.get("withdrawal", "null")))

    def history(self, *, through: int | None = None) -> list[dict]:
        if through is not None and (type(through) is not int or through < 0):
            raise ValueError("事件序号必须是非负整数")
        trials = {}
        for trial_id, kind, body, seq in self._db.execute(
            "SELECT trial_id, kind, body, seq FROM events WHERE ? IS NULL OR seq <= ? ORDER BY seq",
            (through, through),
        ):
            events, sequence = trials.setdefault(trial_id, ({}, {}))
            events[kind] = body
            sequence[kind] = seq
        return [self._entry(tid, *events) for tid, events in trials.items()]

    def assess(self, *, topic: str, context: dict, version: str, source: str,
               mode: str | None = None, horizon: int | None = None,
               min_delta: float | None = None, intervention: str | None = None,
               through: int | None = None) -> dict:
        """Recompute a judgment. A partial query may narrow, never pool protocols."""
        condition = dict(topic=topic, context=context, version=version, source=source)
        filters = dict(mode=mode, horizon=horizon, min_delta=min_delta, intervention=intervention)
        if mode is not None and mode not in ("branch", "sandbox"):
            raise ValueError("实验模式无效")
        if horizon is not None and (type(horizon) is not int or horizon <= 0):
            raise ValueError("观察期限必须是正整数")
        if min_delta is not None and (not _number(min_delta) or min_delta <= 0):
            raise ValueError("最小改善量必须为正数")
        if intervention is not None and not _known(intervention):
            raise ValueError("干预方案必须是非空标识")
        protocols = []
        matches = []
        for entry in self.history(through=through):
            if entry["withdrawal"] or entry["outcome"] not in ("support", "counterexample"):
                continue
            plan = entry["plan"]
            if any(_encode(plan[field]) != _encode(value) for field, value in condition.items()):
                continue
            protocol = dict(mode=plan["mode"], horizon=plan["horizon"], min_delta=plan["min_delta"],
                            intervention=_intervention(plan))
            if any(value is not None and protocol[key] != value for key, value in filters.items()):
                continue
            if protocol not in protocols:
                protocols.append(protocol)
            matches.append(entry)
        lineages = len({entry["plan"]["lineage"].casefold() for entry in matches
                        if entry["outcome"] == "support"}) if len(protocols) == 1 else 0
        failures = [e["trial_id"] for e in matches if e["outcome"] == "counterexample"]
        if failures:
            status, reason = "suspended", "存在有效反例，暂停旧建议"
        elif len(protocols) > 1:
            status, reason = "unknown", "多个实验方案不可合计，请指定模式、期限、改善幅度和干预方案"
        elif lineages >= 2:
            status, reason = "supported", "已有至少两个独立殖民地支持"
        elif lineages:
            status, reason = "candidate", "待其他独立殖民地复验"
        else:
            status, reason = "unknown", "当前条件没有可比较的完整观测"
        return dict(status=status, reason=reason, lineages=lineages, protocols=protocols,
                    counterexamples=failures, evidence=[entry["trial_id"] for entry in matches])


def main() -> int:
    parser = argparse.ArgumentParser(description="只读查询本地经验库，输出 UTF-8 JSON")
    parser.add_argument("database", type=Path, help="已有数据库")
    parser.add_argument("--review", action="store_true", help="只列待测、中断和反例")
    args = parser.parse_args()
    try:
        with Memory(args.database, read_only=True) as memory:
            data = memory.review() if args.review else memory.history()
            sys.stdout.buffer.write((_encode(data) + "\n").encode("utf-8"))
    except (sqlite3.Error, OSError, ValueError, KeyError, TypeError):
        sys.stderr.buffer.write("经验库不存在、不可读或格式有误。\n".encode("utf-8"))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
