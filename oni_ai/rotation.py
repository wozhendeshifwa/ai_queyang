"""Read-only file observations for one disposable local colony."""

import argparse
import hashlib
import json
import math
import os
import secrets
import stat
import time

from ._isolation_paths import check_entry, check_path, local_path


def _locations(save, log):
    save, log = local_path(save), local_path(log, experiment=True)
    if (save.suffix.lower() != ".sav" or log.suffix.lower() != ".jsonl"
            or [part.lower() for part in save.parts[-5:-2]] != ["klei", "oxygennotincluded", "save_files"]):
        raise ValueError("invalid_scope")
    # Apply the shared sync/alias policy to the host and colony, excluding the
    # three required game directory names. local_path only checks spelling/drive.
    local_path(save.parents[4] / save.parent.name, experiment=True)
    check_path(save)
    if not save.is_file():
        raise ValueError("not_a_regular_file")
    check_path(log, new_root=True)
    return save, log


def _read_only(path):
    if os.name != "nt":
        return path.open("rb")
    import _winapi
    import msvcrt
    # Share read, write and deletion. A poll must not prevent a game save or rotation.
    handle = _winapi.CreateFile(str(path), 0x80000000, 7, 0, 3, 0x00200000, 0)
    return os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY), "rb")


def _file(path):
    before = check_entry(path)
    if not stat.S_ISREG(before.st_mode):
        raise ValueError("not_a_regular_file")
    with _read_only(path) as stream:
        if not os.path.samestat(before, os.fstat(stream.fileno())):
            raise OSError("unstable_file")
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    after = check_entry(path)
    if (not before.st_size or not os.path.samestat(before, after)
            or before.st_size != after.st_size or before.st_mtime_ns != after.st_mtime_ns):
        raise OSError("unstable_file")
    return {"sha256": digest, "bytes": after.st_size, "mtime_ns": after.st_mtime_ns,
            "id": f"{after.st_dev:x}-{after.st_ino:x}"}


def _target(save):
    check_path(save.parent)
    info = check_entry(save.parent)
    identity = f"{info.st_dev}:{info.st_ino}:{save}"
    return hashlib.sha256(os.fsencode(identity)).hexdigest()


def _snapshot(save, target):
    if _target(save) != target:
        raise ValueError("colony_changed")
    files = {"main": _file(save)}
    autos = save.parent / "auto_save"
    try:
        info = check_entry(autos)
    except FileNotFoundError:
        return files, None
    check_path(autos)
    for child in autos.iterdir():
        if child.suffix.lower() == ".sav":
            files["auto_save/" + child.name] = _file(child)
    return files, f"{info.st_dev:x}-{info.st_ino:x}"


def _sample(save, target):
    try:
        observed = _snapshot(save, target)
        time.sleep(0.2)
        if observed == _snapshot(save, target):
            return observed
    except OSError:
        pass
    return None, None


def _changes(previous, files):
    added = sorted(files.keys() - previous.keys())
    removed = sorted(previous.keys() - files.keys())
    rewritten = sorted(k for k in files.keys() & previous.keys()
                       if files[k]["sha256"] != previous[k]["sha256"])
    return {"status": "changed" if added or removed or rewritten else "unchanged",
            "added": added, "removed": removed, "rewritten": rewritten,
            "turnover": (len(added) == len(removed) == 1
                         and files[added[0]]["sha256"] != previous[removed[0]]["sha256"])}


def _resume(stream, target):
    # Only one collector per timeline. Closing the stream releases the lock.
    if os.name == "nt":
        import msvcrt
        # Lock beyond the data so operators can still inspect the live timeline.
        stream.seek(2**63 - 2)
        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        stream.seek(0)
    else:
        import fcntl
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    count = 0
    for line in stream:
        row = json.loads(line)
        count += 1
        if (not line.endswith(b"\n") or not isinstance(row, dict)
                or row.get("target") != target or row.get("seq") != count):
            raise ValueError("invalid_history")
    return count


def watch(save, log, *, samples=1, interval=5):
    """Yield each observation after persisting it to a private JSONL timeline."""
    if samples < 1 or not math.isfinite(interval) or interval <= 0:
        raise ValueError("invalid_sampling")
    save, log = _locations(save, log)
    run = secrets.token_hex(16)
    target = _target(save)
    exists = log.exists()
    with log.open("r+b" if exists else "x+b") as stream:
        offset = _resume(stream, target)
        if not offset and exists:
            raise ValueError("empty_history")
        previous = None
        for index in range(samples):
            if index:
                time.sleep(interval)
            files, directory = _sample(save, target)
            now = time.time_ns()
            row = {"target": target, "run": run, "seq": offset + index + 1,
                   "time_ns": now, "interval_s": interval, "status": "baseline"}
            if offset and not index:
                row["gap"] = "restart"
            if not files:
                row.update(status="gap", gap="unstable_or_unreadable")
            else:
                row.update(files=files, auto_directory=directory)
                if previous and "files" in previous:
                    elapsed = (now - previous["time_ns"]) / 1e9
                    if not 0 < elapsed <= interval + 1:
                        row["gap"] = "timing"
                    elif previous["auto_directory"] and directory != previous["auto_directory"]:
                        row["gap"] = "auto_directory_changed"
                    else:
                        row.update(_changes(previous["files"], files))
            previous = row
            stream.write(json.dumps(row).encode() + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
            yield row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save", required=True)
    parser.add_argument("--log", required=True)
    parser.add_argument("--samples", type=int, default=1)
    parser.add_argument("--interval", type=float, default=5)
    try:
        for row in watch(**vars(parser.parse_args())):
            print(json.dumps({"status": row["status"], "time_ns": row["time_ns"],
                              "gap": row.get("gap"), "turnover": row.get("turnover", False)}), flush=True)
    except (ValueError, OSError):
        print(json.dumps({"status": "refused"}))
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
