"""'Add BG': put an image on a gradient with padding, rounded corners and a shadow."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QConicalGradient, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QAbstractButton, QColorDialog, QFileDialog, QGridLayout, QWidget

from rayonite import render
from rayonite.i18n import _
from rayonite.ui import icons
from rayonite.ui.anim import Animator, clamp
from rayonite.ui.dialogs.base import ToolDialog, load_preview, paint_panel
from rayonite.ui.theme import color, theme
from rayonite.ui.widgets import Segmented, SliderRow, label, row

DEFAULTS = {"padding": 160, "corners": 24, "shadow": 24, "ratio": "auto",
            "background": {"type": "gradient", "id": "sunset"}}


class Swatch(QAbstractButton):
    def __init__(self, spec: dict, size: int = 32):
        super().__init__()
        self.spec = spec
        self.setFixedSize(size + 6, size + 6)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.anim = Animator(self)
        self.anim.frame.connect(self.update)
        self.sel = self.anim.spring(0.0, 420, 0.7)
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
        s = 1 + 0.06 * self.hover.value
        c = QPointF(self.width() / 2, self.height() / 2)
        size = (self.width() - 6) * s
        rect = QRectF(c.x() - size / 2, c.y() - size / 2, size, size)
        path = QPainterPath()
        path.addRoundedRect(rect, 8, 8)
        p.save()
        p.setClipPath(path)
        kind = self.spec.get("type")
        if kind == "gradient":
            render.paint_gradient(p, rect, self.spec["id"])
        elif kind == "solid":
            p.fillRect(rect, QColor(self.spec["color"]))
        elif kind == "transparent":
            render.checkerboard(p, rect, 5)
        elif kind == "custom":
            g = QConicalGradient(rect.center(), 90)
            for i, hue in enumerate(range(0, 361, 60)):
                g.setColorAt(i / 6, QColor.fromHsv(hue % 360, 200, 255))
            p.fillRect(rect, g)
        elif kind == "image":
            p.fillRect(rect, QColor(255, 255, 255, 140))
        p.restore()
        if kind == "image":
            icons.paint(p, "image", rect.adjusted(7, 7, -7, -7), color(t.text), stroke=2)
        p.setPen(QPen(QColor(0, 0, 0, 30), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
        sel = clamp(self.sel.value)
        if sel > 0.01:
            p.setPen(QPen(color(t.accent), 2.2 * sel))
            p.drawRoundedRect(rect.adjusted(-2.5, -2.5, 2.5, 2.5), 10, 10)


class PreviewView(QWidget):
    def __init__(self):
        super().__init__()
        self.image = QImage()
        self.previous = QImage()
        self.anim = Animator(self)
        self.anim.frame.connect(self.update)
        self.fade = self.anim.spring(1.0, 260, 1.0)
        self.setMinimumSize(420, 300)

    def set_image(self, image: QImage, fade: bool = False) -> None:
        if fade and not self.image.isNull():
            self.previous = self.image
            self.fade.snap(0.0)
            self.fade.set(1.0)
            self.anim.start()
        self.image = image
        self.update()

    def _fit(self, img: QImage) -> QRectF:
        area = QRectF(self.rect()).adjusted(16, 16, -16, -16)
        scale = min(area.width() / img.width(), area.height() / img.height())
        w, h = img.width() * scale, img.height() * scale
        return QRectF(area.center().x() - w / 2, area.center().y() - h / 2, w, h)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        paint_panel(p, QRectF(self.rect()), 14)
        if self.image.isNull():
            return
        f = clamp(self.fade.value)
        if f < 1 and not self.previous.isNull():
            p.setOpacity(1 - f)
            p.drawImage(self._fit(self.previous), self.previous)
        p.setOpacity(f if not self.previous.isNull() else 1.0)
        target = self._fit(self.image)
        if self.image.hasAlphaChannel():
            render.checkerboard(p, target, 8)
        p.drawImage(target, self.image)


class BackgroundDialog(ToolDialog):
    def __init__(self, controller, op, files: list[Path]):
        super().__init__(controller, op, files, _("Add BG"), 620, 760)
        self.source, _size = load_preview(files[0], 900)
        self.values = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULTS.items()}
        self.image_cache: dict = {}
        self.preview = PreviewView()
        self.body_layout.addWidget(self.preview, 1)

        grid = QGridLayout()
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(4)
        self.swatches: list[Swatch] = []
        gradient_ids = list(render.GRADIENTS)
        for i, gid in enumerate(gradient_ids):
            self._add_swatch(grid, 0, i, {"type": "gradient", "id": gid})
        self._add_swatch(grid, 0, len(gradient_ids), {"type": "image"})
        for i, hex_color in enumerate(render.SOLIDS):
            self._add_swatch(grid, 1, i, {"type": "solid", "color": hex_color})
        self._add_swatch(grid, 1, len(render.SOLIDS), {"type": "custom"})
        self._add_swatch(grid, 1, len(render.SOLIDS) + 1, {"type": "transparent"})
        self.swatches[0].setChecked(True)
        swatch_box = QWidget()
        swatch_box.setLayout(grid)
        bg_label = label(_("Background"), 13, 550)
        bg_label.setFixedWidth(96)
        bg_label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.body_layout.addWidget(row(bg_label, swatch_box, None))

        self.padding = SliderRow(_("Padding"), 0, 400, self.values["padding"], 2, lambda v: f"{v:.0f} px")
        self.corners = SliderRow(_("Corners"), 0, 140, self.values["corners"], 1, lambda v: f"{v:.0f} px")
        self.shadow = SliderRow(_("Shadow"), 0, 120, self.values["shadow"], 1, lambda v: f"{v:.0f} px")
        for key, widget in (("padding", self.padding), ("corners", self.corners), ("shadow", self.shadow)):
            widget.changed.connect(lambda v, k=key: self._set(k, v))
            self.body_layout.addWidget(widget)
        self.ratio = Segmented([("auto", _("Auto")), ("1:1", "1:1"), ("16:9", "16:9"), ("4:5", "4:5"),
                                ("9:16", "9:16")], "auto", compact=True)
        self.ratio.changed.connect(lambda v: self._set("ratio", v, fade=True))
        ratio_label = label(_("Ratio"), 13, 550)
        ratio_label.setFixedWidth(96)
        self.body_layout.addWidget(row(ratio_label, None, self.ratio))
        self.standard_footer(_("Save with Background"), self._reset)
        self._refresh(fade=False)

    def _add_swatch(self, grid: QGridLayout, r: int, c: int, spec: dict) -> None:
        sw = Swatch(spec)
        sw.clicked.connect(lambda _=False, s=sw: self._pick(s))
        grid.addWidget(sw, r, c)
        self.swatches.append(sw)

    def _pick(self, swatch: Swatch) -> None:
        spec = dict(swatch.spec)
        if spec["type"] == "image":
            path, _f = QFileDialog.getOpenFileName(self, _("Choose a background image"), "",
                                                   _("Images") + " (*.png *.jpg *.jpeg *.webp *.bmp)")
            if not path:
                swatch.setChecked(False)
                self._restore_check()
                return
            spec["path"] = path
        elif spec["type"] == "custom":
            current = QColor(self.values["background"].get("color", "#FF7A2E"))
            chosen = QColorDialog.getColor(current, self, _("Background color"))
            if not chosen.isValid():
                swatch.setChecked(False)
                self._restore_check()
                return
            spec = {"type": "solid", "color": chosen.name()}
            swatch.spec = {"type": "custom", "color": chosen.name()}
        for other in self.swatches:
            other.setChecked(other is swatch)
        self.values["background"] = spec
        self._refresh(fade=True)

    def _restore_check(self) -> None:
        current = self.values["background"]
        for sw in self.swatches:
            same = sw.spec.get("type") == current.get("type") and sw.spec.get("id") == current.get("id") and \
                sw.spec.get("color") == current.get("color")
            sw.setChecked(same)

    def _set(self, key: str, value, fade: bool = False) -> None:
        self.values[key] = value
        self._refresh(fade)

    def _refresh(self, fade: bool) -> None:
        composed = render.compose_background(self.source, self.values, image_cache=self.image_cache)
        self.preview.set_image(composed, fade=fade)

    def _reset(self) -> None:
        self.values = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULTS.items()}
        self.padding.set_value(DEFAULTS["padding"])
        self.corners.set_value(DEFAULTS["corners"])
        self.shadow.set_value(DEFAULTS["shadow"])
        self.ratio.set_value("auto")
        for i, sw in enumerate(self.swatches):
            sw.setChecked(i == 0)
        self._refresh(fade=True)

    def params(self) -> dict:
        return dict(self.values)
