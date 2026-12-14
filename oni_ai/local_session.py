"""Opt-in preparation only. Never launches the game or touches Steam settings."""

import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import tempfile
import time

from .isolation import verify_experiment
from ._isolation_paths import check_entry, check_path, local_path, pin_file

# Folder, DLL, static ID, title in the two local KMod packages.
BRIDGES = {
    "ordinary": ("OniAiBridge", "OniBridge.dll", "OniAI.LocalBridge", "Oni AI local bridge"),
    "lab": ("OniAiLab", "OniAiLab.dll", "OniAI.DisposableLab", "Oni AI disposable laboratory"),
}
ACTIVE = ".oni-ai-session"


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _installation(path, names):
    ids = []
    for item in [path, *(path / name for name in sorted(names))]:
        info = check_entry(item)
        ids.append((info.st_dev, info.st_ino))
    return _digest(json.dumps(ids).encode())


def _read(path):
    check_path(path)
    with ExitStack() as stack:
        pin_file(path, stack)
        return path.read_bytes()


def _write(path, data):
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _save(path, data):
    _write(path, json.dumps(data, ensure_ascii=False, indent=2).encode())


def _replace(state, target, data, expected):
    staged = state / (".pending-" + secrets.token_hex(16))
    _write(staged, data)
    if _read(target) != expected:
        raise ValueError("config_changed")
    staged.replace(target)


def _probe(*args, expected_pid=0):
    script = Path(__file__).with_name("local_probe.ps1")
    response = subprocess.run(
        ["pwsh", "-NoProfile", "-NonInteractive", "-File", str(script), *args],
        check=True, capture_output=True, timeout=25,
    )
    result = json.loads(response.stdout)
    if result.get("pid") != expected_pid:
        raise ValueError("wrong_process" if expected_pid else "game_running")
    return result


def _config_paths(profile):
    check_path(profile / "mods/Local")
    return {"mods.json": profile / "mods/mods.json",
            "kplayerprefs.yaml": profile / "kplayerprefs.yaml"}


def _local_version(folder):
    # Build 766861, KMod.Local.Subscribe calls Mono String.GetHashCode on label.id.
    # These two directory names are ASCII, so each byte is also the UTF-16 code unit.
    lanes = [5381, 5381]
    for index, unit in enumerate(folder.encode("ascii")):
        lanes[index % 2] = (lanes[index % 2] * 33) ^ unit
    unsigned = (lanes[0] + 1566083941 * lanes[1]) & 0xffffffff
    return unsigned if unsigned < 2**31 else unsigned - 2**32


def _enabled_for(data, mode):
    config = json.loads(data)
    if (config.get("version") != 1 or config.get("mod_load_in_progress") is not False
            or not isinstance(config.get("mods"), list)):
        raise ValueError("unknown_mod_config")
    for item in config["mods"]:
        label = item["label"]
        if (not isinstance(item["enabledForDlc"], list) or not isinstance(item["enabled"], bool)
                or not isinstance(label["id"], str)):
            raise ValueError("unknown_mod_config")
        for other, _, identifier, _ in BRIDGES.values():
            if (label["id"].casefold() == other.casefold()
                    or str(item.get("staticID")).casefold() == identifier.casefold()):
                raise ValueError("bridge_exists")
        item.update(enabled=False, enabledForDlc=[])
    folder, _, static_id, title = BRIDGES[mode]
    config["mods"].append({
        "label": {"distribution_platform": 0, "id": folder, "title": title, "version": _local_version(folder)},
        "staticID": static_id, "enabled": False, "enabledForDlc": ["", "EXPANSION1_ID"],
        "crash_count": 0, "reinstall_path": None, "status": 1,
    })
    return json.dumps(config, ensure_ascii=False, indent=2).encode()


def _copy_evidence(copy):
    path = local_path(copy, experiment=True)
    if path.name != "snapshot.sav" or path.parent.name not in ("control", "variant"):
        raise ValueError("expected_experiment_copy")
    manifest = path.parent.parent / "manifest.json"
    origin = verify_experiment(manifest)
    if not origin["ok"] or origin["mode"] != "branch":
        raise ValueError("invalid_experiment_copy")
    return {"copy_sha256": origin["source_sha256"], "arm": path.parent.name,
            "copy_location": _digest(str(path).casefold().encode())}


def _windowed_prefs(data):
    for key, value in ((b"FullScreen", b"0"), (b"ResolutionWidth", b"1366"), (b"ResolutionHeight", b"768")):
        pattern = rb"(?m)^([ \t]*" + key + rb":[ \t]*)[0-9]+([ \t]*\r?)$"
        data, count = re.subn(pattern, rb"\g<1>" + value + rb"\g<2>", data)
        if count != 1:
            raise ValueError("ambiguous_display_preferences")
    return data


def prepare(profile, *, game, build, mode, disposable=False, new=False, copy=None, lineage=None,
            windowed=False):
    profile, game, build = map(local_path, (profile, game, build))
    if type(windowed) is not bool or (windowed and mode != "lab"):
        raise ValueError("invalid_window_mode")
    if not disposable or new == (copy is not None) or mode not in BRIDGES:
        raise ValueError("invalid_scope")
    if (new and lineage is not None) or (not new and not re.fullmatch("[0-9a-f]{32}", lineage or "")):
        raise ValueError("invalid_lineage")
    starting_point = {} if new else _copy_evidence(copy)
    if any(p.casefold() in ("userdata", "cloud_save_files", "dropbox", "iclouddrive")
           or p.casefold().startswith("onedrive") for p in profile.parts):
        raise ValueError("unsafe_profile")
    folder, dll, static_id, title = BRIDGES[mode]
    check_path(game / "OxygenNotIncluded.exe")
    check_path(game / "OxygenNotIncluded_Data/Managed/Assembly-CSharp.dll")
    check_path(build)
    if {p.name for p in build.iterdir()} != {dll, "mod.yaml", "mod_info.yaml"}:
        raise ValueError("wrong_build")
    state = profile / ACTIVE
    check_path(profile / "mods/Local")
    if state.exists():
        raise ValueError("session_active")
    saves = profile / "save_files"
    check_path(saves, new_root=True)
    if saves.exists() and not saves.is_dir():
        raise ValueError("unknown_save_directory")
    for other, *_ in BRIDGES.values():
        if (profile / "mods/Local" / other).exists():
            raise ValueError("bridge_exists")
    current = {name: _read(path) for name, path in _config_paths(profile).items()}
    prefs = _windowed_prefs(current["kplayerprefs.yaml"]) if windowed else None
    enabled = _enabled_for(current["mods.json"], mode)
    package = {name: _read(build / name) for name in (dll, "mod.yaml", "mod_info.yaml")}
    header = package["mod.yaml"].decode("utf-8-sig").splitlines()
    info = package["mod_info.yaml"].decode("utf-8-sig").splitlines()
    if (f"staticID: {static_id}" not in header or f'title: "{title}"' not in header
            or "APIVersion: 2" not in info or "minimumSupportedBuild: 766861" not in info):
        raise ValueError("wrong_build")
    with ExitStack() as stack:
        pin_file(build / dll, stack)
        process = _probe("-Game", str(game), "-Mod", str(build / dll), "-Mode", mode)
        if process.get("build") != 766861 or _read(build / dll) != package[dll]:
            raise ValueError("wrong_build")
    session = secrets.token_hex(16)
    record = {
        "session": session, "mode": mode, "lineage": lineage or secrets.token_hex(16),
        "new": new, **starting_point,
        "guest_verified": False, "cloud_verified": False, "process": process,
        "prepared_ns": time.time_ns(), "files": {k: _digest(v) for k, v in package.items()},
        "before": {k: _digest(v) for k, v in current.items()},
        "enabled_sha256": _digest(enabled),
    }
    pending = profile / (".oni-ai-pending-" + session)
    pending.mkdir()
    for name, content in current.items():
        _write(pending / name, content)
    stage = pending / folder
    stage.mkdir()
    for name, content in package.items():
        _write(stage / name, content)
    if mode == "ordinary":
        temporary = local_path(tempfile.gettempdir(), experiment=True)
        check_path(temporary)
        (temporary / ("oni-ai-" + session)).mkdir()
    record["installation"] = _installation(stage, package)
    _save(pending / "prepared.json", record)
    pending.rename(state)
    (state / folder).rename(profile / "mods/Local" / folder)
    _replace(state, profile / "mods/mods.json", enabled, current["mods.json"])
    if windowed:
        _replace(state, profile / "kplayerprefs.yaml", prefs, current["kplayerprefs.yaml"])
    return {"ok": True, "reason": "prepared", **record}


def _record(profile, session):
    record = json.loads(_read(profile / ACTIVE / "prepared.json"))
    if session != record["session"] or not re.fullmatch("[0-9a-f]{32}", session):
        raise ValueError("wrong_session")
    return record


def _inspect(location, record):
    check_path(location)
    names = {BRIDGES[record["mode"]][1], "mod.yaml", "mod_info.yaml"}
    if ({p.name for p in location.iterdir()} != names
            or ("installation" in record and _installation(location, names) != record["installation"])
            or any(_digest(_read(location / k)) != record["files"][k] for k in names)):
        raise ValueError("changed_mod")


def check(profile, session, *, game, pid, save):
    """Corroborate local file facts only. Runtime observation must confirm the world and cloud setting."""
    profile, game, save = map(local_path, (profile, game, save))
    record = _record(profile, session)
    mode = record["mode"]
    folder, dll, static_id, _ = BRIDGES[mode]
    mod = profile / "mods/Local" / folder
    _inspect(mod, record)
    config = json.loads(_read(profile / "mods/mods.json"))
    enabled = [item for item in config["mods"] if item["enabled"] or item["enabledForDlc"]]
    if len(enabled) != 1:
        raise ValueError("unexpected_mod_config")
    bridge = enabled[0]
    label = bridge["label"]
    if (bridge["staticID"] != static_id or bridge["status"] != 1 or bridge.get("reinstall_path")
            or label["id"] != folder or label["distribution_platform"] != 0
            or label["version"] != _local_version(folder)):
        raise ValueError("unexpected_mod_config")
    check_path(game / "OxygenNotIncluded.exe")
    check_path(game / "OxygenNotIncluded_Data/Managed/Assembly-CSharp.dll")
    process = _probe("-Game", str(game), "-Mod", str(mod / dll), "-Mode", mode, expected_pid=pid)
    if (pid <= 0 or process["started_ns"] < record["prepared_ns"]
            or any(process.get(key) != value for key, value in record["process"].items() if key != "pid")):
        raise ValueError("wrong_process")
    if record.get("new", True):
        if save.suffix.lower() != ".sav" or not save.is_relative_to(profile / "save_files"):
            raise ValueError("not_local_save")
    elif _copy_evidence(save)["copy_location"] != record["copy_location"]:
        raise ValueError("wrong_experiment_copy")
    check_path(save)
    with ExitStack() as stack:
        pin_file(save, stack)
        info = save.stat()
        if info.st_size == 0 or (record.get("new", True) and info.st_mtime_ns < process["started_ns"]):
            raise ValueError("stale_save")
        with save.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if not record.get("new", True) and digest != record["copy_sha256"]:
        raise ValueError("changed_experiment_copy")
    report = {"ok": True, "reason": "local_file_only", "session": session,
              "mode": mode, "process": process, "cloud_verified": False, "guest_verified": False,
              "save_sha256": digest, "save_bytes": info.st_size, "mtime_ns": info.st_mtime_ns}
    _save(profile / ACTIVE / f"check-{time.time_ns()}.json", report)
    return report


def restore(profile, session):
    profile = local_path(profile)
    state = profile / ACTIVE
    record = _record(profile, session)
    process = _probe()
    folder = BRIDGES[record["mode"]][0]
    mod = profile / "mods/Local" / folder
    targets = _config_paths(profile)
    before = {name: _read(state / name) for name in targets}
    if {k: _digest(v) for k, v in before.items()} != record["before"]:
        raise ValueError("damaged_backup")
    moved = state / folder
    if mod.exists() == moved.exists():
        raise ValueError("ambiguous_installation")
    location = mod if mod.exists() else moved
    _inspect(location, record)
    current = {name: _read(target) for name, target in targets.items()}
    exit_hashes = {}
    for name, data in current.items():
        archive = state / ("after-" + name)
        if not archive.exists():
            _write(archive, data)
        at_exit = _read(archive)
        if data not in (before[name], at_exit):
            raise ValueError("config_changed")
        exit_hashes[name] = _digest(at_exit)
    if location == mod:
        mod.rename(moved)
    for name, target in targets.items():
        if current[name] != before[name]:
            _replace(state, target, before[name], current[name])
    restored = {name: _digest(_read(target)) for name, target in targets.items()}
    if restored != record["before"]:
        raise ValueError("restore_changed")
    report = {"ok": True, "reason": "restored", "session": session, "process": process,
              "restored_ns": time.time_ns(), "after": exit_hashes, "restored": restored}
    if not (state / "restored.json").exists():
        _save(state / "restored.json", report)
    state.rename(profile / (".oni-ai-restored-" + session))
    return report


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError("invalid_arguments")


def _command():
    parser = _Parser(description="Prepare or restore one disposable local session. Never launches the game.")
    commands = parser.add_subparsers(dest="action", required=True)
    start = commands.add_parser("prepare")
    start.add_argument("--game", required=True)
    start.add_argument("--build", required=True)
    start.add_argument("--mode", choices=BRIDGES, required=True)
    start.add_argument("--disposable", action="store_true", required=True)
    origin = start.add_mutually_exclusive_group(required=True)
    origin.add_argument("--new", action="store_true")
    origin.add_argument("--copy")
    start.add_argument("--lineage")
    stop = commands.add_parser("restore")
    inspect = commands.add_parser("check")
    inspect.add_argument("--game", required=True)
    inspect.add_argument("--pid", type=int, required=True)
    inspect.add_argument("--save", required=True)
    for command in (stop, inspect):
        command.add_argument("--session", required=True)
    for command in (start, stop, inspect):
        command.add_argument("--profile", required=True)
    options = vars(parser.parse_args())
    action = options.pop("action")
    return {"prepare": prepare, "restore": restore, "check": check}[action](**options)


def main():
    try:
        report = _command()
    except subprocess.SubprocessError:
        report = {"ok": False, "reason": "unverified_process_or_build"}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as error:
        reason = str(error) if re.fullmatch("[a-z_]+", str(error)) else "invalid_files_or_config"
        report = {"ok": False, "reason": reason}
    print(json.dumps(report))
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
