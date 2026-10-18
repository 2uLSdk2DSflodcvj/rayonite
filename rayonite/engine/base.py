"""Shared plumbing for engine jobs: progress, cancellation, cleanup, results."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from rayonite import naming

NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def system_env(extra_lib_dir: Path | None = None) -> dict:
    """Environment for child processes.

    Frozen (PyInstaller) builds point LD_LIBRARY_PATH at the bundle; system programs such as
    xdg-open or LibreOffice must not inherit that, or they may load our libraries and crash.
    """
    env = dict(os.environ)
    if sys.platform.startswith("linux") and getattr(sys, "frozen", False):
        original = env.pop("LD_LIBRARY_PATH_ORIG", None)
        if original:
            env["LD_LIBRARY_PATH"] = original
        else:
            env.pop("LD_LIBRARY_PATH", None)
    if extra_lib_dir is not None and extra_lib_dir.is_dir() and sys.platform.startswith("linux"):
        env["LD_LIBRARY_PATH"] = str(extra_lib_dir) + (os.pathsep + env["LD_LIBRARY_PATH"]
                                                       if env.get("LD_LIBRARY_PATH") else "")
    return env


class Cancelled(Exception):
    """Raised inside a job when the user cancelled it."""


class EngineError(Exception):
    """An error with a message that can be shown to the user."""


@dataclass
class Result:
    outputs: list[Path] = field(default_factory=list)
    message: str | None = None
    copy_text: str | None = None

    def extend(self, other: "Result | list[Path] | Path | None") -> None:
        if other is None:
            return
        if isinstance(other, Path):
            self.outputs.append(other)
        elif isinstance(other, list):
            self.outputs.extend(other)
        else:
            self.outputs.extend(other.outputs)
            if other.message:
                self.message = other.message if not self.message else f"{self.message}\n{other.message}"
            if other.copy_text:
                self.copy_text = other.copy_text if not self.copy_text else f"{self.copy_text}\n{other.copy_text}"


def as_result(value) -> Result:
    if isinstance(value, Result):
        return value
    res = Result()
    res.extend(value)
    return res


class Context:
    """Passed to every engine function. Thread-safe progress & cancellation."""

    def __init__(self, progress: Callable[[float, str | None], None] | None = None):
        self._progress_cb = progress
        self._cancel = threading.Event()
        self._lock = threading.Lock()
        self._procs: list[subprocess.Popen] = []
        self._claimed: list[Path] = []
        self._temps: list[Path] = []
        self._base = 0.0
        self._span = 1.0

    # -- progress -----------------------------------------------------------
    def segment(self, index: int, count: int) -> None:
        """Map further progress() calls into slot `index` of `count`."""
        count = max(1, count)
        self._base = index / count
        self._span = 1.0 / count
        self.progress(0.0)

    def progress(self, fraction: float, text: str | None = None) -> None:
        fraction = 0.0 if fraction != fraction else max(0.0, min(1.0, fraction))
        if self._progress_cb:
            self._progress_cb(self._base + self._span * fraction, text)

    # -- cancellation -------------------------------------------------------
    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def check(self) -> None:
        if self._cancel.is_set():
            raise Cancelled()

    def cancel(self) -> None:
        self._cancel.set()
        with self._lock:
            procs = list(self._procs)
        for proc in procs:
            try:
                proc.terminate()
            except OSError:
                pass

    def attach(self, proc: subprocess.Popen) -> None:
        with self._lock:
            self._procs.append(proc)
        if self._cancel.is_set():
            proc.terminate()

    def detach(self, proc: subprocess.Popen) -> None:
        with self._lock:
            if proc in self._procs:
                self._procs.remove(proc)

    # -- files --------------------------------------------------------------
    def claim(self, path: Path) -> Path:
        """Register an output so it gets removed if the job fails or is cancelled."""
        with self._lock:
            self._claimed.append(path)
        return path

    def out(self, src: Path, ext: str, suffix: str = "", folder: Path | None = None) -> Path:
        path = naming.output_path(src, ext, suffix, folder)
        # Reserve the name right away so parallel jobs never pick the same one.
        try:
            path.touch(exist_ok=False)
        except FileExistsError:
            path = naming.output_path(src, ext, suffix, folder)
            path.touch()
        except OSError:
            pass
        return self.claim(path)

    def out_dir(self, src: Path, label: str) -> Path:
        return self.claim(naming.output_dir(src, label))

    def temp_dir(self) -> Path:
        path = Path(tempfile.mkdtemp(prefix="rayonite-"))
        with self._lock:
            self._temps.append(path)
        return path

    def rollback(self) -> None:
        for path in reversed(self._claimed):
            try:
                if path.is_dir():
                    shutil.rmtree(path, ignore_errors=True)
                elif path.exists():
                    path.unlink()
            except OSError:
                pass
        self._claimed.clear()

    def finish(self) -> None:
        for path in self._temps:
            shutil.rmtree(path, ignore_errors=True)
        self._temps.clear()


def run_process(ctx: Context | None, cmd: list[str], *, cwd: Path | None = None,
                timeout: float | None = None, env: dict | None = None) -> subprocess.CompletedProcess:
    """Run a helper program, killable through the context."""
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
        cwd=str(cwd) if cwd else None, creationflags=NO_WINDOW, env=env if env is not None else system_env(),
    )
    if ctx:
        ctx.attach(proc)
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, err = proc.communicate()
        raise EngineError(f"{Path(cmd[0]).name} timed out")
    finally:
        if ctx:
            ctx.detach(proc)
    if ctx:
        ctx.check()
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


def last_lines(text: bytes | str, count: int = 6) -> str:
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    lines = [line for line in text.strip().splitlines() if line.strip()]
    return "\n".join(lines[-count:])
