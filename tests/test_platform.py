"""Packaging helpers: the OpenCV stand-in and desktop integration files."""

from __future__ import annotations

import sys

import numpy as np
import pytest

from rayonite.engine import cv2_shim


def test_cv2_shim_roundtrip():
    img = np.zeros((20, 30, 3), dtype=np.uint8)
    img[:, :, 2] = 255  # red in BGR
    ok, png = cv2_shim.imencode(".png", img)
    assert ok
    back = cv2_shim.imdecode(png, cv2_shim.IMREAD_COLOR)
    assert back.shape == (20, 30, 3) and back[0, 0].tolist() == [0, 0, 255]
    gray = cv2_shim.cvtColor(back, cv2_shim.COLOR_BGR2GRAY)
    assert gray.shape == (20, 30) and abs(int(gray[0, 0]) - 76) <= 1
    _t, binary = cv2_shim.threshold(gray, 253, 255, cv2_shim.THRESH_BINARY_INV)
    assert binary.max() == 255
    contours, hierarchy = cv2_shim.findContours(binary, cv2_shim.RETR_TREE, cv2_shim.CHAIN_APPROX_SIMPLE)
    assert len(contours) == 0 and hierarchy.shape == (1, 0, 4)
    matrix = cv2_shim.getRotationMatrix2D((15, 10), 90, 1.0)
    rotated = cv2_shim.warpAffine(back, matrix, (30, 20))
    assert rotated.shape == (20, 30, 3)
    assert cv2_shim.boundingRect(np.array([[1, 2], [5, 9]])) == (1, 2, 5, 8)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux desktop files")
def test_linux_menu_install(qapp, tmp_path, monkeypatch):
    from rayonite import integration

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    integration.install_menu()
    assert integration.menu_installed()
    desktop = (tmp_path / "data" / "applications" / "rayonite.desktop").read_text()
    assert "Exec=" in desktop and "MimeType=" in desktop and "image/png" in desktop
    assert (tmp_path / "data" / "nautilus" / "scripts" / "Rayonite").stat().st_mode & 0o111
    assert (tmp_path / "data" / "icons" / "hicolor" / "256x256" / "apps" / "rayonite.png").exists()
    integration.set_autostart(True)
    assert integration.autostart_enabled()
    assert "--background" in (tmp_path / "config" / "autostart" / "rayonite.desktop").read_text()
    integration.set_autostart(False)
    integration.remove_menu()
    assert not integration.menu_installed() and not integration.autostart_enabled()
