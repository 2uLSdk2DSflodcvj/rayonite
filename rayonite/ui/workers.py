"""Run small functions off the GUI thread and get the result back on it."""

from __future__ import annotations

import importlib
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal


class _Bridge(QObject):
    deliver = Signal(object, object)

    def __init__(self):
        super().__init__()
        self.deliver.connect(self._call)

    @staticmethod
    def _call(callback, value) -> None:
        try:
            callback(value)
        except RuntimeError:
            # The receiving widget was deleted while we were working.
            pass


_bridge: _Bridge | None = None
_pool: QThreadPool | None = None


def init() -> None:
    """Create the bridge in the GUI thread (call once at startup)."""
    global _bridge, _pool
    if _bridge is None:
        # Import the heavy libraries used by workers here, on the GUI thread: concurrent first
        # imports of the same package from two threads can see a half-initialised module.
        for module in ("numpy", "PIL.Image"):
            importlib.import_module(module)

        _bridge = _Bridge()
        _pool = QThreadPool()
        _pool.setMaxThreadCount(3)


class _Task(QRunnable):
    def __init__(self, fn, callback, error):
        super().__init__()
        self.fn, self.callback, self.error = fn, callback, error
        self.setAutoDelete(True)

    def run(self) -> None:
        try:
            value = self.fn()
        except Exception as exc:
            if self.error is not None:
                _bridge.deliver.emit(self.error, exc)
            return
        if self.callback is not None:
            _bridge.deliver.emit(self.callback, value)


def run_async(fn: Callable[[], Any], callback: Callable[[Any], None] | None = None,
              error: Callable[[Exception], None] | None = None) -> None:
    init()
    _pool.start(_Task(fn, callback, error))


class Latest:
    """Only deliver the result of the most recent request (for live previews)."""

    def __init__(self):
        self.generation = 0

    def run(self, fn: Callable[[], Any], callback: Callable[[Any], None]) -> None:
        self.generation += 1
        gen = self.generation

        def work(gen=gen):
            # A newer request superseded this one before a thread was free: skip the work.
            return fn() if gen == self.generation else None

        def deliver(value, gen=gen):
            if gen == self.generation:
                callback(value)

        run_async(work, deliver)
