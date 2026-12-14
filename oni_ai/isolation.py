"""独立实验区准备与只读复核。此模块从不启动游戏。"""

import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat

from ._isolation_paths import (
    check_entry, check_path, ensure_separate, local_path, pin_directory, pin_file, scope_paths,
)


def _stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_nlink


def _digest(path):
    before = _stamp(check_entry(path))
    with ExitStack() as stack:
        pin_file(path, stack)
        stream = stack.enter_context(path.open("rb"))
        if _stamp(os.fstat(stream.fileno())) != before:
            raise ValueError("file_changed")
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if _stamp(check_entry(path)) != before:
        raise ValueError("file_changed")
    return digest


def _check_workspace(root, *, initialize=False):
    check_path(root)
    info = root.stat()
    token = hashlib.sha256(f"oni-lab-v1/{info.st_dev}/{info.st_ino}".encode()).digest()
    marker = root / ".oni-lab-v1"
    if initialize and not any(root.iterdir()):
        with marker.open("xb") as writer:
            writer.write(token)
    elif not marker.is_file() or check_entry(marker).st_size != len(token) or marker.read_bytes() != token:
        raise ValueError("unrecognized_workspace")


def _validate_id(run_id):
    if not isinstance(run_id, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", run_id):
        raise ValueError("invalid_run_id")
    if PureWindowsPath(run_id).is_reserved():
        raise ValueError("invalid_run_id")


def _record(run_id, mode, digest):
    files = [f"{name}/snapshot.sav" for name in ("control", "variant")] if digest else []
    return {"schema": "oni-lab-v1", "run_id": run_id, "mode": mode,
            "source_sha256": digest, "files": files}


def prepare_experiment(root, *, run_id, mode, source=None, protected=()) -> dict:
    if mode not in ("sandbox", "branch") or (mode == "branch") != (source is not None):
        raise ValueError("invalid_mode_or_source")
    root = local_path(root, experiment=True)
    source = local_path(source, experiment=True) if source is not None else None
    protected = scope_paths(protected)
    ensure_separate(root, source, protected)
    for path in protected:
        check_path(path)
    check_path(root, new_root=True)
    if source:
        check_path(source)
    _validate_id(run_id)
    local_path(root / run_id, experiment=True)
    if source and (not source.is_file() or source.stat().st_size == 0):
        raise ValueError("missing_or_empty_snapshot")
    if source:
        original = _stamp(check_entry(source))
        digest = _digest(source)
    with ExitStack() as stack:
        for directory in reversed(root.parents):
            pin_directory(directory, stack)
        if not root.exists():
            root.mkdir()
        pin_directory(root, stack)
        return _create(root, run_id, mode, source, digest if source else "",
                       original if source else None, stack)


def _create(root, run_id, mode, source, digest, original, stack):
    run = root / run_id
    _check_workspace(root, initialize=True)
    if any(entry.name.casefold() == run_id.casefold() for entry in root.iterdir()):
        raise ValueError("run_already_exists")
    run.mkdir()
    pin_directory(run, stack)
    record = _record(run_id, mode, digest)
    paths = {}
    for name in ("control", "variant"):
        folder = run / name
        folder.mkdir()
        pin_directory(folder, stack)
        paths[name + "_dir"] = str(folder)
        if not source:
            continue
        if _stamp(check_entry(source)) != original:
            raise ValueError("source_changed")
        copy = folder / "snapshot.sav"
        with source.open("rb") as reader, copy.open("xb") as writer:
            if _stamp(os.fstat(reader.fileno())) != original:
                raise ValueError("source_changed")
            shutil.copyfileobj(reader, writer)
            writer.flush()
            os.fsync(writer.fileno())
        pin_file(copy, stack)
        if _stamp(check_entry(source)) != original or _digest(copy) != digest:
            raise ValueError("source_changed")
    if source:
        pin_file(source, stack)
    if source and (_digest(source) != digest or _stamp(check_entry(source)) != original):
        raise ValueError("source_changed")
    manifest = run / "manifest.json"
    with manifest.open("x", encoding="utf-8") as writer:
        json.dump(record, writer)
        writer.flush()
        os.fsync(writer.fileno())
    return {**record, **paths, "manifest": str(manifest)}


def _verify(manifest, source):
    path = local_path(manifest, experiment=True)
    check_path(path)
    run = path.parent
    _check_workspace(run.parent)
    _validate_id(run.name)
    if path.name != "manifest.json" or check_entry(path).st_size > 4096:
        raise ValueError("invalid_manifest")
    raw = path.read_bytes()
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get("mode") not in ("branch", "sandbox"):
        raise ValueError("invalid_manifest")
    mode = data["mode"]
    digest = data.get("source_sha256")
    if mode == "branch" and not (isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest)):
        raise ValueError("invalid_digest")
    record = _record(run.name, mode, digest if mode == "branch" else "")
    if raw != json.dumps(record).encode():
        raise ValueError("invalid_manifest")
    if {p.name for p in run.iterdir()} != {"manifest.json", "control", "variant"}:
        raise ValueError("unexpected_contents")
    for name in ("control", "variant"):
        folder = run / name
        check_path(folder)
        expected = ["snapshot.sav"] if mode == "branch" else []
        if [p.name for p in folder.iterdir()] != expected:
            raise ValueError("unexpected_contents")
        if expected and _digest(folder / "snapshot.sav") != digest:
            raise ValueError("snapshot_changed")
    if source is not None:
        source = local_path(source, experiment=True)
        check_path(source)
        ensure_separate(run.parent, source, ())
        if mode != "branch" or _digest(source) != digest:
            raise ValueError("source_changed")
    return record


def verify_experiment(manifest, *, source=None) -> dict:
    """Check a pristine pair. Supplying the original export adds an independent digest check."""
    try:
        record = _verify(manifest, source)
    except (OSError, TypeError, RecursionError, json.JSONDecodeError, UnicodeError):
        return {"ok": False, "reason": "unreadable_or_incomplete"}
    except ValueError as exc:
        return {"ok": False, "reason": str(exc)}
    return {"ok": True, "reason": "prepared", **record}


def _scan(paths):
    digest = hashlib.sha256()
    files = folders = size = 0
    stack = sorted(paths, reverse=True)
    while stack:
        path = stack.pop()
        info = check_entry(path)
        if stat.S_ISDIR(info.st_mode):
            folders += 1
            content = "dir"
            stack.extend(sorted(path.iterdir(), reverse=True))
        else:
            files += 1
            size += info.st_size
            content = _digest(path)
        # Bind names, replacement, timestamps and contents locally; never return filenames.
        digest.update(json.dumps([str(path), _stamp(info), content]).encode())
    return {"schema": "oni-protected-v1", "roots": len(paths), "files": files,
            "directories": folders, "bytes": size, "sha256": digest.hexdigest()}


def fingerprint_protected(paths) -> dict:
    """Read two identical passes over explicitly supplied guest-side reference data."""
    paths = scope_paths(paths)
    if not paths:
        raise ValueError("empty_protection_scope")
    for path in paths:
        check_path(path)
    before = _scan(paths)
    if _scan(paths) != before:
        raise ValueError("unstable_protection_scope")
    return before


def compare_protected(before, paths) -> dict:
    """Compare the same system and same paths; absence or uncertain scope is failure."""
    try:
        after = fingerprint_protected(paths)
    except (ValueError, TypeError, OSError, RecursionError):
        return {"ok": False, "reason": "unverifiable_scope"}
    same = after["sha256"] == before if isinstance(before, str) else after == before
    return {"ok": same, "reason": "unchanged" if same else "protected_state_changed",
            "after": after}


def native_preflight(manifest, *, protected=(), before=None, source=None) -> dict:
    """Report only independently measured file facts. Launch belongs to the guest host."""
    report = {
        "ok": False, "can_launch": False, "reason": "unverifiable_scope",
        "requires_host_checks": [
            "host_mounts", "independent_disks_and_processes", "player_identity",
            "network_and_redirection", "cloud_sync", "preferences_registry_and_resume",
            "build_and_session", "continuous_monitoring",
        ],
    }
    try:
        protected = scope_paths(protected)
        root = local_path(manifest, experiment=True).parent.parent
        export = local_path(source, experiment=True) if source is not None else None
        ensure_separate(root, export, protected)
    except (OSError, ValueError, TypeError):
        return {**report, "reason": "unproven_separation"}
    if not protected or before is None:
        return {**report, "reason": "missing_protection_baseline"}
    report["scope"] = compare_protected(before, protected)
    if not report["scope"]["ok"]:
        return {**report, "reason": report["scope"]["reason"]}
    experiment = report["experiment"] = verify_experiment(manifest, source=export)
    if not experiment["ok"]:
        return {**report, "reason": experiment["reason"]}
    if experiment["mode"] == "branch" and export is None:
        return {**report, "reason": "missing_export"}
    return {**report, "ok": True, "reason": "file_checks_only"}


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's default error can echo a private path or an entire argument.
        raise ValueError("invalid_arguments")


def _command():
    parser = _Parser(description="准备并复核离线实验区。文件检查不提供游戏启动权限。")
    commands = parser.add_subparsers(dest="action", required=True)
    prepare = commands.add_parser("prepare", help="创建空白沙盒或从已停写的导出建立独立副本")
    prepare.add_argument("root")
    prepare.add_argument("--run-id", required=True)
    prepare.add_argument("--mode", choices=["sandbox", "branch"], required=True)
    verify = commands.add_parser("verify", help="复核未使用的实验起点")
    capture = commands.add_parser("fingerprint", help="只读记录来宾保护范围")
    compare = commands.add_parser("compare", help="比较同一保护范围的前后指纹")
    preflight = commands.add_parser("preflight", help="复核文件侧事实及尚缺的宿主检查")
    for command in (verify, preflight):
        command.add_argument("manifest")
    for command in (prepare, verify, preflight):
        command.add_argument("--source", help="已完成保存的独立导出")
    for command in (prepare, capture, compare, preflight):
        command.add_argument("--protected", action="append", default=[], required=command != prepare,
                             help="来宾内的保护路径，可重复")
    for command in (compare, preflight):
        command.add_argument("--before", required=True, help="此前 fingerprint 的 sha256")
    args = parser.parse_args()
    if args.action == "prepare":
        run = prepare_experiment(args.root, mode=args.mode, run_id=args.run_id,
                                 protected=args.protected, source=args.source)
        return {"ok": True, "reason": "prepared", "manifest": args.run_id + "/manifest.json",
                **{k: v for k, v in run.items() if k not in ("control_dir", "variant_dir", "manifest")}}
    if args.action == "verify":
        return verify_experiment(args.manifest, source=args.source)
    if args.action == "fingerprint":
        return {"ok": True, **fingerprint_protected(args.protected)}
    if args.action == "compare":
        return compare_protected(args.before, args.protected)
    return native_preflight(args.manifest, source=args.source, protected=args.protected,
                            before=args.before)


def main():
    try:
        result = _command()
    except (OSError, ValueError, RecursionError) as error:
        reason = str(error) if re.fullmatch("[a-z_]+", str(error)) else "filesystem_error"
        result = {"ok": False, "reason": reason}
    print(json.dumps(result))
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
