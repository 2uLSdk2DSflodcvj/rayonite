"""Base class for tool dialogs and an image canvas helper."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath
from PySide6.QtWidgets import QApplication, QLineEdit, QPlainTextEdit, QWidget

from rayonite import filetypes
from rayonite.engine.base import EngineError
from rayonite.engine.registry import Operation
from rayonite.i18n import _
from rayonite.ui.theme import color, theme
from rayonite.ui.widgets import Button, GlassWindow

PREVIEW_MAX = 1600


class ToolDialog(GlassWindow):
    accepted = Signal(dict)

    def __init__(self, controller, op: Operation | None, files: list[Path], title: str, width: int = 560,
                 height: int = 600):
        super().__init__(title, width, height)
        self.controller = controller
        self.op = op
        self.files = files
        self.file = files[0] if files else None
        self.primary: Button | None = None

    def subtitle_text(self) -> str:
        if len(self.files) > 1:
            return _("{n} files").format(n=len(self.files))
        return self.file.name if self.file else ""

    def standard_footer(self, primary_text: str, on_reset=None, extra_left=()) -> Button:
        left = list(extra_left)
        if on_reset is not None:
            reset = Button(_("Reset"), "secondary")
            reset.clicked.connect(on_reset)
            left.insert(0, reset)
        self.primary = Button(primary_text, "primary")
        self.primary.clicked.connect(self.on_accept)
        self.set_footer(left, [self.primary])
        return self.primary

    def on_accept(self) -> None:
        if self._closing:
            return
        params = self.params()
        if params is None:
            return
        self.accepted.emit(params)
        self.close_animated()

    def params(self) -> dict | None:
        return {}

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.primary is not None:
            focus = QApplication.focusWidget()
            if not isinstance(focus, (QLineEdit, QPlainTextEdit)):
                self.on_accept()
                return
        super().keyPressEvent(event)

    def fail(self, message: str) -> None:
        self.controller.toast.notify(_("Something went wrong"), message, "error")
        self.close_animated()


def load_preview(path: Path, max_side: int = PREVIEW_MAX) -> tuple[QImage, tuple[int, int]]:
    """Load an image (or a video frame) as a QImage, downscaled, plus the original size."""
    from rayonite import render
    from rayonite.engine import images

    cat = filetypes.category(path)
    if cat == filetypes.VIDEO:
        from rayonite.engine import av, ffmpeg

        info = ffmpeg.probe(path)
        data = av.thumbnail(path, min(info.duration * 0.1, 3.0), height=min(1080, info.height or 720))
        img = QImage.fromData(data)
        if img.isNull():
            raise EngineError(_("Could not read a frame from this video."))
        return img, (info.width or img.width(), info.height or img.height())
    im = images.load(path)
    size = im.size
    if max(size) > max_side:
        im = im.copy()
        im.thumbnail((max_side, max_side))
    return render.pil_to_qimage(im), size


class ImageCanvas(QWidget):
    """Shows an image fitted in the widget; maps between widget and normalised image coords."""

    def __init__(self, image: QImage | None = None, padding: int = 8, radius: float = 10):
        super().__init__()
        self.image = image or QImage()
        self.padding = padding
        self.radius = radius
        self.setMinimumSize(200, 160)

    def set_image(self, image: QImage) -> None:
        self.image = image
        self.update()

    def image_rect(self) -> QRectF:
        if self.image.isNull():
            return QRectF()
        area = QRectF(self.rect()).adjusted(self.padding, self.padding, -self.padding, -self.padding)
        scale = min(area.width() / self.image.width(), area.height() / self.image.height())
        w, h = self.image.width() * scale, self.image.height() * scale
        return QRectF(area.center().x() - w / 2, area.center().y() - h / 2, w, h)

    def to_norm(self, pos: QPointF) -> QPointF:
        r = self.image_rect()
        if r.isEmpty():
            return QPointF()
        return QPointF((pos.x() - r.left()) / r.width(), (pos.y() - r.top()) / r.height())

    def from_norm(self, pos: QPointF) -> QPointF:
        r = self.image_rect()
        return QPointF(r.left() + pos.x() * r.width(), r.top() + pos.y() * r.height())

    def paint_image(self, p: QPainter, rounded: bool = True) -> QRectF:
        r = self.image_rect()
        if r.isEmpty():
            return r
        from rayonite.render import checkerboard

        p.save()
        if rounded:
            path = QPainterPath()
            path.addRoundedRect(r, self.radius * 0.6, self.radius * 0.6)
            p.setClipPath(path)
        if self.image.hasAlphaChannel():
            checkerboard(p, r, 8)
        p.drawImage(r, self.image)
        p.restore()
        return r

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        paint_panel(p, QRectF(self.rect()), self.radius)
        self.paint_image(p)


def paint_panel(p: QPainter, rect: QRectF, radius: float = 12) -> None:
    t = theme()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color(t.surface))
    p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
    p.setBrush(QColor(0, 0, 0, 0))
