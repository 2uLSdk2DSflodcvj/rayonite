"""'Float': keep files in a small always-on-top card; drag them out later.

Images are shown as a picture you can pin over other windows (scroll to resize,
Ctrl+scroll for transparency). Drag the card's content to drop the file(s)
into any application; drag the top bar to move the card.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QMimeData, QPoint, QRectF, Qt, QUrl
from PySide6.QtGui import QColor, QCursor, QDrag, QFontMetricsF, QGuiApplication, QImage, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QWidget

from rayonite import filetypes
from rayonite.engine import actions
from rayonite.i18n import _
from rayonite.ui import icons
from rayonite.ui.anim import Animator, clamp
from rayonite.ui.theme import color, font, theme
from rayonite.ui.workers import run_async

MARGIN = 18
BAR = 30


class FloatWindow(QWidget):
    instances: list["FloatWindow"] = []

    def __init__(self, files: list[Path]):
        flags = (Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        super().__init__(None, flags)
        self.setWindowTitle(files[0].name if len(files) == 1 else _("{n} files").format(n=len(files)))
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setMouseTracking(True)
        self.files = files
        self.image = QImage()
        if len(files) == 1 and filetypes.category(files[0]) == filetypes.IMAGE:
            self.image = self._load(files[0])
        self.scale = 1.0
        self.anim = Animator(self)
        self.anim.frame.connect(self._frame)
        self.appear = self.anim.spring(0.0, 260, 0.7)
        self.hover = self.anim.spring(0.0, 380, 1.0)
        self.zoom = self.anim.spring(1.0, 380, 0.9)
        self._press: QPoint | None = None
        self._press_global: QPoint | None = None
        self._mode = ""
        self._size_text = ""
        if self.image.isNull():
            # Folders can be huge: measure them once, off the GUI thread, not on every paint.
            run_async(lambda: filetypes.total_size(files), self._sized)
        self._apply_size()
        FloatWindow.instances.append(self)

    def _sized(self, total: int) -> None:
        self._size_text = filetypes.human_size(total)
        self.update()

    @staticmethod
    def _load(path: Path) -> QImage:
        try:
            from rayonite import render
            from rayonite.engine import images

            im = images.load(path)
            if max(im.size) > 2400:
                im.thumbnail((2400, 2400))
            return render.pil_to_qimage(im)
        except Exception:
            return QImage()

    def content_size(self) -> tuple[float, float]:
        if not self.image.isNull():
            base = 340 / max(self.image.width(), self.image.height())
            k = base * self.zoom.value
            return max(80, self.image.width() * k), max(60, self.image.height() * k)
        return 250, 96

    def _apply_size(self) -> None:
        w, h = self.content_size()
        center = self.geometry().center() if self.isVisible() else None
        self.resize(int(w + 2 * MARGIN), int(h + 2 * MARGIN + (0 if self.image.isNull() else 0)))
        if center is not None:
            self.move(center - QPoint(self.width() // 2, self.height() // 2))

    def show_float(self) -> None:
        pos = QCursor.pos()
        screen = QGuiApplication.screenAt(pos) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        offset = 24 * (len(FloatWindow.instances) - 1)
        x = min(max(area.left(), pos.x() - self.width() // 2 + offset), area.right() - self.width())
        y = min(max(area.top(), pos.y() - self.height() // 2 + offset), area.bottom() - self.height())
        self.move(x, y)
        self.show()
        self.raise_()
        self.appear.set(1.0)
        self.anim.start()

    def _frame(self) -> None:
        if self.zoom.moving:
            self._apply_size()
        if self._mode == "closing" and self.appear.value < 0.03 and not self.appear.moving:
            self.close()
            return
        self.update()

    def close_float(self) -> None:
        self._mode = "closing"
        self.appear.stiffness = 420
        self.appear.set(0.0)
        self.anim.start()

    def closeEvent(self, event) -> None:
        if self in FloatWindow.instances:
            FloatWindow.instances.remove(self)
        super().closeEvent(event)

    # -- geometry --------------------------------------------------------------
    def card_rect(self) -> QRectF:
        return QRectF(self.rect()).adjusted(MARGIN, MARGIN, -MARGIN, -MARGIN)

    def close_rect(self) -> QRectF:
        r = self.card_rect()
        return QRectF(r.right() - 30, r.top() + 6, 24, 24)

    def open_rect(self) -> QRectF:
        r = self.card_rect()
        return QRectF(r.right() - 58, r.top() + 6, 24, 24)

    # -- events ------------------------------------------------------------------
    def enterEvent(self, event) -> None:
        self.hover.set(1.0)
        self.anim.start()

    def leaveEvent(self, event) -> None:
        self.hover.set(0.0)
        self.anim.start()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.close_float()

    def mouseDoubleClickEvent(self, event) -> None:
        actions.open_path(self.files[0])

    def wheelEvent(self, event) -> None:
        delta = event.angleDelta().y()
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.setWindowOpacity(max(0.25, min(1.0, self.windowOpacity() + (0.08 if delta > 0 else -0.08))))
            return
        if not self.image.isNull():
            self.zoom.set(max(0.3, min(4.0, self.zoom.target * (1.12 if delta > 0 else 1 / 1.12))))
            self.anim.start()

    def mousePressEvent(self, event) -> None:
        pos = event.position()
        if event.button() != Qt.MouseButton.LeftButton:
            if event.button() == Qt.MouseButton.RightButton:
                self._mode = "move"
                self._press = event.globalPosition().toPoint() - self.pos()
            return
        if self.hover.value > 0.4 and self.close_rect().contains(pos):
            self.close_float()
            return
        if self.hover.value > 0.4 and self.open_rect().contains(pos):
            actions.reveal(self.files)
            return
        self._press = event.globalPosition().toPoint() - self.pos()
        self._press_global = event.globalPosition().toPoint()
        bar = QRectF(self.card_rect().left(), self.card_rect().top(), self.card_rect().width(), BAR + 6)
        self._mode = "move" if bar.contains(pos) else "pending-drag"

    def mouseMoveEvent(self, event) -> None:
        if self._press is None:
            return
        if self._mode == "move":
            self.move(event.globalPosition().toPoint() - self._press)
        elif self._mode == "pending-drag" and self._press_global is not None:
            if (event.globalPosition().toPoint() - self._press_global).manhattanLength() > 8:
                self._mode = ""
                self._press = None
                self._start_drag()

    def mouseReleaseEvent(self, event) -> None:
        self._press = None
        self._mode = "" if self._mode != "closing" else self._mode

    def _start_drag(self) -> None:
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(f)) for f in self.files])
        drag = QDrag(self)
        drag.setMimeData(mime)
        if not self.image.isNull():
            pm = QPixmap.fromImage(self.image.scaled(120, 120, Qt.AspectRatioMode.KeepAspectRatio,
                                                     Qt.TransformationMode.SmoothTransformation))
        else:
            pm = icons.pixmap("file", 48, color(theme().accent))
        drag.setPixmap(pm)
        drag.setHotSpot(QPoint(pm.width() // 2, pm.height() // 2))
        drag.exec(Qt.DropAction.CopyAction | Qt.DropAction.LinkAction, Qt.DropAction.CopyAction)

    # -- painting ----------------------------------------------------------------
    def paintEvent(self, event) -> None:
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        a = clamp(self.appear.value)
        if a <= 0.01:
            return
        r = self.card_rect()
        s = 0.85 + 0.15 * a
        p.setOpacity(a)
        p.translate(r.center())
        p.scale(s, s)
        p.translate(-r.center())
        for i, alpha in enumerate((26, 16, 9)):
            grow = 2 + i * 4
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(40, 15, 0, alpha))
            p.drawRoundedRect(r.adjusted(-grow, -grow + 5, grow, grow + 5), 16 + grow, 16 + grow)
        path = QPainterPath()
        path.addRoundedRect(r, 14, 14)
        if not self.image.isNull():
            p.save()
            p.setClipPath(path)
            p.drawImage(r, self.image)
            p.restore()
        else:
            p.setBrush(color(t.bg_top))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawPath(path)
            p.setBrush(QColor(255, 255, 255, 80))
            p.drawPath(path)
            icon_rect = QRectF(r.left() + 16, r.center().y() - 24, 48, 48)
            name = "file" if len(self.files) == 1 else "copy"
            if len(self.files) == 1 and self.files[0].is_dir():
                name = "folder"
            icons.paint(p, name, icon_rect, color(t.accent_lo), stroke=1.7)
            ext = filetypes.extension(self.files[0]).upper() if len(self.files) == 1 else ""
            if ext and not self.files[0].is_dir():
                p.setFont(font(8.5, 750))
                p.setPen(color(t.accent_lo))
                p.drawText(QRectF(icon_rect.left(), icon_rect.bottom() - 22, icon_rect.width(), 14),
                           Qt.AlignmentFlag.AlignCenter, ext[:5])
            title = self.files[0].name if len(self.files) == 1 else _("{n} files").format(n=len(self.files))
            p.setPen(color(t.text))
            p.setFont(font(13, 650))
            x = icon_rect.right() + 12
            width = r.right() - x - 12
            p.drawText(QRectF(x, r.center().y() - 20, width, 20), Qt.AlignmentFlag.AlignVCenter,
                       QFontMetricsF(font(13, 650)).elidedText(title, Qt.TextElideMode.ElideMiddle, width))
            p.setPen(color(t.text_dim))
            p.setFont(font(11.5, 550))
            p.drawText(QRectF(x, r.center().y() + 1, width, 18), Qt.AlignmentFlag.AlignVCenter,
                       (self._size_text + " · " if self._size_text else "") + _("drag me"))
        h = clamp(self.hover.value)
        if h > 0.01:
            p.setOpacity(a * h)
            bar = QRectF(r.left(), r.top(), r.width(), BAR + 6)
            p.save()
            p.setClipPath(path)
            g = QColor(0, 0, 0, 90)
            p.fillRect(bar, g)
            p.restore()
            for rect, name in ((self.close_rect(), "close"), (self.open_rect(), "folder")):
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(255, 255, 255, 220))
                p.drawEllipse(rect)
                icons.paint(p, name, rect.adjusted(6, 6, -6, -6), QColor(40, 20, 10), stroke=2.4)
            p.setPen(QColor(255, 255, 255, 230))
            p.setFont(font(11, 600))
            p.drawText(QRectF(r.left() + 12, r.top() + 6, r.width() - 80, 24), Qt.AlignmentFlag.AlignVCenter,
                       QFontMetricsF(font(11, 600)).elidedText(self.windowTitle(), Qt.TextElideMode.ElideMiddle,
                                                               r.width() - 80))
