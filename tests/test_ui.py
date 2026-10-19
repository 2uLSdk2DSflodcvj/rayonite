"""UI logic tests (offscreen Qt): wheel drag & drop, cutter model, dialogs, translations."""

from __future__ import annotations

import math
import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import QApplication

from rayonite.engine import registry


@pytest.fixture
def wheel(qapp):
    from rayonite.ui import theme, workers
    from rayonite.ui.wheel import WheelWindow

    theme.load_fonts()
    workers.init()
    w = WheelWindow()
    yield w
    w.close_wheel(immediate=True)
    w.deleteLater()


def _mime(files: list[Path]) -> QMimeData:
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(f)) for f in files])
    return mime


def _segment_point(w, index: int) -> QPointF:
    n = len(w.segments)
    angle = -math.pi / 2 + index * 2 * math.pi / n
    r = (w.ri + w.ro) / 2
    return QPointF(w.c.x() + r * math.cos(angle), w.c.y() + r * math.sin(angle))


def test_wheel_drag_and_drop(wheel, workdir):
    photo = workdir / "photo.jpg"
    chosen = []
    wheel.chosen.connect(lambda op, files: chosen.append((op, files)))
    wheel.arm(QPoint(500, 400), registry.CONVERT)
    assert wheel.state == "armed"
    mime = _mime([photo])
    actions = Qt.DropAction.CopyAction | Qt.DropAction.MoveAction
    center = wheel.c.toPoint()
    QApplication.sendEvent(wheel, QDragEnterEvent(center, actions, mime, Qt.MouseButton.LeftButton,
                                                  Qt.KeyboardModifier.ShiftModifier))
    assert wheel.state == "open"
    assert wheel.segments and wheel.segments[0].op.label == "PNG"
    target = _segment_point(wheel, 0)
    move = QDragMoveEvent(target.toPoint(), actions, mime, Qt.MouseButton.LeftButton,
                          Qt.KeyboardModifier.ShiftModifier)
    QApplication.sendEvent(wheel, move)
    assert wheel.hover == 0
    assert wheel.label == "PNG"
    drop = QDropEvent(target, actions, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier)
    QApplication.sendEvent(wheel, drop)
    # The source app must never be told "move", or it could delete its file.
    assert drop.dropAction() == Qt.DropAction.CopyAction
    assert chosen and chosen[0][0].id == "convert:png" and chosen[0][1] == [photo]


def test_wheel_modifier_switches_mode(wheel, workdir):
    mime = _mime([workdir / "clip.mp4"])
    actions = Qt.DropAction.CopyAction
    wheel.arm(QPoint(500, 400), registry.CONVERT)
    QApplication.sendEvent(wheel, QDragEnterEvent(wheel.c.toPoint(), actions, mime, Qt.MouseButton.LeftButton,
                                                  Qt.KeyboardModifier.ShiftModifier))
    assert wheel.mode == registry.CONVERT
    QApplication.sendEvent(wheel, QDragMoveEvent(wheel.c.toPoint(), actions, mime, Qt.MouseButton.LeftButton,
                                                 Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.ControlModifier))
    assert wheel.mode == registry.TOOLS
    assert wheel.segments[0].op.id == "tool:cut"
    # Dropping on the centre cancels.
    QApplication.sendEvent(wheel, QDropEvent(QPointF(wheel.c), actions, mime, Qt.MouseButton.LeftButton,
                                             Qt.KeyboardModifier.NoModifier))
    assert wheel.state in ("closing", "idle")


def test_wheel_pagination_and_keyboard(wheel, workdir):
    chosen = []
    wheel.chosen.connect(lambda op, files: chosen.append(op))
    wheel.open_with([workdir / "doc.pdf"], QPoint(400, 400), mode=registry.CONVERT, click_mode=True)
    assert wheel.page_count() > 1
    assert wheel.segments[-1].more
    first_page = [s.label for s in wheel.segments]
    wheel.next_page()
    assert [s.label for s in wheel.segments] != first_page
    wheel.page = 0
    wheel._rebuild(direction=1)
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtCore import QEvent

    for key in (Qt.Key.Key_Right, Qt.Key.Key_Right, Qt.Key.Key_Return):
        QApplication.sendEvent(wheel, QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier))
    assert chosen and chosen[0].id == "convert:jpg"


def test_cut_model():
    from rayonite.ui.dialogs.cutter import CutModel

    m = CutModel(10.0)
    assert m.split(4.0) == 1
    assert m.split(7.0) == 2
    m.toggle(1)
    assert m.kept() == [(0.0, 4.0), (7.0, 10.0)]
    assert abs(m.kept_duration() - 7.0) < 1e-9
    m._save()  # the timeline records an undo step when a drag starts
    m.move_boundary(1, 3.0)
    assert m.kept() == [(0.0, 3.0), (7.0, 10.0)]
    m.undo()
    assert m.kept() == [(0.0, 4.0), (7.0, 10.0)]
    m.redo()
    m.set_in(1.0)
    assert m.kept()[0] == (1.0, 3.0)
    m.set_out(9.0)
    assert m.kept()[-1] == (7.0, 9.0)
    assert m.next_kept_start(5.0) == 7.0
    assert m.split(0.02) is None  # too close to an edge


def test_cut_trim_handles(qapp):
    from rayonite.ui.dialogs.cutter import CutModel, Timeline

    m = CutModel(10.0)
    tl = Timeline(m, True, True)
    tl.drag = ("edge", "in")
    tl._drag_edge("in", 3.0)
    assert tl.drag == ("trim", "in") and m.kept() == [(3.0, 10.0)]
    tl._drag_trim("in", 0.0)  # back to the start: nothing trimmed, no sliver left
    assert tl.drag == ("edge", "in") and m.pieces == [[0.0, 10.0, True]]
    tl._drag_edge("out", 8.0)
    tl._drag_trim("out", 10.0)
    assert m.pieces == [[0.0, 10.0, True]]

    m = CutModel(10.0)
    m.split(2.0)
    tl = Timeline(m, True, True)
    tl._drag_edge("in", 3.0)  # the mouse jumped past the split: only the first piece is trimmed
    assert len(m.pieces) == 3 and not m.pieces[0][2]
    assert m.pieces[1][0] == pytest.approx(1.9, abs=1e-3)


def test_dialog_params(qapp, workdir):
    from rayonite.ui import theme, workers
    from rayonite.ui.dialogs import create

    theme.load_fonts()
    workers.init()
    crop = create("crop", None, None, [workdir / "photo.jpg"])
    crop.ratio_control.set_value("1:1", emit=True)
    p = crop.params()
    assert abs(p["w"] * 640 - p["h"] * 400) < 2
    bg = create("background", None, None, [workdir / "photo.jpg"])
    assert bg.params()["background"]["type"] == "gradient"
    cutter = create("cutter", None, None, [workdir / "clip.mp4"])
    cutter.seek(1.0)
    cutter.split()
    cutter.seek(2.0)
    cutter.split()
    cutter.timeline.selected = 1
    cutter.toggle_selected()
    params = cutter.params()
    assert params["segments"] == [[0.0, 1.0], [2.0, pytest.approx(4.0, abs=0.1)]]
    rotate = create("rotate", None, None, [workdir / "photo.jpg"])
    assert rotate.params() is None
    rotate._rotate(90)
    assert rotate.params()["rotate"] == 90
    for dlg in (crop, bg, cutter, rotate):
        dlg.close()


def test_translations_complete():
    root = Path(__file__).resolve().parents[1]
    out = subprocess.run([sys.executable, str(root / "scripts" / "extract_strings.py"), "--missing"],
                         capture_output=True, text=True, timeout=120)
    assert out.stdout.strip() == "", f"Missing French strings:\n{out.stdout}"


def test_french_labels(qapp, workdir):
    from rayonite.i18n import _, set_language

    set_language("fr")
    try:
        labels = [op.label for op in registry.tool_ops([workdir / "clip.mp4"])]
        assert "Couper" in labels
        assert _("Converting to {fmt}").format(fmt="PNG") == "Conversion en PNG"
    finally:
        set_language("en")


def test_documents_without_libreoffice(workdir, monkeypatch):
    from rayonite.engine import documents, office

    monkeypatch.setattr(office, "soffice_exe", lambda: None)
    from rayonite.engine.base import Context

    res = documents.convert(Context(), workdir / "report.docx", "pdf")
    assert res.outputs[0].read_bytes()[:4] == b"%PDF"
    assert "odt" not in documents.targets_for(workdir / "report.docx")
