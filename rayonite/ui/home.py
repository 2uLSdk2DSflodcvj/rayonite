"""Home window: a drop zone, how-to hints, trigger status and recent results."""

from __future__ import annotations

import math
import time
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QGridLayout, QVBoxLayout, QWidget

from rayonite.config import settings
from rayonite.engine import actions
from rayonite.i18n import _
from rayonite.ui import icons
from rayonite.ui.anim import Animator, clamp
from rayonite.ui.theme import color, font, theme
from rayonite.ui.wheel import key_label, sector_path
from rayonite.ui.widgets import Button, GlassWindow, label, row


class DropZone(QWidget):
    files_dropped = Signal(list)
    drag_entered = Signal()

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.setMinimumHeight(230)
        self.anim = Animator(self)
        self.anim.frame.connect(self.update)
        self.over = self.anim.spring(0.0, 300, 0.7)
        self.anim.keep_alive(lambda: self.isVisible())

    def dragEnterEvent(self, event) -> None:
        if any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()
            self.over.set(1)
            self.anim.start()
            self.drag_entered.emit()

    def dragLeaveEvent(self, event) -> None:
        self.over.set(0)
        self.anim.start()

    def dropEvent(self, event) -> None:
        self.over.set(0)
        files = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
        if event.possibleActions() & Qt.DropAction.CopyAction:
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        if files:
            self.files_dropped.emit(files)

    def showEvent(self, event) -> None:
        self.anim.keep_alive(lambda: self.isVisible())
        super().showEvent(event)

    def paintEvent(self, event) -> None:
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        o = clamp(self.over.value)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color(t.surface))
        p.drawRoundedRect(rect, 18, 18)
        pen = QPen(color(t.accent) if o > 0.5 else QColor(255, 255, 255, 170), 2, Qt.PenStyle.DashLine)
        pen.setDashPattern([5, 5])
        pen.setDashOffset(-self.anim.time * 6)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect.adjusted(8, 8, -8, -8), 14, 14)
        # Animated mini wheel
        c = QPointF(rect.center().x(), rect.top() + 82)
        ro, ri = 46 * (1 + 0.12 * o), 18 * (1 + 0.12 * o)
        n = 8
        step = 2 * math.pi / n
        spin = self.anim.time * (0.25 + 1.2 * o)
        for i in range(n):
            mid = -math.pi / 2 + i * step + spin
            path = sector_path(c.x(), c.y(), ri, ro, mid - step / 2, mid + step / 2, 4, 6, 3)
            phase = (math.sin(self.anim.time * 2.2 - i * 0.8) + 1) / 2
            hot = clamp(phase ** 6 * (0.6 + 0.4 * o))
            base = color(t.seg_top)
            fill = QColor.fromRgbF(base.redF() + (color(t.accent).redF() - base.redF()) * hot,
                                   base.greenF() + (color(t.accent).greenF() - base.greenF()) * hot,
                                   base.blueF() + (color(t.accent).blueF() - base.blueF()) * hot)
            p.fillPath(path, fill)
            p.setPen(QPen(QColor(255, 255, 255, 180), 1))
            p.drawPath(path)
        p.setPen(color(t.text))
        p.setFont(font(19, 700))
        p.drawText(QRectF(rect.left(), c.y() + 58, rect.width(), 28), Qt.AlignmentFlag.AlignCenter,
                   _("Drop files here") if o < 0.5 else _("Release to choose"))
        p.setPen(color(t.text_dim))
        p.setFont(font(12.5, 550))
        key = key_label(settings().get("key_convert"))
        p.drawText(QRectF(rect.left() + 20, c.y() + 88, rect.width() - 40, 22), Qt.AlignmentFlag.AlignCenter,
                   _("…or hold {key} while dragging a file anywhere").format(key=key))


class Chip(QWidget):
    def __init__(self, keys: str, text: str, icon_name: str):
        super().__init__()
        self.keys, self.text, self.icon_name = keys, text, icon_name
        self.setFixedHeight(46)

    def paintEvent(self, event) -> None:
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color(t.surface))
        p.drawRoundedRect(rect, 12, 12)
        icons.paint(p, self.icon_name, QRectF(rect.left() + 12, rect.center().y() - 9, 18, 18), color(t.accent_lo),
                    stroke=2.1)
        f = font(10.5, 750)
        fm = QFontMetricsF(f)
        kw = fm.horizontalAdvance(self.keys) + 14
        krect = QRectF(rect.left() + 38, rect.center().y() - 10, kw, 20)
        p.setBrush(QColor(255, 255, 255, 170) if not t.dark else QColor(255, 255, 255, 30))
        p.drawRoundedRect(krect, 6, 6)
        p.setFont(f)
        p.setPen(color(t.text))
        p.drawText(krect, Qt.AlignmentFlag.AlignCenter, self.keys)
        p.setFont(font(12, 600))
        p.drawText(QRectF(krect.right() + 8, rect.top(), rect.right() - krect.right() - 10, rect.height()),
                   Qt.AlignmentFlag.AlignVCenter, self.text)


class RecentItem(QAbstractButton):
    def __init__(self, item: dict):
        super().__init__()
        self.item = item
        self.path = Path(item["path"])
        self.setFixedHeight(40)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.anim = Animator(self)
        self.anim.frame.connect(self.update)
        self.hover = self.anim.spring(0, 420, 1)
        self.clicked.connect(lambda: actions.reveal([self.path]))
        self.setToolTip(str(self.path))

    def enterEvent(self, event) -> None:
        self.hover.set(1)
        self.anim.start()

    def leaveEvent(self, event) -> None:
        self.hover.set(0)
        self.anim.start()

    def paintEvent(self, event) -> None:
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        h = clamp(self.hover.value)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, int(40 + 50 * h)) if not t.dark else QColor(255, 255, 255, int(8 + 14 * h)))
        p.drawRoundedRect(rect, 10, 10)
        name = "folder" if self.path.is_dir() else "file"
        icons.paint(p, name, QRectF(rect.left() + 12, rect.center().y() - 9, 18, 18), color(t.accent_lo), stroke=2)
        p.setPen(color(t.text))
        p.setFont(font(12.5, 600))
        width = rect.width() - 190
        p.drawText(QRectF(rect.left() + 40, rect.top(), width, rect.height()), Qt.AlignmentFlag.AlignVCenter,
                   QFontMetricsF(font(12.5, 600)).elidedText(self.path.name, Qt.TextElideMode.ElideMiddle, width))
        p.setPen(color(t.text_dim))
        p.setFont(font(11.5, 550))
        ago = _ago(self.item.get("time", 0))
        p.drawText(QRectF(rect.right() - 150, rect.top(), 138, rect.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, f"{self.item.get('label', '')} · {ago}")


def _ago(ts: float) -> str:
    delta = max(0, time.time() - ts)
    if delta < 60:
        return _("just now")
    if delta < 3600:
        return _("{n} min ago").format(n=int(delta // 60))
    if delta < 86400:
        return _("{n} h ago").format(n=int(delta // 3600))
    return _("{n} d ago").format(n=int(delta // 86400))


class StatusDot(QWidget):
    def __init__(self, ok: bool):
        super().__init__()
        self.ok = ok
        self.setFixedSize(12, 12)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(theme().success if self.ok else "#F5A524"))
        p.drawEllipse(QRectF(1, 1, 10, 10))


class HomeWindow(GlassWindow):
    def __init__(self, controller):
        super().__init__("Rayonite", 620, 720, stay_on_top=False)
        self.controller = controller
        self.zone = DropZone()
        self.zone.drag_entered.connect(self._drag_entered)
        self.zone.files_dropped.connect(self._dropped)
        self.body_layout.addWidget(self.zone)

        active, text = controller.trigger_status()
        self.body_layout.addWidget(row(StatusDot(active), label(text, 12.5, 550, wrap=True), stretch_last=True))
        s = settings()
        grid = QWidget()
        g = QGridLayout(grid)
        g.setContentsMargins(0, 0, 0, 0)
        g.setSpacing(8)
        chips = [
            (key_label(s.get("key_convert")) + " + " + _("drag"), _("Convert"), "convert"),
            (key_label(s.get("key_tools")) + " + " + _("drag"), _("Tools"), "tools"),
            (key_label(s.get("key_actions")) + " + " + _("drag"), _("Actions"), "bolt"),
        ]
        if s.get("hotkey_enabled") and controller.input.active:
            chips.append((_pretty_hotkey(s.get("hotkey")), _("Selected files"), "keyboard"))
        else:
            chips.append((_("Right-click"), _("Open with Rayonite"), "external"))
        for i, (keys, text, icon_name) in enumerate(chips):
            g.addWidget(Chip(keys, text, icon_name), i // 2, i % 2)
        self.body_layout.addWidget(grid)

        self.body_layout.addWidget(label(_("Recent"), 13, 700))
        self.recent_box = QWidget()
        self.recent_layout = QVBoxLayout(self.recent_box)
        self.recent_layout.setContentsMargins(0, 0, 0, 0)
        self.recent_layout.setSpacing(6)
        self.body_layout.addWidget(self.recent_box, 1)
        self.refresh_recent()

        settings_btn = Button(_("Settings"), "secondary", "settings")
        settings_btn.clicked.connect(controller.show_settings)
        quit_btn = Button(_("Quit"), "ghost", "power")
        quit_btn.clicked.connect(controller.quit)
        hide_btn = Button(_("Keep running in background"), "primary")
        hide_btn.clicked.connect(self.close_animated)
        self.set_footer([settings_btn, quit_btn], [hide_btn])
        # A bound method, unlike a lambda, is disconnected when the window is deleted.
        controller.jobs.completed.connect(self._job_completed)

    def _job_completed(self, _job) -> None:
        self.refresh_recent()

    def refresh_recent(self) -> None:
        while self.recent_layout.count():
            item = self.recent_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        items = self.controller.jobs.history.existing()[:5]
        if not items:
            self.recent_layout.addWidget(label(_("Converted files will appear here."), 12.5, 500, dim=True))
        for item in items:
            self.recent_layout.addWidget(RecentItem(item))
        self.recent_layout.addStretch(1)

    def _drag_entered(self) -> None:
        self.controller.wheel.arm(QCursor.pos(), "convert")

    def _dropped(self, files: list[Path]) -> None:
        # The wheel normally catches the drop; this is the fallback (e.g. Wayland).
        if not self.controller.wheel.is_busy() or self.controller.wheel.state == "armed":
            self.controller.wheel.close_wheel(immediate=True)
            self.controller.wheel.open_with(files, QCursor.pos(), click_mode=True)


def _pretty_hotkey(combo: str) -> str:
    parts = [p.strip("<>") for p in (combo or "").split("+") if p]
    names = {"ctrl": "Ctrl", "alt": "Alt", "shift": "⇧", "cmd": "Super", "space": _("Space")}
    return "+".join(names.get(p, p.upper() if len(p) == 1 else p.title()) for p in parts)

