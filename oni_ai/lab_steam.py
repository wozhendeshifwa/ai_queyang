"""Steam launcher for a single disposable session. No account, cloud or login changes."""

from contextlib import ExitStack, contextmanager
import json
from pathlib import Path
import re
import subprocess
import time

from ._isolation_paths import check_path, local_path


class SteamGame:
    """Hold a real process handle so a reused PID cannot become the active session."""
    def __init__(self, pid, profile, session, game):
        import _winapi
        self.pid = pid
        self.profile, self.session, self.game = profile, session, game
        self._handle = _winapi.OpenProcess(0x101000, False, pid)

    def verify_save(self, save):
        from .local_session import check
        report = check(self.profile, self.session, game=self.game, pid=self.pid, save=save)
        if not report["ok"]:
            raise ValueError("unverified_local_save")

    def poll(self):
        import _winapi
        if _winapi.WaitForSingleObject(self._handle, 0) == 0:
            return _winapi.GetExitCodeProcess(self._handle)
        return None

    def close(self):
        import _winapi
        try:
            if _winapi.WaitForSingleObject(self._handle, 90000) != 0:
                raise TimeoutError("exit_timeout")
            self.returncode = _winapi.GetExitCodeProcess(self._handle)
        finally:
            _winapi.CloseHandle(self._handle)


def _find(game, token, deadline):
    # Never infer a game's identity from Steam.exe's own PID.
    command = """
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$items = @(Get-CimInstance Win32_Process -Filter "Name='OxygenNotIncluded.exe'" |
    Select-Object ProcessId,ExecutablePath,CommandLine)
ConvertTo-Json -InputObject $items -Compress
"""
    while time.monotonic() < deadline:
        result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                                capture_output=True, encoding="utf-8", check=True, timeout=15,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        processes = json.loads(result.stdout)
        if not processes:
            time.sleep(0.5)
            continue
        if len(processes) == 1 and Path(processes[0]["ExecutablePath"]) == game / "OxygenNotIncluded.exe":
            args = processes[0]["CommandLine"].replace('"', '').split()
            if (args.count("-oniLabSession") == 1 and "-oniAiSession" not in args
                    and "-oniAiLineage" not in args
                    and args[args.index("-oniLabSession") + 1:][:1] == [token]):
                return processes[0]["ProcessId"]
        raise ValueError("wrong_session")
    raise TimeoutError("startup_timeout")


def _client(steam_exe):
    if steam_exe is None:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            steam_exe = winreg.QueryValueEx(key, "SteamExe")[0]
    client = local_path(steam_exe)
    check_path(client)
    if not client.is_file() or client.name.casefold() != "steam.exe":
        raise ValueError("invalid_client")
    return client


def _on_exit(report, phase, action):
    """Record cleanup faults without discarding a guest refusal or earlier timeout."""
    def finish(exc_type, error, traceback):
        try:
            action()
        except Exception as failure:
            code = str(failure)
            report[phase] = code if re.fullmatch("[a-z_]{1,48}", code) else type(failure).__name__
            if exc_type is None:
                raise
        else:
            report[phase] = "ok"
    return finish


def disposable_host(*, workspace, game_dir, build, profile, lineage, steam_exe=None, windowed=False):
    """Create a LocalHost. Only run_pair and probe start a prepared Steam session."""
    from .lab import LocalHost
    if not re.fullmatch("[a-f0-9]{32}", lineage):
        raise ValueError("invalid_lineage")
    game = local_path(game_dir)
    steam = _client(steam_exe)
    if type(windowed) is not bool:
        raise ValueError("invalid_window_mode")

    @contextmanager
    def launch(spec, deadline):
        from .local_session import prepare, restore
        if spec.get("lineage", lineage) != lineage:
            raise ValueError("wrong_lineage")
        token = spec["env"]["ONI_LAB_SESSION"]
        copy = spec["env"].get("ONI_LAB_COPY")
        origin = dict(copy=copy, lineage=lineage) if copy else dict(new=True)
        state = prepare(profile, game=game, build=build, mode="lab", disposable=True,
                        windowed=windowed, **origin)
        cleanup = spec.setdefault("cleanup", {})
        cleanup.update(exit="unbound", restore="pending")
        with ExitStack() as closing:
            closing.push(_on_exit(cleanup, "restore", lambda: restore(profile, state["session"])))
            args = [steam, "-applaunch", "457140", "-oniLabSession", token]
            if windowed:
                args.extend(["-screen-fullscreen", "0", "-screen-width", "1366", "-screen-height", "768"])
            subprocess.Popen(args)
            pid = _find(game, token, min(deadline, time.monotonic() + 180))
            child = SteamGame(pid, profile, state["session"], game)
            closing.push(_on_exit(cleanup, "exit", child.close))
            yield child

    return LocalHost(launch, workspace, game, build)
