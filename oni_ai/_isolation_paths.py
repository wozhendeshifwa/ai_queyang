"""Path policy shared by preparation and independent readback."""

import os
from pathlib import Path, PureWindowsPath
import re
import stat


_RESERVED = {
    "klei", "oxygennotincluded", "oxygen not included", "save_files",
    "cloud_save_files", "auto_save", "steam", "steamlibrary", "userdata",
    "dropbox", "google drive", "iclouddrive",
}


def local_path(value, *, experiment=False):
    """Reject ambiguous spellings before any filesystem operation."""
    raw = os.fspath(value)
    windows = PureWindowsPath(raw)
    if not raw or (windows.drive and not re.fullmatch(r"[a-zA-Z]:", windows.drive)):
        raise ValueError("invalid_local_path")
    if windows.drive and not windows.is_absolute():
        raise ValueError("invalid_local_path")
    if os.name == "nt" and windows.root and not windows.drive:
        raise ValueError("invalid_local_path")
    path = Path(raw).absolute()
    if os.name == "nt":
        import ctypes
        # Reject UNC, mapped shares and unknown volumes before traversing them.
        if ctypes.windll.kernel32.GetDriveTypeW(path.anchor) not in (2, 3):
            raise ValueError("non_local_volume")
    for part in path.parts[1:]:
        if (part.endswith((".", " ")) or PureWindowsPath(part).is_reserved()
                or re.search(r'[<>:"|?*\\\x00-\x1f]', part)):
            raise ValueError("invalid_local_path")
        if experiment and (part.lower() in _RESERVED or part.lower().startswith("onedrive")):
            raise ValueError("known_player_or_sync_path")
    return path


def scope_paths(protected):
    if isinstance(protected, (str, os.PathLike)):
        protected = (protected,)
    return tuple(local_path(path) for path in protected)


def _contains(parent, child):
    return PureWindowsPath(child).is_relative_to(PureWindowsPath(parent))


def ensure_separate(root, source, protected):
    if source and _contains(root, source):
        raise ValueError("source_inside_workspace")
    for path in protected:
        if _contains(path, root) or _contains(root, path) or (source and _contains(path, source)):
            raise ValueError("protected_path")


def check_entry(path):
    info = path.lstat()
    if (stat.S_ISLNK(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError("redirected_path")
    if not stat.S_ISDIR(info.st_mode) and not (stat.S_ISREG(info.st_mode) and info.st_nlink == 1):
        raise ValueError("unsafe_file_or_hardlink")
    if not info.st_ino:
        raise ValueError("unknown_file_identity")
    return info


def check_path(path, *, new_root=False):
    """Check all ancestors, including a junction followed by an absent leaf."""
    for node in (*reversed(path.parents), path):
        try:
            check_entry(node)
        except FileNotFoundError:
            if new_root and node == path:
                break
            raise ValueError("missing_path") from None
        if node.resolve(strict=True) != node:
            raise ValueError("path_alias")


def pin_directory(path, stack):
    """Hold directory handles until the last exclusive creation has finished."""
    if os.name == "nt":
        import _winapi

        # FILE_LIST_DIRECTORY | FILE_READ_ATTRIBUTES, FILE_SHARE_READ (no delete/write), OPEN_EXISTING,
        # FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT.
        handle = _winapi.CreateFile(str(path), 0x81, 1, 0, 3, 0x02200000, 0)
        stack.callback(_winapi.CloseHandle, handle)
    if not stat.S_ISDIR(check_entry(path).st_mode) or path.resolve(strict=True) != path:
        raise ValueError("unsafe_directory")


def pin_file(path, stack):
    """Refuse an active writer and prevent replacement during a checked read."""
    if os.name == "nt":
        import _winapi

        try:
            # GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING, OPEN_REPARSE_POINT.
            handle = _winapi.CreateFile(str(path), 0x80000000, 1, 0, 3, 0x00200000, 0)
        except OSError:
            raise ValueError("file_busy_or_unreadable") from None
        stack.callback(_winapi.CloseHandle, handle)
    if not stat.S_ISREG(check_entry(path).st_mode):
        raise ValueError("not_a_regular_file")
