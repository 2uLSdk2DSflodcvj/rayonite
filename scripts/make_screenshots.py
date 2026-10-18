"""Generate the README screenshots into docs/screenshots (needs ffmpeg).

Usage: python scripts/make_screenshots.py [--lang fr]
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_SCALE_FACTOR", "2")
os.environ.pop("DISPLAY", None)
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))


def sample_files(folder: Path) -> dict[str, Path]:
    import math

    import pymupdf
    from PIL import Image, ImageDraw, ImageFilter

    w, h = 1600, 1000
    img = Image.new("RGB", (w, h))
    px = img.load()
    for y in range(h):
        t = y / h
        for x in range(w):
            px[x, y] = (int(255 - 90 * t), int(170 - 60 * t + 30 * math.sin(x / 300)), int(110 + 100 * t))
    d = ImageDraw.Draw(img)
    d.ellipse((1050, 160, 1330, 440), fill=(255, 226, 150))
    for i, color in enumerate([(120, 70, 110), (90, 50, 90), (60, 35, 70)]):
        base = 640 + i * 110
        pts = [(0, h)] + [(x, base - 160 * abs(math.sin(x / (260 + 70 * i) + i))) for x in range(0, w + 40, 40)] + [(w, h)]
        d.polygon(pts, fill=color)
    img = img.filter(ImageFilter.GaussianBlur(1.2))
    photo = folder / "Coucher de soleil.jpg"
    img.save(photo, quality=92)

    page = Image.new("RGB", (1275, 1650), "white")
    d = ImageDraw.Draw(page)
    lines = ["Title: Nurses Turnover: Retention of the Staff",
             "According to (Alharbi, 2022), the causes of nurse turnover and retention",
             "methods in a Kuwaiti government outpatient setting were studied in this",
             "literature-based mixed-methods study."] * 9
    for i, line in enumerate(lines):
        d.text((130, 140 + i * 34), line, fill=(20, 20, 20))
    page_path = folder / "Page 001.jpg"
    page.save(page_path, quality=92)

    clip = folder / "Vacances.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=1280x720:rate=30", "-f", "lavfi", "-i",
                    "sine=frequency=220:sample_rate=44100:beep_factor=4", "-t", "24", "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(clip)], check=True)

    doc = pymupdf.open()
    for i in range(10):
        p = doc.new_page()
        p.insert_text((72, 110), f"Chapitre {i + 1}", fontsize=34)
        for j in range(18):
            p.insert_text((72, 170 + j * 26), "Lorem ipsum dolor sit amet, consectetur adipiscing elit.", fontsize=12)
    pdf = folder / "Rapport.pdf"
    doc.save(str(pdf))
    return {"photo": photo, "page": page_path, "clip": clip, "pdf": pdf}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--lang", default="fr")
    args = parser.parse_args()
    out = ROOT / "docs" / "screenshots"
    out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="rayonite-shots-"))
    os.environ["XDG_CONFIG_HOME"] = str(tmp / "config")

    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtWidgets import QApplication

    app = QApplication([])
    from rayonite.i18n import set_language
    from rayonite.ui import theme, workers

    set_language(args.lang)
    theme.load_fonts()
    theme.set_theme("tangerine")
    app.setStyleSheet(theme.stylesheet())
    workers.init()
    import render_previews as rp
    from rayonite.engine.registry import CONVERT, TOOLS
    from rayonite.ui import dialogs
    from rayonite.ui.wheel import WheelWindow

    files = sample_files(tmp)

    def save(img: QImage, name: str, pad: int = 70) -> None:
        dpr = img.devicePixelRatio() or 1
        w, h = int(img.width() / dpr + 2 * pad), int(img.height() / dpr + 2 * pad)
        bg = rp.desktop_background(int(w * dpr), int(h * dpr))
        bg.setDevicePixelRatio(dpr)
        p = QPainter(bg)
        p.drawImage(QPointF(pad, pad), img)
        p.end()
        path = out / f"{name}.webp"
        bg.save(str(path), "WEBP", 88)
        print("wrote", path.relative_to(ROOT))

    def settle(widget, seconds: float = 0.4) -> None:
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)
        for child in [widget] + widget.findChildren(object):
            anim = getattr(child, "anim", None)
            if anim is not None:
                for spring in anim._springs:
                    spring.snap(spring.target)
        app.processEvents()

    for name, path, mode, hover in (("wheel-convert", files["photo"], CONVERT, 1),
                                    ("wheel-tools", files["clip"], TOOLS, 0),
                                    ("wheel-pdf", files["pdf"], TOOLS, 2)):
        wheel = WheelWindow()
        wheel.open_with([path], mode=mode, click_mode=True)
        wheel.hide()
        save(wheel.render_preview(hover=hover), name, 40)

    def shoot(dialog_name: str, file: Path, name: str, prepare=None, wait: float = 0.4) -> None:
        dlg = dialogs.create(dialog_name, None, None, [file])
        dlg.appear.snap(1)
        dlg.show()
        settle(dlg, wait)
        if prepare:
            prepare(dlg)
            settle(dlg, 1.2)
        save(dlg.grab().toImage(), name, 30)
        dlg.hide()

    def cut(d) -> None:
        d.seek(5.0)
        d.split()
        d.seek(9.0)
        d.split()
        d.timeline.selected = 1
        d.toggle_selected()
        d.seek(15.5)
        d.split()
        d.seek(19.0)

    shoot("cutter", files["clip"], "cutter", cut, wait=4.0)
    shoot("background", files["page"], "add-background")
    shoot("crop", files["photo"], "crop", lambda d: d.ratio_control.set_value("16:9", emit=True))
    shoot("organize", files["pdf"], "organize", wait=3.0)
    shoot("edit", files["photo"], "edit", lambda d: (d._set_filter("warm"), d.rows["vignette"].set_value(45),
                                                     d._set("vignette", 0.45)), wait=0.5)


if __name__ == "__main__":
    main()
