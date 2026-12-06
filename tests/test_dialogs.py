"""Regression tests for dialog, window, toast and job review findings (offscreen Qt)."""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QPointF, QRect, Qt
from PySide6.QtGui import QGuiApplication, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from rayonite.engine import registry


@pytest.fixture
def ui(qapp):
    from rayonite.ui import theme, workers

    theme.load_fonts()
    workers.init()
    return qapp


def _wait_until(cond, timeout: float = 5.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        QApplication.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    return cond()


def _dialog(name: str, files: list[Path]):
    from rayonite.ui.dialogs import create

    op = next((o for o in registry.tool_ops(files) if o.dialog == name), None)
    return create(name, None, op, files)


def _pdf(path: Path, pages: int) -> Path:
    import pymupdf

    doc = pymupdf.open()
    for i in range(pages):
        doc.new_page().insert_text((72, 90), f"Page {i + 1}", fontsize=20)
    doc.save(str(path))
    doc.close()
    return path


def test_annotate_and_redact_dialogs_open(ui, workdir):
    for name in ("annotate", "redact"):
        dlg = _dialog(name, [workdir / "photo.jpg"])
        dlg.show_animated()  # used to fail: a "width" attribute hid QWidget.width()
        assert dlg.isVisible() and isinstance(dlg.width(), int)
        dlg.close()


def test_dialog_accepts_only_once(ui, workdir):
    dlg = _dialog("rotate", [workdir / "photo.jpg"])
    dlg._rotate(90)
    got = []
    dlg.accepted.connect(got.append)
    dlg.on_accept()
    dlg.on_accept()  # a double click or a second Enter during the close animation
    assert len(got) == 1
    dlg.close()

    doc = _pdf(workdir / "pages.pdf", 3)
    org = _dialog("organize", [doc])
    org.grid.select_all()
    got = []
    org.accepted.connect(got.append)
    org._extract()
    org._extract()
    assert len(got) == 1
    org.close()

    class Jobs:
        submitted = []

        def submit(self, op, files, params):
            self.submitted.append(op)

    class Controller:
        jobs = Jobs()

    meta = _dialog("metadata", [workdir / "photo.jpg"])
    meta.controller = Controller()
    meta._remove_all()
    meta._remove_all()
    assert len(Jobs.submitted) == 1
    meta.close()


def test_enter_in_number_field_does_not_apply(ui, workdir):
    from rayonite.ui.widgets import NumberField

    dlg = _dialog("crop", [workdir / "photo.jpg"])
    got = []
    dlg.accepted.connect(got.append)
    dlg.show()
    dlg.activateWindow()
    field = dlg.findChildren(NumberField)[0]
    field.setFocus()
    assert _wait_until(lambda: QApplication.focusWidget() is field)
    field.selectAll()
    QTest.keyClicks(field, "500")
    QTest.keyClick(field, Qt.Key.Key_Return)
    assert not got and not dlg._closing
    dlg.primary.setFocus()
    assert _wait_until(lambda: QApplication.focusWidget() is dlg.primary)
    QTest.keyClick(dlg.primary, Qt.Key.Key_Return)  # Enter elsewhere still applies
    assert len(got) == 1
    dlg.close()


def test_resize_uses_upright_size_and_keeps_ratio(ui, tmp_path):
    from PIL import Image

    from rayonite.engine.images import resize_dimensions

    im = Image.new("RGB", (400, 300), (200, 30, 30))
    exif = im.getexif()
    exif[0x0112] = 6  # stored landscape, shown portrait
    im.save(tmp_path / "phone.jpg", exif=exif.tobytes())
    dlg = _dialog("resize", [tmp_path / "phone.jpg"])
    assert dlg.src_size == (300, 400)
    dlg.mode.set_value("exact", emit=True)
    assert resize_dimensions(300, 400, dlg.params()) == (300, 400)
    dlg.close()

    Image.new("RGB", (400, 300)).save(tmp_path / "land.png")
    Image.new("RGB", (300, 400)).save(tmp_path / "port.png")
    dlg = _dialog("resize", [tmp_path / "land.png", tmp_path / "port.png"])
    dlg.mode.set_value("exact", emit=True)
    dlg.w_field.setText("200")
    dlg._sync("w")
    params = dlg.params()
    assert (params["width"], params["height"], params["keep_aspect"]) == (200, 150, True)
    assert resize_dimensions(300, 400, params) == (112, 150)  # the portrait one is not squashed
    dlg.keep.setChecked(False)
    assert resize_dimensions(300, 400, dlg.params()) == (200, 150)
    dlg.close()


def test_resize_exact_keeps_the_typed_size_of_one_file(ui, tmp_path):
    from PIL import Image

    from rayonite.engine.images import resize_dimensions

    Image.new("RGB", (1920, 1080)).save(tmp_path / "screen.png")
    dlg = _dialog("resize", [tmp_path / "screen.png"])
    dlg.mode.set_value("exact", emit=True)
    dlg.w_field.setText("1000")
    dlg._sync("w")
    assert dlg.h_field.text() == "562"
    assert resize_dimensions(1920, 1080, dlg.params()) == (1000, 562)  # fitting the rounded box gave 999
    dlg.keep.setChecked(False)
    dlg.h_field.setText("300")
    dlg._sync("h")
    dlg.keep.setChecked(True)  # turning the ratio back on re-derives the other side
    assert (dlg.w_field.text(), dlg.h_field.text()) == ("533", "300")
    assert resize_dimensions(1920, 1080, dlg.params()) == (533, 300)
    dlg.close()


class _FakeJob:
    state = "running"
    title = "Working"
    subject = "file"
    result = None
    error = ""


def test_toast_keep_alive_does_not_grow(ui):
    from rayonite.ui.toast import ToastHost

    host = ToastHost()
    job = _FakeJob()
    host.track(job)
    for _ in range(50):
        host._frame()
    assert len(host.anim._continuous) == 1
    job.state = "done"
    host.close()
    host.deleteLater()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows lets clicks through transparent pixels")
def test_toast_takes_input_only_around_cards(ui):
    from rayonite.ui.toast import ToastHost

    host = ToastHost()
    host.notify("Hello", "world")
    _wait_until(lambda: not host.cards[0].y.moving, 3)
    host._frame()
    mask = host.mask()
    card = host.card_rect(host.cards[0]).toAlignedRect()
    assert mask.contains(card.center())
    assert not mask.contains(QRect(0, 0, host.width(), card.top() - 20).center())
    host.close()
    host.deleteLater()


def test_organize_renders_only_visible_pages_and_stops(ui, tmp_path):
    from rayonite.ui.dialogs.organize import ThumbLoader

    doc = _pdf(tmp_path / "long.pdf", 80)
    dlg = _dialog("organize", [doc])
    dlg.show_animated()
    first = dlg.grid.tiles[0]
    assert _wait_until(lambda: first.thumb is not None)
    loaded = sum(t.thumb is not None for t in dlg.grid.tiles)
    assert 0 < loaded < 80
    painted = []
    original = dlg.grid._paint_tile
    dlg.grid._paint_tile = lambda p, tile, number: (painted.append(tile), original(p, tile, number))
    dlg.grid.repaint()
    assert 0 < len(painted) < 80
    dlg.close()
    assert dlg.thumbs.stop

    loader = ThumbLoader(doc)
    loader.stop = True  # the dialog closed: queued renders end at once
    loader._render(list(range(80)))
    assert not loader.ready and not loader.busy


def test_float_window_measures_folder_once(ui, workdir, monkeypatch):
    from rayonite import filetypes
    from rayonite.ui.float_window import FloatWindow

    calls = []
    real = filetypes.total_size
    monkeypatch.setattr(filetypes, "total_size", lambda paths: calls.append(1) or real(paths))
    win = FloatWindow([workdir / "folder"])
    win.appear.snap(1.0)
    assert _wait_until(lambda: win._size_text)
    for _ in range(5):
        win.grab()
    assert len(calls) == 1
    win.close()


def test_cancelling_a_queued_job_ends_it_without_running(qapp):
    from rayonite.jobs import JobManager

    release = threading.Event()
    ran = []

    def work(ctx, files, params):
        ran.append(files[0].name)
        release.wait(5)

    op = registry.custom_op("wait", "Wait", "Waiting", "Done", work)
    manager = JobManager()
    manager.pool.setMaxThreadCount(1)
    ended = []
    manager.completed.connect(lambda job: ended.append((job.files[0].name, job.state)))
    first = manager.submit(op, [Path("first")])
    queued = manager.submit(op, [Path("queued")])
    assert _wait_until(lambda: ran == ["first"])
    queued.cancel()
    assert ended == [("queued", "cancelled")]  # at once, not after the running job
    release.set()
    assert _wait_until(lambda: len(ended) == 2)
    manager.pool.waitForDone(5000)
    QApplication.processEvents()
    assert ran == ["first"] and first.state == "done"


def test_window_fits_a_short_screen(ui):
    from rayonite.ui.widgets import SHADOW, Button, GlassWindow

    area = QGuiApplication.primaryScreen().availableGeometry()
    win = GlassWindow("Tall", 400, area.height() + 300)
    tall = QWidget()
    tall.setMinimumHeight(area.height() + 200)
    win.body_layout.addWidget(tall, 1)
    ok = Button("OK", "primary")
    win.set_footer([], [ok])
    win.show_animated()
    assert win.height() <= area.height() + 2 * SHADOW
    assert win._anchor.y() + win.height() - SHADOW <= area.bottom() + 1
    win.move(win._anchor)
    bottom = ok.mapToGlobal(QPointF(0, ok.height())).y()
    assert bottom <= area.bottom() + 1
    assert win.body_scroll.verticalScrollBar().maximum() > 0
    win.close()


def test_window_grows_with_its_content_up_to_the_screen(ui):
    from rayonite.ui.widgets import SHADOW, GlassWindow

    area = QGuiApplication.primaryScreen().availableGeometry()
    win = GlassWindow("Grow", 400, 100)
    first = QWidget()
    first.setMinimumHeight(100)
    win.body_layout.addWidget(first)
    win.show_animated()
    height = win.height()
    more = QWidget()
    more.setMinimumHeight(150)
    win.body_layout.addWidget(more)  # e.g. Home's Recent list filling up while it is open
    assert _wait_until(lambda: win.height() >= height + 150)
    assert win.body_scroll.verticalScrollBar().maximum() == 0
    huge = QWidget()
    huge.setMinimumHeight(area.height())
    win.body_layout.addWidget(huge)
    assert _wait_until(lambda: win.height() == area.height() + 2 * SHADOW)
    assert _wait_until(lambda: win.body_scroll.verticalScrollBar().maximum() > 0)
    assert area.top() - SHADOW <= win._anchor.y() <= area.bottom() + SHADOW - win.height() + 1
    win.close()


def test_dialog_that_fits_does_not_scroll(ui, workdir):
    dlg = _dialog("rotate", [workdir / "photo.jpg"])
    dlg.show_animated()
    QApplication.processEvents()
    assert dlg.body_scroll.verticalScrollBar().maximum() == 0
    dlg.close()


def test_window_body_shows_the_glass_without_the_app_stylesheet(ui):
    from PySide6.QtGui import QPalette

    from rayonite.ui.widgets import SHADOW, GlassWindow

    previous = ui.styleSheet()
    ui.setStyleSheet("")
    try:
        win = GlassWindow("Plain", 400, 300)
        win.body_layout.addStretch(1)
        win.show()
        body = win.body_scroll.geometry()
        shown = win.grab().toImage().pixelColor(SHADOW + 30, body.center().y())
        assert shown.rgb() != win.palette().color(QPalette.ColorRole.Window).rgb()  # the scroll area filled it
        win.close()
    finally:
        ui.setStyleSheet(previous)


def test_dim_labels_follow_theme_changes(ui):
    from rayonite.ui import theme
    from rayonite.ui.widgets import label

    def matches_theme(lbl) -> bool:
        shown, wanted = lbl.palette().color(lbl.foregroundRole()), theme.color(theme.theme().text_dim)
        return shown.getRgb()[:3] == wanted.getRgb()[:3] and abs(shown.alpha() - wanted.alpha()) <= 1

    previous = ui.styleSheet()
    try:
        theme.set_theme("tangerine")
        ui.setStyleSheet(theme.stylesheet())
        lbl = label("hint", dim=True)
        lbl.ensurePolished()
        assert matches_theme(lbl)
        theme.set_theme("midnight")
        ui.setStyleSheet(theme.stylesheet())  # what Controller.apply_theme does
        lbl.ensurePolished()
        assert matches_theme(lbl)
    finally:
        theme.set_theme("tangerine")
        ui.setStyleSheet(previous)


def test_pdf_redact_page_cache_is_bounded(ui, tmp_path, monkeypatch):
    from rayonite.engine import pdf
    from rayonite.ui.dialogs import pdf_redact

    doc = _pdf(tmp_path / "many.pdf", 12)
    monkeypatch.setattr(pdf, "render_page", lambda path, index, width: QImage(8, 8, QImage.Format.Format_RGB888))
    dlg = _dialog("pdf_redact", [doc])
    for i in range(12):
        dlg.show_page(i)
        assert _wait_until(lambda i=i: i in dlg.cache)
    assert len(dlg.cache) <= pdf_redact.CACHED_PAGES
    assert 11 in dlg.cache and 0 not in dlg.cache
    dlg.close()
