"""Shared fixtures: sample media generated on the fly."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rayonite.config import Settings, use_settings  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path):
    use_settings(Settings(tmp_path / "settings.json"))
    yield


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app
    # The offscreen platform crashes at exit while its clipboard holds data set from Python.
    app.clipboard().clear()


def _ffmpeg() -> str:
    from rayonite.engine.ffmpeg import find_tool

    exe = find_tool("ffmpeg")
    if not exe:
        pytest.skip("ffmpeg not available")
    return exe


@pytest.fixture(scope="session")
def samples(tmp_path_factory):
    """Create one sample file of each family."""
    from PIL import Image, ImageDraw

    root = tmp_path_factory.mktemp("samples")
    img = Image.new("RGB", (640, 400), (255, 140, 60))
    draw = ImageDraw.Draw(img)
    draw.ellipse((200, 80, 440, 320), fill=(255, 220, 120))
    draw.text((20, 20), "Rayonite", fill=(0, 0, 0))
    exif = img.getexif()
    exif[0x013B] = "Tester"
    img.save(root / "photo.jpg", quality=92, exif=exif.tobytes())
    rgba = img.convert("RGBA")
    rgba.putalpha(200)
    rgba.save(root / "alpha.png")
    frames = [Image.new("RGB", (120, 80), (i * 40, 100, 200 - i * 30)) for i in range(5)]
    frames[0].save(root / "anim.gif", save_all=True, append_images=frames[1:], duration=120, loop=0)
    (root / "vector.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64"><circle cx="32" cy="32" r="28" '
        'fill="#ff7a2e"/></svg>', encoding="utf-8")

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25",
                        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100", "-t", "4",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
                        str(root / "clip.mp4")], check=True)
        subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                        "sine=frequency=330:sample_rate=44100", "-t", "3", str(root / "tone.wav")], check=True)

    import pymupdf

    doc = pymupdf.open()
    for i in range(3):
        page = doc.new_page()
        page.insert_text((72, 90), f"Chapter {i + 1}", fontsize=22)
        page.insert_text((72, 130), f"Secret number {1000 + i} and some body text.", fontsize=11)
    doc.set_metadata({"title": "Sample", "author": "Someone"})
    doc.save(str(root / "doc.pdf"))

    (root / "notes.md").write_text("# Title\n\nSome **bold** and *italic* text.\n\n- one\n- two\n\n"
                                   "| a | b |\n|---|---|\n| 1 | 2 |\n", encoding="utf-8")
    (root / "plain.txt").write_text("First paragraph.\n\nSecond paragraph\nwith a line break.\n", encoding="utf-8")
    (root / "table.csv").write_text("name,age,city\nAda,36,London\nLinus,28,Helsinki\n", encoding="utf-8")
    (root / "subs.srt").write_text("1\n00:00:01,000 --> 00:00:02,500\nHello <i>world</i>\n\n"
                                   "2\n00:00:03,000 --> 00:00:04,000\nSecond line\n", encoding="utf-8")
    (root / "data.json").write_text('[{"a": 1, "b": "x"}, {"a": 2, "b": "y"}]', encoding="utf-8")
    (root / "folder").mkdir()
    (root / "folder" / "inner.txt").write_text("inside", encoding="utf-8")

    from docx import Document

    d = Document()
    d.add_heading("Report", level=1)
    d.add_paragraph("Hello from DOCX.")
    d.save(str(root / "report.docx"))
    return root


@pytest.fixture
def workdir(samples, tmp_path):
    """A fresh copy of the samples for tests that write outputs next to sources."""
    dest = tmp_path / "work"
    shutil.copytree(samples, dest)
    return dest
