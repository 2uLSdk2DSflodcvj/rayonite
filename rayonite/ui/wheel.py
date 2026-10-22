"""The radial wheel: appears around the cursor while a file is dragged.

States
  idle     hidden
  armed    shown fully transparent under the cursor, waiting for a file drag to
           enter (lets us ignore Shift+drags that are not file drags)
  open     visible; either a drag is hovering it, or (click mode) the files are
           known and the user picks with the mouse / keyboard
  closing  animating out
"""

from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QCursor, QFontMetricsF, QGuiApplication, QImage, QLinearGradient, QPainter,
                           QPainterPath, QPen, QRadialGradient, QRegion)
from PySide6.QtWidgets import QWidget

from rayonite import filetypes
from rayonite.config import settings
from rayonite.engine import registry
from rayonite.engine.registry import ACTIONS, CONVERT, MODES, TOOLS, Operation
from rayonite.i18n import _, plural
from rayonite.ui import icons
from rayonite.ui.anim import Animator, clamp
from rayonite.ui.theme import color, font, mix, theme

PAGE_SIZE = 8
DWELL_SECONDS = 0.55
MODE_ICONS = {CONVERT: "convert", TOOLS: "tools", ACTIONS: "bolt"}
MODIFIER_KEYS = {Qt.Key.Key_Shift: "shift", Qt.Key.Key_Control: "ctrl", Qt.Key.Key_Alt: "alt"}


def mode_label(mode: str) -> str:
    return {CONVERT: _("Convert"), TOOLS: _("Tools"), ACTIONS: _("Actions")}[mode]


def key_label(key: str) -> str:
    return {"shift": "⇧", "ctrl": "Ctrl", "alt": "Alt", "super": "Super"}.get(key, key.title())


class Segment:
    __slots__ = ("op", "more", "label", "icon", "appear", "hot", "press", "start_at", "index", "count")

    def __init__(self, animator: Animator, op: Operation | None, index: int, count: int, start_at: float):
        self.op = op
        self.more = op is None
        self.label = _("More") if op is None else op.label
        self.icon = "more" if op is None else op.icon
        self.appear = animator.spring(0.0, 300, 0.74)
        self.hot = animator.spring(0.0, 520, 0.82)
        self.press = animator.spring(0.0, 600, 0.6)
        self.start_at = start_at
        self.index = index
        self.count = count


def sector_path(cx: float, cy: float, ri: float, ro: float, a0: float, a1: float, gap: float,
                rc_out: float, rc_in: float) -> QPainterPath:
    """Annular sector between angles a0..a1 (radians, clockwise from +x) with rounded corners."""
    path = QPainterPath()
    if a1 - a0 >= 2 * math.pi - 1e-6:
        path.addEllipse(QPointF(cx, cy), ro, ro)
        inner = QPainterPath()
        inner.addEllipse(QPointF(cx, cy), ri, ri)
        return path.subtracted(inner)

    def pt(r: float, a: float) -> QPointF:
        return QPointF(cx + r * math.cos(a), cy + r * math.sin(a))

    def half_gap(r: float) -> float:
        return math.asin(min(0.99, (gap / 2) / r))

    ao0, ao1 = a0 + half_gap(ro), a1 - half_gap(ro)
    ai0, ai1 = a0 + half_gap(ri), a1 - half_gap(ri)
    span_o, span_i = ao1 - ao0, ai1 - ai0
    rc_out = min(rc_out, span_o * ro / 2.2, (ro - ri) / 2.2)
    rc_in = min(rc_in, span_i * ri / 2.2, (ro - ri) / 2.2)
    p1, p2, p3, p4 = pt(ro, ao0), pt(ro, ao1), pt(ri, ai1), pt(ri, ai0)

    def toward(a: QPointF, b: QPointF, d: float) -> QPointF:
        dx, dy = b.x() - a.x(), b.y() - a.y()
        length = math.hypot(dx, dy) or 1.0
        return QPointF(a.x() + dx / length * d, a.y() + dy / length * d)

    k = 0.55

    def corner(start: QPointF, c: QPointF, end: QPointF) -> None:
        path.cubicTo(start + (c - start) * k, end + (c - end) * k, end)

    def arc(r: float, start: float, end: float) -> None:
        rect = QRectF(cx - r, cy - r, 2 * r, 2 * r)
        path.arcTo(rect, -math.degrees(start), -math.degrees(end - start))

    s1 = toward(p1, p4, rc_out)
    path.moveTo(s1)
    corner(s1, p1, pt(ro, ao0 + rc_out / ro))
    arc(ro, ao0 + rc_out / ro, ao1 - rc_out / ro)
    corner(pt(ro, ao1 - rc_out / ro), p2, toward(p2, p3, rc_out))
    path.lineTo(toward(p3, p2, rc_in))
    corner(toward(p3, p2, rc_in), p3, pt(ri, ai1 - rc_in / ri))
    arc(ri, ai1 - rc_in / ri, ai0 + rc_in / ri)
    corner(pt(ri, ai0 + rc_in / ri), p4, toward(p4, p1, rc_in))
    path.closeSubpath()
    return path


class WheelWindow(QWidget):
    chosen = Signal(object, list)   # Operation, files
    dismissed = Signal()

    def __init__(self):
        flags = (Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
                 | Qt.WindowType.NoDropShadowWindowHint)
        super().__init__(None, flags)
        self.setWindowTitle("Rayonite")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self.anim = Animator(self)
        self.anim.frame.connect(self._on_frame)
        self.open_s = self.anim.spring(0.0, 230, 0.66)
        self.bar_s = self.anim.spring(0.0, 260, 0.8)
        self.label_t = self.anim.spring(1.0, 380, 1.0)
        self.pill_w = self.anim.spring(84.0, 420, 0.82)
        self.mode_pos = self.anim.spring(0.0, 380, 0.78)
        self.dwell = self.anim.spring(0.0, 900, 1.0)

        self.state = "idle"
        self.click_mode = False
        self.files: list[Path] = []
        self.mode = CONVERT
        self.page = 0
        self.all_ops: list[Operation] = []
        self.segments: list[Segment] = []
        self.outgoing: list[Segment] = []
        self.hover: int | None = None          # segment index, -1 = centre
        self.hover_mode: str | None = None     # mode chip under the cursor
        self.dwell_target: tuple | None = None
        self.dwell_started = 0.0
        self.label = ""
        self.prev_label = ""
        self.chosen_index: int | None = None
        self.pending_mode = CONVERT
        self.last_modifiers = Qt.KeyboardModifier.NoModifier
        # Whether the global listener will report the end of a drag; otherwise leaving the wheel ends it.
        self.release_tracked: Callable[[], bool] = lambda: True
        self._drag_tracked = True
        self._mod_tap: Qt.Key | None = None
        self._shadow_cache: dict[tuple, QImage] = {}
        self._path_cache: dict[tuple, list[QPainterPath]] = {}
        self._drop_seen = False
        self._layout()

        self._release_timer = QTimer(self)
        self._release_timer.setSingleShot(True)
        self._release_timer.timeout.connect(self._release_timeout)

    # ------------------------------------------------------------------ geometry
    def _layout(self) -> None:
        d = int(settings().get("wheel_size") or 340)
        d = max(260, min(520, d))
        self.R = d / 2
        self.pad = 46
        self.bar_h = 40
        w = d + 2 * self.pad
        h = d + 2 * self.pad + self.bar_h + 6
        self.setFixedSize(w, h)
        self.c = QPointF(w / 2, self.pad + self.R)
        self.ro = self.R - 10
        self.ri = self.R * 0.40
        self.hole = self.ri - 8
        self._path_cache.clear()
        self._shadow_cache.clear()

    def bar_rect(self) -> QRectF:
        width = min(self.width() - 24, 330)
        return QRectF(self.c.x() - width / 2, self.c.y() + self.R + 12, width, self.bar_h - 6)

    def chip_rects(self) -> list[QRectF]:
        bar = self.bar_rect().adjusted(4, 4, -4, -4)
        w = bar.width() / 3
        return [QRectF(bar.left() + i * w, bar.top(), w, bar.height()) for i in range(3)]

    def paths_for(self, count: int) -> list[QPainterPath]:
        key = (count, self.R)
        if key not in self._path_cache:
            step = 2 * math.pi / count
            scale = self.R / 170
            paths = []
            for i in range(count):
                mid = -math.pi / 2 + i * step
                a0, a1 = mid - step / 2, mid + step / 2
                if count == 1:
                    a0, a1 = 0, 2 * math.pi
                paths.append(sector_path(self.c.x(), self.c.y(), self.ri, self.ro, a0, a1, 7 * scale,
                                         18 * scale, 11 * scale))
            self._path_cache[key] = paths
        return self._path_cache[key]

    def mid_angle(self, index: int, count: int) -> float:
        return -math.pi / 2 + index * 2 * math.pi / count

    # ------------------------------------------------------------------ public API
    def arm(self, global_pos, mode: str) -> None:
        """Show invisibly under the cursor; a file drag entering opens the wheel."""
        if self.state == "open":
            return
        self._layout()
        self.pending_mode = mode
        self.state = "armed"
        self.click_mode = False
        self._drop_seen = False
        self._place(global_pos)
        self.open_s.snap(0.0)
        self.bar_s.snap(0.0)
        self._apply_mask()
        self.show()
        self.raise_()
        self.update()
        self._release_timer.stop()
        if not self.release_tracked():
            self._release_timer.start(3000)  # no file drag reached us

    def open_with(self, files: list[Path], global_pos=None, mode: str | None = None, click_mode: bool = True) -> None:
        """Open directly (CLI, orb click, keyboard shortcut)."""
        self._layout()
        if global_pos is None:
            global_pos = QCursor.pos()
        self._place(global_pos)
        self.click_mode = click_mode
        self._begin(files, mode or registry.default_mode(files))
        self.show()
        self.raise_()
        if click_mode:
            self.activateWindow()
            self.setFocus()

    def set_mode(self, mode: str) -> None:
        if mode not in MODES:
            return
        if self.state != "open":
            self.pending_mode = mode
            return
        if mode == self.mode:
            return
        self.mode = mode
        self.page = 0
        self.all_ops = registry.ops_for(mode, self.files)
        self.mode_pos.set(MODES.index(mode))
        self._rebuild(direction=1)

    def next_page(self) -> None:
        pages = self.page_count()
        if pages <= 1:
            return
        self.page = (self.page + 1) % pages
        self._rebuild(direction=1)

    def page_count(self) -> int:
        n = len(self.all_ops)
        if n <= PAGE_SIZE:
            return 1
        per = PAGE_SIZE - 1
        return math.ceil(n / per)

    def global_release(self) -> None:
        """The mouse button was released somewhere (from the global listener)."""
        if self.state == "armed":
            self.close_wheel(immediate=True)
        elif self.state == "open" and not self.click_mode:
            self._release_timer.start(260)

    def close_wheel(self, immediate: bool = False) -> None:
        if self.state in ("idle",):
            return
        self.state = "closing"
        self.hover = None
        self.hover_mode = None
        self.dwell_target = None
        if immediate or self.open_s.value < 0.05:
            self._finish_close()
            return
        self.open_s.stiffness = 420
        self.open_s.damping = 2 * 1.0 * math.sqrt(420)
        self.open_s.set(0.0)
        self.bar_s.set(0.0)
        self.anim.start()

    def is_busy(self) -> bool:
        return self.state in ("armed", "open")

    # ------------------------------------------------------------------ internals
    def _place(self, global_pos) -> None:
        screen = QGuiApplication.screenAt(global_pos) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        x = int(global_pos.x() - self.c.x())
        y = int(global_pos.y() - self.c.y())
        x = max(area.left() - self.pad + 4, min(x, area.right() - self.width() + self.pad - 4))
        y = max(area.top() - self.pad + 4, min(y, area.bottom() - self.height() + 4))
        self.move(x, y)

    def _apply_mask(self) -> None:
        from rayonite.platform import compositing_available

        if compositing_available():
            self.clearMask()
            return
        region = QRegion(QRect(int(self.c.x() - self.R - 8), int(self.c.y() - self.R - 8),
                               int(2 * self.R + 16), int(2 * self.R + 16)), QRegion.RegionType.Ellipse)
        region = region.united(QRegion(self.bar_rect().toAlignedRect()))
        self.setMask(region)

    def _begin(self, files: list[Path], mode: str) -> None:
        self.files = files
        self.state = "open"
        self._drop_seen = False
        self._mod_tap = None
        self.chosen_index = None
        self.hover = None
        self.hover_mode = None
        self.mode = mode
        self.page = 0
        self.all_ops = registry.ops_for(mode, files)
        if not self.all_ops and mode == CONVERT:
            # Nothing to convert: jump to the most useful wheel.
            for alt in (TOOLS, ACTIONS):
                ops = registry.ops_for(alt, files)
                if ops:
                    self.mode, self.all_ops = alt, ops
                    break
        self.mode_pos.snap(MODES.index(self.mode))
        self.open_s.stiffness = 230
        self.open_s.damping = 2 * 0.66 * math.sqrt(230)
        self.open_s.set(1.0)
        self.bar_s.set(1.0)
        self.outgoing = []
        self.segments = []
        self._rebuild(direction=0, first=True)
        self._set_label(self._idle_label(), animate=False)
        self.pill_w.snap(self._pill_width(self.label))
        self._apply_mask()
        self.anim.start()
        self.update()

    def _idle_label(self) -> str:
        if not self.files:
            return ""
        if len(self.files) == 1:
            f = self.files[0]
            if f.is_dir():
                return _("Folder")
            return filetypes.human_size(filetypes.total_size([f]))
        return plural(len(self.files), "{n} file", "{n} files")

    def _rebuild(self, direction: int, first: bool = False) -> None:
        for seg in self.segments:
            seg.appear.stiffness = 520
            seg.appear.damping = 2 * math.sqrt(520)
            seg.appear.set(0.0)
            seg.hot.set(0.0)
        self.outgoing = [s for s in self.segments if s.appear.value > 0.02]
        ops = self.all_ops
        if len(ops) > PAGE_SIZE:
            per = PAGE_SIZE - 1
            chunk = ops[self.page * per:(self.page + 1) * per]
            entries: list[Operation | None] = list(chunk) + [None]
        else:
            entries = list(ops)
        n = len(entries)
        now = self.anim.time
        base_delay = 0.0 if first else 0.06
        self.segments = [Segment(self.anim, op, i, n, now + base_delay + i * 0.022) for i, op in enumerate(entries)]
        self.hover = None
        self.anim.keep_alive(self._pending_segments)
        self._set_label(self._idle_label())
        self.update()

    def _pending_segments(self) -> bool:
        pending = False
        for seg in self.segments:
            if seg.appear.target < 1.0 and self.state == "open":
                if self.anim.time >= seg.start_at:
                    seg.appear.set(1.0)
                else:
                    pending = True
        return pending

    def _set_label(self, text: str, animate: bool = True) -> None:
        if text == self.label:
            return
        self.prev_label = self.label
        self.label = text
        self.pill_w.set(self._pill_width(text))
        if animate:
            self.label_t.snap(0.0)
            self.label_t.set(1.0)
        else:
            self.label_t.snap(1.0)
        self.anim.start()

    def _pill_width(self, text: str) -> float:
        fm = QFontMetricsF(font(15, 650))
        return max(64.0, min(2 * self.hole - 10, fm.horizontalAdvance(text) + 34))

    def _hit(self, pos: QPointF) -> tuple[str, int | str | None]:
        bar_alpha = self.bar_s.value
        if bar_alpha > 0.4:
            for i, rect in enumerate(self.chip_rects()):
                if rect.adjusted(-2, -4, 2, 4).contains(pos):
                    return "mode", MODES[i]
        dx, dy = pos.x() - self.c.x(), pos.y() - self.c.y()
        r = math.hypot(dx, dy)
        if r < self.ri - 3:
            return "center", -1
        if r > self.R + 34 or not self.segments:
            return "none", None
        n = len(self.segments)
        deg = (math.degrees(math.atan2(dy, dx)) + 90) % 360
        idx = int(((deg + 180 / n) % 360) // (360 / n))
        return "segment", idx

    def _update_hover(self, pos: QPointF) -> None:
        kind, value = self._hit(pos)
        hover = value if kind in ("segment", "center") else None
        hover_mode = value if kind == "mode" else None
        if hover != self.hover:
            self.hover = hover
            for i, seg in enumerate(self.segments):
                seg.hot.set(1.0 if i == hover else 0.0)
            if hover is not None and hover >= 0:
                seg = self.segments[hover]
                self._set_label(seg.label.upper() if not seg.more else _("More").upper())
            elif hover == -1 and not self.click_mode:
                self._set_label(_("Cancel"))
            else:
                self._set_label(self._idle_label())
        self.hover_mode = hover_mode
        # Dwell targets (only matter while dragging: you cannot click during a drag)
        target = None
        if not self.click_mode:
            if hover is not None and hover >= 0 and self.segments[hover].more:
                target = ("more", hover)
            elif hover_mode and hover_mode != self.mode:
                target = ("mode", hover_mode)
        if target != self.dwell_target:
            self.dwell_target = target
            self.dwell_started = time.monotonic()
            self.dwell.snap(0.0)
            if target:
                self.anim.keep_alive(self._dwell_tick)
        self.anim.start()

    def _dwell_tick(self) -> bool:
        if not self.dwell_target or self.state != "open":
            return False
        progress = (time.monotonic() - self.dwell_started) / DWELL_SECONDS
        self.dwell.snap(clamp(progress))
        if progress >= 1.0:
            kind, value = self.dwell_target
            self.dwell_target = None
            self.dwell.snap(0.0)
            if kind == "more":
                self.next_page()
            else:
                self.set_mode(value)
            return False
        return True

    def _on_frame(self) -> None:
        if self.state == "closing" and self.open_s.value < 0.03 and not self.open_s.moving:
            self._finish_close()
            return
        self.update()

    def _finish_close(self) -> None:
        self.state = "idle"
        self._release_timer.stop()
        self.hide()
        self.files = []
        self.segments = []
        self.outgoing = []
        self.open_s.snap(0.0)
        self.bar_s.snap(0.0)
        self.dismissed.emit()

    def _release_timeout(self) -> None:
        if self.state == "armed" or (self.state == "open" and not self.click_mode and not self._drop_seen):
            self.close_wheel()

    def _choose(self, index: int) -> None:
        seg = self.segments[index]
        if seg.more:
            self.next_page()
            return
        op = seg.op
        files = list(self.files)
        self.chosen_index = index
        seg.press.kick(9.0)
        seg.hot.set(1.0)
        self._set_label(seg.label.upper())
        QTimer.singleShot(90, self.close_wheel)
        self.chosen.emit(op, files)

    @staticmethod
    def _files_from(mime) -> list[Path]:
        files = []
        if mime is None or not mime.hasUrls():
            return files
        for url in mime.urls():
            if url.isLocalFile():
                path = Path(url.toLocalFile())
                if path.exists():
                    files.append(path)
        return files

    def _mode_from_modifiers(self, mods) -> str | None:
        s = settings()
        mapping = {"shift": Qt.KeyboardModifier.ShiftModifier, "ctrl": Qt.KeyboardModifier.ControlModifier,
                   "alt": Qt.KeyboardModifier.AltModifier, "super": Qt.KeyboardModifier.MetaModifier}
        added = mods & ~self.last_modifiers
        self.last_modifiers = mods
        for mode, key in ((TOOLS, s.get("key_tools")), (ACTIONS, s.get("key_actions")), (CONVERT, s.get("key_convert"))):
            flag = mapping.get(key)
            if flag is not None and added & flag:
                return mode
        return None

    # ------------------------------------------------------------------ Qt events: drag & drop
    def dragEnterEvent(self, event) -> None:
        files = self._files_from(event.mimeData())
        if files and self.state == "closing":
            # Do not reopen, but stay the drop target (Qt sends moves only then): a modifier may arm us again.
            event.accept()
            return
        if not files or self.state not in ("armed", "open"):
            event.ignore()
            if self.state == "armed":
                self.close_wheel(immediate=True)  # not a file drag (e.g. a web link)
            return
        self._accept(event)
        self._release_timer.stop()
        self.last_modifiers = event.modifiers()
        # The listener follows the left button only: a right-button drag ends out of its sight.
        self._drag_tracked = self.release_tracked() and bool(event.buttons() & Qt.MouseButton.LeftButton)
        if self.state == "armed":
            self.click_mode = False
            self._begin(files, self.pending_mode)
        elif files != self.files:
            # Other files dragged onto an open wheel: its operations were meant for the previous ones.
            self.click_mode = False
            self._begin(files, self._mode_for(files))
        self._update_hover(event.position())

    def dragMoveEvent(self, event) -> None:
        if self.state == "armed":
            self.dragEnterEvent(event)  # armed under a drag that had already entered: no new enter comes
            return
        if self.state != "open":
            event.ignore()
            return
        self._accept(event)
        mode = self._mode_from_modifiers(event.modifiers())
        if mode and mode != self.mode:
            self.set_mode(mode)
        self._update_hover(event.position())

    def dragLeaveEvent(self, event) -> None:
        self._update_hover(QPointF(-1000, -1000))
        if self.state == "open" and not self.click_mode and not self._drag_tracked:
            self._release_timer.start(600)  # nobody reports where the drag ends: close unless it comes back

    def dropEvent(self, event) -> None:
        if self.state != "open":
            event.ignore()
            return
        files = self._files_from(event.mimeData()) or self.files
        # Never report a "move": the source app must keep its file.
        if event.possibleActions() & Qt.DropAction.CopyAction:
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()
        if files != self.files:
            # The segments were built for other files: show the right ones and let the user pick.
            self._begin(files, self._mode_for(files))
            self._enter_click_mode()
            return
        self._drop_seen = True
        kind, value = self._hit(event.position())
        if kind == "segment" and self.segments:
            seg = self.segments[value]
            if seg.more:
                self.next_page()
                self._enter_click_mode()
            else:
                self._choose(value)
        elif kind == "mode":
            self.set_mode(value)
            self._enter_click_mode()
        else:
            self.close_wheel()

    def _mode_for(self, files: list[Path]) -> str:
        return self.mode if registry.ops_for(self.mode, files) else registry.default_mode(files)

    def _accept(self, event) -> None:
        if event.possibleActions() & Qt.DropAction.CopyAction:
            event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()

    def _enter_click_mode(self) -> None:
        self.click_mode = True
        self.activateWindow()
        self.setFocus()

    # ------------------------------------------------------------------ Qt events: mouse & keyboard
    def mouseMoveEvent(self, event) -> None:
        if self.state == "open":
            self._update_hover(event.position())

    def mousePressEvent(self, event) -> None:
        if self.state == "armed":
            self.close_wheel(immediate=True)  # left over from a drag that never reached us
        if self.state != "open":
            return
        kind, value = self._hit(event.position())
        if event.button() != Qt.MouseButton.LeftButton:
            if event.button() == Qt.MouseButton.RightButton:
                self.close_wheel()
            return
        if kind == "segment":
            self._choose(value)
        elif kind == "mode":
            self.set_mode(value)
        else:
            self.close_wheel()

    def wheelEvent(self, event) -> None:
        if self.state == "open" and self.page_count() > 1 and event.angleDelta().y() < 0:
            self.next_page()

    def keyPressEvent(self, event) -> None:
        if self.state != "open":
            return
        key = event.key()
        if key in MODIFIER_KEYS:
            # Switch wheels on release, unless the modifier was part of a chord (Shift+Tab, Shift+1 on AZERTY).
            self._mod_tap = key
            return
        self._mod_tap = None
        n = len(self.segments)
        if key == Qt.Key.Key_Escape:
            self.close_wheel()
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            if self.hover is not None and self.hover >= 0:
                self._choose(self.hover)
        elif n and key in (Qt.Key.Key_Right, Qt.Key.Key_Down, Qt.Key.Key_Left, Qt.Key.Key_Up):
            step = 1 if key in (Qt.Key.Key_Right, Qt.Key.Key_Down) else -1
            current = self.hover if self.hover is not None and self.hover >= 0 else (-1 if step > 0 else 0)
            self._focus_segment((current + step) % n)
        elif key == Qt.Key.Key_Tab:
            self.set_mode(MODES[(MODES.index(self.mode) + 1) % 3])
        elif key == Qt.Key.Key_Backtab:
            self.set_mode(MODES[(MODES.index(self.mode) - 1) % 3])
        elif key == Qt.Key.Key_PageDown:
            self.next_page()
        elif Qt.Key.Key_1 <= key <= Qt.Key.Key_9:
            idx = key - Qt.Key.Key_1
            if idx < n:
                self._choose(idx)

    def keyReleaseEvent(self, event) -> None:
        tapped, self._mod_tap = self._mod_tap, None
        if self.state == "open" and event.key() == tapped and not event.isAutoRepeat():
            self._key_mode(MODIFIER_KEYS[tapped])

    def _key_mode(self, key: str) -> None:
        s = settings()
        for mode, setting in ((CONVERT, "key_convert"), (TOOLS, "key_tools"), (ACTIONS, "key_actions")):
            if s.get(setting) == key:
                self.set_mode(mode)
                return

    def _focus_segment(self, index: int) -> None:
        self.hover = None
        seg_center = self._segment_center(index)
        self._update_hover(seg_center)

    def _segment_center(self, index: int) -> QPointF:
        a = self.mid_angle(index, len(self.segments))
        r = (self.ri + self.ro) / 2
        return QPointF(self.c.x() + r * math.cos(a), self.c.y() + r * math.sin(a))

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        if self.click_mode and self.state == "open":
            QTimer.singleShot(120, self._close_if_inactive)

    def _close_if_inactive(self) -> None:
        if self.click_mode and self.state == "open" and not self.isActiveWindow():
            self.close_wheel()

    # ------------------------------------------------------------------ painting
    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if self.state == "armed":
            from rayonite.platform import compositing_available

            if compositing_available():
                # Invisible but hit-testable, so drags entering are reported to us.
                p.fillRect(self.rect(), QColor(0, 0, 0, 1))
                return
            # No compositor: real transparency is impossible, show an empty wheel instead.
            self.open_s.snap(1.0)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            self._paint_ring(p)
            self._paint_center(p)
            return
        self.paint_wheel(p)

    def paint_wheel(self, p: QPainter) -> None:
        o = self.open_s.value
        if o <= 0.002:
            return
        p.save()
        p.setOpacity(clamp(o * 1.5))
        scale = 0.6 + 0.4 * o
        p.translate(self.c)
        p.scale(scale, scale)
        p.translate(-self.c)
        self._paint_ring(p)
        for layer in (self.outgoing, self.segments):
            if layer:
                self._paint_layer_shadow(p, layer)
                for seg in layer:
                    self._paint_segment(p, seg)
        if not self.segments and self.state == "open":
            self._paint_empty(p)
        self._paint_center(p)
        p.restore()
        self._paint_bar(p)
        self.outgoing = [s for s in self.outgoing if s.appear.value > 0.01 or s.appear.moving]

    def _paint_ring(self, p: QPainter) -> None:
        t = theme()
        c, R = self.c, self.R
        shadow = self._ring_shadow()
        p.drawImage(QPointF(c.x() - shadow.width() / 2, c.y() - shadow.height() / 2 + 6), shadow)
        grad = QRadialGradient(c, R)
        grad.setColorAt(0.0, color(t.ring_center))
        grad.setColorAt(0.75, color(t.ring_center))
        grad.setColorAt(1.0, color(t.ring_edge))
        p.setPen(QPen(color("rgba(110,50,15,0.20)") if not t.dark else QColor(0, 0, 0, 120), 1.0))
        p.setBrush(grad)
        p.drawEllipse(c, R, R)
        p.setPen(QPen(color(t.rim), 1.6))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(c, R - 1.6, R - 1.6)
        sheen = QLinearGradient(QPointF(c.x(), c.y() - R), QPointF(c.x(), c.y()))
        sheen.setColorAt(0, QColor(255, 255, 255, 70 if not t.dark else 18))
        sheen.setColorAt(1, QColor(255, 255, 255, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(sheen)
        p.drawEllipse(c, R - 2, R - 2)

    def _ring_shadow(self) -> QImage:
        key = ("ring", self.R, theme().id)
        if key not in self._shadow_cache:
            from rayonite.render import blurred_shadow

            size = int(2 * self.R + 80)
            path = QPainterPath()
            path.addEllipse(QPointF(size / 2, size / 2), self.R, self.R)
            from PySide6.QtCore import QSize

            self._shadow_cache[key] = blurred_shadow(QSize(size, size), path, 18, color(theme().shadow))
        return self._shadow_cache[key]

    def _layer_shadow(self, count: int) -> QImage:
        key = ("layer", count, self.R, theme().id)
        if key not in self._shadow_cache:
            from PySide6.QtCore import QSize

            from rayonite.render import blurred_shadow

            union = QPainterPath()
            for path in self.paths_for(count):
                union.addPath(path.translated(0, 3))
            img = blurred_shadow(QSize(self.width(), self.height()), union, 7,
                                 color("rgba(120,50,10,0.26)") if not theme().dark else QColor(0, 0, 0, 150))
            self._shadow_cache[key] = img
        return self._shadow_cache[key]

    def _paint_layer_shadow(self, p: QPainter, layer: list[Segment]) -> None:
        avg = sum(clamp(s.appear.value) for s in layer) / len(layer)
        if avg < 0.02:
            return
        p.save()
        p.setOpacity(p.opacity() * avg)
        p.drawImage(0, 0, self._layer_shadow(layer[0].count))
        p.restore()

    def _paint_segment(self, p: QPainter, seg: Segment) -> None:
        a = seg.appear.value
        if a <= 0.004:
            return
        t = theme()
        h = clamp(seg.hot.value)
        path = self.paths_for(seg.count)[seg.index]
        mid = self.mid_angle(seg.index, seg.count)
        p.save()
        p.setOpacity(p.opacity() * clamp(a))
        offset = h * 5 + seg.press.value * 2.5
        s = 0.78 + 0.22 * a
        p.translate(self.c)
        p.rotate((1 - a) * -16)
        p.scale(s, s)
        p.translate(math.cos(mid) * offset, math.sin(mid) * offset)
        p.translate(-self.c)
        if h > 0.01:
            accent = color(t.accent)
            for width, alpha in ((18, 0.07), (11, 0.12), (5, 0.18)):
                glow = QColor(accent)
                glow.setAlphaF(alpha * h)
                p.strokePath(path, QPen(glow, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                                        Qt.PenJoinStyle.RoundJoin))
        base = QLinearGradient(QPointF(0, self.c.y() - self.R), QPointF(0, self.c.y() + self.R))
        base.setColorAt(0, color(t.seg_top))
        base.setColorAt(1, color(t.seg_bottom))
        p.fillPath(path, base)
        if h > 0.004:
            hot = QLinearGradient(QPointF(0, self.c.y() - self.R), QPointF(0, self.c.y() + self.R))
            hot.setColorAt(0, color(t.accent_hi))
            hot.setColorAt(1, color(t.accent_lo))
            p.save()
            p.setOpacity(p.opacity() * h)
            p.fillPath(path, hot)
            p.restore()
        rim = QLinearGradient(QPointF(0, self.c.y() - self.R), QPointF(0, self.c.y() + self.R))
        rim.setColorAt(0, QColor(255, 255, 255, 235 if not t.dark else 60))
        rim.setColorAt(1, QColor(255, 255, 255, 90 if not t.dark else 20))
        p.setPen(QPen(rim, 1.3))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
        self._paint_segment_label(p, seg, mid, h)
        if self.dwell_target and self.dwell_target[0] == "more" and self.dwell_target[1] == seg.index:
            self._paint_dwell(p, self._segment_center(seg.index), 22)
        p.restore()

    def _paint_segment_label(self, p: QPainter, seg: Segment, mid: float, h: float) -> None:
        t = theme()
        text_color = mix(color(t.text), color(t.on_accent), h)
        r = (self.ri + self.ro) / 2 + (2 if seg.count > 4 else 0)
        center = QPointF(self.c.x() + r * math.cos(mid), self.c.y() + r * math.sin(mid))
        scale = self.R / 170
        avail = 2 * r * math.sin(math.pi / max(seg.count, 2)) * 0.80 if seg.count > 1 else self.ro
        avail = min(avail, (self.ro - self.ri) * 1.25)
        label = seg.label.upper()
        if seg.op is None or seg.op.kind != registry.CONVERT:
            icon_size = 22 * scale
            lines = self._fit_lines(label, 10.5 * scale, 700, avail, 1.1)
            f = lines[1]
            fm = QFontMetricsF(f)
            line_h = fm.height() * 0.92
            total = icon_size + 4 + line_h * len(lines[0])
            top = center.y() - total / 2
            icons.paint(p, seg.icon, QRectF(center.x() - icon_size / 2, top, icon_size, icon_size), text_color,
                        stroke=1.9)
            p.setFont(f)
            p.setPen(text_color)
            y = top + icon_size + 4
            for line in lines[0]:
                p.drawText(QRectF(center.x() - avail, y, 2 * avail, line_h), Qt.AlignmentFlag.AlignCenter, line)
                y += line_h
        else:
            lines = self._fit_lines(label, 17 * scale, 700, avail, 0.4, allow_wrap=False)
            p.setFont(lines[1])
            p.setPen(text_color)
            p.drawText(QRectF(center.x() - avail, center.y() - 20, 2 * avail, 40), Qt.AlignmentFlag.AlignCenter,
                       lines[0][0])

    def _fit_lines(self, text: str, size: float, weight: int, avail: float, spacing: float,
                   allow_wrap: bool = True):
        f = font(size, weight, spacing)
        fm = QFontMetricsF(f)
        if fm.horizontalAdvance(text) <= avail:
            return [text], f
        if allow_wrap and " " in text:
            words = text.split(" ")
            best = None
            for i in range(1, len(words)):
                a, b = " ".join(words[:i]), " ".join(words[i:])
                width = max(fm.horizontalAdvance(a), fm.horizontalAdvance(b))
                if best is None or width < best[0]:
                    best = (width, [a, b])
            if best and best[0] <= avail:
                return best[1], f
            lines = best[1] if best else [text]
        else:
            lines = [text]
        while size > 7.5:
            size -= 0.5
            f = font(size, weight, spacing * 0.8)
            fm = QFontMetricsF(f)
            if max(fm.horizontalAdvance(line) for line in lines) <= avail:
                break
        return lines, f

    def _paint_dwell(self, p: QPainter, center: QPointF, radius: float) -> None:
        progress = self.dwell.value
        if progress <= 0:
            return
        pen = QPen(QColor(255, 255, 255, 230), 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        rect = QRectF(center.x() - radius, center.y() - radius, radius * 2, radius * 2)
        p.drawArc(rect, 90 * 16, int(-progress * 360 * 16))

    def _paint_empty(self, p: QPainter) -> None:
        t = theme()
        text = {CONVERT: _("No conversions for this file"), TOOLS: _("No tools for this file"),
                ACTIONS: _("No actions")}[self.mode]
        p.setFont(font(13, 600))
        p.setPen(color(t.text_dim))
        r = (self.ri + self.ro) / 2
        p.drawText(QRectF(self.c.x() - self.R, self.c.y() - r - 16, 2 * self.R, 32), Qt.AlignmentFlag.AlignCenter,
                   text)
        p.setFont(font(11, 500))
        p.drawText(QRectF(self.c.x() - self.R, self.c.y() + r - 16, 2 * self.R, 32), Qt.AlignmentFlag.AlignCenter,
                   _("Try another wheel below"))

    def _paint_center(self, p: QPainter) -> None:
        t = theme()
        c = self.c
        hole = self.hole
        grad = QRadialGradient(c, hole)
        grad.setColorAt(0.0, color(t.ring_edge))
        grad.setColorAt(1.0, color(t.ring_center))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grad)
        p.drawEllipse(c, hole, hole)
        inner = QPen(color("rgba(120,55,15,0.16)") if not t.dark else QColor(0, 0, 0, 110), 3)
        p.setPen(inner)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(c, hole - 1.5, hole - 1.5)
        p.setPen(QPen(color(t.rim), 1.2))
        p.drawArc(QRectF(c.x() - hole, c.y() - hole, 2 * hole, 2 * hole), 200 * 16, 140 * 16)
        # Pill
        w = self.pill_w.value
        hgt = 38 * self.R / 170
        rect = QRectF(c.x() - w / 2, c.y() - hgt / 2, w, hgt)
        hot_center = self.hover == -1
        p.setPen(QPen(QColor(120, 55, 15, 30), 1))
        p.setBrush(QColor(120, 55, 15, 25) if not t.dark else QColor(0, 0, 0, 90))
        p.drawRoundedRect(rect.translated(0, 2), hgt / 2, hgt / 2)
        pill = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        pill.setColorAt(0, color(t.seg_top))
        pill.setColorAt(1, color(t.seg_bottom))
        p.setBrush(pill)
        p.setPen(QPen(color(t.rim), 1.2))
        p.drawRoundedRect(rect, hgt / 2, hgt / 2)
        tt = clamp(self.label_t.value)
        f = font(15 * self.R / 170, 650, 0.3)
        p.setFont(f)
        txt = color(t.danger) if hot_center else color(t.text)
        if self.prev_label and tt < 1:
            col = QColor(color(t.text))
            col.setAlphaF(1 - tt)
            p.setPen(col)
            p.drawText(rect.translated(0, -8 * tt), Qt.AlignmentFlag.AlignCenter, self.prev_label)
        txt.setAlphaF(tt)
        p.setPen(txt)
        p.drawText(rect.translated(0, 8 * (1 - tt)), Qt.AlignmentFlag.AlignCenter, self.label)
        pages = self.page_count()
        if pages > 1:
            y = rect.bottom() + 11
            for i in range(pages):
                x = c.x() + (i - (pages - 1) / 2) * 11
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(color(t.accent) if i == self.page else color(t.text_dim, 0.35))
                p.drawEllipse(QPointF(x, y), 3, 3)

    def _paint_bar(self, p: QPainter) -> None:
        b = clamp(self.bar_s.value)
        if b <= 0.01:
            return
        t = theme()
        p.save()
        p.setOpacity(b)
        p.translate(0, (1 - b) * -14)
        bar = self.bar_rect()
        p.setPen(QPen(color(t.rim), 1.2))
        p.setBrush(color(t.ring_center) if t.dark else color("rgba(255,244,232,0.94)"))
        p.drawRoundedRect(bar, bar.height() / 2, bar.height() / 2)
        chips = self.chip_rects()
        pos = self.mode_pos.value
        w = chips[0].width()
        sel = QRectF(chips[0].left() + pos * w, chips[0].top(), w, chips[0].height())
        grad = QLinearGradient(sel.topLeft(), sel.bottomLeft())
        grad.setColorAt(0, color(t.accent_hi))
        grad.setColorAt(1, color(t.accent_lo))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grad)
        p.drawRoundedRect(sel, sel.height() / 2, sel.height() / 2)
        s = settings()
        keys = {CONVERT: s.get("key_convert"), TOOLS: s.get("key_tools"), ACTIONS: s.get("key_actions")}
        for i, (mode, rect) in enumerate(zip(MODES, chips)):
            weight = clamp(1 - abs(pos - i))
            col = mix(color(t.text), color(t.on_accent), weight)
            hovered = self.hover_mode == mode
            label = mode_label(mode)
            key = key_label(keys[mode])
            f = font(12, 650)
            kf = font(9.5, 700)
            fm, kfm = QFontMetricsF(f), QFontMetricsF(kf)
            kw = kfm.horizontalAdvance(key) + 9
            total = 15 + 5 + fm.horizontalAdvance(label) + 6 + kw
            x = rect.center().x() - total / 2
            cy = rect.center().y()
            icons.paint(p, MODE_ICONS[mode], QRectF(x, cy - 7.5, 15, 15), col, stroke=2.1)
            x += 20
            p.setFont(f)
            p.setPen(col)
            p.drawText(QRectF(x, rect.top(), fm.horizontalAdvance(label) + 2, rect.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
            x += fm.horizontalAdvance(label) + 6
            krect = QRectF(x, cy - 8, kw, 16)
            kc = QColor(col)
            kc.setAlphaF(0.18 + 0.1 * weight)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(kc)
            p.drawRoundedRect(krect, 5, 5)
            p.setFont(kf)
            p.setPen(col)
            p.drawText(krect, Qt.AlignmentFlag.AlignCenter, key)
            if hovered and self.dwell_target and self.dwell_target[0] == "mode" and self.dwell_target[1] == mode:
                prog = self.dwell.value
                p.setPen(QPen(color(t.accent), 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                y = rect.bottom() + 3
                p.drawLine(QPointF(rect.left() + 12, y), QPointF(rect.left() + 12 + (rect.width() - 24) * prog, y))
        p.restore()

    # ------------------------------------------------------------------ testing helpers
    def render_preview(self, hover: int | None = None) -> QImage:
        """Render the settled wheel into an image (used by tests and screenshots)."""
        for seg in self.segments:
            seg.appear.snap(1.0)
            seg.hot.snap(1.0 if seg.index == hover else 0.0)
        self.outgoing = []
        self.open_s.snap(1.0)
        self.bar_s.snap(1.0)
        self.label_t.snap(1.0)
        if hover is not None and 0 <= hover < len(self.segments):
            self.hover = hover
            self.label = self.segments[hover].label.upper()
            self.pill_w.snap(self._pill_width(self.label))
        img = QImage(self.size() * 2, QImage.Format.Format_ARGB32_Premultiplied)
        img.setDevicePixelRatio(2)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.paint_wheel(p)
        p.end()
        return img

