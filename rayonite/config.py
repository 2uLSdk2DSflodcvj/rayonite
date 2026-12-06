"""Persistent user settings stored as JSON in the platform config folder."""

from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path
from typing import Any, Callable

DEFAULTS: dict[str, Any] = {
    "language": "auto",
    "theme": "apricot",
    "wheel_size": 340,
    "animation_speed": 1.0,
    "reduce_motion": False,
    # Triggers
    "trigger_enabled": True,
    "key_convert": "shift",
    "key_tools": "ctrl",
    "key_actions": "alt",
    "hotkey_enabled": True,
    "hotkey": "<ctrl>+<alt>+<space>",
    "show_orb": None,  # None = automatic (shown when global drag detection is unavailable)
    "orb_pos": None,
    "launch_at_login": False,
    "first_run": True,
    # Output
    "output_mode": "beside",  # beside | folder
    "output_folder": "",
    "reveal_after": False,
    "notify_done": True,
    # Images
    "jpg_quality": 90,
    "webp_quality": 88,
    "avif_quality": 70,
    "heic_quality": 85,
    "svg_min_size": 1024,
    "keep_metadata": True,
    # PDF
    "pdf_dpi": 300,
    # Video / audio
    "video_crf": 20,
    "video_preset": "medium",
    "prefer_remux": True,
    "audio_bitrate": 256,
    "gif_fps": 15,
    "gif_width": 640,
    # Tools
    "ffmpeg_path": "",
    "soffice_path": "",
}


# Theme ids that were renamed: settings saved under the old id keep working.
_RENAMED_THEMES = {"tangerine": "apricot"}


def config_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    path = base / "Rayonite"
    path.mkdir(parents=True, exist_ok=True)
    return path


class Settings:
    def __init__(self, path: Path | None = None):
        self.path = path or (config_dir() / "settings.json")
        self._data: dict[str, Any] = dict(DEFAULTS)
        self._lock = threading.Lock()
        self._listeners: list[Callable[[str, Any], None]] = []
        self.load()

    def load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for key, value in raw.items():
                    if key in DEFAULTS:
                        self._data[key] = value
                theme = self._data.get("theme")
                self._data["theme"] = _RENAMED_THEMES.get(theme, theme) if isinstance(theme, str) else theme
        except (OSError, ValueError):
            pass

    def save(self) -> None:
        with self._lock:
            tmp = self.path.with_suffix(".tmp")
            try:
                tmp.write_text(json.dumps(self._data, indent=2, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, self.path)
            except OSError:
                pass

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, DEFAULTS.get(key, default))

    def __getitem__(self, key: str) -> Any:
        return self.get(key)

    def set(self, key: str, value: Any) -> None:
        if self._data.get(key) == value:
            return
        self._data[key] = value
        self.save()
        for listener in list(self._listeners):
            try:
                listener(key, value)
            except Exception:
                pass

    def reset(self) -> None:
        self._data = dict(DEFAULTS)
        self._data["first_run"] = False
        self.save()
        for listener in list(self._listeners):
            listener("*", None)

    def on_change(self, callback: Callable[[str, Any], None]) -> None:
        self._listeners.append(callback)


_settings: Settings | None = None


def settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings


def use_settings(instance: Settings) -> None:
    """Swap the global settings object (used by tests)."""
    global _settings
    _settings = instance
