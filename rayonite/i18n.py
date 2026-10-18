"""Tiny translation layer.

Strings are written in English in the code and looked up in a per-language
dictionary at runtime. Missing entries fall back to English.
"""

from __future__ import annotations

import locale
import os

_lang = "en"
_table: dict[str, str] = {}

SUPPORTED = {"en": "English", "fr": "Français"}


def detect_language() -> str:
    for var in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
        value = os.environ.get(var)
        if value:
            return value[:2].lower()
    try:
        from PySide6.QtCore import QLocale

        return QLocale.system().name()[:2].lower()
    except Exception:
        pass
    try:
        code = locale.getlocale()[0] or ""
        return code[:2].lower()
    except Exception:
        return "en"


def set_language(code: str) -> None:
    global _lang, _table
    if not code or code == "auto":
        code = detect_language()
    _lang = code if code in SUPPORTED else "en"
    if _lang == "fr":
        from rayonite.locales.fr import STRINGS

        _table = STRINGS
    else:
        _table = {}


def language() -> str:
    return _lang


def _(text: str) -> str:
    return _table.get(text, text)


def suffix(word: str) -> str:
    """Translate a file-name suffix ('Cut' as in 'clip Cut.mp4'), which may differ from the same label."""
    return _table.get("suffix:" + word, _table.get(word, word))


def plural(n: int, one: str, many: str) -> str:
    return (_(one) if n == 1 else _(many)).format(n=n)
