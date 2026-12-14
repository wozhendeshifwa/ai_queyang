"""An external suggestion can rank an existing candidate, never describe a command."""

import json


def _unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("提案不能有重复字段")
    return result


def preferred_action(raw: str | None, observation: dict, actions: list[dict]) -> str | None:
    if type(raw) is not str or len(raw) > 2048:
        return None
    try:
        if len(raw.encode("utf-8")) > 2048:
            return None
        data = json.loads(raw, object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        return None
    fields = {"tick", "version", "world_id"}
    if "session" in observation:
        fields.add("session")
    if type(data) is not dict or data.keys() != fields | {"action_id"}:
        return None
    for field in fields:
        if type(data[field]) is not (int if field == "tick" else str):
            return None
        if data[field] != observation.get(field):
            return None
    if type(data["action_id"]) is str and any(a["id"] == data["action_id"] for a in actions):
        return data["action_id"]
    return None
