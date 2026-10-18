"""Crop dialog for images and video (with a frame as preview)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen

from rayonite import filetypes
from rayonite.i18n import _
from rayonite.ui.anim import Animator, clamp
from rayonite.ui.dialogs.base import ImageCanvas, ToolDialog, load_preview, paint_panel
from rayonite.ui.theme import color, theme
from rayonite.ui.widgets import NumberField, Segmented, label, row

RATIOS = [("free", None), ("original", "original"), ("1:1", 1.0), ("16:9", 16 / 9), ("9:16", 9 / 16),
          ("4:3", 4 / 3), ("3:4", 3 / 4)]
MIN_PX = 8


class CropCanvas(ImageCanvas):
    changed = Signal()

    def __init__(self, image, size: tuple[int, int]):
        super().__init__(image, padding=18)
        self.orig_w, self.orig_h = size
        self.anim = Animator(self)
        self.anim.frame.connect(self.update)
        self.sx, self.sy = self.anim.spring(0, 420, 0.9), self.anim.spring(0, 420, 0.9)
        self.sw, self.sh = self.anim.spring(1, 420, 0.9), self.anim.spring(1, 420, 0.9)
        self.grid = self.anim.spring(0, 300, 1.0)
        self.sel = QRectF(0, 0, 1, 1)
        self.ratio: float | None = None
        self.drag: str | None = None
        self.drag_start = QPointF()
        self.drag_rect = QRectF()
        self.hover_handle: str | None = None
        self.setMouseTracking(True)
        self.setMinimumSize(420, 380)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    # -- model ---------------------------------------------------------------
    def norm_ratio(self) -> float | None:
        if self.ratio is None:
            return None
        return self.ratio * self.orig_h / self.orig_w

    def set_selection(self, rect: QRectF, animate: bool = True) -> None:
        rect = rect.normalized()
        rect = QRectF(clamp(rect.x()), clamp(rect.y()), rect.width(), rect.height())
        rect.setWidth(min(rect.width(), 1 - rect.x()))
        rect.setHeight(min(rect.height(), 1 - rect.y()))
        self.sel = rect
        for spring, value in ((self.sx, rect.x()), (self.sy, rect.y()), (self.sw, rect.width()),
                              (self.sh, rect.height())):
            if animate:
                spring.set(value)
            else:
                spring.snap(value)
        self.anim.start()
        self.changed.emit()

    def set_ratio(self, ratio: float | None) -> None:
        self.ratio = ratio
        rn = self.norm_ratio()
        if rn is None:
            self.update()
            return
        c = self.sel.center()
        w, h = self.sel.width(), self.sel.height()
        area = max(w * h, 0.04)
        w = (area * rn) ** 0.5
        h = w / rn
        scale = min(1.0, 1 / w, 1 / h)
        w, h = w * scale, h * scale
        # Grow to the largest rect of this ratio that fits.
        grow = min(1 / w, 1 / h)
        w, h = w * grow, h * grow
        x = min(max(0.0, c.x() - w / 2), 1 - w)
        y = min(max(0.0, c.y() - h / 2), 1 - h)
        self.set_selection(QRectF(x, y, w, h))

    def reset(self) -> None:
        self.ratio = None
        self.set_selection(QRectF(0, 0, 1, 1))

    def set_pixel_size(self, w: int | None = None, h: int | None = None) -> None:
        rect = QRectF(self.sel)
        rn = self.norm_ratio()
        if w is not None:
            nw = min(1.0, max(MIN_PX / self.orig_w, w / self.orig_w))
            rect.setWidth(nw)
            if rn:
                rect.setHeight(nw / rn)
        if h is not None:
            nh = min(1.0, max(MIN_PX / self.orig_h, h / self.orig_h))
            rect.setHeight(nh)
            if rn:
                rect.setWidth(nh * rn)
        if rect.right() > 1:
            rect.moveLeft(max(0.0, 1 - rect.width()))
        if rect.bottom() > 1:
            rect.moveTop(max(0.0, 1 - rect.height()))
        self.set_selection(rect)

    def pixel_size(self) -> tuple[int, int]:
        return round(self.sel.width() * self.orig_w), round(self.sel.height() * self.orig_h)

    # -- geometry ------------------------------------------------------------
    def shown_rect(self) -> QRectF:
        r = self.image_rect()
        return QRectF(r.left() + self.sx.value * r.width(), r.top() + self.sy.value * r.height(),
                      self.sw.value * r.width(), self.sh.value * r.height())

    def handles(self) -> dict[str, QPointF]:
        r = self.shown_rect()
        return {
            "tl": r.topLeft(), "tr": r.topRight(), "bl": r.bottomLeft(), "br": r.bottomRight(),
            "t": QPointF(r.center().x(), r.top()), "b": QPointF(r.center().x(), r.bottom()),
            "l": QPointF(r.left(), r.center().y()), "r": QPointF(r.right(), r.center().y()),
        }

    def handle_at(self, pos: QPointF) -> str | None:
        for name, point in self.handles().items():
            if abs(pos.x() - point.x()) <= 13 and abs(pos.y() - point.y()) <= 13:
                return name
        if self.shown_rect().contains(pos):
            return "move"
        if self.image_rect().contains(pos):
            return "new"
        return None

    # -- events --------------------------------------------------------------
    def mousePressEvent(self, event) -> None:
        handle = self.handle_at(event.position())
        if handle is None:
            return
        self.drag = handle
        self.drag_start = self.to_norm(event.position())
        self.drag_rect = QRectF(self.sel)
        if handle == "new":
            self.drag = "br"
            self.drag_rect = QRectF(self.drag_start, self.drag_start)
        self.grid.set(1.0)
        self.anim.start()

    def mouseMoveEvent(self, event) -> None:
        if self.drag is None:
            handle = self.handle_at(event.position())
            cursors = {"tl": Qt.CursorShape.SizeFDiagCursor, "br": Qt.CursorShape.SizeFDiagCursor,
                       "tr": Qt.CursorShape.SizeBDiagCursor, "bl": Qt.CursorShape.SizeBDiagCursor,
                       "t": Qt.CursorShape.SizeVerCursor, "b": Qt.CursorShape.SizeVerCursor,
                       "l": Qt.CursorShape.SizeHorCursor, "r": Qt.CursorShape.SizeHorCursor,
                       "move": Qt.CursorShape.SizeAllCursor, "new": Qt.CursorShape.CrossCursor}
            self.setCursor(cursors.get(handle, Qt.CursorShape.ArrowCursor))
            return
        pos = self.to_norm(event.position())
        if self.drag == "move":
            d = pos - self.drag_start
            rect = QRectF(self.drag_rect)
            rect.moveLeft(min(max(0.0, rect.left() + d.x()), 1 - rect.width()))
            rect.moveTop(min(max(0.0, rect.top() + d.y()), 1 - rect.height()))
        else:
            rect = self._resized(self.drag, pos)
        self.set_selection(rect, animate=False)

    def mouseReleaseEvent(self, event) -> None:
        self.drag = None
        self.grid.set(0.0)
        self.anim.start()

    def mouseDoubleClickEvent(self, event) -> None:
        if self.ratio is None:
            self.reset()
        else:
            self.set_ratio(self.ratio)

    def keyPressEvent(self, event) -> None:
        step = (10 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1)
        dx = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1}.get(event.key(), 0) * step / self.orig_w
        dy = {Qt.Key.Key_Up: -1, Qt.Key.Key_Down: 1}.get(event.key(), 0) * step / self.orig_h
        if dx or dy:
            rect = QRectF(self.sel)
            rect.moveLeft(min(max(0.0, rect.left() + dx), 1 - rect.width()))
            rect.moveTop(min(max(0.0, rect.top() + dy), 1 - rect.height()))
            self.set_selection(rect, animate=True)
            return
        super().keyPressEvent(event)

    def _resized(self, handle: str, pos: QPointF) -> QRectF:
        x0, y0, x1, y1 = self.drag_rect.left(), self.drag_rect.top(), self.drag_rect.right(), self.drag_rect.bottom()
        px, py = clamp(pos.x()), clamp(pos.y())
        if "l" in handle:
            x0 = px
        if "r" in handle:
            x1 = px
        if "t" in handle:
            y0 = py
        if "b" in handle:
            y1 = py
        min_w, min_h = MIN_PX / self.orig_w, MIN_PX / self.orig_h
        if x1 < x0:
            x0, x1 = x1, x0
        if y1 < y0:
            y0, y1 = y1, y0
        w, h = max(min_w, x1 - x0), max(min_h, y1 - y0)
        rn = self.norm_ratio()
        if rn:
            if handle in ("l", "r"):
                h = w / rn
                cy = self.drag_rect.center().y()
                y0 = cy - h / 2
            elif handle in ("t", "b"):
                w = h * rn
                cx = self.drag_rect.center().x()
                x0 = cx - w / 2
            else:
                if w / h > rn:
                    w = h * rn
                else:
                    h = w / rn
                if "l" in handle:
                    x0 = self.drag_rect.right() - w
                if "t" in handle:
                    y0 = self.drag_rect.bottom() - h
            scale = min(1.0, 1 / w, 1 / h)
            w, h = w * scale, h * scale
            x0 = min(max(0.0, x0), 1 - w)
            y0 = min(max(0.0, y0), 1 - h)
        else:
            x0, y0 = max(0.0, x0), max(0.0, y0)
            w, h = min(w, 1 - x0), min(h, 1 - y0)
        return QRectF(x0, y0, w, h)

    # -- painting ------------------------------------------------------------
    def paintEvent(self, event) -> None:
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        paint_panel(p, QRectF(self.rect()), 14)
        img_rect = self.paint_image(p, rounded=False)
        if img_rect.isEmpty():
            return
        sel = self.shown_rect()
        outside = QPainterPath()
        outside.addRect(img_rect)
        inner = QPainterPath()
        inner.addRect(sel)
        p.fillPath(outside.subtracted(inner), QColor(25, 12, 5, 120))
        g = clamp(self.grid.value)
        if g > 0.01:
            p.setPen(QPen(QColor(255, 255, 255, int(150 * g)), 1))
            for i in (1, 2):
                x = sel.left() + sel.width() * i / 3
                y = sel.top() + sel.height() * i / 3
                p.drawLine(QPointF(x, sel.top()), QPointF(x, sel.bottom()))
                p.drawLine(QPointF(sel.left(), y), QPointF(sel.right(), y))
        accent = color(t.accent)
        p.setPen(QPen(accent, 2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(sel)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(accent)
        for name, pt in self.handles().items():
            if len(name) == 2:
                p.drawRect(QRectF(pt.x() - 5, pt.y() - 5, 10, 10))
            elif name in ("t", "b"):
                p.drawRoundedRect(QRectF(pt.x() - 12, pt.y() - 2.5, 24, 5), 2, 2)
            else:
                p.drawRoundedRect(QRectF(pt.x() - 2.5, pt.y() - 12, 5, 24), 2, 2)


class CropDialog(ToolDialog):
    def __init__(self, controller, op, files: list[Path]):
        video = filetypes.category(files[0]) == filetypes.VIDEO
        super().__init__(controller, op, files, _("Crop Video") if video else _("Crop Image"), 600, 660)
        image, size = load_preview(files[0])
        self.canvas = CropCanvas(image, size)
        self.body_layout.addWidget(self.canvas, 1)
        options = [(key, _("Free") if key == "free" else _("Original") if key == "original" else key)
                   for key, _v in RATIOS]
        self.ratio_control = Segmented(options, "free", compact=True)
        self.ratio_control.changed.connect(self._ratio_changed)
        self.body_layout.addWidget(row(label(_("Aspect ratio"), 13, 550), None, self.ratio_control))
        self.w_field = NumberField(size[0], 1, size[0])
        self.h_field = NumberField(size[1], 1, size[1])
        self.w_field.value_changed.connect(lambda v: self.canvas.set_pixel_size(w=v))
        self.h_field.value_changed.connect(lambda v: self.canvas.set_pixel_size(h=v))
        self.body_layout.addWidget(row(label("W", 13, 600, dim=True), self.w_field, 6, label("H", 13, 600, dim=True),
                                       self.h_field, label("px", 12, 500, dim=True), None,
                                       label(_("Drag to select · double-click to reset"), 11.5, 500, dim=True)))
        self.canvas.changed.connect(self._sync_fields)
        self.standard_footer(_("Apply"), self._reset)

    def _ratio_changed(self, key) -> None:
        value = dict(RATIOS)[key]
        if value == "original":
            value = self.canvas.orig_w / self.canvas.orig_h
        self.canvas.set_ratio(value)

    def _reset(self) -> None:
        self.ratio_control.set_value("free")
        self.canvas.reset()

    def _sync_fields(self) -> None:
        w, h = self.canvas.pixel_size()
        self.w_field.set_value(w)
        self.h_field.set_value(h)

    def params(self) -> dict:
        s = self.canvas.sel
        return {"x": s.x(), "y": s.y(), "w": s.width(), "h": s.height()}
