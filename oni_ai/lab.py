"""Predeclared paired trials with one live, supervised process per arm."""

from contextlib import ExitStack
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import os
import re
import secrets
import sqlite3
import subprocess
import tempfile
import time
from typing import Callable

from . import isolation
from .memory import Memory
from .lab_steam import SteamGame, disposable_host  # re-export the opt-in factory
from ._isolation_paths import (
    check_path, ensure_separate, local_path, pin_directory, pin_file, scope_paths,
)


@dataclass(frozen=True)
class Workspace:
    """A pristine, read-only import created by isolation.prepare_experiment."""
    manifest: Path | str
    protected: tuple
    before: dict
    export: Path | str | None = None

    def check(self, plan, ledger):
        manifest = local_path(self.manifest, experiment=True)
        scope = scope_paths(self.protected)
        if not scope:
            return "missing_protection_baseline"
        ensure_separate(ledger, None, (manifest.parent.parent, *scope))
        report = isolation.native_preflight(
            manifest, protected=scope, before=self.before, source=self.export)
        if not report["ok"]:
            return report["reason"]
        origin = report["experiment"]
        mode = "sandbox" if plan.get("fresh") else plan["mode"]
        if (origin["mode"] != mode or origin["run_id"] != plan["trial_id"]
                or (origin["mode"] == "branch" and origin["source_sha256"] != plan["start_hash"])):
            return "origin_mismatch"
        return None


@dataclass(frozen=True)
class ControlledHost:
    """Trusted test driver, with no route to game evidence."""
    open: Callable
    workspace: Workspace | None = None


@dataclass(frozen=True)
class LocalHost:
    """Launch callback owns the lifetime of one disposable process per arm."""
    open: Callable
    workspace: Workspace
    game_dir: Path | str
    mod_dir: Path | str

    def pin(self, stack):
        game = local_path(self.game_dir)
        dll = local_path(self.mod_dir) / "OniAiLab.dll"
        for path, expected in (
            (game / "OxygenNotIncluded.exe",
             "e5074437153a81e93c4588da4e90f6f34856b65c83a65be899dd458cd3189489"),
            (game / "OxygenNotIncluded_Data/Managed/Assembly-CSharp.dll",
             "cba727d58fbf6deb267bae45fa79f00f1138c24b594902308da1ee90794ef9e5"),
            (dll, None),
        ):
            check_path(path)
            pin_file(path, stack)
            if expected and hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                raise ValueError("unverified_build")
        binary = dll.read_bytes()
        if not binary.startswith(b"MZ") or any(name not in binary for name in
                (b"OniAiLab.dll\0", b"LabMod\0", b"ImportCopy\0")):
            raise ValueError("wrong_module")
        return binary

    def check_process(self, process):
        import ctypes
        from ctypes.wintypes import DWORD, HANDLE
        name = ctypes.create_unicode_buffer(32768)
        size = DWORD(len(name))
        query = ctypes.windll.kernel32.QueryFullProcessImageNameW
        if (type(process) not in (subprocess.Popen, SteamGame) or process.poll() is not None
                or not query(HANDLE(int(process._handle)), 0, name, ctypes.byref(size))
                or Path(name.value) != local_path(self.game_dir) / "OxygenNotIncluded.exe"):
            raise ValueError("wrong_process")


def _encode(data):
    return json.dumps(data, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def _freeze(decision, trial_id, lineage, version, site, start_hash, source):
    common = {"kind", "topic", "reason", "horizon", "sources", "metric", "direction",
              "min_delta", "mode", "intervention", "context"}
    metadata = {"expected", "guidance", "cost", "priority", "assessment", "skipped", "stop_if"}
    if (type(decision) is not dict or not common <= decision.keys()
            or decision.keys() - common - metadata or decision["kind"] != "experiment"
            or type(decision["sources"]) is not list or not decision["sources"]):
        raise ValueError("invalid_decision")
    plan = dict(decision, trial_id=trial_id, lineage=lineage, version=version,
                start_hash=start_hash, site=site, source=source)
    for name in (trial_id, lineage, version, decision["reason"], *decision["sources"]):
        if (type(name) is not str or not name or name.strip() != name
                or name.casefold() == "unknown" or "\x00" in name):
            raise ValueError("missing_identity_or_basis")
    if (type(start_hash) is not str or not re.fullmatch("[0-9a-f]{64}", start_hash)
            or not re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", trial_id)):
        raise ValueError("invalid_origin")
    protocols = (("airflow", "sandbox", "co2_fraction", "lower", "airflow_tile"),
                 ("oxygen", "branch", "oxygen_g", "higher", "oxygen_diffuser"))
    fields = ("topic", "mode", "metric", "direction", "intervention")
    delta = plan["min_delta"]
    if (tuple(plan[k] for k in fields) not in protocols or type(plan["horizon"]) is not int
            or plan["horizon"] != 60 or type(delta) not in (float, int) or not 0 < delta < float("inf")
            or (plan["topic"] == "airflow" and delta > 1)):
        raise ValueError("unsupported_protocol")
    context = plan["context"]
    if (type(context) is not dict or set(context) != {"passage", "lower_co2"}
            or context["passage"] not in ("closed", "open") or context["lower_co2"] not in ("low", "high")
            or (plan["topic"] == "airflow" and context["passage"] != "closed")):
        raise ValueError("unknown_conditions")
    branch = plan["mode"] == "branch"
    cells = ["gas_cell", "lower_cell", "barrier_cell"] + (["build_cell"] if branch else [])
    if (type(site) is not dict or set(site) != set(cells + (["material"] if branch else []))
            or any(type(site[k]) is not int or not 0 <= site[k] < 2**31 for k in cells)
            or len({site[k] for k in cells}) != len(cells)
            or site["barrier_cell"] <= site["lower_cell"]
            or (not branch and site["gas_cell"] - site["barrier_cell"]
                != site["barrier_cell"] - site["lower_cell"])
            or (branch and (abs(site["gas_cell"] - site["barrier_cell"]) != 1
                            or site["gas_cell"] - site["build_cell"]
                            != site["barrier_cell"] - site["lower_cell"]
                            or type(site["material"]) is not str
                            or not re.fullmatch("[A-Za-z0-9_-]{1,64}", site["material"])))):
        raise ValueError("invalid_site")
    if plan["topic"] == "airflow":
        plan["aggregation"] = "co2_ticks_per_sample"
    return json.loads(_encode(plan))


def _run_dir(db_path, trial_id, source):
    db = local_path(db_path, experiment=True)
    check_path(db, new_root=True)
    if db.suffix.lower() == ".sav" or source not in ("game", "controlled"):
        raise ValueError("invalid_lab_path")
    key = hashlib.sha256(_encode([db.name.casefold(), trial_id.casefold()])).hexdigest()
    return db.parent / ("oni-" + source + "-" + key)


def _write(path, data):
    with path.open("xb") as stream:
        stream.write(_encode(data))
        stream.flush()
        os.fsync(stream.fileno())


def _read(path):
    check_path(path)
    with ExitStack() as stack:
        pin_file(path, stack)
        return json.loads(path.read_bytes())


def inspect_trial(db_path, trial_id, *, source):
    """Read the prediction first, even after an uncertain exit. Never reissue a command."""
    root = _run_dir(db_path, trial_id, source)
    plan = _read(root / "plan.json")
    if plan["source"] != source or plan["trial_id"] != trial_id:
        raise ValueError("trial_conflict")
    status = root / "status.json"
    result = _read(status) if status.exists() else {"status": "pending", "reason": "inspect_guest"}
    if source == "game" and result.get("status") == "completed":
        try:
            with Memory(db_path, read_only=True) as memory:
                match = next(entry for entry in memory.history() if entry["trial_id"] == trial_id)
                if (_encode(match["plan"]) != _encode(plan) or not match["result"]
                        or _encode(match["result"]) != _encode(result.get("result"))):
                    raise ValueError("unverified_evidence")
        except (sqlite3.Error, StopIteration):
            raise ValueError("unverified_evidence") from None
    return {**result, "plan": plan, "source": source, "trial_id": trial_id}


class _Stopped(Exception):
    pass


def _require(condition, reason):
    if not condition:
        raise _Stopped(reason)


def _protect(host, plan, root):
    _require(type(host.workspace) is Workspace, "missing_workspace")
    error = host.workspace.check(plan, root)
    _require(not error, error)


def _wait(path, process, deadline, pulse, auth=None):
    while True:
        if time.monotonic() >= deadline:
            raise TimeoutError
        _require(not (path.parent / "takeover").exists(), "takeover")
        error = path.parent / "error.json"
        if error.exists():
            rejection = _read(error)
            reason = rejection.get("reason")
            # A failed measurement can be acknowledged only after a verified handshake.
            # Never close a game on takeover, failed identity or loss of isolation.
            if (auth and reason in ("diffuser_missing", "diffuser_disconnected",
                                    "diffuser_unpowered", "diffuser_idle", "no_oxygen_output",
                                    "unfinished", "missing_metric", "incomplete_window")
                    and all(rejection.get(k) == v for k, v in auth.items())
                    and not (path.parent / "takeover").exists()):
                (path.parent / "ack").touch(exist_ok=False)
            raise _Stopped(reason if isinstance(reason, str) and re.fullmatch("[a-z_]{1,48}", reason)
                           else "guest_stopped")
        _require(process.poll() is None, "disconnected")
        pulse()
        if path.exists():
            return _read(path)
        time.sleep(0.025)


def _measure(plan, initial, final):
    ticks = plan["horizon"] * 5
    _require(type(initial["tick"]) is int and initial["tick"] >= 0
             and type(final["tick"]) is int and final["tick"] - initial["tick"] == ticks
             and type(final["samples"]) is int and final["samples"] == ticks, "incomplete_window")
    expected = "completed" if initial["arm"] == "variant" else "untouched"
    _require(final["task"] == expected, "unfinished")
    measurements = dict(initial=initial, final=final)
    if plan["topic"] == "airflow":
        count = final["co2_ticks"]
        _require(type(count) is int and 0 <= count <= ticks, "missing_metric")
        measurements.update(co2_ticks=count, samples=ticks)
        value = count / ticks
    else:
        if initial["arm"] == "variant":
            output = final.get("production")
            _require(type(output) is dict and output.get("cell") == plan["site"]["build_cell"]
                     and output.get("output_cell") == plan["site"]["gas_cell"]
                     and all(output.get(k) is True for k in ("connected", "powered", "active"))
                     and type(output.get("oxygen_kg_s")) in (int, float)
                     and 0 < output["oxygen_kg_s"] < float("inf"), "no_oxygen_output")
        value = final["oxygen_g"]
        _require(type(value) in (int, float) and 0 <= value < float("inf"), "missing_metric")
    return dict(start_hash=initial["start_hash"], horizon=plan["horizon"], value=value,
                evidence_id=initial["session"], measurements=measurements)


def _pin_channel(channel, stack):
    # Windows File.Move needs FILE_SHARE_WRITE here. Still deny directory deletion.
    if os.name == "nt":
        import _winapi
        handle = _winapi.CreateFile(str(channel), 0x81, 3, 0, 3, 0x02200000, 0)
        stack.callback(_winapi.CloseHandle, handle)
    check_path(channel)


def _arm(plan, arm, host, root, dll, previous, cleanup):
    session = secrets.token_hex(16)
    channel = local_path(Path(tempfile.gettempdir()) / ("oni-lab-" + session), experiment=True)
    digest = hashlib.sha256(_encode(plan)).hexdigest()
    site = plan["site"]
    env = {"ONI_LAB_SESSION": session}
    workspace = host.workspace
    if workspace is not None:
        folder = local_path(workspace.manifest).parent / arm
        if plan["mode"] == "branch" and not plan.get("fresh"):
            env["ONI_LAB_COPY"] = str(folder / "snapshot.sav")
        ensure_separate(channel, None, scope_paths(workspace.protected))
    else:
        folder = None
    spec = dict(json.loads(_encode(plan)), arm=arm, env=env, arm_dir=folder)
    if dll:
        spec["cleanup"] = cleanup.setdefault(arm, {})
    auth = dict(source=plan["source"], arm=arm, session=session, plan_hash=digest)
    fields = [session, digest, arm, plan["mode"], plan["start_hash"],
              site["gas_cell"], site["barrier_cell"], site["lower_cell"],
              site.get("build_cell", 0), site.get("material", "none"), plan["source"]]
    survey = plan.get("survey", False)
    if survey:
        fields.append("survey")
    elif "start_tick" in plan:
        fields.append(plan["start_tick"])
    deadline = time.monotonic() + (900 if dll else 15)
    with ExitStack() as stack:
        check_path(channel, new_root=True)
        channel.mkdir()
        _pin_channel(channel, stack)
        with (channel / "plan").open("x", encoding="ascii") as stream:
            stream.write(" ".join(map(str, fields)))
        pin_file(channel / "plan", stack)
        if "ONI_LAB_COPY" in env:
            pin_file(local_path(workspace.export), stack)
        _write(root / (arm + "-launch.json"), auth)
        process = stack.enter_context(host.open(spec, deadline))
        stack.callback((channel / "takeover").touch)
        _protect(host, plan, root)
        if dll:
            host.check_process(process)
        with (channel / "pid.tmp").open("x", encoding="utf-8") as marker:
            marker.write(str(process.pid))
            if "ONI_LAB_COPY" in env:
                marker.write("\n" + env["ONI_LAB_COPY"])
        (channel / "pid.tmp").rename(channel / "pid")
        pin_file(channel / "pid", stack)
        recheck = 0

        def monitor():
            nonlocal recheck
            if time.monotonic() >= recheck:
                # WorldGen.CanLoad uses File.Open(path, FileMode.Open) with no sharing.
                # Keep the export locked but leave the current copy free until loaded.
                if "ONI_LAB_COPY" in env:
                    scope = isolation.compare_protected(workspace.before, workspace.protected)
                    _require(scope["ok"], scope["reason"])
                else:
                    _protect(host, plan, root)
                if dll:
                    host.check_process(process)
                recheck = time.monotonic() + 1

        initial = _wait(channel / "ready.json", process, deadline, monitor)
        if "ONI_LAB_COPY" in env:
            pin_file(folder / "snapshot.sav", stack)
        _protect(host, plan, root)
        save = initial.pop("save", None)
        _write(root / (arm + "-before.json"), initial)
        world = initial["world_id"]
        _require(re.fullmatch("[0-9a-f]{32}", world), "invalid_world")
        auth.update(pid=process.pid, world_id=world, mode=plan["mode"])
        if survey:
            _require(re.fullmatch("[a-f0-9]{64}", initial["start_hash"]) and initial["version"]
                     and initial["version"] == initial["state"]["version"]
                     and (plan.get("fresh") or initial["start_hash"] == plan["start_hash"]),
                     "origin_mismatch")
        else:
            auth.update(version=plan["version"], start_hash=plan["start_hash"])
        _require(all(initial.get(k) == v for k, v in auth.items()), "identity_mismatch")
        if dll:
            import uuid
            _require(uuid.UUID(initial["module"]).bytes_le in dll, "wrong_module")
        if type(process) is SteamGame:
            process.verify_save(save)
        result = initial if survey else _observe(
            host, plan, root, process, channel, auth, previous, initial)
        (channel / "ack").touch(exist_ok=False)
    code = process.returncode if type(process) is SteamGame else process.poll()
    _require(code == 0, "unclean_exit")
    return result


def _powered(worksite, cell):
    fields = ("additional_w", "safe_w", "load_w", "stored_j", "generated_w")
    if (type(worksite) is not dict or worksite.get("powered") is not True
            or worksite.get("cell") != cell or any(type(worksite.get(k)) not in (int, float)
            or not 0 <= worksite[k] < float("inf") for k in fields)):
        return False
    peak = worksite["additional_w"] + worksite["load_w"]
    return (worksite["additional_w"] == 120 and peak <= worksite["safe_w"]
            and (worksite["stored_j"] > 0 or worksite["generated_w"] >= peak))


def _observe(host, plan, root, process, channel, auth, previous, initial):
    world, arm = auth["world_id"], auth["arm"]
    if "start_tick" in plan:
        _require(initial["tick"] == plan["start_tick"], "missed_start")
    _require(initial["state"]["context"] == plan["context"], "conditions_mismatch")
    if plan["mode"] == "branch":
        _require(_powered(initial["state"].get("supply"), plan["site"]["build_cell"]),
                 "no_powered_diffuser_site")
    if previous:
        _require(previous["world_id"] != world and previous["session"] != auth["session"]
                 and previous["pid"] != process.pid, "reused_world")
        _require(_encode(previous["state"]) == _encode(initial["state"])
                 and previous["tick"] == initial["tick"], "unequal_start")
    renewed = None
    lease = channel / "lease"

    def pulse():
        nonlocal renewed
        if renewed is None or time.monotonic() - renewed >= 0.5:
            _protect(host, plan, root)
            if type(host) is LocalHost:
                host.check_process(process)
            if renewed is None:
                with (channel / "next").open("x", encoding="ascii") as stream:
                    stream.write(world)
                (channel / "next").rename(lease)
                pin_file(lease, stack)
            else:
                # Windows can deny replacing a lease held by a Mono reader.
                # The bound world never changes. Refresh only the pinned file's time.
                _require(time.monotonic() - renewed < 4, "lease_expired")
                os.utime(lease, None)
            renewed = time.monotonic()

    with ExitStack() as stack:
        final = _wait(channel / "result.json", process, time.monotonic() + 180, pulse, auth)
    _write(root / (arm + "-after.json"), final)
    _require(all(final.get(k) == v for k, v in auth.items()), "identity_mismatch")
    return _measure(plan, initial, final)


def _collect(plan, host, root, dll, cleanup):
    result = {k: plan[k] for k in ("source", "lineage", "version")}
    prior = None
    for arm in ("control", "variant"):
        try:
            result[arm] = _arm(plan, arm, host, root, dll, prior, cleanup)
        finally:
            if host.workspace is not None:
                check = isolation.compare_protected(host.workspace.before, host.workspace.protected)
                _write(root / (arm + "-protection.json"), {"before": host.workspace.before, **check})
                _protect(host, plan, root)
        prior = result[arm]["measurements"]["initial"]
    return result


def probe(host, *, mode, fresh=True):
    """Read available sites in a new disposable world or on one exact ordinary copy."""
    if type(host) not in (ControlledHost, LocalHost) or type(host.workspace) is not Workspace:
        return {"status": "blocked", "reason": "independent_host_required"}
    if mode not in ("sandbox", "branch") or type(fresh) is not bool or not fresh and mode != "branch":
        raise ValueError("unsupported_probe")
    workspace = host.workspace
    source = "game" if type(host) is LocalHost else "controlled"
    origin = isolation.verify_experiment(workspace.manifest, source=workspace.export)
    if not origin["ok"]:
        return {"status": "blocked", "reason": origin["reason"]}
    plan = dict(source=source, survey=True, fresh=fresh, mode=mode, trial_id=origin["run_id"],
                start_hash=origin["source_sha256"] or "0" * 64,
                site=dict(gas_cell=3, barrier_cell=2, lower_cell=1))
    root = local_path(Path(tempfile.gettempdir()) / ("oni-probe-" + secrets.token_hex(16)),
                      experiment=True)
    cleanup = {}
    with ExitStack() as stack:
        try:
            _protect(host, plan, root)
            dll = host.pin(stack) if source == "game" else None
            _require(source != "game" or (os.name == "nt" and dll), "wrong_module")
            root.mkdir()
            pin_directory(root, stack)
            try:
                return _arm(plan, "control", host, root, dll, None, cleanup)
            finally:
                _protect(host, plan, root)
        except _Stopped as error:
            reason = str(error)
        except TimeoutError:
            reason = "timeout"
        except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
            reason = "invalid_or_missing_observation"
        return {"status": "incomplete", "reason": reason, "cleanup": cleanup}


def run_pair(decision, *, trial_id, lineage, version, site, start_hash, db_path,
             host=None, start_tick=None):
    """Admit only a dedicated host. Existing, even interrupted, IDs are never re-launched."""
    if type(host) not in (ControlledHost, LocalHost):
        return {"status": "blocked", "reason": "independent_host_required"}
    source = "game" if type(host) is LocalHost else "controlled"
    plan = _freeze(decision, trial_id, lineage, version, site, start_hash, source)
    if start_tick is not None:
        if plan["mode"] != "sandbox" or type(start_tick) is not int or not 0 <= start_tick < 10**15:
            raise ValueError("invalid_start_tick")
        plan["start_tick"] = start_tick
    root = _run_dir(db_path, trial_id, source)
    with ExitStack() as stack:
        for directory in reversed(root.parents):
            pin_directory(directory, stack)
        if root.exists():
            prior = inspect_trial(db_path, trial_id, source=source)
            if _encode(plan) != _encode(prior["plan"]):
                raise ValueError("trial_conflict")
            return prior
        dll = None
        try:
            if source == "game" or host.workspace is not None:
                _protect(host, plan, root)
                scope = scope_paths(host.workspace.protected)
                ensure_separate(local_path(db_path), None,
                                (*scope, local_path(host.workspace.manifest).parent.parent))
            if source == "game":
                _require(os.name == "nt" and version.startswith("766861+"), "unverified_build")
                dll = host.pin(stack)
                _require(dll, "wrong_module")
        except _Stopped as error:
            return {"status": "blocked", "reason": str(error)}
        except (ValueError, OSError):
            return {"status": "blocked", "reason": "unverified_host"}
        root.mkdir()
        pin_directory(root, stack)
        _write(root / "plan.json", plan)
        memory = None
        verified = None
        if dll:
            def verified_pair(prediction, result):
                return _encode(prediction) == _encode(plan) and _encode(result) == _encode(verified)
            memory = stack.enter_context(Memory(db_path, game_verifier=verified_pair))
            entry = memory.predict(plan)
            if entry["outcome"] != "pending" or entry["withdrawal"]:
                raise ValueError("trial_conflict")
        cleanup = {}
        try:
            verified = _collect(plan, host, root, dll, cleanup)
        except TimeoutError:
            reason = "timeout"
        except _Stopped as error:
            reason = str(error)
        except (OSError, EOFError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            reason = "invalid_or_missing_observation"
        else:
            if memory:
                memory.record(trial_id, verified)
            _write(root / "status.json", {"status": "completed", "result": verified})
            return inspect_trial(db_path, trial_id, source=source)
        if memory:
            memory.interrupt(trial_id, reason)
        _write(root / "status.json", {"status": "incomplete", "reason": reason, "cleanup": cleanup})
        return inspect_trial(db_path, trial_id, source=source)
