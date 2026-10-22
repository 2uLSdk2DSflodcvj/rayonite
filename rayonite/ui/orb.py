"""A small floating bubble you can drop files on (for Wayland, or by preference)."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPen
from PySide6.QtWidgets import QMenu, QWidget

from rayonite.config import settings
from rayonite.i18n import _
from rayonite.ui import appicon
from rayonite.ui.anim import Animator, clamp
from rayonite.ui.theme import color, theme

SIZE = 96
RADIUS = 28


class Orb(QWidget):
    clicked = Signal()
    files_entered = Signal(QPoint)
    menu_requested = Signal(QPoint)

    def __init__(self):
        flags = (Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
                 | Qt.WindowType.NoDropShadowWindowHint)
        super().__init__(None, flags)
        self.setWindowTitle("Rayonite Orb")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setAcceptDrops(True)
        self.setFixedSize(SIZE, SIZE)
        self.anim = Animator(self)
        self.anim.frame.connect(self.update)
        self.hover = self.anim.spring(0.0, 380, 0.7)
        self.drop = self.anim.spring(0.0, 300, 0.6)
        self._dropping = lambda: self.drop.value > 0.01  # one predicate: keep_alive dedupes by identity
        self.appear = self.anim.spring(0.0, 220, 0.7)
        self._icon = QImage()
        self._press: QPoint | None = None
        self._moved = False
        self.setToolTip(_("Drop files here"))

    def place(self) -> None:
        pos = settings().get("orb_pos")
        screen = QGuiApplication.primaryScreen().availableGeometry()
        if pos and any(s.availableGeometry().contains(QPoint(*pos)) for s in QGuiApplication.screens()):
            self.move(pos[0], pos[1])
        else:
            self.move(screen.right() - SIZE - 6, screen.center().y() - SIZE // 2)

    def show_orb(self) -> None:
        self.place()
        self.appear.snap(0)
        self.appear.set(1)
        self.show()
        self.raise_()
        self.anim.start()

    def center_global(self) -> QPoint:
        return self.mapToGlobal(QPoint(SIZE // 2, SIZE // 2))

    # -- events ----------------------------------------------------------------
    def enterEvent(self, event) -> None:
        self.hover.set(1)
        self.anim.start()

    def leaveEvent(self, event) -> None:
        self.hover.set(0)
        self.anim.start()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            self.menu_requested.emit(event.globalPosition().toPoint())
            return
        self._press = event.globalPosition().toPoint() - self.pos()
        self._moved = False

    def mouseMoveEvent(self, event) -> None:
        if self._press is not None:
            target = event.globalPosition().toPoint() - self._press
            if (target - self.pos()).manhattanLength() > 3:
                self._moved = True
            self.move(target)

    def mouseReleaseEvent(self, event) -> None:
        if self._press is None:
            return
        self._press = None
        if self._moved:
            settings().set("orb_pos", [self.x(), self.y()])
        else:
            self.clicked.emit()

    def dragEnterEvent(self, event) -> None:
        # Only local files: the wheel cannot take a web link and would wait for it forever.
        if any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()
            self.drop.set(1)
            self.anim.start()
            self.files_entered.emit(self.center_global())

    def dragLeaveEvent(self, event) -> None:
        self.drop.set(0)
        self.anim.start()

    def dropEvent(self, event) -> None:
        self.drop.set(0)
        self.anim.start()
        event.ignore()

    # -- painting --------------------------------------------------------------
    def paintEvent(self, event) -> None:
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        a = clamp(self.appear.value)
        h, d = self.hover.value, self.drop.value
        c = QPointF(SIZE / 2, SIZE / 2)
        r = RADIUS * (0.6 + 0.4 * a) * (1 + 0.08 * h + 0.18 * d)
        p.setOpacity(a)
        if d > 0.01:
            for i in range(3):
                phase = (self.anim.time * 1.2 + i / 3) % 1.0
                ring = QColor(color(t.accent))
                ring.setAlphaF(clamp((1 - phase) * 0.55 * d))
                p.setPen(QPen(ring, 2))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(c, r + 4 + phase * 14, r + 4 + phase * 14)
            self.anim.keep_alive(self._dropping)
        size = int(r * 2.25)
        if self._icon.width() != size:
            self._icon = appicon.render(max(16, size))
        p.drawImage(QRectF(c.x() - size / 2, c.y() - size / 2, size, size), self._icon)
        if h > 0.01 and d < 0.5:
            p.setOpacity(a * h * 0.6)
            p.setPen(QPen(QColor(255, 255, 255), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(c, r + 3, r + 3)


def orb_menu(parent, controller) -> QMenu:
    menu = QMenu(parent)
    menu.addAction(_("Open Rayonite"), controller.show_home)
    menu.addAction(_("Settings…"), controller.show_settings)
    menu.addSeparator()
    menu.addAction(_("Hide the orb"), lambda: controller.set_orb(False))
    menu.addAction(_("Quit Rayonite"), controller.quit)
    return menu
