"""Tests for the persistent settings in rayonite/config.py."""

from __future__ import annotations

import json

from rayonite.config import DEFAULTS, Settings
from rayonite.ui.theme import THEMES


def test_default_theme_exists():
    assert DEFAULTS["theme"] in THEMES


def test_renamed_theme_is_migrated(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"theme": "tangerine"}), encoding="utf-8")
    assert Settings(path).get("theme") == "apricot"


def test_other_themes_are_kept(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"theme": "lime"}), encoding="utf-8")
    assert Settings(path).get("theme") == "lime"
