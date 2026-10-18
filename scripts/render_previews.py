"""Render the wheel and dialogs to PNG files (for docs and visual checks).

Usage: python scripts/render_previews.py OUTPUT_DIR [sample files...]
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QPointF  # noqa: E402
from PySide6.QtGui import QImage, QLinearGradient, QPainter, QRadialGradient, QColor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402


def desktop_background(w: int, h: int) -> QImage:
    img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
    p = QPainter(img)
    g = QLinearGradient(0, 0, w, h)
    g.setColorAt(0, QColor("#F8A13A"))
    g.setColorAt(0.5, QColor("#F3633F"))
    g.setColorAt(1, QColor("#B788D8"))
    p.fillRect(img.rect(), g)
    r = QRadialGradient(QPointF(w * 0.8, h * 0.15), w * 0.5)
    r.setColorAt(0, QColor(250, 210, 80, 200))
    r.setColorAt(1, QColor(250, 210, 80, 0))
    p.fillRect(img.rect(), r)
    p.end()
    return img


def compose(widget_img: QImage, name: str, out_dir: Path, scale: int = 2) -> None:
    w, h = widget_img.width() // scale + 160, widget_img.height() // scale + 80
    bg = desktop_background(w * scale, h * scale)
    bg.setDevicePixelRatio(scale)
    p = QPainter(bg)
    p.drawImage(QPointF(80, 40), widget_img)
    p.end()
    bg.save(str(out_dir / f"{name}.png"))


def main() -> None:
    out_dir = Path(sys.argv[1])
    out_dir.mkdir(parents=True, exist_ok=True)
    files = [Path(f) for f in sys.argv[2:]]
    app = QApplication.instance() or QApplication([])
    from rayonite.i18n import set_language
    from rayonite.ui import theme

    set_language(os.environ.get("RAYONITE_LANG", "en"))
    theme.load_fonts()
    theme.set_theme(os.environ.get("RAYONITE_THEME", "tangerine"))
    from rayonite.engine.registry import ACTIONS, CONVERT, TOOLS
    from rayonite.ui.wheel import WheelWindow

    for f in files:
        for mode in (CONVERT, TOOLS, ACTIONS):
            wheel = WheelWindow()
            wheel.open_with([f], mode=mode, click_mode=True)
            wheel.hide()
            hover = 3 if len(wheel.segments) > 3 else 0
            img = wheel.render_preview(hover=hover)
            compose(img, f"wheel-{f.stem}-{mode}", out_dir)
            wheel.deleteLater()
    app.processEvents()


if __name__ == "__main__":
    main()


def render_dialog(cls, files, name: str, out_dir: Path, setup=None) -> None:
    """Render a tool dialog (settled) to a PNG."""
    dlg = cls(None, None, files)
    if setup:
        setup(dlg)
    dlg.appear.snap(1.0)
    dlg.setWindowOpacity(1.0)
    dlg.show()
    QApplication.processEvents()
    for _ in range(80):
        QApplication.processEvents()
        for child in dlg.findChildren(object):
            anim = getattr(child, "anim", None)
            if anim is not None:
                for s in anim._springs:
                    s.snap(s.target)
    img = dlg.grab().toImage()
    compose(img, name, out_dir, scale=int(img.devicePixelRatio()) or 1)
    dlg.hide()
    dlg.deleteLater()
