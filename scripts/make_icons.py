"""Export the app icon (drawn in code) to PNG/ICO files for packaging."""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtGui import QGuiApplication  # noqa: E402

from rayonite import render  # noqa: E402
from rayonite.ui import appicon  # noqa: E402


def main() -> None:
    QGuiApplication.instance() or QGuiApplication([])
    assets = ROOT / "rayonite" / "assets"
    images = {size: render.qimage_to_pil(appicon.render(size), keep_alpha=True) for size in (16, 24, 32, 48, 64,
                                                                                               128, 256, 512)}
    images[256].save(assets / "rayonite.png")
    images[512].save(ROOT / "packaging" / "rayonite-512.png")
    images[256].save(assets / "rayonite.ico", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
    print("icons written to", assets)


if __name__ == "__main__":
    main()
