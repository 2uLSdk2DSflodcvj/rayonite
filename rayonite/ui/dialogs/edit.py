"""Photo adjustments with filter presets and a live preview."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QAbstractButton, QHBoxLayout, QWidget

from rayonite import render
from rayonite.engine import images
from rayonite.i18n import _
from rayonite.ui.anim import Animator, clamp
from rayonite.ui.dialogs.base import ImageCanvas, ToolDialog, load_preview
from rayonite.ui.theme import color, font, theme
from rayonite.ui.widgets import Button, SliderRow
from rayonite.ui.workers import Latest

FILTER_NAMES = {
    "none": "Original", "vivid": "Vivid", "warm": "Warm", "cool": "Cool", "mono": "Mono", "noir": "Noir",
    "fade": "Fade", "sepia": "Sepia",
}

SLIDERS = [
    ("exposure", "Exposure", -1.0, 1.0),
    ("contrast", "Contrast", -1.0, 1.0),
    ("saturation", "Saturation", -1.0, 1.0),
    ("warmth", "Warmth", -1.0, 1.0),
    ("sharpness", "Sharpness", -1.0, 1.0),
    ("vignette", "Vignette", 0.0, 1.0),
]


class FilterTile(QAbstractButton):
    def __init__(self, key: str, thumb: QImage):
        super().__init__()
        self.key = key
        self.thumb = thumb
        self.setCheckable(True)
        self.setFixedSize(66, 84)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.anim = Animator(self)
        self.anim.frame.connect(self.update)
        self.sel = self.anim.spring(0.0, 420, 0.75)
        self.hover = self.anim.spring(0.0, 420, 1.0)
        self.toggled.connect(lambda v: (self.sel.set(1.0 if v else 0.0), self.anim.start()))

    def enterEvent(self, event) -> None:
        self.hover.set(1.0)
        self.anim.start()

    def leaveEvent(self, event) -> None:
        self.hover.set(0.0)
        self.anim.start()

    def paintEvent(self, event) -> None:
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        lift = self.hover.value * 2
        rect = QRectF(5, 4 - lift, 56, 56)
        path = QPainterPath()
        path.addRoundedRect(rect, 10, 10)
        p.save()
        p.setClipPath(path)
        scale = max(rect.width() / self.thumb.width(), rect.height() / self.thumb.height())
        w, h = self.thumb.width() * scale, self.thumb.height() * scale
        p.drawImage(QRectF(rect.center().x() - w / 2, rect.center().y() - h / 2, w, h), self.thumb)
        p.restore()
        s = clamp(self.sel.value)
        if s > 0.01:
            p.setPen(QPen(color(t.accent), 2.5 * s))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(rect.adjusted(-2, -2, 2, 2), 12, 12)
        p.setPen(color(t.text) if s < 0.5 else color(t.accent_lo) if not t.dark else color(t.accent_hi))
        p.setFont(font(11, 650 if s > 0.5 else 550))
        p.drawText(QRectF(0, 64, self.width(), 18), Qt.AlignmentFlag.AlignCenter, _(FILTER_NAMES[self.key]))


class CompareCanvas(ImageCanvas):
    """Shows the edited preview; press and hold to see the original."""

    def __init__(self, original: QImage):
        super().__init__(original, padding=12, radius=14)
        self.original = original
        self.edited = original
        self.anim = Animator(self)
        self.anim.frame.connect(self.update)
        self.show_original = self.anim.spring(0.0, 360, 1.0)
        self.setToolTip(_("Press and hold to compare with the original"))

    def set_edited(self, img: QImage) -> None:
        self.edited = img
        self.update()

    def mousePressEvent(self, event) -> None:
        self.show_original.set(1.0)
        self.anim.start()

    def mouseReleaseEvent(self, event) -> None:
        self.show_original.set(0.0)
        self.anim.start()

    def paintEvent(self, event) -> None:
        from rayonite.ui.dialogs.base import paint_panel

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        paint_panel(p, QRectF(self.rect()), 14)
        r = self.image_rect()
        path = QPainterPath()
        path.addRoundedRect(r, 8, 8)
        p.setClipPath(path)
        p.drawImage(r, self.edited)
        o = clamp(self.show_original.value)
        if o > 0.01:
            p.setOpacity(o)
            p.drawImage(r, self.original)
            p.setOpacity(1)
            p.setClipping(False)
            p.setPen(QColor(255, 255, 255))
            p.setFont(font(11, 700, 1))
            badge = QRectF(r.left() + 10, r.top() + 10, 88, 22)
            p.setBrush(QColor(0, 0, 0, int(120 * o)))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(badge, 11, 11)
            p.setPen(QColor(255, 255, 255, int(255 * o)))
            p.drawText(badge, Qt.AlignmentFlag.AlignCenter, _("ORIGINAL"))


class EditDialog(ToolDialog):
    def __init__(self, controller, op, files: list[Path]):
        super().__init__(controller, op, files, _("Edit"), 640, 780)
        self.preview, _size = load_preview(files[0], 1000)
        self.pil_preview = render.qimage_to_pil(self.preview)
        self.values = {key: 0.0 for key, *_rest in SLIDERS}
        self.filter = "none"
        self.latest = Latest()
        self.canvas = CompareCanvas(self.preview)
        self.canvas.setMinimumHeight(300)
        self.body_layout.addWidget(self.canvas, 1)

        thumb_src = self.pil_preview.copy()
        thumb_src.thumbnail((140, 140))
        strip = QWidget()
        strip_layout = QHBoxLayout(strip)
        strip_layout.setContentsMargins(0, 0, 0, 0)
        strip_layout.setSpacing(2)
        self.tiles: list[FilterTile] = []
        for key in FILTER_NAMES:
            thumb = render.pil_to_qimage(images.adjust(thumb_src, {"filter": key}))
            tile = FilterTile(key, thumb)
            tile.clicked.connect(lambda _=False, k=key: self._set_filter(k))
            strip_layout.addWidget(tile)
            self.tiles.append(tile)
        strip_layout.addStretch(1)
        self.tiles[0].setChecked(True)
        self.body_layout.addWidget(strip)

        self.rows: dict[str, SliderRow] = {}
        for key, name, lo, hi in SLIDERS:
            r = SliderRow(_(name), lo * 100, hi * 100, 0, 1, lambda v: f"{v:+.0f}" if v else "0",
                          centered=lo < 0)
            r.changed.connect(lambda v, k=key: self._set(k, v / 100))
            self.rows[key] = r
            self.body_layout.addWidget(r)
        compare = Button(_("Compare"), "secondary", "eye")
        compare.pressed.connect(lambda: (self.canvas.show_original.set(1.0), self.canvas.anim.start()))
        compare.released.connect(lambda: (self.canvas.show_original.set(0.0), self.canvas.anim.start()))
        self.standard_footer(_("Save"), self._reset, extra_left=[compare])

    def _set_filter(self, key: str) -> None:
        self.filter = key
        for tile in self.tiles:
            tile.setChecked(tile.key == key)
        self._render()

    def _set(self, key: str, value: float) -> None:
        self.values[key] = value
        self._render()

    def _render(self) -> None:
        params = self.params()
        src = self.pil_preview
        self.latest.run(lambda: render.pil_to_qimage(images.adjust(src, params)), self.canvas.set_edited)

    def _reset(self) -> None:
        for key, row_widget in self.rows.items():
            row_widget.set_value(0)
            self.values[key] = 0.0
        self._set_filter("none")

    def params(self) -> dict:
        params = {"filter": self.filter}
        params.update({k: v for k, v in self.values.items() if v})
        return params

