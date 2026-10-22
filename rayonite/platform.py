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


# Window classes of file managers and desktops, where Ctrl+C copies the selected files.
_WINDOWS_FILE_MANAGERS = {"CabinetWClass", "ExploreWClass", "Progman", "WorkerW", "TTOTAL_CMD", "dopus.lister"}
_X11_FILE_MANAGERS = {
    "nautilus", "org.gnome.nautilus", "dolphin", "nemo", "nemo-desktop", "thunar", "xfdesktop", "caja", "pcmanfm",
    "pcmanfm-qt", "spacefm", "io.elementary.files", "pantheon-files", "peony", "dde-file-manager", "doublecmd",
    "krusader", "konqueror", "plasmashell", "dde-desktop", "gjs", "com.rastersoft.ding",  # last two: GNOME's DING
}


def file_manager_focused() -> bool:
    """Is a file manager (or the desktop) the active window? Elsewhere Ctrl+C may interrupt a terminal."""
    try:
        if IS_WINDOWS:
            import ctypes

            user32 = ctypes.windll.user32
            cls = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(user32.GetForegroundWindow(), cls, 64)
            return cls.value in _WINDOWS_FILE_MANAGERS
        from Xlib import X, display

        d = display.Display()
        try:
            root = d.screen().root
            prop = root.get_full_property(d.intern_atom("_NET_ACTIVE_WINDOW"), X.AnyPropertyType)
            if prop and prop.value and prop.value[0]:
                window = d.create_resource_object("window", prop.value[0])
            else:  # no EWMH window manager (twm, plain dwm…): start from the keyboard focus
                window = d.get_input_focus().focus
            for _ in range(8):  # up to the top-level window, which names the application
                if isinstance(window, int) or window == root:
                    return False
                names = window.get_wm_class()
                if names:
                    break
                window = window.query_tree().parent
            else:
                return False
            kind = window.get_full_property(d.intern_atom("_NET_WM_WINDOW_TYPE"), X.AnyPropertyType)
            if kind and d.intern_atom("_NET_WM_WINDOW_TYPE_DESKTOP") in kind.value:
                return True  # desktop icons
            return any(name.lower() in _X11_FILE_MANAGERS for name in names)
        finally:
            d.close()
    except Exception:
        return False
