"""Small option dialogs: speed, resize, rotate, split, protect, unlock, frame, merge order."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter, QPainterPath
from PySide6.QtWidgets import QAbstractItemView, QLineEdit, QListWidget, QListWidgetItem, QWidget

from rayonite import filetypes
from rayonite.engine import ffmpeg
from rayonite.engine.base import EngineError
from rayonite.i18n import _
from rayonite.ui import icons
from rayonite.ui.anim import Animator
from rayonite.ui.dialogs.base import ImageCanvas, ToolDialog, load_preview, paint_panel
from rayonite.ui.theme import color, theme
from rayonite.ui.widgets import IconButton, NumberField, Segmented, Slider, Toggle, label, row
from rayonite.ui.workers import Latest


def _lbl(text: str, width: int = 120):
    lbl = label(text, 13, 550)
    lbl.setFixedWidth(width)
    return lbl


# ---------------------------------------------------------------------------
# Speed
# ---------------------------------------------------------------------------

class SpeedDialog(ToolDialog):
    SPEEDS = [0.25, 0.5, 0.75, 1.25, 1.5, 2.0, 3.0, 4.0]

    def __init__(self, controller, op, files: list[Path]):
        super().__init__(controller, op, files, _("Speed"), 560, 290)
        try:
            self.duration = ffmpeg.probe(files[0]).duration
        except EngineError:
            self.duration = 0.0
        self.body_layout.addWidget(label(self.subtitle_text(), 12.5, 550, dim=True))
        self.speed = Segmented([(s, f"{s:g}×") for s in self.SPEEDS], 2.0, compact=True)
        self.speed.changed.connect(self._update)
        self.body_layout.addWidget(self.speed)
        self.pitch = Toggle(True)
        self.body_layout.addWidget(row(_lbl(_("Keep pitch"), 160), None, self.pitch))
        self.result = label("", 13, 600)
        self.body_layout.addWidget(self.result)
        self.body_layout.addStretch(1)
        self.standard_footer(_("Apply"))
        self._update()

    def _update(self, *_args) -> None:
        if self.duration:
            new = self.duration / float(self.speed.value)
            self.result.setText(_("Duration: {a} → {b}").format(a=ffmpeg.format_time(self.duration),
                                                                b=ffmpeg.format_time(new)))

    def params(self) -> dict:
        return {"factor": float(self.speed.value), "keep_pitch": self.pitch.isChecked()}


# ---------------------------------------------------------------------------
# Resize
# ---------------------------------------------------------------------------

class ResizeDialog(ToolDialog):
    def __init__(self, controller, op, files: list[Path]):
        self.cat = filetypes.category(files[0])
        super().__init__(controller, op, files, _("Resize"), 560, 330 if self.cat == filetypes.VIDEO else 380)
        self.body_layout.addWidget(label(self.subtitle_text(), 12.5, 550, dim=True))
        self.result = label("", 13.5, 650)
        if self.cat == filetypes.VIDEO:
            info = ffmpeg.probe(files[0])
            self.src_size = (info.width, info.height)
            heights = [h for h in (2160, 1440, 1080, 720, 480, 360, 240) if h < (info.height or 99999)] or [480]
            self.height_control = Segmented([(h, f"{h}p") for h in heights], heights[0], compact=True)
            self.height_control.changed.connect(self._update)
            self.body_layout.addWidget(self.height_control)
        else:
            from PIL import Image

            from rayonite.engine import images

            images.ensure_plugins()
            if filetypes.extension(files[0]) in ("svg", "svgz"):
                self.src_size = images.load(files[0]).size
            else:
                with Image.open(files[0]) as im:
                    w, h = im.size
                    # The engine resizes the upright image: swap for EXIF orientations that turn it 90°.
                    if im.getexif().get(0x0112, 1) in (5, 6, 7, 8):
                        w, h = h, w
                    self.src_size = (w, h)
            self.mode = Segmented([("percent", _("Percent")), ("long_side", _("Longest side")),
                                   ("exact", _("Exact size"))], "percent")
            self.mode.changed.connect(self._mode_changed)
            self.body_layout.addWidget(self.mode)
            self.percent = Segmented([(p, f"{p}%") for p in (75, 50, 33, 25, 10)], 50, compact=True)
            self.long_side = Segmented([(s, str(s)) for s in (3840, 2560, 1920, 1280, 1024, 512)], 1920,
                                       compact=True)
            self.w_field = NumberField(self.src_size[0], 1, 30000)
            self.h_field = NumberField(self.src_size[1], 1, 30000)
            self.keep = Toggle(True)
            self.exact_row = row(label("W", 13, 600, dim=True), self.w_field, label("H", 13, 600, dim=True),
                                 self.h_field, 12, label(_("Keep ratio"), 12.5, 550), self.keep, None)
            for w in (self.percent, self.long_side, self.exact_row):
                self.body_layout.addWidget(w)
            for w in (self.percent, self.long_side):
                w.changed.connect(self._update)
            self._edited = "w"
            self.w_field.textEdited.connect(lambda _t: self._sync("w"))
            self.h_field.textEdited.connect(lambda _t: self._sync("h"))
            self.keep.toggled.connect(lambda _v: self._sync(self._edited))
            self._mode_changed("percent")
        self.body_layout.addWidget(self.result)
        self.body_layout.addStretch(1)
        self.standard_footer(_("Resize"))
        self._update()

    def _mode_changed(self, mode) -> None:
        self.percent.setVisible(mode == "percent")
        self.long_side.setVisible(mode == "long_side")
        self.exact_row.setVisible(mode == "exact")
        self._update()

    def _sync(self, changed: str) -> None:
        self._edited = changed
        if not self.keep.isChecked():
            self._update()
            return
        w0, h0 = self.src_size
        try:
            if changed == "w":
                self.h_field.setText(str(max(1, round(int(self.w_field.text()) * h0 / w0))))
            else:
                self.w_field.setText(str(max(1, round(int(self.h_field.text()) * w0 / h0))))
        except ValueError:
            pass
        self._update()

    def _update(self, *_a) -> None:
        w0, h0 = self.src_size
        if self.cat == filetypes.VIDEO:
            h = int(self.height_control.value)
            w = round(w0 * h / h0 / 2) * 2 if h0 else 0
        else:
            from rayonite.engine.images import resize_dimensions

            w, h = resize_dimensions(w0, h0, self.params())
        self.result.setText(f"{w0} × {h0}  →  {w} × {h}")

    def params(self) -> dict:
        if self.cat == filetypes.VIDEO:
            return {"height": int(self.height_control.value)}
        mode = self.mode.value
        if mode == "percent":
            return {"mode": "percent", "percent": int(self.percent.value)}
        if mode == "long_side":
            return {"mode": "long_side", "size": int(self.long_side.value)}
        try:
            w, h = int(self.w_field.text()), int(self.h_field.text())
        except ValueError:
            w, h = self.src_size
        # One file: the fields already hold its ratio, and fitting the rounded box could lose a pixel.
        return {"mode": "exact", "width": w, "height": h, "keep_aspect": self.keep.isChecked() and len(self.files) > 1}


# ---------------------------------------------------------------------------
# Rotate & flip with an animated preview
# ---------------------------------------------------------------------------

class RotatePreview(QWidget):
    def __init__(self, image: QImage):
        super().__init__()
        self.image = image
        self.anim = Animator(self)
        self.anim.frame.connect(self.update)
        self.angle = self.anim.spring(0.0, 220, 0.72)
        self.fx = self.anim.spring(1.0, 260, 0.8)
        self.fy = self.anim.spring(1.0, 260, 0.8)
        self.setMinimumHeight(300)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        paint_panel(p, QRectF(self.rect()), 14)
        if self.image.isNull():
            return
        area = QRectF(self.rect()).adjusted(30, 30, -30, -30)
        diag = max(self.image.width(), self.image.height())
        scale = min(area.width(), area.height()) / diag
        w, h = self.image.width() * scale, self.image.height() * scale
        p.translate(area.center())
        p.rotate(self.angle.value)
        p.scale(self.fx.value, self.fy.value)
        rect = QRectF(-w / 2, -h / 2, w, h)
        path = QPainterPath()
        path.addRoundedRect(rect, 8, 8)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color(theme().shadow))
        p.drawRoundedRect(rect.translated(0, 4), 8, 8)
        p.setClipPath(path)
        p.drawImage(rect, self.image)


class RotateDialog(ToolDialog):
    def __init__(self, controller, op, files: list[Path]):
        self.cat = filetypes.category(files[0])
        super().__init__(controller, op, files, _("Rotate"), 520, 520)
        if self.cat == filetypes.PDF:
            from rayonite.engine import pdf

            image = pdf.render_page(files[0], 0, 600)
        else:
            image, _size = load_preview(files[0], 700)
        self.preview = RotatePreview(image)
        self.body_layout.addWidget(self.preview, 1)
        self.rotation = 0
        self.flip_h = False
        self.flip_v = False
        buttons = [IconButton("rotate_left", 44, tooltip=_("Rotate left")),
                   IconButton("rotate", 44, tooltip=_("Rotate right"))]
        buttons[0].clicked.connect(lambda: self._rotate(-90))
        buttons[1].clicked.connect(lambda: self._rotate(90))
        if self.cat != filetypes.PDF:
            fh = IconButton("flip_h", 44, tooltip=_("Flip horizontally"))
            fv = IconButton("flip_v", 44, tooltip=_("Flip vertically"))
            fh.clicked.connect(self._flip_h)
            fv.clicked.connect(self._flip_v)
            buttons += [fh, fv]
        self.body_layout.addWidget(row(None, *buttons, None, spacing=12))
        self.standard_footer(_("Apply"), self._reset)
        if self.cat == filetypes.PDF:
            self.body_layout.addWidget(label(_("Applies to every page."), 12, 500, dim=True))

    def _rotate(self, delta: int) -> None:
        self.rotation += delta
        self.preview.angle.set(self.rotation)
        self.preview.anim.start()

    def _flip_h(self) -> None:
        self.flip_h = not self.flip_h
        self.preview.fx.set(-1.0 if self.flip_h else 1.0)
        self.preview.anim.start()

    def _flip_v(self) -> None:
        self.flip_v = not self.flip_v
        self.preview.fy.set(-1.0 if self.flip_v else 1.0)
        self.preview.anim.start()

    def _reset(self) -> None:
        self.rotation = 0
        self.flip_h = self.flip_v = False
        self.preview.angle.set(0)
        self.preview.fx.set(1)
        self.preview.fy.set(1)
        self.preview.anim.start()

    def params(self) -> dict | None:
        angle = self.rotation % 360
        if not angle and not self.flip_h and not self.flip_v:
            return None
        return {"rotate": angle, "flip_h": self.flip_h, "flip_v": self.flip_v}


# ---------------------------------------------------------------------------
# PDF split / protect / unlock
# ---------------------------------------------------------------------------

class SplitDialog(ToolDialog):
    def __init__(self, controller, op, files: list[Path]):
        super().__init__(controller, op, files, _("Split PDF"), 540, 330)
        from rayonite.engine import pdf

        self.pages = pdf.page_count(files[0])
        self.body_layout.addWidget(label(f"{self.subtitle_text()} · " + _("{n} pages").format(n=self.pages),
                                         12.5, 550, dim=True))
        self.mode = Segmented([("each", _("Every page")), ("every", _("Every N pages")), ("ranges", _("Ranges"))],
                              "each")
        self.mode.changed.connect(self._mode)
        self.body_layout.addWidget(self.mode)
        self.every = NumberField(2, 1, max(1, self.pages))
        self.every_row = row(_lbl(_("Pages per file")), self.every, None)
        self.ranges = QLineEdit()
        self.ranges.setPlaceholderText(_("e.g. 1-3, 4, 5-"))
        self.ranges_row = row(_lbl(_("Page ranges")), self.ranges, stretch_last=True)
        self.body_layout.addWidget(self.every_row)
        self.body_layout.addWidget(self.ranges_row)
        self.hint = label("", 12, 500, dim=True)
        self.body_layout.addWidget(self.hint)
        self.body_layout.addStretch(1)
        self.standard_footer(_("Split"))
        self._mode("each")

    def _mode(self, mode) -> None:
        self.every_row.setVisible(mode == "every")
        self.ranges_row.setVisible(mode == "ranges")
        hints = {"each": _("Creates one PDF per page."), "every": _("Groups consecutive pages."),
                 "ranges": _("Each range becomes a PDF.")}
        self.hint.setText(hints[mode])

    def params(self) -> dict | None:
        mode = self.mode.value
        if mode == "ranges":
            from rayonite.engine.pdf import parse_ranges

            try:
                parse_ranges(self.ranges.text(), self.pages)
            except EngineError as exc:
                self.hint.setText(str(exc))
                return None
            return {"mode": "ranges", "ranges": self.ranges.text()}
        if mode == "every":
            return {"mode": "every", "every": int(self.every.text() or 2)}
        return {"mode": "each"}


class ProtectDialog(ToolDialog):
    def __init__(self, controller, op, files: list[Path]):
        super().__init__(controller, op, files, _("Protect PDF"), 500, 300)
        self.body_layout.addWidget(label(self.subtitle_text(), 12.5, 550, dim=True))
        self.pw1 = QLineEdit()
        self.pw2 = QLineEdit()
        for field, placeholder in ((self.pw1, _("Password")), (self.pw2, _("Confirm password"))):
            field.setEchoMode(QLineEdit.EchoMode.Password)
            field.setPlaceholderText(placeholder)
            self.body_layout.addWidget(field)
        show = Toggle(False)
        show.toggled.connect(lambda v: [f.setEchoMode(QLineEdit.EchoMode.Normal if v else QLineEdit.EchoMode.Password)
                                        for f in (self.pw1, self.pw2)])
        self.body_layout.addWidget(row(label(_("Show password"), 12.5, 550), None, show))
        self.hint = label(_("AES-256 encryption. Without the password the file cannot be opened."), 12, 500,
                          dim=True, wrap=True)
        self.body_layout.addWidget(self.hint)
        self.standard_footer(_("Protect"))
        self.pw1.setFocus()

    def params(self) -> dict | None:
        if not self.pw1.text():
            self.hint.setText(_("Enter a password."))
            return None
        if self.pw1.text() != self.pw2.text():
            self.hint.setText(_("The passwords do not match."))
            return None
        return {"password": self.pw1.text()}


class UnlockDialog(ToolDialog):
    def __init__(self, controller, op, files: list[Path]):
        super().__init__(controller, op, files, _("Unlock PDF"), 480, 230)
        self.body_layout.addWidget(label(self.subtitle_text(), 12.5, 550, dim=True))
        self.pw = QLineEdit()
        self.pw.setEchoMode(QLineEdit.EchoMode.Password)
        self.pw.setPlaceholderText(_("Password"))
        self.body_layout.addWidget(self.pw)
        self.hint = label(_("Creates an unprotected copy."), 12, 500, dim=True)
        self.body_layout.addWidget(self.hint)
        self.standard_footer(_("Unlock"))
        self.pw.setFocus()

    def params(self) -> dict | None:
        from rayonite.engine import pdf

        try:
            pdf.open_pdf(self.file, self.pw.text()).close()
        except EngineError:
            self.hint.setText(_("Wrong password."))
            return None
        return {"password": self.pw.text()}


# ---------------------------------------------------------------------------
# Video frame export
# ---------------------------------------------------------------------------

class FrameDialog(ToolDialog):
    def __init__(self, controller, op, files: list[Path]):
        super().__init__(controller, op, files, _("Save a frame"), 680, 560)
        self.info = ffmpeg.probe(files[0])
        image, _size = load_preview(files[0], 960)
        self.canvas = ImageCanvas(image, padding=12, radius=14)
        self.body_layout.addWidget(self.canvas, 1)
        self.slider = Slider(0, max(0.05, self.info.duration - 0.05), min(3.0, self.info.duration * 0.1), 0.04)
        self.time_label = label("", 13, 650)
        self.time_label.setFixedWidth(90)
        self.body_layout.addWidget(row(self.slider, self.time_label, stretch_last=False))
        self.latest = Latest()
        self.slider.changed.connect(self._seek)
        self.standard_footer(_("Save PNG"))
        self._seek(self.slider.value)

    def _seek(self, t: float) -> None:
        from rayonite.engine import av

        self.time_label.setText(ffmpeg.format_time(t, precise=True))
        src = self.file
        height = min(720, self.info.height or 720)
        self.latest.run(lambda: QImage.fromData(av.thumbnail(src, t, height)),
                        lambda img: self.canvas.set_image(img) if not img.isNull() else None)

    def params(self) -> dict:
        return {"time": self.slider.value}


# ---------------------------------------------------------------------------
# Merge order
# ---------------------------------------------------------------------------

class MergeOrderDialog(ToolDialog):
    def __init__(self, controller, op, files: list[Path]):
        super().__init__(controller, op, files, _("Merge order"), 520, 480)
        from rayonite.engine.images import _natural_key

        self.body_layout.addWidget(label(_("Drag to reorder. The first file comes first."), 12.5, 550, dim=True))
        self.list = QListWidget()
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.list.setStyleSheet(
            "QListWidget { background: rgba(255,255,255,0.28); border: none; border-radius: 12px; padding: 6px;"
            " font-size: 13px; } QListWidget::item { padding: 9px 10px; border-radius: 8px; }"
            f" QListWidget::item:selected {{ background: {theme().accent}; color: white; }}")
        for path in sorted(files, key=lambda p: _natural_key(p.name)):
            item = QListWidgetItem(icons.icon("file", color(theme().text), 18), path.name)
            item.setData(Qt.ItemDataRole.UserRole, str(path))
            self.list.addItem(item)
        self.body_layout.addWidget(self.list, 1)
        self.standard_footer(_("Merge"))

    def params(self) -> dict:
        order = [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())]
        return {"order": order}

