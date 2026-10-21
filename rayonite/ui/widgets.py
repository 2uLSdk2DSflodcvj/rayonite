"""Custom-painted, animated widgets matching the Rayonite look."""

from __future__ import annotations

import math
from typing import Any, Callable, Iterable

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QCursor, QFontMetricsF, QGuiApplication, QImage, QIntValidator,
                           QLinearGradient, QPainter, QPainterPath, QPen)
from PySide6.QtWidgets import (QAbstractButton, QHBoxLayout, QLabel, QLineEdit, QScrollArea, QSizePolicy, QVBoxLayout,
                               QWidget)

from rayonite.ui import icons
from rayonite.ui.anim import Animator, clamp
from rayonite.ui.theme import color, font, mix, paint_window_background, theme

SHADOW = 26
QWIDGETSIZE_MAX = 16777215


# ---------------------------------------------------------------------------
# Glass window
# ---------------------------------------------------------------------------

class BodyScroll(QScrollArea):
    """Holds a window's body. It only scrolls when the screen is too short for the whole window."""

    def __init__(self, body: QWidget):
        super().__init__()
        self.max_height = QWIDGETSIZE_MAX
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setWidget(body)
        # Show the window's glass through, even without the app stylesheet (setWidget turns filling on).
        self.viewport().setAutoFillBackground(False)
        body.setAutoFillBackground(False)

    def minimumSizeHint(self) -> QSize:
        hint = self.widget().minimumSizeHint()
        return QSize(hint.width() + self.verticalScrollBar().sizeHint().width(), min(hint.height(), self.max_height))

    def event(self, event) -> bool:
        # The body's layout changed (forwarded from the viewport): let the window grow with it.
        if event.type() == QEvent.Type.LayoutRequest:
            self.updateGeometry()
        return super().event(event)

    def keyPressEvent(self, event) -> None:
        # Arrows and page keys belong to the window's own shortcuts (e.g. frame stepping in the cutter).
        event.ignore()


class GlassWindow(QWidget):
    closed = Signal()

    def __init__(self, title: str = "", width: int = 520, height: int = 560, *, stay_on_top: bool = True,
                 parent: QWidget | None = None, closable: bool = True):
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window
        if stay_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        super().__init__(parent, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setWindowTitle(f"{title} — Rayonite" if title else "Rayonite")
        self.title = title
        self.resize(width + 2 * SHADOW, height + 2 * SHADOW)
        self.anim = Animator(self)
        self.anim.frame.connect(self._frame)
        self.appear = self.anim.spring(0.0, 280, 0.8)
        self._closing = False
        self._drag_from: QPoint | None = None
        self._anchor = QPoint()
        self._shadow: QImage | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(SHADOW, SHADOW, SHADOW, SHADOW)
        outer.setSpacing(0)
        self.header = QWidget(self)
        self.header.setFixedHeight(52)
        header_layout = QHBoxLayout(self.header)
        header_layout.setContentsMargins(14, 10, 14, 4)
        self.close_button = IconButton("close", size=28, round=True, tooltip="")
        self.close_button.clicked.connect(self.close_animated)
        self.close_button.setVisible(closable)
        header_layout.addWidget(self.close_button)
        self.title_label = QLabel(title)
        self.title_label.setFont(font(15, 650))
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header_layout.addWidget(self.title_label, 1)
        self.header_right = QHBoxLayout()
        self.header_right.setSpacing(6)
        spacer = QWidget()
        spacer.setFixedWidth(28)
        self.header_right.addWidget(spacer)
        header_layout.addLayout(self.header_right)
        outer.addWidget(self.header)
        self.body = QWidget(self)
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(22, 6, 22, 14)
        self.body_layout.setSpacing(12)
        self.body_scroll = BodyScroll(self.body)
        outer.addWidget(self.body_scroll, 1)
        self.footer = QWidget(self)
        self.footer_layout = QHBoxLayout(self.footer)
        self.footer_layout.setContentsMargins(22, 12, 22, 18)
        self.footer_layout.setSpacing(10)
        self.footer.hide()
        outer.addWidget(self.footer)

    # -- API -----------------------------------------------------------------
    def set_footer(self, left: Iterable[QWidget] = (), right: Iterable[QWidget] = ()) -> None:
        while self.footer_layout.count():
            item = self.footer_layout.takeAt(0)
            if item.widget():
                item.widget().setParent(None)
        for w in left:
            self.footer_layout.addWidget(w)
        self.footer_layout.addStretch(1)
        for w in right:
            self.footer_layout.addWidget(w)
        self.footer.show()

    def show_animated(self, near: QPoint | None = None) -> None:
        screen = QGuiApplication.screenAt(near or QCursor.pos()) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        self._fit(area)
        if near is None:
            x = area.center().x() - self.width() // 2
            y = area.center().y() - self.height() // 2
        else:
            x = near.x() - self.width() // 2
            y = near.y() - self.height() // 2
        x = max(area.left() - SHADOW, min(x, area.right() - self.width() + SHADOW))
        y = max(area.top() - SHADOW, min(y, area.bottom() - self.height() + SHADOW))
        self.move(x, y + 14)
        self.setWindowOpacity(0.0)
        self.show()
        # Set after show(): its pending move event resets the anchor to the start position.
        self._anchor = QPoint(x, y)
        self.raise_()
        self.activateWindow()
        self.appear.snap(0.0)
        self.appear.set(1.0)
        self.anim.start()

    def _fit(self, area: QRect) -> None:
        """Stay within the screen: on a short one the body scrolls, so the footer stays reachable."""
        scroll = self.body_scroll
        scroll.max_height = QWIDGETSIZE_MAX
        scroll.updateGeometry()
        need = self.layout().totalMinimumSize().height()
        limit = area.height() + 2 * SHADOW
        height = min(max(self.height(), need), limit)
        # Content that grows later may enlarge the window up to the screen height, then it scrolls.
        scroll.max_height = max(0, self.body.minimumSizeHint().height() + limit - need)
        scroll.updateGeometry()
        self.layout().activate()
        self.resize(min(self.width(), area.width() + 2 * SHADOW), height)

    def close_animated(self) -> None:
        if self._closing:
            return
        self._closing = True
        self._anchor = self.pos()
        self.appear.stiffness = 420
        self.appear.damping = 2 * math.sqrt(420)
        self.appear.set(0.0)
        self.anim.start()

    def _frame(self) -> None:
        v = self.appear.value
        self.setWindowOpacity(clamp(v * 1.2))
        if self._closing:
            self.move(self._anchor.x(), self._anchor.y() + round((1 - v) * 10))
            if v < 0.03 and not self.appear.moving:
                self.close()
        else:
            self.move(self._anchor.x(), self._anchor.y() + round((1 - clamp(v)) * 14))

    def closeEvent(self, event) -> None:
        self.closed.emit()
        super().closeEvent(event)

    # -- events --------------------------------------------------------------
    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.close_animated()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() < SHADOW + 52:
            handle = self.windowHandle()
            if handle is not None and handle.startSystemMove():
                return
            self._drag_from = event.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_from is not None:
            self.move(event.globalPosition().toPoint() - self._drag_from)
            self._anchor = self.pos()

    def mouseReleaseEvent(self, event) -> None:
        self._drag_from = None
        self._anchor = self.pos()

    def moveEvent(self, event) -> None:
        if not self.anim._timer.isActive():
            self._anchor = self.pos()
        super().moveEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(SHADOW, SHADOW, -SHADOW, -SHADOW)
        if self._shadow is None or self._shadow.size() != self.size():
            from rayonite.render import blurred_shadow

            path = QPainterPath()
            path.addRoundedRect(rect.translated(0, 8), 22, 22)
            self._shadow = blurred_shadow(self.size(), path, 18, color(theme().shadow))
        p.drawImage(0, 0, self._shadow)
        paint_window_background(p, rect, 22)

    def resizeEvent(self, event) -> None:
        self._shadow = None
        super().resizeEvent(event)
        if self.isVisible() and not self._closing and event.size().height() > event.oldSize().height():
            # Content grew after showing: keep the bottom, and so the footer, on screen.
            area = self.screen().availableGeometry()
            y = max(area.top() - SHADOW, min(self._anchor.y(), area.bottom() - self.height() + SHADOW))
            if y != self._anchor.y():
                self._anchor = QPoint(self._anchor.x(), y)
                if not self.anim._timer.isActive():
                    self.move(self._anchor)


# ---------------------------------------------------------------------------
# Buttons
# ---------------------------------------------------------------------------

class Button(QAbstractButton):
    def __init__(self, text: str = "", kind: str = "secondary", icon: str | None = None, parent=None,
                 height: int = 34):
        super().__init__(parent)
        self.setText(text)
        self.kind = kind
        self.icon_name = icon
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(height)
        self.anim = Animator(self)
        self.anim.frame.connect(self.update)
        self.hover = self.anim.spring(0.0, 420, 1.0)
        self.down = self.anim.spring(0.0, 700, 0.9)
        self.setFont(font(13, 650))
        self.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:
        fm = QFontMetricsF(self.font())
        w = fm.horizontalAdvance(self.text()) + 30 + (22 if self.icon_name else 0)
        return QSize(int(max(w, 64)), self.height())

    def enterEvent(self, event) -> None:
        self.hover.set(1.0)
        self.anim.start()

    def leaveEvent(self, event) -> None:
        self.hover.set(0.0)
        self.anim.start()

    def mousePressEvent(self, event) -> None:
        self.down.set(1.0)
        self.anim.start()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self.down.set(0.0)
        self.anim.start()
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        h, d = self.hover.value, self.down.value
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        s = 1 - 0.03 * d
        p.translate(rect.center())
        p.scale(s, s)
        p.translate(-rect.center())
        radius = 9
        enabled = self.isEnabled()
        if self.kind in ("primary", "danger"):
            base = color(t.accent if self.kind == "primary" else t.danger)
            hi = color(t.accent_hi) if self.kind == "primary" else base.lighter(118)
            lo = color(t.accent_lo) if self.kind == "primary" else base.darker(112)
            g = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            g.setColorAt(0, mix(hi, QColor("#FFFFFF"), 0.12 * h))
            g.setColorAt(1, lo)
            p.setPen(Qt.PenStyle.NoPen)
            if enabled:
                p.setBrush(QColor(lo.red(), lo.green(), lo.blue(), int(60 + 40 * h)))
                p.drawRoundedRect(rect.translated(0, 1.5), radius, radius)
            p.setBrush(g)
            p.setOpacity(1.0 if enabled else 0.45)
            p.drawRoundedRect(rect, radius, radius)
            fg = QColor(t.on_accent)
        elif self.kind == "ghost":
            bg = QColor(255, 255, 255, int(70 * h)) if not t.dark else QColor(255, 255, 255, int(20 * h))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(rect, radius, radius)
            fg = color(t.text)
            p.setOpacity(1.0 if enabled else 0.45)
        else:
            bg = color(t.track)
            bg.setAlphaF(min(1.0, bg.alphaF() + 0.18 * h))
            p.setPen(QPen(QColor(255, 255, 255, 90) if not t.dark else QColor(255, 255, 255, 25), 1))
            p.setBrush(bg)
            p.setOpacity(1.0 if enabled else 0.45)
            p.drawRoundedRect(rect, radius, radius)
            fg = color(t.text)
        p.setFont(self.font())
        fm = QFontMetricsF(self.font())
        tw = fm.horizontalAdvance(self.text())
        total = tw + (20 if self.icon_name else 0)
        x = rect.center().x() - total / 2
        if self.icon_name:
            icons.paint(p, self.icon_name, QRectF(x, rect.center().y() - 8, 16, 16), fg, stroke=2.2)
            x += 20
        p.setPen(fg)
        p.drawText(QRectF(x, rect.top(), tw + 2, rect.height()), Qt.AlignmentFlag.AlignVCenter, self.text())


class IconButton(QAbstractButton):
    def __init__(self, icon: str, size: int = 32, *, round: bool = False, tooltip: str = "", checkable=False,
                 parent=None, icon_size: int | None = None):
        super().__init__(parent)
        self.icon_name = icon
        self.round = round
        self.icon_size = icon_size or int(size * 0.5)
        self.setFixedSize(size, size)
        self.setCheckable(checkable)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        if tooltip:
            self.setToolTip(tooltip)
        self.anim = Animator(self)
        self.anim.frame.connect(self.update)
        self.hover = self.anim.spring(0.0, 420, 1.0)
        self.on = self.anim.spring(0.0, 420, 0.85)
        self.toggled.connect(lambda v: (self.on.set(1.0 if v else 0.0), self.anim.start()))
        self.swatch: QColor | None = None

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
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        h, on = self.hover.value, self.on.value
        radius = rect.height() / 2 if self.round else 9
        bg = color(t.track)
        bg.setAlphaF(clamp(bg.alphaF() * (0.75 + 0.6 * h)))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(rect, radius, radius)
        if on > 0.01:
            acc = color(t.accent)
            acc.setAlphaF(clamp(on))
            p.setBrush(acc)
            p.drawRoundedRect(rect, radius, radius)
        fg = mix(color(t.text), QColor(t.on_accent), clamp(on))
        if not self.isEnabled():
            p.setOpacity(0.4)
        s = self.icon_size
        icons.paint(p, self.icon_name, QRectF(rect.center().x() - s / 2, rect.center().y() - s / 2, s, s), fg,
                    stroke=2.2)
        if self.swatch is not None:
            p.setBrush(self.swatch)
            p.setPen(QPen(QColor(255, 255, 255), 1.5))
            p.drawEllipse(QPointF(rect.right() - 6, rect.bottom() - 6), 4.5, 4.5)


# ---------------------------------------------------------------------------
# Segmented control
# ---------------------------------------------------------------------------

class Segmented(QWidget):
    changed = Signal(object)

    def __init__(self, options: list[tuple[Any, str]], value: Any = None, parent=None, height: int = 30,
                 compact: bool = False):
        super().__init__(parent)
        self.options = options
        self.value = value if value is not None else (options[0][0] if options else None)
        self.compact = compact
        self.setFixedHeight(height)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self.anim = Animator(self)
        self.anim.frame.connect(self.update)
        self.pos_s = self.anim.spring(self._index(), 420, 0.8)
        self.hover_index = -1
        self.setFont(font(12.5, 600))
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

    def _index(self) -> int:
        for i, (v, _label) in enumerate(self.options):
            if v == self.value:
                return i
        return 0

    def set_value(self, value: Any, emit: bool = False) -> None:
        if value == self.value:
            return
        self.value = value
        self.pos_s.set(self._index())
        self.anim.start()
        if emit:
            self.changed.emit(value)

    def sizeHint(self) -> QSize:
        fm = QFontMetricsF(self.font())
        w = sum(fm.horizontalAdvance(label) + (20 if self.compact else 28) for _v, label in self.options) + 6
        return QSize(int(w), self.height())

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def _rects(self) -> list[QRectF]:
        fm = QFontMetricsF(self.font())
        widths = [fm.horizontalAdvance(label) + (20 if self.compact else 28) for _v, label in self.options]
        total = sum(widths)
        avail = self.width() - 6
        scale = avail / total if total else 1
        x = 3.0
        rects = []
        for w in widths:
            rects.append(QRectF(x, 3, w * scale, self.height() - 6))
            x += w * scale
        return rects

    def mouseMoveEvent(self, event) -> None:
        idx = next((i for i, r in enumerate(self._rects()) if r.contains(event.position())), -1)
        if idx != self.hover_index:
            self.hover_index = idx
            self.update()

    def leaveEvent(self, event) -> None:
        self.hover_index = -1
        self.update()

    def mousePressEvent(self, event) -> None:
        for i, rect in enumerate(self._rects()):
            if rect.contains(event.position()):
                self.set_value(self.options[i][0], emit=True)
                break

    def paintEvent(self, event) -> None:
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color(t.track))
        p.drawRoundedRect(rect, 9, 9)
        rects = self._rects()
        if not rects:
            return
        pos = self.pos_s.value
        i0 = max(0, min(len(rects) - 1, int(math.floor(pos))))
        i1 = min(len(rects) - 1, i0 + 1)
        frac = pos - i0
        r0, r1 = rects[i0], rects[i1]
        sel = QRectF(r0.left() + (r1.left() - r0.left()) * frac, r0.top(),
                     r0.width() + (r1.width() - r0.width()) * frac, r0.height())
        g = QLinearGradient(sel.topLeft(), sel.bottomLeft())
        g.setColorAt(0, color(t.accent_hi))
        g.setColorAt(1, color(t.accent))
        p.setBrush(g)
        p.drawRoundedRect(sel, 7, 7)
        p.setFont(self.font())
        for i, (rect_i, (_v, label)) in enumerate(zip(rects, self.options)):
            weight = clamp(1 - abs(pos - i))
            fg = mix(color(t.text), QColor(t.on_accent), weight)
            if i == self.hover_index and weight < 0.5:
                hover_bg = QColor(255, 255, 255, 60) if not t.dark else QColor(255, 255, 255, 18)
                p.setBrush(hover_bg)
                p.setPen(Qt.PenStyle.NoPen)
                p.drawRoundedRect(rect_i, 7, 7)
            p.setPen(fg)
            p.drawText(rect_i, Qt.AlignmentFlag.AlignCenter, label)
            if i < len(rects) - 1 and weight < 0.3 and clamp(1 - abs(pos - i - 1)) < 0.3:
                p.setPen(QPen(color(t.text_dim, 0.25), 1))
                x = rect_i.right()
                p.drawLine(QPointF(x, rect_i.top() + 7), QPointF(x, rect_i.bottom() - 7))


# ---------------------------------------------------------------------------
# Slider
# ---------------------------------------------------------------------------

class Slider(QWidget):
    changed = Signal(float)
    released = Signal(float)

    def __init__(self, minimum: float = 0, maximum: float = 100, value: float = 0, step: float = 1, parent=None,
                 centered: bool = False):
        super().__init__(parent)
        self.minimum, self.maximum, self.step = minimum, maximum, step
        self.value = value
        self.centered = centered
        self.setFixedHeight(26)
        self.setMinimumWidth(120)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.anim = Animator(self)
        self.anim.frame.connect(self.update)
        self.knob = self.anim.spring(0.0, 420, 0.8)
        self.display = self.anim.spring(self._frac(value), 600, 1.0)
        self._dragging = False
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def _frac(self, v: float) -> float:
        span = self.maximum - self.minimum
        return (v - self.minimum) / span if span else 0

    def set_value(self, v: float, emit: bool = False, animate: bool = True) -> None:
        v = max(self.minimum, min(self.maximum, round(v / self.step) * self.step))
        changed = v != self.value
        self.value = v
        if animate:
            self.display.set(self._frac(v))
        else:
            self.display.snap(self._frac(v))
        self.anim.start()
        if changed and emit:
            self.changed.emit(v)

    def _track(self) -> QRectF:
        return QRectF(10, self.height() / 2 - 2.5, self.width() - 20, 5)

    def _from_x(self, x: float) -> float:
        track = self._track()
        f = clamp((x - track.left()) / track.width())
        return self.minimum + f * (self.maximum - self.minimum)

    def enterEvent(self, event) -> None:
        self.knob.set(0.6)
        self.anim.start()

    def leaveEvent(self, event) -> None:
        if not self._dragging:
            self.knob.set(0.0)
            self.anim.start()

    def mousePressEvent(self, event) -> None:
        self._dragging = True
        self.knob.set(1.0)
        self.set_value(self._from_x(event.position().x()), emit=True)
        self.display.snap(self._frac(self.value))

    def mouseMoveEvent(self, event) -> None:
        if self._dragging:
            self.set_value(self._from_x(event.position().x()), emit=True)
            self.display.snap(self._frac(self.value))

    def mouseReleaseEvent(self, event) -> None:
        self._dragging = False
        self.knob.set(0.6 if self.underMouse() else 0.0)
        self.anim.start()
        self.released.emit(self.value)

    def mouseDoubleClickEvent(self, event) -> None:
        if self.centered:
            self.set_value((self.minimum + self.maximum) / 2, emit=True)
            self.released.emit(self.value)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Right, Qt.Key.Key_Up):
            self.set_value(self.value + self.step, emit=True)
            self.released.emit(self.value)
        elif event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Down):
            self.set_value(self.value - self.step, emit=True)
            self.released.emit(self.value)
        else:
            super().keyPressEvent(event)

    def wheelEvent(self, event) -> None:
        event.ignore()

    def paintEvent(self, event) -> None:
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        track = self._track()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color(t.track) if not t.dark else QColor(255, 255, 255, 30))
        p.drawRoundedRect(track, 2.5, 2.5)
        f = clamp(self.display.value)
        x = track.left() + f * track.width()
        if self.centered:
            mid = track.left() + track.width() / 2
            fill = QRectF(min(mid, x), track.top(), abs(x - mid), track.height())
            p.setBrush(QColor(255, 255, 255, 150))
            p.drawEllipse(QPointF(mid, track.center().y()), 2, 2)
        else:
            fill = QRectF(track.left(), track.top(), x - track.left(), track.height())
        g = QLinearGradient(track.topLeft(), track.topRight())
        g.setColorAt(0, color(t.accent_hi))
        g.setColorAt(1, color(t.accent))
        p.setBrush(g)
        p.drawRoundedRect(fill, 2.5, 2.5)
        k = self.knob.value
        r = 8 + 2 * k
        center = QPointF(x, track.center().y())
        p.setBrush(QColor(0, 0, 0, 40))
        p.drawEllipse(center + QPointF(0, 1.2), r + 0.6, r + 0.6)
        p.setBrush(QColor("#FFFFFF"))
        p.setPen(QPen(QColor(0, 0, 0, 25), 0.8))
        p.drawEllipse(center, r, r)
        if self.hasFocus():
            p.setPen(QPen(color(t.accent, 0.5), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(center, r + 3, r + 3)


class SliderRow(QWidget):
    """Label · slider · value text, like 'Padding ——o—— 160 px'."""

    changed = Signal(float)
    released = Signal(float)

    def __init__(self, label: str, minimum: float, maximum: float, value: float, step: float = 1,
                 fmt: Callable[[float], str] | None = None, label_width: int = 96, centered: bool = False):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self.label = QLabel(label)
        self.label.setFont(font(13, 550))
        self.label.setFixedWidth(label_width)
        self.slider = Slider(minimum, maximum, value, step, centered=centered)
        self.value_label = QLabel()
        self.value_label.setFont(font(12.5, 550))
        self.value_label.setFixedWidth(64)
        self.value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.fmt = fmt or (lambda v: f"{v:g}")
        layout.addWidget(self.label)
        layout.addWidget(self.slider, 1)
        layout.addWidget(self.value_label)
        self.slider.changed.connect(self._changed)
        self.slider.released.connect(self.released)
        self._changed(value, emit=False)

    def _changed(self, v: float, emit: bool = True) -> None:
        self.value_label.setText(self.fmt(v))
        if emit:
            self.changed.emit(v)

    @property
    def value(self) -> float:
        return self.slider.value

    def set_value(self, v: float) -> None:
        self.slider.set_value(v)
        self.value_label.setText(self.fmt(self.slider.value))


# ---------------------------------------------------------------------------
# Toggle
# ---------------------------------------------------------------------------

class Toggle(QAbstractButton):
    def __init__(self, checked: bool = False, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setFixedSize(42, 24)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.anim = Animator(self)
        self.anim.frame.connect(self.update)
        self.pos_s = self.anim.spring(1.0 if checked else 0.0, 420, 0.75)
        self.toggled.connect(lambda v: (self.pos_s.set(1.0 if v else 0.0), self.anim.start()))

    def paintEvent(self, event) -> None:
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        v = clamp(self.pos_s.value)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        off = color(t.track) if not t.dark else QColor(255, 255, 255, 40)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(mix(off, color(t.accent), v))
        p.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        r = rect.height() / 2 - 2.5
        x = rect.left() + 2.5 + r + (rect.width() - 5 - 2 * r) * self.pos_s.value
        p.setBrush(QColor(0, 0, 0, 40))
        p.drawEllipse(QPointF(x, rect.center().y() + 1), r, r)
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QPointF(x, rect.center().y()), r, r)


# ---------------------------------------------------------------------------
# Misc
# ---------------------------------------------------------------------------

class NumberField(QLineEdit):
    value_changed = Signal(int)

    def __init__(self, value: int = 0, minimum: int = 1, maximum: int = 100000, width: int = 92):
        super().__init__(str(value))
        self.setValidator(QIntValidator(minimum, maximum, self))
        self.setFixedWidth(width)
        self.setFont(font(13, 500))
        self.editingFinished.connect(self._emit)
        self.returnPressed.connect(self._emit)

    def _emit(self) -> None:
        try:
            self.value_changed.emit(int(self.text()))
        except ValueError:
            pass

    def set_value(self, v: int) -> None:
        if not self.hasFocus():
            self.setText(str(int(v)))


class Panel(QWidget):
    """Translucent rounded container."""

    def __init__(self, parent=None, radius: float = 14, padding: int = 14):
        super().__init__(parent)
        self.radius = radius
        self.layout_ = QVBoxLayout(self)
        self.layout_.setContentsMargins(padding, padding, padding, padding)
        self.layout_.setSpacing(10)

    def paintEvent(self, event) -> None:
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor(255, 255, 255, 90) if not t.dark else QColor(255, 255, 255, 18), 1))
        p.setBrush(color(t.surface))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), self.radius, self.radius)


def label(text: str, size: float = 13, weight: int = 550, dim: bool = False, wrap: bool = False) -> QLabel:
    lbl = QLabel(text)
    lbl.setFont(font(size, weight))
    if dim:
        lbl.setProperty("dim", True)  # colored by the app stylesheet, so theme changes apply
    lbl.setWordWrap(wrap)
    return lbl


def row(*widgets, spacing: int = 10, stretch_last: bool = False) -> QWidget:
    w = QWidget()
    layout = QHBoxLayout(w)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(spacing)
    for i, item in enumerate(widgets):
        if item is None:
            layout.addStretch(1)
        elif isinstance(item, int):
            layout.addSpacing(item)
        else:
            layout.addWidget(item, 1 if (stretch_last and i == len(widgets) - 1) else 0)
    return w


def form_row(text: str, widget: QWidget, label_width: int = 110) -> QWidget:
    lbl = label(text, 13, 550)
    lbl.setFixedWidth(label_width)
    return row(lbl, widget, None)


class Debouncer:
    def __init__(self, ms: int, callback: Callable[[], None]):
        self.timer = QTimer()
        self.timer.setSingleShot(True)
        self.timer.setInterval(ms)
        self.timer.timeout.connect(callback)

    def __call__(self, *args) -> None:
        self.timer.start()
