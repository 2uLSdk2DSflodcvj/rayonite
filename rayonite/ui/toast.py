"""Progress cards stacked in the bottom-right corner of the screen."""

from __future__ import annotations

import math
import sys

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QCursor, QFontMetricsF, QGuiApplication, QLinearGradient, QPainter, QPainterPath,
                           QPen, QRegion)
from PySide6.QtWidgets import QApplication, QWidget

from rayonite import filetypes
from rayonite.i18n import _
from rayonite.jobs import Job
from rayonite.ui import icons
from rayonite.ui.anim import Animator, clamp
from rayonite.ui.theme import color, font, theme

CARD_W = 340
CARD_H = 78
GAP = 10
MARGIN = 18
MAX_CARDS = 5


class Card:
    def __init__(self, animator: Animator, job: Job | None = None, *, title: str = "", subtitle: str = "",
                 kind: str = "info"):
        self.job = job
        self.kind = kind if job is None else "job"
        self._title = title
        self._subtitle = subtitle
        self.enter = animator.spring(0.0, 260, 0.78)
        self.y = animator.spring(0.0, 300, 0.85)
        self.progress = animator.spring(0.0, 140, 1.0)
        self.check = animator.spring(0.0, 160, 1.0)
        self.hover = animator.spring(0.0, 400, 1.0)
        self.leaving = False
        self.placed = False
        self.age = 0.0
        self.ttl = 4.5

    @property
    def state(self) -> str:
        if self.job is None:
            return self.kind
        return self.job.state

    @property
    def title(self) -> str:
        return self.job.title if self.job else self._title

    @property
    def subtitle(self) -> str:
        if self.job is None:
            return self._subtitle
        job = self.job
        if job.state == "done" and job.result:
            res = job.result
            if res.message:
                return res.message.split("\n")[0]
            if res.outputs:
                out = res.outputs[0]
                extra = ""
                if len(res.outputs) > 1:
                    extra = " " + _("+{n} more").format(n=len(res.outputs) - 1)
                elif out.is_file():
                    extra = f" · {filetypes.human_size(out.stat().st_size)}"
                return out.name + extra
        if job.state == "failed":
            return job.error.split("\n")[0][:140]
        return job.subject


class ToastHost(QWidget):
    reveal_requested = Signal(list)

    def __init__(self):
        flags = (Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
                 | Qt.WindowType.NoDropShadowWindowHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        super().__init__(None, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setMouseTracking(True)
        self.anim = Animator(self)
        self.anim.frame.connect(self._frame)
        self.cards: list[Card] = []
        self.hovered: Card | None = None
        self._any_running = lambda: any(c.state == "running" for c in self.cards)
        self._clock = QTimer(self)
        self._clock.setInterval(250)
        self._clock.timeout.connect(self._age)
        self.resize(CARD_W + 2 * MARGIN, MAX_CARDS * (CARD_H + GAP) + 2 * MARGIN)

    # -------------------------------------------------------------- public
    def attach(self, manager) -> None:
        manager.added.connect(self.track)
        manager.progressed.connect(self.on_progress)
        manager.completed.connect(self.on_completed)

    def track(self, job: Job) -> None:
        self._add(Card(self.anim, job))

    def on_progress(self, job: Job, fraction: float) -> None:
        card = self._card_for(job)
        if card:
            self._progress(card, fraction)

    def on_completed(self, job: Job) -> None:
        card = self._card_for(job)
        if card:
            self._ended(card)

    def _card_for(self, job: Job) -> Card | None:
        return next((c for c in self.cards if c.job is job), None)

    def notify(self, title: str, subtitle: str = "", kind: str = "info") -> None:
        card = Card(self.anim, None, title=title, subtitle=subtitle, kind=kind)
        card.ttl = 3.5 if kind != "error" else 8
        card.check.set(1.0)
        self._add(card)

    # -------------------------------------------------------------- internals
    def _add(self, card: Card) -> None:
        live = [c for c in self.cards if not c.leaving]
        if len(live) >= MAX_CARDS:
            oldest = next((c for c in live if c.state != "running"), None)
            if oldest:
                self._dismiss(oldest)
        self.cards.append(card)
        self._place_window()
        self._restack()
        self._update_mask()
        card.enter.set(1.0)
        self.show()
        self.raise_()
        self._clock.start()
        self.anim.start()

    def _place_window(self) -> None:
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        self.move(area.right() - self.width() + 1, area.bottom() - self.height() + 1)

    def _restack(self) -> None:
        live = [c for c in self.cards if not c.leaving]
        bottom = self.height() - MARGIN
        for i, card in enumerate(reversed(live)):
            target = bottom - (i + 1) * CARD_H - i * GAP
            if not card.placed:
                card.y.snap(target + 24)
                card.placed = True
            card.y.set(target)

    def _progress(self, card: Card, fraction: float) -> None:
        card.progress.set(fraction)
        self.anim.start()

    def _ended(self, card: Card) -> None:
        job = card.job
        card.progress.set(1.0)
        card.age = 0.0
        if job.state == "done":
            card.check.set(1.0)
            card.ttl = 4.5
            if job.result and job.result.copy_text:
                QApplication.clipboard().setText(job.result.copy_text)
        elif job.state == "failed":
            card.ttl = 9.0
            card.check.set(1.0)
        else:
            card.ttl = 1.6
        self.anim.start()
        self.update()

    def _age(self) -> None:
        any_live = False
        for card in list(self.cards):
            if card.leaving:
                continue
            any_live = True
            if card.state == "running" or card is self.hovered:
                continue
            card.age += 0.25
            if card.age >= card.ttl:
                self._dismiss(card)
        if not any_live:
            self._clock.stop()

    def _dismiss(self, card: Card) -> None:
        if card.leaving:
            return
        card.leaving = True
        card.enter.stiffness = 380
        card.enter.set(0.0)
        self._restack()
        self.anim.start()

    def _frame(self) -> None:
        self.cards = [c for c in self.cards if not (c.leaving and c.enter.value < 0.02 and not c.enter.moving)]
        if not self.cards:
            self.hide()
            self._clock.stop()
            return
        if self._any_running():
            self.anim.keep_alive(self._any_running)
        self._update_mask()
        self.update()

    def _update_mask(self) -> None:
        # On X11 even fully transparent pixels take clicks: limit input to the card stack. Windows already
        # lets clicks through transparent pixels, and a window region there would only cost repaints.
        if sys.platform == "win32":
            return
        top = min((c.y.value for c in self.cards), default=self.height())
        top = max(0, int(top) - 12)  # room for the hover lift and the shadow
        self.setMask(QRegion(0, top, self.width(), self.height() - top))

    def card_rect(self, card: Card) -> QRectF:
        slide = (1 - card.enter.value) * 60
        return QRectF(MARGIN + slide, card.y.value, CARD_W, CARD_H)

    def _card_at(self, pos: QPointF) -> Card | None:
        for card in reversed(self.cards):
            if not card.leaving and self.card_rect(card).contains(pos):
                return card
        return None

    @staticmethod
    def _button_rect(rect: QRectF) -> QRectF:
        return QRectF(rect.left() + 16, rect.center().y() - 15, 30, 30)

    # -------------------------------------------------------------- events
    def mouseMoveEvent(self, event) -> None:
        card = self._card_at(event.position())
        if card is not self.hovered:
            if self.hovered:
                self.hovered.hover.set(0.0)
            self.hovered = card
            if card:
                card.hover.set(1.0)
            self.anim.start()
        self.setCursor(Qt.CursorShape.PointingHandCursor if card else Qt.CursorShape.ArrowCursor)

    def leaveEvent(self, event) -> None:
        if self.hovered:
            self.hovered.hover.set(0.0)
            self.hovered = None
            self.anim.start()

    def mousePressEvent(self, event) -> None:
        card = self._card_at(event.position())
        if not card:
            return
        if event.button() == Qt.MouseButton.RightButton:
            self._dismiss(card)
            return
        rect = self.card_rect(card)
        if card.state == "running":
            if self._button_rect(rect).contains(event.position()) and card.job:
                card.job.cancel()
            return
        if card.state == "failed" and card.job:
            QApplication.clipboard().setText(card.job.error)
            card._subtitle = _("Error details copied")
            self._dismiss(card)
            return
        if card.job and card.job.result and card.job.result.outputs:
            self.reveal_requested.emit(card.job.result.outputs)
        self._dismiss(card)

    # -------------------------------------------------------------- painting
    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for card in self.cards:
            self._paint_card(p, card)

    def _paint_card(self, p: QPainter, card: Card) -> None:
        t = theme()
        e = clamp(card.enter.value)
        if e <= 0.01:
            return
        rect = self.card_rect(card)
        lift = card.hover.value * 2
        rect.translate(0, -lift)
        p.save()
        p.setOpacity(e)
        # shadow
        for i, alpha in enumerate((16, 10, 6)):
            grow = 2 + i * 3
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(60, 25, 5, alpha) if not t.dark else QColor(0, 0, 0, alpha * 3))
            p.drawRoundedRect(rect.adjusted(-grow, -grow + 4, grow, grow + 4), 18 + grow, 18 + grow)
        bg = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        bg.setColorAt(0, color(t.bg_top))
        bg.setColorAt(1, color(t.bg_mid))
        p.setBrush(bg)
        p.setPen(QPen(color(t.rim), 1.0))
        p.drawRoundedRect(rect, 18, 18)
        veil = QColor(255, 255, 255, 70) if not t.dark else QColor(255, 255, 255, 8)
        p.setBrush(veil)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(rect, 18, 18)
        # leading button / status icon
        btn = self._button_rect(rect)
        state = card.state
        check = clamp(card.check.value)
        if state == "running":
            p.setBrush(QColor(255, 255, 255, 120) if not t.dark else QColor(255, 255, 255, 25))
            p.drawEllipse(btn)
            ring = QPen(color(t.accent), 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            p.setPen(ring)
            p.setBrush(Qt.BrushStyle.NoBrush)
            prog = clamp(card.progress.value)
            if prog <= 0.001:
                spin = (self.anim.time * 360) % 360
                p.drawArc(btn.adjusted(1.5, 1.5, -1.5, -1.5), int(-spin * 16), 90 * 16)
            else:
                p.drawArc(btn.adjusted(1.5, 1.5, -1.5, -1.5), 90 * 16, int(-prog * 360 * 16))
            icons.paint(p, "close", btn.adjusted(9, 9, -9, -9), color(t.text), stroke=2.6)
        else:
            if state in ("done", "info"):
                fill = color(t.accent)
                name = "check"
            elif state in ("failed", "error"):
                fill = color(t.danger)
                name = "alert"
            else:
                fill = color(t.text_dim)
                name = "close"
            scale = 0.7 + 0.3 * check
            c = btn.center()
            r = 15 * scale
            p.setBrush(fill)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(c, r, r)
            if name == "check":
                self._paint_check(p, c, 15, check)
            else:
                icons.paint(p, name, QRectF(c.x() - 9, c.y() - 9, 18, 18), QColor("#FFFFFF"), stroke=2.4,
                            opacity=check)
        # text
        left = btn.right() + 14
        width = rect.right() - left - 16
        p.setPen(color(t.text))
        p.setFont(font(13.5, 650))
        title = QFontMetricsF(font(13.5, 650)).elidedText(card.title, Qt.TextElideMode.ElideRight, width)
        p.drawText(QRectF(left, rect.top() + 15, width, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   title)
        p.setPen(color(t.text_dim))
        p.setFont(font(12, 500))
        sub = QFontMetricsF(font(12, 500)).elidedText(card.subtitle, Qt.TextElideMode.ElideMiddle, width)
        p.drawText(QRectF(left, rect.top() + 36, width, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   sub)
        # progress bar
        if state == "running" or card.progress.moving:
            bar = QRectF(left, rect.bottom() - 17, width, 4)
            p.setBrush(QColor(255, 255, 255, 110) if not t.dark else QColor(255, 255, 255, 25))
            p.drawRoundedRect(bar, 2, 2)
            prog = clamp(card.progress.value)
            if prog > 0.002:
                fill_rect = QRectF(bar.left(), bar.top(), max(4.0, bar.width() * prog), bar.height())
                grad = QLinearGradient(fill_rect.topLeft(), fill_rect.topRight())
                grad.setColorAt(0, color(t.accent_hi))
                grad.setColorAt(1, color(t.accent))
                p.setBrush(grad)
                p.drawRoundedRect(fill_rect, 2, 2)
                # shimmer
                shimmer_x = fill_rect.left() + ((self.anim.time * 0.9) % 1.4 - 0.2) * fill_rect.width()
                sh = QLinearGradient(QPointF(shimmer_x - 30, 0), QPointF(shimmer_x + 30, 0))
                sh.setColorAt(0, QColor(255, 255, 255, 0))
                sh.setColorAt(0.5, QColor(255, 255, 255, 150))
                sh.setColorAt(1, QColor(255, 255, 255, 0))
                p.setBrush(sh)
                p.drawRoundedRect(fill_rect, 2, 2)
            else:
                # indeterminate sweep
                x = bar.left() + ((self.anim.time * 0.8) % 1.0) * (bar.width() + 60) - 60
                seg = QRectF(max(bar.left(), x), bar.top(), 60 - max(0, bar.left() - x), bar.height())
                seg = seg.intersected(bar)
                p.setBrush(color(t.accent))
                p.drawRoundedRect(seg, 2, 2)
        elif state == "done" and card.job and card.job.result and card.job.result.outputs:
            p.setFont(font(11, 600))
            p.setPen(color(t.accent_lo))
            hint = _("Click to show")
            p.drawText(QRectF(left, rect.bottom() - 25, width, 16),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, hint)
        p.restore()

    @staticmethod
    def _paint_check(p: QPainter, c: QPointF, r: float, t: float) -> None:
        path = QPainterPath()
        a = QPointF(c.x() - r * 0.38, c.y() + r * 0.02)
        b = QPointF(c.x() - r * 0.08, c.y() + r * 0.32)
        d = QPointF(c.x() + r * 0.42, c.y() - r * 0.30)
        first = math.dist((a.x(), a.y()), (b.x(), b.y()))
        second = math.dist((b.x(), b.y()), (d.x(), d.y()))
        total = first + second
        drawn = t * total
        path.moveTo(a)
        if drawn <= first:
            path.lineTo(a + (b - a) * (drawn / first))
        else:
            path.lineTo(b)
            path.lineTo(b + (d - b) * ((drawn - first) / second))
        p.setPen(QPen(QColor("#FFFFFF"), 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
