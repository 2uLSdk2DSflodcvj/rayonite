"""Platform detection and small OS integration helpers."""

from __future__ import annotations

import os
import sys
from functools import lru_cache

IS_WINDOWS = sys.platform == "win32"
IS_LINUX = sys.platform.startswith("linux")


def session_type() -> str:
    """'windows', 'x11', 'wayland' or 'other'."""
    if IS_WINDOWS:
        return "windows"
    if IS_LINUX:
        if os.environ.get("WAYLAND_DISPLAY") or os.environ.get("XDG_SESSION_TYPE") == "wayland":
            return "wayland"
        if os.environ.get("DISPLAY"):
            return "x11"
    return "other"


def qt_platform() -> str:
    try:
        from PySide6.QtGui import QGuiApplication

        return QGuiApplication.platformName()
    except Exception:
        return ""


@lru_cache(maxsize=1)
def compositing_available() -> bool:
    """Whether translucent windows are composited (no black squares)."""
    if IS_WINDOWS or qt_platform() in ("offscreen", "wayland", "minimal"):
        return True
    try:
        from Xlib import display

        d = display.Display()
        atom = d.intern_atom(f"_NET_WM_CM_S{d.get_default_screen()}")
        owner = d.get_selection_owner(atom)
        d.close()
        return owner != 0 and owner is not None and getattr(owner, "id", owner) != 0
    except Exception:
        return True


def global_input_supported() -> bool:
    """Can we observe mouse/keyboard events system-wide (needed for drag + key)?"""
    if IS_WINDOWS:
        return True
    # pynput relies on the X RECORD extension; under Wayland only XWayland apps are visible.
    return session_type() == "x11"
