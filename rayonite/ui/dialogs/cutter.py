"""Video & audio cutter: split the timeline into parts, remove the ones you don't want, export.

Keyboard: Space play/pause · S split at playhead · Del remove/restore part · I / O set in / out ·
←/→ one frame (Shift: one second) · Home/End · Ctrl+Z / Ctrl+Shift+Z · +/- zoom.
"""

from __future__ import annotations

import copy
import math
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QImage, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from rayonite.engine import av, ffmpeg
from rayonite.engine.base import EngineError
from rayonite.i18n import _
from rayonite.ui import icons
from rayonite.ui.anim import Animator, clamp
from rayonite.ui.dialogs.base import ToolDialog, paint_panel
from rayonite.ui.theme import color, font, theme
from rayonite.ui.widgets import Button, IconButton, Segmented, Toggle, label, row
from rayonite.ui.workers import run_async

MIN_PIECE = 0.1


# ---------------------------------------------------------------------------
# Model
# ---------------------------------------------------------------------------

class CutModel:
    def __init__(self, duration: float):
        self.duration = max(0.1, duration)
        self.pieces: list[list] = [[0.0, self.duration, True]]
        self.undo_stack: list[list[list]] = []
        self.redo_stack: list[list[list]] = []

    def _save(self) -> None:
        self.undo_stack.append(copy.deepcopy(self.pieces))
        self.undo_stack = self.undo_stack[-200:]
        self.redo_stack.clear()

    def undo(self) -> bool:
        if not self.undo_stack:
            return False
        self.redo_stack.append(copy.deepcopy(self.pieces))
        self.pieces = self.undo_stack.pop()
        return True

    def redo(self) -> bool:
        if not self.redo_stack:
            return False
        self.undo_stack.append(copy.deepcopy(self.pieces))
        self.pieces = self.redo_stack.pop()
        return True

    def reset(self) -> None:
        self._save()
        self.pieces = [[0.0, self.duration, True]]

    def index_at(self, t: float) -> int:
        for i, (start, end, _keep) in enumerate(self.pieces):
            if start <= t < end:
                return i
        return len(self.pieces) - 1

    def split(self, t: float, record: bool = True) -> int | None:
        i = self.index_at(t)
        start, end, keep = self.pieces[i]
        if t - start < MIN_PIECE or end - t < MIN_PIECE:
            return None
        if record:
            self._save()
        self.pieces[i:i + 1] = [[start, t, keep], [t, end, keep]]
        return i + 1

    def toggle(self, i: int) -> None:
        if 0 <= i < len(self.pieces):
            self._save()
            self.pieces[i][2] = not self.pieces[i][2]

    def boundaries(self) -> list[float]:
        return [p[0] for p in self.pieces[1:]]

    def move_boundary(self, b: int, t: float) -> float:
        """Move boundary b (between piece b-1 and b)."""
        left, right = self.pieces[b - 1], self.pieces[b]
        t = max(left[0] + MIN_PIECE, min(right[1] - MIN_PIECE, t))
        left[1] = right[0] = t
        return t

    def set_in(self, t: float) -> None:
        self._save()
        self.split(t, record=False)
        for p in self.pieces:
            if p[1] <= t + 1e-6:
                p[2] = False

    def set_out(self, t: float) -> None:
        self._save()
        self.split(t, record=False)
        for p in self.pieces:
            if p[0] >= t - 1e-6:
                p[2] = False

    def kept(self) -> list[tuple[float, float]]:
        segs: list[tuple[float, float]] = []
        for start, end, keep in self.pieces:
            if not keep:
                continue
            if segs and abs(segs[-1][1] - start) < 1e-6:
                segs[-1] = (segs[-1][0], end)
            else:
                segs.append((start, end))
        return segs

    def kept_duration(self) -> float:
        return sum(e - s for s, e in self.kept())

    def next_kept_start(self, t: float) -> float | None:
        for start, end, keep in self.pieces:
            if keep and end > t + 1e-3:
                return max(start, t)
        return None


# ---------------------------------------------------------------------------
# Background thumbnail loader
# ---------------------------------------------------------------------------

class ThumbLoader(QObject):
    ready = Signal(int, QImage)

    def __init__(self, path: Path, times: list[float], height: int = 72):
        super().__init__()
        self.path, self.times, self.height = path, times, height
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self.thread.start()

    def _run(self) -> None:
        # Coarse first (every 4th), then fill in, so the strip appears quickly everywhere.
        order = list(range(0, len(self.times), 4)) + [i for i in range(len(self.times)) if i % 4]
        for i in order:
            if self.stop.is_set():
                return
            try:
                data = av.thumbnail(self.path, self.times[i], self.height)
            except Exception:
                continue
            img = QImage.fromData(data)
            if not img.isNull():
                self.ready.emit(i, img)


# ---------------------------------------------------------------------------
# Timeline
# ---------------------------------------------------------------------------

class Timeline(QWidget):
    seek = Signal(float)
    changed = Signal()
    selection = Signal(int)

    def __init__(self, model: CutModel, has_video: bool, has_audio: bool):
        super().__init__()
        self.model = model
        self.has_video = has_video
        self.has_audio = has_audio
        self.thumbs: list[QImage | None] = []
        self.thumb_times: list[float] = []
        self.peaks: list[float] = []
        self.playhead = 0.0
        self.hover_x: float | None = None
        self.selected = 0
        self.drag: tuple | None = None
        self.snap_flash = 0.0
        self.anim = Animator(self)
        self.anim.frame.connect(self.update)
        self.view_start = self.anim.spring(0.0, 300, 1.0)
        self.view_span = self.anim.spring(model.duration, 300, 1.0)
        self.piece_fx: dict[int, object] = {}
        self.wave_in = self.anim.spring(0.0, 160, 1.0)
        self.snap_s = self.anim.spring(0.0, 300, 1.0)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedHeight(150 if has_audio and has_video else 128)

    # -- geometry --------------------------------------------------------------
    def track_rect(self) -> QRectF:
        h = 66 if self.has_video else 0
        return QRectF(18, 28, self.width() - 36, h if h else 70)

    def wave_rect(self) -> QRectF:
        tr = self.track_rect()
        if not self.has_video:
            return tr
        return QRectF(tr.left(), tr.bottom() + 6, tr.width(), 26)

    def lanes_rect(self) -> QRectF:
        tr = self.track_rect()
        if self.has_video and self.has_audio:
            return tr.united(self.wave_rect())
        return tr

    def t_to_x(self, t: float) -> float:
        tr = self.track_rect()
        span = max(1e-6, self.view_span.value)
        return tr.left() + (t - self.view_start.value) / span * tr.width()

    def x_to_t(self, x: float) -> float:
        tr = self.track_rect()
        t = self.view_start.value + (x - tr.left()) / tr.width() * self.view_span.value
        return max(0.0, min(self.model.duration, t))

    def zoom(self, factor: float, around: float | None = None) -> None:
        d = self.model.duration
        span = max(min(d, 0.5), min(d, self.view_span.target / factor))
        around = self.playhead if around is None else around
        rel = (around - self.view_start.target) / max(1e-6, self.view_span.target)
        start = around - rel * span
        start = max(0.0, min(d - span, start))
        self.view_span.set(span)
        self.view_start.set(start)
        self.anim.start()

    def ensure_visible(self, t: float) -> None:
        start, span = self.view_start.target, self.view_span.target
        if t < start or t > start + span:
            self.view_start.set(max(0.0, min(self.model.duration - span, t - span * 0.15)))
            self.anim.start()

    # -- data ------------------------------------------------------------------
    def set_thumb_times(self, times: list[float]) -> None:
        self.thumb_times = times
        self.thumbs = [None] * len(times)

    def set_thumb(self, i: int, img: QImage) -> None:
        if 0 <= i < len(self.thumbs):
            self.thumbs[i] = img
            self.update()

    def set_peaks(self, peaks: list[float]) -> None:
        self.peaks = peaks
        self.wave_in.set(1.0)
        self.anim.start()

    def set_playhead(self, t: float) -> None:
        self.playhead = t
        self.update()

    def fx(self, i: int, keep: bool):
        """Per-piece animation for the removed/kept transition."""
        key = id(self.model.pieces[i]) if i < len(self.model.pieces) else i
        spring = self.piece_fx.get(key)
        if spring is None:
            spring = self.anim.spring(0.0 if keep else 1.0, 360, 0.9)
            self.piece_fx[key] = spring
        spring.set(0.0 if keep else 1.0)
        if spring.moving:
            self.anim.start()
        return spring

    # -- hit testing -------------------------------------------------------------
    def boundary_at(self, x: float) -> int | None:
        best, best_d = None, 8.0
        for b, t in enumerate(self.model.boundaries(), start=1):
            d = abs(self.t_to_x(t) - x)
            if d < best_d:
                best, best_d = b, d
        return best

    def edge_at(self, x: float, y: float) -> str | None:
        lanes = self.lanes_rect()
        if not lanes.adjusted(-12, -6, 12, 6).contains(QPointF(x, y)):
            return None
        if abs(x - self.t_to_x(0.0)) < 10 and self.model.pieces[0][2]:
            return "in"
        if abs(x - self.t_to_x(self.model.duration)) < 10 and self.model.pieces[-1][2]:
            return "out"
        return None

    # -- mouse -------------------------------------------------------------------
    def mousePressEvent(self, event) -> None:
        pos = event.position()
        x, y = pos.x(), pos.y()
        lanes = self.lanes_rect()
        if y < lanes.top() - 4:  # ruler: scrub
            self.drag = ("playhead",)
            self._scrub(x)
            return
        edge = self.edge_at(x, y)
        if edge:
            self.model._save()
            self.drag = ("edge", edge)
            return
        b = self.boundary_at(x)
        if b is not None and lanes.adjusted(0, -6, 0, 6).contains(pos):
            self.model._save()
            pieces = self.model.pieces
            if b == 1 and not pieces[0][2] and pieces[1][2]:
                self.drag = ("trim", "in")  # dragging it back to the start restores the head
            elif b == len(pieces) - 1 and not pieces[-1][2] and pieces[-2][2]:
                self.drag = ("trim", "out")
            else:
                self.drag = ("boundary", b)
            return
        if lanes.contains(pos):
            t = self.x_to_t(x)
            idx = self.model.index_at(t)
            self.selected = idx
            self.selection.emit(idx)
            self.drag = ("playhead",)
            self._scrub(x)
            return
        self.drag = ("playhead",)
        self._scrub(x)

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        x = pos.x()
        self.hover_x = x if self.track_rect().adjusted(-4, -26, 4, 40).contains(pos) else None
        if self.drag is None:
            lanes = self.lanes_rect()
            if self.edge_at(x, pos.y()) or (self.boundary_at(x) is not None and
                                            lanes.adjusted(0, -6, 0, 6).contains(pos)):
                self.setCursor(Qt.CursorShape.SizeHorCursor)
            else:
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.update()
            return
        kind = self.drag[0]
        if kind == "playhead":
            self._scrub(x)
        elif kind == "boundary":
            t = self._snapped(self.x_to_t(x))
            self.model.move_boundary(self.drag[1], t)
            self.changed.emit()
        elif kind == "edge":
            t = self._snapped(self.x_to_t(x))
            self._drag_edge(self.drag[1], t)
            self.changed.emit()
        elif kind == "trim":
            t = self._snapped(self.x_to_t(x))
            self._drag_trim(self.drag[1], t)
            self.changed.emit()
        self.update()

    def _drag_edge(self, which: str, t: float) -> None:
        """First move of a trim handle: split off the removed head (or tail) of the clip."""
        model, pieces = self.model, self.model.pieces
        if which == "in":
            # Only ever cut into the first piece, even when the mouse jumped past a split.
            t = min(t, pieces[0][1] - MIN_PIECE - 1e-6)
            if t < MIN_PIECE or model.split(t, record=False) is None:
                return
            pieces[0][2] = False
        else:
            t = max(t, pieces[-1][0] + MIN_PIECE + 1e-6)
            if model.duration - t < MIN_PIECE or model.split(t, record=False) is None:
                return
            pieces[-1][2] = False
        self.drag = ("trim", which)

    def _drag_trim(self, which: str, t: float) -> None:
        """Slide a trim boundary; bringing it back to the clip edge restores the trimmed part."""
        model, pieces = self.model, self.model.pieces
        if which == "in":
            if t < MIN_PIECE:
                pieces[1][0] = 0.0
                del pieces[0]
                self.drag = ("edge", "in")
            else:
                model.move_boundary(1, t)
        else:
            if model.duration - t < MIN_PIECE:
                pieces[-2][1] = model.duration
                del pieces[-1]
                self.drag = ("edge", "out")
            else:
                model.move_boundary(len(pieces) - 1, t)
        self.selected = min(self.selected, len(pieces) - 1)

    def _snapped(self, t: float) -> float:
        if abs(self.t_to_x(t) - self.t_to_x(self.playhead)) < 7:
            if self.snap_s.target != 1.0:
                self.snap_s.snap(1.0)
                self.snap_s.set(0.0)
                self.anim.start()
            return self.playhead
        return t

    def mouseReleaseEvent(self, event) -> None:
        if self.drag and self.drag[0] in ("boundary", "edge", "trim"):
            self.changed.emit()
        self.drag = None

    def leaveEvent(self, event) -> None:
        self.hover_x = None
        self.update()

    def wheelEvent(self, event) -> None:
        delta = event.angleDelta().y() or event.angleDelta().x()
        zoomed_out = self.view_span.target >= self.model.duration - 1e-6
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier or (event.angleDelta().y() and zoomed_out):
            self.zoom(1.25 if delta > 0 else 0.8, self.x_to_t(event.position().x()))
        else:
            span = self.view_span.target
            start = self.view_start.target - delta / 120 * span * 0.12
            self.view_start.set(max(0.0, min(self.model.duration - span, start)))
            self.anim.start()

    def _scrub(self, x: float) -> None:
        t = self.x_to_t(x)
        self.playhead = t
        self.seek.emit(t)
        self.update()

    # -- painting ----------------------------------------------------------------
    def paintEvent(self, event) -> None:
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        paint_panel(p, QRectF(self.rect()), 14)
        self._paint_ruler(p)
        tr = self.track_rect()
        lanes = self.lanes_rect()
        clip = QPainterPath()
        clip.addRoundedRect(lanes, 9, 9)
        p.save()
        p.setClipPath(clip)
        p.fillRect(lanes, QColor(0, 0, 0, 60) if not t.dark else QColor(0, 0, 0, 120))
        if self.has_video:
            self._paint_filmstrip(p, tr)
        if self.has_audio:
            self._paint_wave(p, self.wave_rect())
        self._paint_pieces(p, lanes)
        p.restore()
        self._paint_handles(p, lanes)
        self._paint_playhead(p, lanes)

    def _paint_ruler(self, p: QPainter) -> None:
        t = theme()
        span = self.view_span.value
        tr = self.track_rect()
        steps = [0.04, 0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600]
        px_per_s = tr.width() / max(1e-6, span)
        step = next((s for s in steps if s * px_per_s >= 70), steps[-1])
        start = math.floor(self.view_start.value / step) * step
        p.setFont(font(10.5, 600))
        x_t = start
        while x_t <= self.view_start.value + span + step:
            x = self.t_to_x(x_t)
            if tr.left() - 1 <= x <= tr.right() + 1:
                p.setPen(QPen(color(t.text_dim, 0.5), 1))
                p.drawLine(QPointF(x, 18), QPointF(x, 24))
                text = ffmpeg.format_time(x_t, precise=step < 1)
                if x + 3 + QFontMetricsF(p.font()).horizontalAdvance(text) <= self.width() - 6:
                    p.setPen(color(t.text_dim))
                    p.drawText(QRectF(x + 3, 6, 70, 14), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                               text)
            for k in range(1, 5):
                xm = self.t_to_x(x_t + step * k / 5)
                if tr.left() <= xm <= tr.right():
                    p.setPen(QPen(color(t.text_dim, 0.25), 1))
                    p.drawLine(QPointF(xm, 21), QPointF(xm, 24))
            x_t += step

    def _paint_filmstrip(self, p: QPainter, tr: QRectF) -> None:
        if not self.thumb_times:
            return
        sample = next((img for img in self.thumbs if img is not None), None)
        aspect = (sample.width() / sample.height()) if sample is not None else 16 / 9
        tile_w = tr.height() * aspect
        x = tr.left()
        d = self.model.duration
        while x < tr.right():
            t_mid = self.x_to_t(x + tile_w / 2)
            idx = min(len(self.thumb_times) - 1, max(0, int(t_mid / d * len(self.thumb_times))))
            img = self._nearest_thumb(idx)
            rect = QRectF(x, tr.top(), tile_w, tr.height())
            if img is not None:
                p.drawImage(rect, img)
            else:
                p.fillRect(rect.adjusted(0.5, 0, -0.5, 0), QColor(255, 255, 255, 30))
            x += tile_w

    def _nearest_thumb(self, idx: int) -> QImage | None:
        for off in range(len(self.thumbs)):
            for j in (idx - off, idx + off):
                if 0 <= j < len(self.thumbs) and self.thumbs[j] is not None:
                    return self.thumbs[j]
        return None

    def _paint_wave(self, p: QPainter, rect: QRectF) -> None:
        if not self.peaks:
            return
        t = theme()
        n = len(self.peaks)
        d = self.model.duration
        grow = clamp(self.wave_in.value)
        mid = rect.center().y()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 200) if self.has_video else color(t.accent_hi, 0.9))
        x = rect.left()
        bar = 3.0
        while x < rect.right():
            t0 = self.x_to_t(x)
            t1 = self.x_to_t(x + bar)
            i0 = int(t0 / d * n)
            i1 = max(i0 + 1, int(t1 / d * n))
            v = max(self.peaks[max(0, min(n - 1, i0)):max(1, min(n, i1))] or [0])
            h = max(1.5, v * (rect.height() - 4) * grow)
            p.drawRoundedRect(QRectF(x, mid - h / 2, bar - 1, h), 1, 1)
            x += bar

    def _paint_pieces(self, p: QPainter, lanes: QRectF) -> None:
        t = theme()
        for i, (start, end, keep) in enumerate(self.model.pieces):
            x0, x1 = self.t_to_x(start), self.t_to_x(end)
            if x1 < lanes.left() or x0 > lanes.right():
                self.fx(i, keep)
                continue
            rect = QRectF(x0, lanes.top(), x1 - x0, lanes.height())
            removed = clamp(self.fx(i, keep).value)
            if removed > 0.01:
                p.fillRect(rect, QColor(20, 10, 5, int(170 * removed)))
                p.save()
                p.setClipRect(rect)
                p.setPen(QPen(QColor(255, 255, 255, int(45 * removed)), 2))
                step = 10
                xx = rect.left() - rect.height()
                while xx < rect.right():
                    p.drawLine(QPointF(xx, rect.bottom()), QPointF(xx + rect.height(), rect.top()))
                    xx += step
                p.restore()
                if rect.width() > 30:
                    s = 16
                    icons.paint(p, "close", QRectF(rect.center().x() - s / 2, rect.center().y() - s / 2, s, s),
                                QColor(255, 255, 255, int(200 * removed)), stroke=2.6)
        # boundaries
        for b in self.model.boundaries():
            x = self.t_to_x(b)
            p.setPen(QPen(QColor(255, 255, 255, 210), 2))
            p.drawLine(QPointF(x, lanes.top()), QPointF(x, lanes.bottom()))
        # selected piece outline
        if 0 <= self.selected < len(self.model.pieces):
            start, end, keep = self.model.pieces[self.selected]
            rect = QRectF(self.t_to_x(start), lanes.top(), self.t_to_x(end) - self.t_to_x(start), lanes.height())
            p.setPen(QPen(color(t.accent) if keep else QColor(255, 255, 255, 160), 3))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(rect.adjusted(1.5, 1.5, -1.5, -1.5), 8, 8)

    def _paint_handles(self, p: QPainter, lanes: QRectF) -> None:
        t = theme()
        # trim handles on the outer edges of the clip when they are kept
        for which, tt in (("in", 0.0), ("out", self.model.duration)):
            piece = self.model.pieces[0] if which == "in" else self.model.pieces[-1]
            if not piece[2]:
                continue
            x = self.t_to_x(tt)
            if not (lanes.left() - 12 <= x <= lanes.right() + 12):
                continue
            w = 11
            rect = QRectF(x - (0 if which == "in" else w), lanes.top() - 3, w, lanes.height() + 6)
            g = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            g.setColorAt(0, color(t.accent_hi))
            g.setColorAt(1, color(t.accent_lo))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(g)
            p.drawRoundedRect(rect, 4, 4)
            p.setPen(QPen(QColor(255, 255, 255, 220), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            cx = rect.center().x()
            p.drawLine(QPointF(cx, rect.center().y() - 8), QPointF(cx, rect.center().y() + 8))
        for b in self.model.boundaries():
            x = self.t_to_x(b)
            if lanes.left() <= x <= lanes.right():
                knob = QRectF(x - 5, lanes.top() - 7, 10, 10)
                p.setPen(QPen(QColor(255, 255, 255), 1.5))
                p.setBrush(color(t.accent))
                p.drawEllipse(knob)
        snap = clamp(self.snap_s.value)
        if snap > 0.01:
            x = self.t_to_x(self.playhead)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, int(120 * snap)))
            p.drawEllipse(QPointF(x, lanes.center().y()), 10 + 12 * (1 - snap), 10 + 12 * (1 - snap))

    def _paint_playhead(self, p: QPainter, lanes: QRectF) -> None:
        t = theme()
        if self.hover_x is not None and self.drag is None:
            hx = max(lanes.left(), min(lanes.right(), self.hover_x))
            p.setPen(QPen(QColor(255, 255, 255, 120), 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(hx, lanes.top()), QPointF(hx, lanes.bottom()))
            text = ffmpeg.format_time(self.x_to_t(hx), precise=True)
            p.setFont(font(10.5, 650))
            bubble = QRectF(hx - 32, lanes.bottom() + 4, 64, 17)
            if bubble.bottom() > self.height() - 2:
                bubble.moveTop(lanes.top() - 21)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(30, 18, 10, 200))
            p.drawRoundedRect(bubble, 8, 8)
            p.setPen(QColor("#FFFFFF"))
            p.drawText(bubble, Qt.AlignmentFlag.AlignCenter, text)
        x = self.t_to_x(self.playhead)
        if lanes.left() - 2 <= x <= lanes.right() + 2:
            p.setPen(QPen(QColor(0, 0, 0, 70), 4))
            p.drawLine(QPointF(x, lanes.top() - 4), QPointF(x, lanes.bottom() + 3))
            p.setPen(QPen(QColor("#FFFFFF"), 2))
            p.drawLine(QPointF(x, lanes.top() - 4), QPointF(x, lanes.bottom() + 3))
            head = QPainterPath()
            head.addRoundedRect(QRectF(x - 6, lanes.top() - 14, 12, 12), 4, 4)
            p.setPen(QPen(color(t.accent), 1.5))
            p.setBrush(QColor("#FFFFFF"))
            p.drawPath(head)


# ---------------------------------------------------------------------------
# Video view
# ---------------------------------------------------------------------------

class VideoView(QWidget):
    clicked = Signal()

    def __init__(self, has_video: bool, name: str):
        super().__init__()
        self.has_video = has_video
        self.name = name
        self.frame = QImage()
        self.removed = False
        self.anim = Animator(self)
        self.anim.frame.connect(self.update)
        self.paused = self.anim.spring(1.0, 300, 1.0)
        self.removed_s = self.anim.spring(0.0, 300, 1.0)
        self.time_text = ""
        self.setMinimumHeight(300)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_frame(self, img: QImage) -> None:
        self.frame = img
        self.update()

    def set_paused(self, paused: bool) -> None:
        self.paused.set(1.0 if paused else 0.0)
        self.anim.start()

    def set_removed(self, removed: bool) -> None:
        if removed != self.removed:
            self.removed = removed
            self.removed_s.set(1.0 if removed else 0.0)
            self.anim.start()

    def mousePressEvent(self, event) -> None:
        self.clicked.emit()

    def paintEvent(self, event) -> None:
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        area = QRectF(self.rect())
        paint_panel(p, area, 16)
        inner = area.adjusted(10, 10, -10, -10)
        clip = QPainterPath()
        clip.addRoundedRect(inner, 10, 10)
        p.save()
        p.setClipPath(clip)
        p.fillRect(inner, QColor(12, 8, 6))
        if self.has_video and not self.frame.isNull():
            scale = min(inner.width() / self.frame.width(), inner.height() / self.frame.height())
            w, h = self.frame.width() * scale, self.frame.height() * scale
            p.drawImage(QRectF(inner.center().x() - w / 2, inner.center().y() - h / 2, w, h), self.frame)
        elif not self.has_video:
            g = QLinearGradient(inner.topLeft(), inner.bottomRight())
            g.setColorAt(0, color(t.accent_hi))
            g.setColorAt(1, color(t.accent_lo))
            p.fillRect(inner, g)
            icons.paint(p, "music", QRectF(inner.center().x() - 34, inner.center().y() - 60, 68, 68),
                        QColor(255, 255, 255, 230), stroke=1.6)
            p.setPen(QColor(255, 255, 255, 235))
            p.setFont(font(15, 650))
            p.drawText(QRectF(inner.left(), inner.center().y() + 18, inner.width(), 24), Qt.AlignmentFlag.AlignCenter,
                       self.name)
            p.setFont(font(26, 700))
            p.drawText(QRectF(inner.left(), inner.center().y() + 44, inner.width(), 36),
                       Qt.AlignmentFlag.AlignCenter, self.time_text)
        r = clamp(self.removed_s.value)
        if r > 0.01:
            p.fillRect(inner, QColor(20, 10, 5, int(130 * r)))
            badge = QRectF(inner.left() + 14, inner.top() + 14, 150, 28)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, int(150 * r)))
            p.drawRoundedRect(badge, 14, 14)
            p.setPen(QColor(255, 255, 255, int(255 * r)))
            p.setFont(font(12, 650))
            p.drawText(badge, Qt.AlignmentFlag.AlignCenter, _("Removed part"))
        pa = clamp(self.paused.value)
        if pa > 0.01:
            c = inner.center()
            rad = 32 * (0.85 + 0.15 * pa)
            p.setOpacity(pa)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 110))
            p.drawEllipse(c, rad, rad)
            icons.paint(p, "play", QRectF(c.x() - 15, c.y() - 16, 32, 32), QColor("#FFFFFF"))
        p.restore()


# ---------------------------------------------------------------------------
# Dialog
# ---------------------------------------------------------------------------

class CutterDialog(ToolDialog):
    def __init__(self, controller, op, files: list[Path]):
        self.info = ffmpeg.probe(files[0])
        if self.info.duration <= 0:
            raise EngineError(_("The length of this file cannot be read, so it cannot be cut."))
        is_video = self.info.has_video
        super().__init__(controller, op, files, _("Cut Video") if is_video else _("Cut Audio"), 1000, 780)
        self.model = CutModel(self.info.duration)
        self.fps = self.info.fps or 25.0
        self.position = 0.0
        self.playing = False
        self.player = None
        self.loader: ThumbLoader | None = None
        self._last_frame_at = 0.0

        details = [ffmpeg.format_time(self.info.duration, precise=True)]
        if is_video:
            details.append(f"{self.info.width}×{self.info.height}")
            details.append(f"{self.fps:.3g} fps")
        self.body_layout.addWidget(label(f"{files[0].name}  ·  " + "  ·  ".join(details), 12.5, 550, dim=True))
        self.view = VideoView(is_video, files[0].name)
        self.view.clicked.connect(self.toggle_play)
        self.body_layout.addWidget(self.view, 1)

        self.play_btn = IconButton("play", 40, round=True, tooltip=_("Play / Pause") + " (Space)")
        back = IconButton("chevron_left", 32, round=True, tooltip=_("Previous frame") + " (←)")
        fwd = IconButton("chevron_right", 32, round=True, tooltip=_("Next frame") + " (→)")
        self.time_label = label("", 13.5, 650)
        self.time_label.setMinimumWidth(170)
        split = Button(_("Split"), "secondary", "split_at")
        split.setToolTip(_("Split at playhead") + " (S)")
        self.remove_btn = Button(_("Remove part"), "secondary", "trash")
        self.remove_btn.setToolTip(_("Remove or restore the selected part") + " (Del)")
        self.undo_btn = IconButton("undo", 32, tooltip=_("Undo") + " (Ctrl+Z)")
        self.redo_btn = IconButton("redo", 32, tooltip=_("Redo") + " (Ctrl+Shift+Z)")
        zoom_out = IconButton("zoom_out", 32, tooltip=_("Zoom out") + " (−)")
        zoom_in = IconButton("zoom_in", 32, tooltip=_("Zoom in") + " (+)")
        self.body_layout.addWidget(row(back, self.play_btn, fwd, 8, self.time_label, None, split, self.remove_btn,
                                       8, self.undo_btn, self.redo_btn, 8, zoom_out, zoom_in, spacing=6))
        self.timeline = Timeline(self.model, is_video, self.info.has_audio)
        self.body_layout.addWidget(self.timeline)

        self.preview_cut = Toggle(True)
        self.mode = Segmented([("precise", _("Precise")), ("fast", _("Fast (no re-encode)"))], "precise",
                              compact=True)
        self.mode.setToolTip(_("Fast export copies the streams: instant and lossless, but cuts snap to keyframes."))
        self.output = Segmented([("merge", _("One file")), ("separate", _("Separate files"))], "merge",
                                compact=True)
        self.summary = label("", 12.5, 650)
        self.body_layout.addWidget(row(label(_("Skip removed parts"), 12.5, 550), self.preview_cut, 14, self.mode, 8,
                                       self.output, None, self.summary, spacing=8))

        back.clicked.connect(lambda: self.step(-1))
        fwd.clicked.connect(lambda: self.step(1))
        self.play_btn.clicked.connect(self.toggle_play)
        split.clicked.connect(self.split)
        self.remove_btn.clicked.connect(self.toggle_selected)
        self.undo_btn.clicked.connect(self.undo)
        self.redo_btn.clicked.connect(self.redo)
        zoom_in.clicked.connect(lambda: self.timeline.zoom(1.6))
        zoom_out.clicked.connect(lambda: self.timeline.zoom(1 / 1.6))
        self.timeline.seek.connect(self.seek)
        self.timeline.changed.connect(self.refresh)
        self.timeline.selection.connect(lambda _i: self.refresh())

        self.standard_footer(_("Export"), self.reset)
        self._setup_player()
        self._load_strips()
        self.refresh()
        self.seek(0.0)

    # -- media -------------------------------------------------------------------
    def _setup_player(self) -> None:
        try:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink

            self.player = QMediaPlayer(self)
            self.audio = QAudioOutput(self)
            self.player.setAudioOutput(self.audio)
            if self.info.has_video:
                self.sink = QVideoSink(self)
                self.player.setVideoSink(self.sink)
                self.sink.videoFrameChanged.connect(self._on_frame)
            self.player.positionChanged.connect(self._on_position)
            self.player.playbackStateChanged.connect(self._on_state)
            self.player.mediaStatusChanged.connect(self._on_status)
            self.player.errorOccurred.connect(self._on_error)
            self.player.setSource(QUrl.fromLocalFile(str(self.file)))
        except Exception:
            self.player = None
        if self.player is None:
            self.play_btn.setEnabled(False)
            self.play_btn.setToolTip(_("Playback is not available on this system (Qt Multimedia missing)."))

    def _on_error(self, *_args) -> None:
        if self.player is not None:
            self.player.stop()
        self.player = None
        self.play_btn.setEnabled(False)
        self.seek(self.position)

    def _on_status(self, status) -> None:
        from PySide6.QtMultimedia import QMediaPlayer

        if status == QMediaPlayer.MediaStatus.LoadedMedia and not self.playing:
            # Paused (not stopped) so that seeking renders the frame under the playhead.
            self.player.pause()
            self.player.setPosition(int(self.position * 1000))

    def _on_frame(self, frame) -> None:
        try:
            img = frame.toImage()
        except Exception:
            return
        if not img.isNull():
            self._last_frame_at = time.monotonic()
            self.view.set_frame(img)

    def _on_state(self, state) -> None:
        from PySide6.QtMultimedia import QMediaPlayer

        self.playing = state == QMediaPlayer.PlaybackState.PlayingState
        self.play_btn.icon_name = "pause" if self.playing else "play"
        self.play_btn.update()
        self.view.set_paused(not self.playing)

    def _on_position(self, ms: int) -> None:
        t = ms / 1000.0
        if self.playing and self.preview_cut.isChecked():
            idx = self.model.index_at(t)
            if not self.model.pieces[idx][2]:
                nxt = self.model.next_kept_start(t)
                if nxt is None or nxt <= t:
                    self.player.pause()
                else:
                    self.player.setPosition(int(nxt * 1000))
                    return
        self.position = t
        self.timeline.set_playhead(t)
        if self.playing:
            self.timeline.ensure_visible(t)
        self._update_time()

    def _load_strips(self) -> None:
        d = self.info.duration
        if self.info.has_video and d > 0:
            count = max(6, min(40, int(d * 2)))
            times = [(i + 0.5) * d / count for i in range(count)]
            self.timeline.set_thumb_times(times)
            self.loader = ThumbLoader(self.file, times, 72)
            self.loader.ready.connect(self.timeline.set_thumb)
            self.loader.start()
        if self.info.has_audio:
            path = self.file
            run_async(lambda: av.waveform(path, 2000), self.timeline.set_peaks)

    # -- actions -----------------------------------------------------------------
    def toggle_play(self) -> None:
        if self.player is None:
            return
        if self.playing:
            self.player.pause()
            return
        if self.position >= self.model.duration - 0.05:
            self.seek(0.0)
        if self.preview_cut.isChecked():
            idx = self.model.index_at(self.position)
            if not self.model.pieces[idx][2]:
                nxt = self.model.next_kept_start(self.position)
                if nxt is None:  # stopped in a removed tail: start over
                    nxt = self.model.next_kept_start(0.0)
                if nxt is not None:
                    self.seek(nxt)
        self.player.play()

    def seek(self, t: float) -> None:
        t = max(0.0, min(self.model.duration, t))
        self.position = t
        self.timeline.set_playhead(t)
        self._update_time()
        if self.player is not None:
            self.player.setPosition(int(t * 1000))
            if not self.playing and self.info.has_video:
                # If the media backend does not deliver the frame quickly, ask ffmpeg for it.
                asked = time.monotonic()
                QTimer.singleShot(350, lambda: self._fallback_frame(t) if self._last_frame_at < asked
                                  and abs(self.position - t) < 1e-6 else None)
        elif self.info.has_video:
            self._fallback_frame(t)

    def _fallback_frame(self, t: float) -> None:
        gen = getattr(self, "_frame_gen", 0) + 1
        self._frame_gen = gen
        path = self.file
        height = min(540, self.info.height or 540)

        def done(img, gen=gen):
            if gen == self._frame_gen and not img.isNull():
                self.view.set_frame(img)
        run_async(lambda: QImage.fromData(av.thumbnail(path, t, height)), done)

    def step(self, frames: int) -> None:
        self.seek(self.position + frames / self.fps)

    def split(self) -> None:
        idx = self.model.split(self.position)
        if idx is not None:
            self.timeline.selected = idx
            self.refresh()

    def toggle_selected(self) -> None:
        self.model.toggle(self.timeline.selected)
        self.refresh()

    def undo(self) -> None:
        if self.model.undo():
            self.timeline.selected = min(self.timeline.selected, len(self.model.pieces) - 1)
            self.refresh()

    def redo(self) -> None:
        if self.model.redo():
            self.refresh()

    def reset(self) -> None:
        self.model.reset()
        self.timeline.selected = 0
        self.timeline.zoom(1 / 1000)
        self.refresh()

    def refresh(self) -> None:
        kept = self.model.kept()
        total = self.model.kept_duration()
        parts = len(kept)
        self.summary.setText(_("Keeping {a} of {b} · {n} parts").format(
            a=ffmpeg.format_time(total), b=ffmpeg.format_time(self.model.duration), n=parts))
        sel = self.timeline.selected
        if 0 <= sel < len(self.model.pieces):
            self.remove_btn.setText(_("Remove part") if self.model.pieces[sel][2] else _("Restore part"))
            self.remove_btn.icon_name = "trash" if self.model.pieces[sel][2] else "undo"
            self.remove_btn.updateGeometry()
            self.remove_btn.update()
        self.undo_btn.setEnabled(bool(self.model.undo_stack))
        self.redo_btn.setEnabled(bool(self.model.redo_stack))
        if self.primary:
            self.primary.setEnabled(parts > 0)
        self.output.setEnabled(parts > 1)
        self.timeline.update()
        self._update_time()

    def _update_time(self) -> None:
        text = f"{ffmpeg.format_time(self.position, precise=True)} / {ffmpeg.format_time(self.model.duration, True)}"
        self.time_label.setText(text)
        self.view.time_text = ffmpeg.format_time(self.position, precise=True)
        idx = self.model.index_at(self.position)
        self.view.set_removed(not self.model.pieces[idx][2])
        if not self.info.has_video:
            self.view.update()

    # -- keyboard ----------------------------------------------------------------
    def keyPressEvent(self, event) -> None:
        key = event.key()
        mods = event.modifiers()
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        if key == Qt.Key.Key_Space:
            self.toggle_play()
        elif key == Qt.Key.Key_S and not ctrl:
            self.split()
        elif key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.toggle_selected()
        elif key == Qt.Key.Key_I:
            self.model.set_in(self.position)
            self.refresh()
        elif key == Qt.Key.Key_O:
            self.model.set_out(self.position)
            self.refresh()
        elif key == Qt.Key.Key_Left:
            self.seek(self.position - (1.0 if shift else 1 / self.fps))
        elif key == Qt.Key.Key_Right:
            self.seek(self.position + (1.0 if shift else 1 / self.fps))
        elif key == Qt.Key.Key_Home:
            self.seek(0)
        elif key == Qt.Key.Key_End:
            self.seek(self.model.duration)
        elif key == Qt.Key.Key_Z and ctrl:
            self.redo() if shift else self.undo()
        elif key == Qt.Key.Key_Y and ctrl:
            self.redo()
        elif key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.timeline.zoom(1.6)
        elif key == Qt.Key.Key_Minus:
            self.timeline.zoom(1 / 1.6)
        elif key == Qt.Key.Key_Up:
            self.timeline.selected = max(0, self.timeline.selected - 1)
            self.refresh()
        elif key == Qt.Key.Key_Down:
            self.timeline.selected = min(len(self.model.pieces) - 1, self.timeline.selected + 1)
            self.refresh()
        else:
            super().keyPressEvent(event)

    # -- lifecycle ---------------------------------------------------------------
    def closeEvent(self, event) -> None:
        if self.loader:
            self.loader.stop.set()
        if self.player is not None:
            self.player.stop()
            self.player.setSource(QUrl())
        super().closeEvent(event)

    def params(self) -> dict | None:
        kept = self.model.kept()
        if not kept:
            return None
        if self.player is not None:
            self.player.pause()
        return {"segments": [list(s) for s in kept], "mode": self.mode.value,
                "merge": self.output.value == "merge" or len(kept) == 1}

