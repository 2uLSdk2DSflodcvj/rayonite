"""Annotate (arrows, shapes, text, highlighter, numbered steps) and Redact images."""

from __future__ import annotations

import copy
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QHBoxLayout, QLineEdit, QWidget

from rayonite import render
from rayonite.i18n import _
from rayonite.ui.anim import Animator, clamp
from rayonite.ui.dialogs.base import ImageCanvas, ToolDialog, load_preview, paint_panel
from rayonite.ui.theme import color, font, theme
from rayonite.ui.widgets import IconButton, Segmented

COLORS = ["#FF4D1A", "#FFC400", "#22C55E", "#3B82F6", "#A855F7", "#111111", "#FFFFFF"]
WIDTHS = {"s": 4.0, "m": 7.0, "l": 12.0}
ANNOTATE_TOOLS = [("arrow", "Arrow"), ("pen", "Pen"), ("highlighter", "Highlighter"), ("line", "Line"),
                  ("rect", "Rectangle"), ("ellipse", "Ellipse"), ("text", "Text"), ("step", "Number"),
                  ("pixelate", "Pixelate"), ("blur", "Blur")]
REDACT_TOOLS = [("redact", "Black box"), ("pixelate", "Pixelate"), ("blur", "Blur")]
TOOL_ICONS = {"redact": "redact_box"}
RECT_TOOLS = {"rect", "ellipse", "redact", "pixelate", "blur"}


class ColorDot(QAbstractButton):
    def __init__(self, hex_color: str):
        super().__init__()
        self.hex = hex_color
        self.setCheckable(True)
        self.setFixedSize(26, 26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.anim = Animator(self)
        self.anim.frame.connect(self.update)
        self.sel = self.anim.spring(0.0, 420, 0.7)
        self.toggled.connect(lambda v: (self.sel.set(1.0 if v else 0.0), self.anim.start()))

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = QPointF(13, 13)
        s = clamp(self.sel.value)
        p.setPen(QPen(QColor(0, 0, 0, 40), 1))
        p.setBrush(QColor(self.hex))
        p.drawEllipse(c, 8 + 1.5 * s, 8 + 1.5 * s)
        if s > 0.01:
            p.setPen(QPen(color(theme().accent), 2 * s))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(c, 12, 12)


class AnnotCanvas(ImageCanvas):
    def __init__(self, image, dialog: "AnnotateDialog"):
        super().__init__(image, padding=12, radius=14)
        self.dialog = dialog
        self.shapes: list[dict] = []
        self.current: dict | None = None
        self.undo_stack: list[list[dict]] = []
        self.redo_stack: list[list[dict]] = []
        self.anim = Animator(self)
        self.anim.frame.connect(self.update)
        self.pop = self.anim.spring(1.0, 500, 0.6)
        self.editor: QLineEdit | None = None
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMinimumSize(560, 400)

    def _norm(self, pos: QPointF) -> list[float]:
        n = self.to_norm(pos)
        return [clamp(n.x()), clamp(n.y())]

    def _commit(self, shape: dict) -> None:
        self.undo_stack.append(copy.deepcopy(self.shapes))
        self.redo_stack.clear()
        self.shapes.append(shape)
        self.pop.snap(0.0)
        self.pop.set(1.0)
        self.anim.start()
        self.dialog.update_buttons()

    def undo(self) -> None:
        if self.undo_stack:
            self.redo_stack.append(copy.deepcopy(self.shapes))
            self.shapes = self.undo_stack.pop()
            self.update()
            self.dialog.update_buttons()

    def redo(self) -> None:
        if self.redo_stack:
            self.undo_stack.append(copy.deepcopy(self.shapes))
            self.shapes = self.redo_stack.pop()
            self.update()
            self.dialog.update_buttons()

    def clear(self) -> None:
        if self.shapes:
            self.undo_stack.append(copy.deepcopy(self.shapes))
            self.shapes = []
            self.update()
            self.dialog.update_buttons()

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or not self.image_rect().contains(event.position()):
            return
        self._finish_text()
        tool = self.dialog.tool
        pt = self._norm(event.position())
        style = {"color": self.dialog.color, "width": WIDTHS[self.dialog.stroke]}
        if tool == "text":
            self._start_text(event.position(), pt)
            return
        if tool == "step":
            number = 1 + sum(1 for s in self.shapes if s["type"] == "step")
            self._commit({"type": "step", "points": [pt], "number": number, "color": self.dialog.color,
                          "size": 14 + WIDTHS[self.dialog.stroke] * 2})
            return
        if tool in RECT_TOOLS:
            self.current = {"type": tool, "rect": [pt[0], pt[1], 0, 0], "origin": pt, **style}
            if tool == "redact":
                self.current["color"] = "#000000"
        else:
            self.current = {"type": tool, "points": [pt], **style}
        self.update()

    def mouseMoveEvent(self, event) -> None:
        if self.current is None:
            return
        pt = self._norm(event.position())
        shape = self.current
        if "origin" in shape:
            ox, oy = shape["origin"]
            shape["rect"] = [min(ox, pt[0]), min(oy, pt[1]), abs(pt[0] - ox), abs(pt[1] - oy)]
        elif shape["type"] in ("arrow", "line"):
            shape["points"] = [shape["points"][0], pt]
        else:
            shape["points"].append(pt)
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        shape = self.current
        self.current = None
        if shape is None:
            return
        shape.pop("origin", None)
        if "rect" in shape and (shape["rect"][2] < 0.004 or shape["rect"][3] < 0.004):
            self.update()
            return
        if shape["type"] in ("arrow", "line") and len(shape["points"]) < 2:
            self.update()
            return
        self._commit(shape)

    def _start_text(self, pos: QPointF, pt: list[float]) -> None:
        size = 22 + WIDTHS[self.dialog.stroke] * 3
        r = self.image_rect()
        px = max(10.0, size * max(r.width(), r.height()) / 1000)
        editor = QLineEdit(self)
        editor.setPlaceholderText(_("Type, then Enter"))
        editor.setFont(font(px, 700))
        editor.setStyleSheet(f"background: rgba(255,255,255,0.85); color: {self.dialog.color};"
                             "border: 1.5px dashed rgba(0,0,0,0.25); border-radius: 6px; padding: 0 4px;")
        editor.resize(260, int(px * 1.6))
        editor.move(int(pos.x()), int(pos.y() - px * 1.1))
        editor.show()
        editor.setFocus()
        editor.returnPressed.connect(self._finish_text)
        editor.setProperty("norm", pt)
        editor.setProperty("size", size)
        self.editor = editor

    def _finish_text(self) -> None:
        editor = self.editor
        if editor is None:
            return
        self.editor = None
        text = editor.text().strip()
        pt = editor.property("norm")
        size = editor.property("size")
        editor.deleteLater()
        if text:
            self._commit({"type": "text", "points": [list(pt)], "text": text, "size": size,
                          "color": self.dialog.color})

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        paint_panel(p, QRectF(self.rect()), 14)
        r = self.paint_image(p, rounded=False)
        if r.isEmpty():
            return
        p.save()
        p.setClipRect(r)
        p.translate(r.topLeft())
        shapes = self.shapes
        if shapes:
            done, last = shapes[:-1], shapes[-1]
            render.paint_shapes(p, done, r.width(), r.height(), self.image)
            k = clamp(self.pop.value)
            p.save()
            p.setOpacity(0.3 + 0.7 * k)
            render.paint_shapes(p, [last], r.width(), r.height(), self.image)
            p.restore()
        if self.current is not None:
            preview = dict(self.current)
            preview.pop("origin", None)
            render.paint_shapes(p, [preview], r.width(), r.height(), self.image)
            if "rect" in preview:
                x, y, w, h = preview["rect"]
                p.setPen(QPen(color(theme().accent), 1.2, Qt.PenStyle.DashLine))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRect(QRectF(x * r.width(), y * r.height(), w * r.width(), h * r.height()))
        p.restore()


class AnnotateDialog(ToolDialog):
    redact_mode = False

    def __init__(self, controller, op, files: list[Path]):
        title = _("Redact") if self.redact_mode else _("Annotate")
        super().__init__(controller, op, files, title, 860, 720)
        image, _size = load_preview(files[0], 1600)
        tools = REDACT_TOOLS if self.redact_mode else ANNOTATE_TOOLS
        self.tool = tools[0][0]
        self.color = COLORS[0]
        self.stroke = "m"
        bar = QWidget()
        bar_layout = QHBoxLayout(bar)
        bar_layout.setContentsMargins(0, 0, 0, 0)
        bar_layout.setSpacing(5)
        self.tool_buttons: dict[str, IconButton] = {}
        for key, name in tools:
            btn = IconButton(TOOL_ICONS.get(key, key), 34, tooltip=_(name), checkable=True)
            btn.clicked.connect(lambda _=False, k=key: self.set_tool(k))
            bar_layout.addWidget(btn)
            self.tool_buttons[key] = btn
        bar_layout.addSpacing(10)
        self.color_dots: list[ColorDot] = []
        if not self.redact_mode:
            for hex_color in COLORS:
                dot = ColorDot(hex_color)
                dot.clicked.connect(lambda _=False, c=hex_color: self.set_color(c))
                bar_layout.addWidget(dot)
                self.color_dots.append(dot)
            bar_layout.addSpacing(8)
            self.width_control = Segmented([("s", "S"), ("m", "M"), ("l", "L")], "m", compact=True)
            self.width_control.changed.connect(lambda v: setattr(self, "stroke", v))
            bar_layout.addWidget(self.width_control)
        bar_layout.addStretch(1)
        self.undo_btn = IconButton("undo", 34, tooltip=_("Undo") + " (Ctrl+Z)")
        self.redo_btn = IconButton("redo", 34, tooltip=_("Redo") + " (Ctrl+Shift+Z)")
        self.clear_btn = IconButton("trash", 34, tooltip=_("Clear all"))
        for b in (self.undo_btn, self.redo_btn, self.clear_btn):
            bar_layout.addWidget(b)
        self.body_layout.addWidget(bar)
        self.canvas = AnnotCanvas(image, self)
        self.body_layout.addWidget(self.canvas, 1)
        self.undo_btn.clicked.connect(self.canvas.undo)
        self.redo_btn.clicked.connect(self.canvas.redo)
        self.clear_btn.clicked.connect(self.canvas.clear)
        self.set_tool(self.tool)
        if self.color_dots:
            self.color_dots[0].setChecked(True)
        self.standard_footer(_("Save"))
        self.update_buttons()

    def set_tool(self, key: str) -> None:
        self.tool = key
        for k, btn in self.tool_buttons.items():
            btn.setChecked(k == key)

    def set_color(self, hex_color: str) -> None:
        self.color = hex_color
        for dot in self.color_dots:
            dot.setChecked(dot.hex == hex_color)
        for btn in self.tool_buttons.values():
            btn.swatch = None

    def update_buttons(self) -> None:
        self.undo_btn.setEnabled(bool(self.canvas.undo_stack))
        self.redo_btn.setEnabled(bool(self.canvas.redo_stack))
        self.clear_btn.setEnabled(bool(self.canvas.shapes))
        if self.primary:
            self.primary.setEnabled(bool(self.canvas.shapes))

    def keyPressEvent(self, event) -> None:
        mods = event.modifiers()
        if event.key() == Qt.Key.Key_Z and mods & Qt.KeyboardModifier.ControlModifier:
            if mods & Qt.KeyboardModifier.ShiftModifier:
                self.canvas.redo()
            else:
                self.canvas.undo()
            return
        if event.key() == Qt.Key.Key_Y and mods & Qt.KeyboardModifier.ControlModifier:
            self.canvas.redo()
            return
        super().keyPressEvent(event)

    def params(self) -> dict | None:
        self.canvas._finish_text()
        if not self.canvas.shapes:
            return None
        return {"shapes": self.canvas.shapes, "redact": self.redact_mode}


class RedactDialog(AnnotateDialog):
    redact_mode = True
