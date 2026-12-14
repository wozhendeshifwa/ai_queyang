"""Single-writer client for the local, one-packet-at-a-time game bridge."""

from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import tempfile
import time


class Halt(Exception):
    """The caller cannot safely issue another command."""


def identifier(value):
    if not re.fullmatch(r"[0-9a-f]{32}", value):
        raise ValueError("invalid_identifier")
    return value


def channel(session):
    path = Path(tempfile.gettempdir()) / ("oni-ai-" + identifier(session))
    if any(p.is_symlink() or p.is_junction() for p in (path, *path.parents)):
        raise Halt("redirected_channel")
    return path


def prepare(lineage):
    session = secrets.token_hex(16)
    channel(session).mkdir(mode=0o700)
    return dict(session=session, lineage=lineage or secrets.token_hex(16))


def status(session):
    root = channel(session)
    path = root / "player.json"
    state = _decode(path.read_bytes()) if path.exists() else {}
    result = {key: state[key] for key in ("seq", "tick", "source", "world_id", "version",
                                          "last", "map", "task", "owns_pause", "stop_reason") if key in state}
    if not state.get("version"):
        result.pop("source", None)
    if "actions_left" in state:
        result["budget"] = budget(state)
    if state.get("pending"):
        result["pending"] = state["pending"]["op"]
    return dict(result, event="status", ready=(root / "ready").is_file(),
                takeover=(root / "takeover").exists())


def takeover(session):
    path = channel(session) / "takeover"
    path.touch(exist_ok=True)
    return dict(event="takeover_requested", requested=path.is_file())


def _decode(data):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise Halt("duplicate_field")
        return result

    result = json.loads(data, object_pairs_hook=unique)
    if not isinstance(result, dict):
        raise Halt("invalid_packet")
    return result


def _publish(path, obj):
    temp = path.with_name(secrets.token_hex(16) + ".tmp")
    with temp.open("x", encoding="utf8") as handle:
        json.dump(obj, handle, ensure_ascii=False, allow_nan=False)
        handle.flush()
        os.fsync(handle.fileno())
    if path.name == "request.json":
        temp.rename(path)
    else:
        temp.replace(path)


@contextmanager
def connect(args):
    root = channel(args.session)
    if not (root / "ready").is_file():
        raise Halt("not_ready")
    # An OS lock disappears on process death. A stale file alone never grants
    # permission to reissue a packet. Takeover deliberately bypasses this lock.
    with (root / "player.lock").open("a+b") as lock:
        try:
            lock.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise Halt("controller_busy") from exc
        bridge = Bridge(args)
        try:
            if bridge.state.get("pending"):
                bridge.receive()
            elif bridge.reply.exists():
                # A crash after committing the receipt but before retiring it.
                digest = hashlib.sha256(bridge.reply.read_bytes()).hexdigest()
                if digest != bridge.state.get("receipt"):
                    raise Halt("unknown_packet")
                bridge.reply.unlink()
            yield bridge
        except (Halt, OSError, ValueError, TypeError, KeyError, KeyboardInterrupt) as error:
            takeover(args.session)
            if isinstance(error, Halt):
                # Re-read the durable checkpoint. The pending response may have
                # failed validation after part of it had already been examined.
                saved = Bridge(args)
                saved.state.setdefault("stop_reason", str(error))
                saved.save()
            raise


def budget(state):
    elapsed = max((state["tick"] - state["start_tick"]) / 5,
                  time.monotonic() - state["start_time"])
    return dict(actions_left=state["actions_left"], experiments_left=0,
                ticks_left=max(0, math.ceil(state["seconds"] - elapsed)))


class Bridge:
    def __init__(self, args):
        self.root = channel(args.session)
        self.statefile = self.root / "player.json"
        self.reply = self.root / "reply.json"
        self.timeout = args.timeout
        identity = dict(session=args.session, lineage=args.lineage, source=args.source)
        self.state = dict(identity, seq=0, tick=0, status="idle", task=None, owns_pause=False)
        if self.statefile.exists():
            self.state = _decode(self.statefile.read_bytes())
            if any(self.state[k] != v for k, v in identity.items()):
                raise Halt("identity_changed")

    def save(self):
        _publish(self.statefile, self.state)

    def send(self, op, **fields):
        state = self.state
        if not (self.root / "ready").is_file() or (self.root / "takeover").exists():
            raise Halt("takeover_or_disconnected")
        path = self.root / "request.json"
        if path.exists() or self.reply.exists() or (self.root / "writing").exists():
            raise Halt("unknown_packet")
        packet = dict(op=op, session=state["session"], seq=state["seq"] + 1, **fields)
        if state["seq"]:
            packet.update(world_id=state["world_id"], tick=state["tick"])
        if op in ("build", "dig", "connect_wire"):
            if state["actions_left"] <= 0 or state["task"] or not budget(state)["ticks_left"]:
                raise Halt("no_order_permit")
            state["actions_left"] -= 1
        state["pending"] = packet
        self.save()
        _publish(path, packet)
        return self.receive()

    def receive(self):
        state = self.state
        packet = state["pending"]
        op = packet["op"]
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                data = self.reply.read_bytes()
                break
            except (FileNotFoundError, PermissionError):
                # A Windows rename can become visible before the final handle
                # is released. Wait for this one reply, never publish again.
                if time.monotonic() >= deadline:
                    raise Halt("timeout")
                time.sleep(0.01)
        reply = _decode(data)
        if (reply.get("session") != state["session"] or reply.get("source") != state["source"]
                or type(reply.get("seq")) is not int
                or type(reply.get("tick")) is not int or reply["tick"] < state["tick"]
                or not re.fullmatch(r"[\w.-]{1,96}", reply.get("world_id", ""), flags=re.ASCII)
                or state["seq"] and reply["world_id"] != state["world_id"]):
            raise Halt("invalid_receipt")
        # A change of world invalidates the session before consuming the packet.
        if (reply["ok"] is False and reply["seq"] == state["seq"]
                and reply["reason"] == "world_changed" and reply["status"] == "stopped"):
            raise Halt("world_changed")
        if reply["seq"] != packet["seq"]:
            raise Halt("invalid_sequence")
        if reply["ok"] is not True:
            raise Halt(reply["reason"])
        if reply["status"] == "stopped":
            for task in reply.get("observation", {}).get("tasks", []):
                if task.get("status") == "unknown":
                    raise Halt("unknown_task:" + task["reason"])
            raise Halt("session_stopped")
        if reply["status"] != ("armed" if op == "arm" else state["status"]):
            raise Halt("unexpected_status")
        state.update({k: reply[k] for k in ("seq", "world_id", "tick", "status")})
        if op in ("build", "dig", "connect_wire"):
            task = reply["task"]
            if (reply["task_id"] != packet["seq"] or task["task_id"] != reply["seq"]
                    or task["status"] != "accepted" or task["kind"] != op
                    or any(task.get(k) != packet.get(k) for k in ("cell", "end_cell", "building", "material"))
                    or task["id"] != state["decision"]["action"]["id"]):
                raise Halt("unknown_order")
            state.update(task=task, since=reply["tick"])
        if op in ("pause", "resume"):
            state["owns_pause"] = op == "pause"
        del state["pending"]
        state["receipt"] = hashlib.sha256(data).hexdigest()
        self.save()
        self.reply.unlink()
        return reply

    def observe(self, **fields):
        state = self.state
        obs = self.send("observe" if state["seq"] else "hello", **fields)["observation"]
        identity = ("world_id", "source", "lineage", "tick")
        if (any(obs[k] != state[k] for k in identity) or obs["takeover"] is not False
                or type(obs["paused"]) is not bool or type(obs["emergency"]) is not bool):
            raise Halt("invalid_observation")
        for key in ("version", "active_world", "cell_count"):
            if state.setdefault(key, obs[key]) != obs[key]:
                raise Halt("world_changed")
        return obs

    def scan_map(self):
        state = self.state
        limit = state["cell_count"]
        if type(limit) is not int or limit <= 0:
            raise Halt("invalid_grid")
        result = dict(start_tick=state["tick"], cell_count=limit, pages=0, loaded=0, fog=0)
        digest = hashlib.sha256()
        cursor = 0
        while cursor < limit:
            page = self.send("map", cursor=cursor)
            end = min(cursor + 1024, limit)
            if page["next_cursor"] != (end if end < limit else None):
                raise Halt("invalid_cursor")
            last = cursor - 1
            for cell in page["cells"]:
                if not last < cell["cell"] < end:
                    raise Halt("invalid_cell")
                last = cell["cell"]
                result["loaded"] += 1
                if cell["visible"] == 0:
                    result["fog"] += 1
                    result.setdefault("fog_sample", cell)
            digest.update(json.dumps(page["cells"], sort_keys=True).encode())
            result["pages"] += 1
            cursor = end
        result.update(end_tick=state["tick"], sha256=digest.hexdigest())
        state["map"] = result
        return result
