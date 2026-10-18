"""Physics-based springs driving every animation in the app.

A widget owns an `Animator`; it creates springs through it, sets their
targets, and repaints on `frame`. The timer only runs while something moves.
"""

from __future__ import annotations

import math
from typing import Callable

from PySide6.QtCore import QElapsedTimer, QObject, Qt, QTimer, Signal

from rayonite.config import settings


class Spring:
    __slots__ = ("value", "target", "velocity", "stiffness", "damping", "precision")

    def __init__(self, value: float = 0.0, stiffness: float = 320.0, ratio: float = 1.0, precision: float = 0.0008):
        self.value = float(value)
        self.target = float(value)
        self.velocity = 0.0
        self.stiffness = stiffness
        self.damping = 2.0 * ratio * math.sqrt(stiffness)
        self.precision = precision

    def set(self, target: float) -> None:
        self.target = float(target)

    def snap(self, value: float) -> None:
        self.value = self.target = float(value)
        self.velocity = 0.0

    def kick(self, velocity: float) -> None:
        self.velocity += velocity

    @property
    def moving(self) -> bool:
        return abs(self.velocity) > self.precision or abs(self.target - self.value) > self.precision

    def step(self, dt: float) -> bool:
        if not self.moving:
            self.value = self.target
            self.velocity = 0.0
            return False
        steps = max(1, int(math.ceil(dt / (1 / 240))))
        h = dt / steps
        for _ in range(steps):
            force = -self.stiffness * (self.value - self.target) - self.damping * self.velocity
            self.velocity += force * h
            self.value += self.velocity * h
        if not self.moving:
            self.value = self.target
            self.velocity = 0.0
            return False
        return True


def speed_factor() -> float:
    s = settings()
    if s.get("reduce_motion"):
        return 4.0
    try:
        return max(0.25, min(3.0, float(s.get("animation_speed") or 1.0)))
    except (TypeError, ValueError):
        return 1.0


class Animator(QObject):
    frame = Signal()

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._springs: list[Spring] = []
        self._continuous: list[Callable[[], bool]] = []
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(7)
        self._timer.timeout.connect(self._tick)
        self._clock = QElapsedTimer()
        self.time = 0.0

    def spring(self, value: float = 0.0, stiffness: float = 320.0, ratio: float = 1.0) -> Spring:
        s = Spring(value, stiffness, ratio)
        self._springs.append(s)
        return s

    def forget(self, spring: Spring) -> None:
        if spring in self._springs:
            self._springs.remove(spring)

    def keep_alive(self, predicate: Callable[[], bool]) -> None:
        """Keep ticking while predicate() is True (for looping effects)."""
        if predicate not in self._continuous:
            self._continuous.append(predicate)
        self.start()

    def start(self) -> None:
        if not self._timer.isActive():
            self._clock.restart()
            self._timer.start()

    def _tick(self) -> None:
        dt = min(self._clock.restart() / 1000.0, 1 / 20)
        dt *= speed_factor()
        self.time += dt
        moving = False
        for s in self._springs:
            if s.step(dt):
                moving = True
        alive = [p for p in self._continuous if p()]
        self._continuous = alive
        self.frame.emit()
        if not moving and not alive:
            self._timer.stop()


def ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, v))
