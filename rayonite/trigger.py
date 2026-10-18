"""System-wide input observation: 'a drag is in progress and a modifier is held'.

pynput gives us global mouse/keyboard events on Windows (low-level hooks) and
X11 (RECORD extension). We never block or alter input; we only watch it and
tell the GUI thread when to arm the wheel.
"""

from __future__ import annotations

import math
import threading

from PySide6.QtCore import QObject, Signal

from rayonite.config import settings
from rayonite.platform import global_input_supported

DRAG_THRESHOLD = 7.0

_KEY_NAMES = {
    "shift": "shift", "shift_l": "shift", "shift_r": "shift",
    "ctrl": "ctrl", "ctrl_l": "ctrl", "ctrl_r": "ctrl",
    "alt": "alt", "alt_l": "alt", "alt_r": "alt", "alt_gr": "alt",
    "cmd": "super", "cmd_l": "super", "cmd_r": "super",
}


def modifier_name(key) -> str | None:
    name = getattr(key, "name", None)
    return _KEY_NAMES.get(name) if name else None


class GlobalInput(QObject):
    drag_armed = Signal(str)          # mode: a drag started/continues with the mode's modifier held
    modifier_during_drag = Signal(str)
    released = Signal()               # left button released after a drag
    hotkey = Signal()
    failed = Signal(str)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._mouse = None
        self._keyboard = None
        self._lock = threading.Lock()
        self.mods: set[str] = set()
        self._down = False
        self._press = (0.0, 0.0)
        self._dragging = False
        self._fired = False
        self._hotkey = None
        self.paused = False
        self.active = False

    # -------------------------------------------------------------- lifecycle
    def start(self) -> bool:
        if self.active:
            return True
        if not global_input_supported():
            return False
        try:
            from pynput import keyboard, mouse
        except Exception as exc:  # missing X server, missing backend...
            self.failed.emit(str(exc))
            return False
        try:
            self._mouse = mouse.Listener(on_move=self._on_move, on_click=self._on_click)
            self._keyboard = keyboard.Listener(on_press=self._on_press, on_release=self._on_release)
            self._mouse.daemon = True
            self._keyboard.daemon = True
            self._mouse.start()
            self._keyboard.start()
            self._configure_hotkey()
            self.active = True
            return True
        except Exception as exc:
            self.failed.emit(str(exc))
            self.stop()
            return False

    def stop(self) -> None:
        for listener in (self._mouse, self._keyboard):
            try:
                if listener is not None:
                    listener.stop()
            except Exception:
                pass
        self._mouse = self._keyboard = None
        self.active = False

    def _configure_hotkey(self) -> None:
        from pynput import keyboard

        self._hotkey = None
        s = settings()
        combo = s.get("hotkey")
        if not s.get("hotkey_enabled") or not combo:
            return
        try:
            self._hotkey = keyboard.HotKey(keyboard.HotKey.parse(combo), self.hotkey.emit)
        except ValueError:
            self._hotkey = None

    def reload(self) -> None:
        if self.active:
            self._configure_hotkey()

    def modifiers_held(self) -> bool:
        return bool(self.mods)

    # -------------------------------------------------------------- mode mapping
    @staticmethod
    def mode_for(mod: str) -> str | None:
        s = settings()
        for mode, key in (("tools", "key_tools"), ("actions", "key_actions"), ("convert", "key_convert")):
            if s.get(key) == mod:
                return mode
        return None

    def _current_mode(self) -> str | None:
        # Most specific first, so Shift+Ctrl picks the Ctrl wheel.
        for mode, key in (("tools", "key_tools"), ("actions", "key_actions"), ("convert", "key_convert")):
            if settings().get(key) in self.mods:
                return mode
        return None

    # -------------------------------------------------------------- callbacks (listener threads)
    def _on_click(self, x, y, button, pressed) -> None:
        if getattr(button, "name", "") != "left":
            return
        with self._lock:
            if pressed:
                self._down = True
                self._press = (float(x), float(y))
                self._dragging = False
                self._fired = False
                return
            self._down = False
            was_dragging = self._dragging
            self._dragging = False
            self._fired = False
        if was_dragging:
            self.released.emit()

    def _on_move(self, x, y) -> None:
        fire = None
        with self._lock:
            if not self._down or self.paused:
                return
            if not self._dragging:
                if math.hypot(x - self._press[0], y - self._press[1]) < DRAG_THRESHOLD:
                    return
                self._dragging = True
            if not self._fired:
                fire = self._current_mode()
                if fire:
                    self._fired = True
        if fire:
            self.drag_armed.emit(fire)

    def _on_press(self, key) -> None:
        if self._hotkey is not None and self._keyboard is not None:
            try:
                self._hotkey.press(self._keyboard.canonical(key))
            except Exception:
                pass
        name = modifier_name(key)
        if not name:
            return
        fire = None
        switch = None
        with self._lock:
            already = name in self.mods
            self.mods.add(name)
            if already or self.paused:
                return
            if self._dragging:
                mode = self.mode_for(name)
                if mode and not self._fired:
                    self._fired = True
                    fire = mode
                elif mode:
                    switch = mode
        if fire:
            self.drag_armed.emit(fire)
        if switch:
            self.modifier_during_drag.emit(switch)

    def _on_release(self, key) -> None:
        if self._hotkey is not None and self._keyboard is not None:
            try:
                self._hotkey.release(self._keyboard.canonical(key))
            except Exception:
                pass
        name = modifier_name(key)
        if name:
            with self._lock:
                self.mods.discard(name)

    # -------------------------------------------------------------- helpers for the hotkey flow
    def send_copy(self) -> None:
        """Simulate Ctrl+C in the focused application (file managers put the selection on the clipboard)."""
        from pynput.keyboard import Controller, Key

        kb = Controller()
        with kb.pressed(Key.ctrl):
            kb.press("c")
            kb.release("c")
