"""Run a FreeCAD script in a separate ``freecadcmd`` process.

Heavy OCCT work (helical sweeps, lofts, many-tool booleans) can segfault
OpenCascade. Inside the GUI process that kills FreeCAD together with every
unsaved document; here it only kills the helper process, and the caller gets
the exit status and the script's output back.
"""

from contextvars import ContextVar
from threading import Event
import time
import logging
import math
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

logger = logging.getLogger("FreeCADMCPserver")

FLATPAK_APP = "org.freecad.FreeCAD"
cancellation_event: ContextVar[Event | None] = ContextVar("headless_cancellation", default=None)


class HeadlessCancelled(RuntimeError):
    """The caller cancelled this headless invocation."""


def _check_cancelled() -> None:
    event = cancellation_event.get()
    if event is not None and event.is_set():
        raise HeadlessCancelled("Headless execution cancelled; prior file writes are not undone")


def _windows_install_candidates() -> list[str]:
    """Default Windows install locations, newest FreeCAD version first."""
    roots: list[Path] = []
    for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        value = os.environ.get(key)
        if not value or not Path(value).is_absolute():
            continue
        if key == "LOCALAPPDATA":
            roots.append(Path(value) / "Programs")
        roots.append(Path(value))

    def version(folder: Path) -> tuple[int, ...]:
        # Ignore digits in parent directories and architecture suffixes.
        match = re.match(r"FreeCAD[ _-]*(\d+(?:\.\d+)*)", folder.name, re.IGNORECASE)
        return tuple(map(int, match[1].split("."))) if match else ()

    folders = (folder for root in roots for folder in root.glob("FreeCAD*") if folder.is_dir())
    # Prefer the top-level launcher when both layouts are present.
    return [
        str(exe)
        for folder in sorted(folders, key=version, reverse=True)
        for exe in (folder / "freecadcmd.exe", folder / "bin" / "freecadcmd.exe")
        if exe.is_file()
    ]


def detect_freecadcmd() -> list[str] | None:
    """Find a headless FreeCAD executable: PATH, the Windows installer dirs, then the Flatpak."""
    for name in ("freecadcmd", "FreeCADCmd", "freecadcmd.exe", "freecad.cmd"):
        path = shutil.which(name)
        if path:
            return [path]
    if os.name == "nt":
        for path in _windows_install_candidates():
            return [path]
    flatpak = shutil.which("flatpak")
    if flatpak:
        try:
            probe = _run_process([flatpak, "info", FLATPAK_APP], timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            return None
        if probe.returncode == 0:
            return [flatpak, "run", f"--command=freecadcmd", FLATPAK_APP]
    return None


def parse_command(value: str | None) -> list[str] | None:
    if not value:
        return None
    # --freecadcmd can be an executable path already passed as one CLI argument.
    # Shell splitting would consume Windows backslashes and split its spaces.
    try:
        if Path(value).is_file():
            return [value]
    except OSError:
        # A command line can be an invalid/overlong filename on some platforms.
        pass
    return _split_windows_command(value) if sys.platform == "win32" else shlex.split(value)


def _split_windows_command(value: str) -> list[str]:
    """Split Windows argv quoting, preserving literal path backslashes."""
    args: list[str] = []
    i = 0
    while i < len(value):
        while i < len(value) and value[i] in " \t":
            i += 1
        if i == len(value):
            break
        arg: list[str] = []
        quoted = False
        while i < len(value) and (quoted or value[i] not in " \t"):
            slashes = 0
            while i < len(value) and value[i] == "\\":
                slashes += 1
                i += 1
            if i < len(value) and value[i] == '"':
                arg.extend("\\" * (slashes // 2))
                if slashes % 2:
                    arg.append('"')
                elif quoted and i + 1 < len(value) and value[i + 1] == '"':
                    arg.append('"')
                    i += 1
                else:
                    quoted = not quoted
                i += 1
            else:
                arg.extend("\\" * slashes)
                if i < len(value) and (quoted or value[i] not in " \t"):
                    arg.append(value[i])
                    i += 1
        if quoted:
            raise ValueError("Unclosed quote in Windows command")
        args.append("".join(arg))
    return args


def _script_dir() -> Path:
    # Flatpak sandboxes usually see $HOME but not /tmp, so keep scripts under HOME.
    d = Path.home() / ".cache" / "freecad-mcp" / "headless"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _snap_script_dir(command: list[str]) -> Path | None:
    """Return a script directory a strictly confined snap can read, if any.

    The snap ``home`` interface hides dot-directories such as ``~/.cache``, so
    a snap command (``/snap/bin/<name>[.<app>]``) gets ``~/snap/<name>/common``.
    """
    executable = command[0]
    if not os.path.dirname(executable):
        # Look up bare --freecadcmd values just as the child process will.
        # Resolving the symlink would lose both /snap/bin and the snap name.
        executable = shutil.which(executable) or executable
    exe = Path(executable)
    if exe.parent != Path("/snap/bin"):
        return None
    d = Path.home() / "snap" / exe.name.split(".", 1)[0] / "common" / "freecad-mcp" / "headless"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _clean(output: str | bytes | None) -> str:
    # TimeoutExpired retains captured bytes even when run(text=True) is used.
    # A timeout can also cut a multibyte character in half.
    if output is None:
        return ""
    if isinstance(output, bytes):
        output = output.decode("utf-8", errors="replace")
    return output.rstrip("\r\n")


def _terminate_process_tree(proc: subprocess.Popen) -> None:
    """Stop this invocation's process group/tree, including ordinary children."""
    if os.name == "nt":
        # Windows has no killpg. taskkill /T includes descendants of this PID.
        killed = subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
            capture_output=True, timeout=10,
        )
        if killed.returncode and proc.poll() is None:
            raise OSError("taskkill could not terminate the headless process tree")
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if proc.poll() is None:
        proc.kill()


def _run_process(argv: list[str], timeout: float) -> subprocess.CompletedProcess:
    _check_cancelled()
    with subprocess.Popen(
        argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
        text=True, encoding="utf-8", errors="replace", start_new_session=os.name != "nt",
    ) as proc:
        try:
            deadline = time.monotonic() + timeout
            while True:
                _check_cancelled()
                remaining = max(0, deadline - time.monotonic())
                try:
                    stdout, stderr = proc.communicate(timeout=min(remaining, 0.1))
                    break
                except subprocess.TimeoutExpired:
                    if time.monotonic() >= deadline:
                        raise
        except subprocess.TimeoutExpired as exc:
            cleanup_note = ""
            try:
                _terminate_process_tree(proc)
            except (OSError, subprocess.TimeoutExpired) as cleanup_error:
                logger.warning("Headless process tree cleanup failed: %s", cleanup_error)
                cleanup_note = f"\nProcess tree cleanup failed: {cleanup_error}"
                if proc.poll() is None:
                    proc.kill()
            try:
                stdout, stderr = proc.communicate(timeout=5)
                exc.stdout, exc.stderr = stdout, stderr + cleanup_note
            except subprocess.TimeoutExpired:
                # A child that deliberately detached can retain the pipe. Do
                # not wait indefinitely or imply that arbitrary scripts were undone.
                exc.stderr = _clean(exc.stderr) + cleanup_note + "\nA detached child may still be running."
            raise exc
        except BaseException:
            try:
                _terminate_process_tree(proc)
            finally:
                if proc.poll() is None:
                    proc.kill()
            raise
    return subprocess.CompletedProcess(argv, proc.returncode, stdout, stderr)


def run_headless(code: str, timeout: float, command: list[str] | None) -> dict[str, Any]:
    """Execute ``code`` with ``command -c "exec(open(script).read())"``.

    Returns ``success``, ``returncode``, ``output`` (stdout+stderr), and flags
    ``crashed`` (killed by a signal) / ``timed_out``.
    """
    try:
        valid_timeout = not isinstance(timeout, bool) and math.isfinite(timeout) and timeout > 0
    except (TypeError, ValueError, OverflowError):
        valid_timeout = False
    if not valid_timeout:
        return {"success": False, "mutation_outcome": "not_started", "error": "timeout must be a positive finite number"}
    command = command or detect_freecadcmd()
    if not command:
        return {
            "success": False, "mutation_outcome": "not_started",
            "error": "freecadcmd not found: install FreeCAD, or pass --freecadcmd to freecad-mcp",
        }
    # freecadcmd block-buffers stdout into a pipe and does not flush it when the
    # script raises, exits, aborts or is killed; PYTHONUNBUFFERED has no effect.
    # Line buffering keeps everything printed before such an exit.
    # The comprehension keeps the script's namespace free of helper names.
    unbuffer = (
        "[getattr(s, 'reconfigure', lambda **k: None)(line_buffering=True) "
        "for s in (__import__('sys').stdout, __import__('sys').stderr)]; "
    )
    script = None
    try:
        try:
            with tempfile.NamedTemporaryFile(
                "w", suffix=".py", dir=_snap_script_dir(command) or _script_dir(),
                delete=False, encoding="utf-8",
            ) as f:
                script = f.name
                f.write(code)
        except (OSError, UnicodeError) as exc:
            return {"success": False, "mutation_outcome": "not_started",
                    "error": f"could not prepare headless FreeCAD script: {exc}"}
        argv = command + ["-c", unbuffer + f"exec(open({script!r}, encoding='utf-8').read())"]
        proc = _run_process(argv, timeout)
    except subprocess.TimeoutExpired as e:
        out = "\n".join(part for part in (_clean(e.stdout), _clean(e.stderr)) if part)
        return {
            "success": False, "mutation_outcome": "partial_or_unknown",
            "timed_out": True,
            "error": f"headless FreeCAD did not finish within {timeout:g} s",
            "output": out,
        }
    except OSError as e:
        return {"success": False, "mutation_outcome": "not_started", "error": f"could not start headless FreeCAD: {e}"}
    finally:
        if script is not None:
            try:
                os.unlink(script)
            except OSError:
                pass
    output = "\n".join(part for part in (_clean(proc.stdout), _clean(proc.stderr)) if part)
    result: dict[str, Any] = {
        "success": proc.returncode == 0,
        "mutation_outcome": "completed" if proc.returncode == 0 else "partial_or_unknown",
        "returncode": proc.returncode,
        "output": output,
    }
    if proc.returncode < 0:
        sig = -proc.returncode
        try:
            name = signal.Signals(sig).name
        except ValueError:
            name = str(sig)
        result["crashed"] = True
        result["error"] = f"headless FreeCAD crashed with {name} (OCCT native crash; the GUI is unaffected)"
    elif proc.returncode != 0:
        # FreeCAD's own signal handler can print a native backtrace and exit 1,
        # hiding the signal from the OS exit status. Label this as a report
        # from FreeCAD, distinct from an OS-observed negative return code.
        crash = re.search(r"(?m)^Program received signal (SIG[A-Z0-9]+),", output)
        if crash:
            result["crashed"] = True
            result["error"] = (
                f"headless FreeCAD reported a crash with {crash.group(1)} "
                f"(exit code {proc.returncode}; the GUI is unaffected)"
            )
        else:
            result["error"] = f"script failed (exit code {proc.returncode})"
    return result
