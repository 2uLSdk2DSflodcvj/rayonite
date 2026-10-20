"""Background execution of operations with progress, cancellation and history."""

from __future__ import annotations

import itertools
import json
import threading
import time
import traceback
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QThread, QThreadPool, Signal

from rayonite.config import config_dir
from rayonite.engine import registry
from rayonite.engine.base import Cancelled, Context, EngineError, Result
from rayonite.engine.registry import Operation
from rayonite.i18n import _

_ids = itertools.count(1)


class Job:
    """One user action (possibly over several files). Lives in the GUI thread."""

    def __init__(self, manager: "JobManager", op: Operation, files: list[Path], params: dict):
        self.manager = manager
        self.id = next(_ids)
        self.op = op
        self.files = files
        self.params = params
        self.progress = 0.0
        self.state = "running"
        self.result: Result | None = None
        self.error = ""
        self.started = time.monotonic()
        self._last_emit = 0.0
        self.ctx = Context(progress=self._on_progress)
        self._lock = threading.Lock()
        self._started = False

    def _on_progress(self, fraction: float, _text: str | None) -> None:
        self.progress = fraction
        now = time.monotonic()
        if now - self._last_emit > 0.03 or fraction >= 1.0:
            self._last_emit = now
            self.manager.progressed.emit(self, fraction)

    def cancel(self) -> None:
        if self.state != "running":
            return
        self.ctx.cancel()
        with self._lock:
            queued = not self._started
            self._started = True
        if queued:
            # Still waiting for a pool thread: end it now; its runner will skip it.
            self.state = "cancelled"
            self.manager.ended.emit(self)

    def claim(self) -> bool:
        """Called by the runner: False when the job was cancelled before it could start."""
        with self._lock:
            if self._started:
                return False
            self._started = True
            return True

    @property
    def title(self) -> str:
        if self.state == "done":
            return self.op.done or self.op.label
        if self.state == "failed":
            return _("Something went wrong")
        if self.state == "cancelled":
            return _("Cancelled")
        return self.op.verb or self.op.label

    @property
    def subject(self) -> str:
        if len(self.files) == 1:
            return self.files[0].name
        return _("{n} files").format(n=len(self.files))


class _Runner(QRunnable):
    def __init__(self, job: Job):
        super().__init__()
        self.job = job
        self.setAutoDelete(True)

    def run(self) -> None:
        job = self.job
        if not job.claim():
            return
        QThread.currentThread().setPriority(QThread.Priority.LowPriority)
        try:
            result = registry.run_operation(job.ctx, job.op, job.files, job.params)
            job.ctx.check()
            job.result = result
            job.state = "done"
        except Cancelled:
            job.ctx.rollback()
            job.state = "cancelled"
        except EngineError as exc:
            job.ctx.rollback()
            if job.ctx.cancelled:
                job.state = "cancelled"
            else:
                job.state = "failed"
                job.error = str(exc)
        except Exception as exc:  # unexpected: keep details for the user to copy
            job.ctx.rollback()
            job.state = "failed"
            job.error = f"{type(exc).__name__}: {exc}\n\n{traceback.format_exc(limit=6)}"
        finally:
            job.ctx.finish()
        # Emitted from the worker thread; receivers live in the GUI thread (queued).
        try:
            job.manager.ended.emit(job)
        except RuntimeError:
            pass  # the manager is gone: the app is quitting


class JobManager(QObject):
    added = Signal(object)              # Job
    progressed = Signal(object, float)  # Job, fraction
    ended = Signal(object)              # Job (worker thread -> GUI thread)
    completed = Signal(object)          # Job, after history bookkeeping

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(max(2, min(4, (QThread.idealThreadCount() or 4) // 2)))
        self.jobs: list[Job] = []
        self.history = History()
        self.ended.connect(self._done)

    def submit(self, op: Operation, files: list[Path], params: dict | None = None) -> Job:
        job = Job(self, op, files, params or {})
        self.jobs.append(job)
        self.added.emit(job)
        self.pool.start(_Runner(job))
        return job

    def _done(self, job: Job) -> None:
        if job in self.jobs:
            self.jobs.remove(job)
        if job.state == "done" and job.result and job.result.outputs:
            self.history.add(job)
        self.completed.emit(job)

    def cancel_all(self) -> None:
        for job in list(self.jobs):
            job.cancel()

    def busy(self) -> bool:
        return bool(self.jobs)


class History:
    """Recently produced files, shown on the home window."""

    LIMIT = 40

    def __init__(self):
        self.path = config_dir() / "history.json"
        self.items: list[dict] = []
        try:
            self.items = json.loads(self.path.read_text(encoding="utf-8"))[: self.LIMIT]
        except (OSError, ValueError):
            self.items = []

    def add(self, job: Job) -> None:
        for output in job.result.outputs:
            self.items.insert(0, {"path": str(output), "label": job.op.done or job.op.label,
                                  "source": str(job.files[0]) if job.files else "", "time": time.time()})
        self.items = self.items[: self.LIMIT]
        self.save()

    def existing(self) -> list[dict]:
        return [item for item in self.items if Path(item["path"]).exists()]

    def clear(self) -> None:
        self.items = []
        self.save()

    def save(self) -> None:
        try:
            self.path.write_text(json.dumps(self.items, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            pass
