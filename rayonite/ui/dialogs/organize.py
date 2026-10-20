"""Reorder, rotate, delete and extract PDF pages with an animated thumbnail grid."""

from __future__ import annotations

import math
from collections import deque
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import QScrollArea, QWidget

from rayonite.engine import pdf
from rayonite.i18n import _
from rayonite.ui import icons
from rayonite.ui.anim import Animator, clamp
from rayonite.ui.dialogs.base import ToolDialog
from rayonite.ui.theme import color, font, theme
from rayonite.ui.widgets import Button, IconButton, label, row
from rayonite.ui.workers import run_async

TILE_W, TILE_H, GAP, PAD = 132, 176, 18, 16
THUMB_H = 150
THUMB_W = 220


class Tile:
    def __init__(self, animator: Animator, index: int):
        self.index = index
        self.rotate = 0
        self.thumb: QImage | None = None
        self.x = animator.spring(0, 320, 0.82)
        self.y = animator.spring(0, 320, 0.82)
        self.appear = animator.spring(0, 260, 0.8)
        self.hover = animator.spring(0, 420, 1.0)
        self.sel = animator.spring(0, 420, 0.8)
        self.rot = animator.spring(0, 260, 0.75)
        self.fade = animator.spring(0, 200, 1.0)
        self.selected = False
        self.removed = False
        self.placed = False


class PageGrid(QWidget):
    def __init__(self, dialog: "OrganizeDialog", count: int):
        super().__init__()
        self.dialog = dialog
        self.anim = Animator(self)
        self.anim.frame.connect(self._frame)
        self.tiles = [Tile(self.anim, i) for i in range(count)]
        self.order: list[Tile] = list(self.tiles)
        self.hovered: Tile | None = None
        self.drag_tile: Tile | None = None
        self.drag_offset = QPointF()
        self.press_pos: QPointF | None = None
        self.drag_candidate: Tile | None = None
        self.anchor: Tile | None = None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        for i, tile in enumerate(self.tiles):
            tile.appear.snap(0)
            tile.appear.set(1)
            tile.appear.velocity = -i * 0.05

    def columns(self) -> int:
        return max(1, (self.width() - 2 * PAD + GAP) // (TILE_W + GAP))

    def slot_pos(self, i: int) -> QPointF:
        cols = self.columns()
        used = cols * TILE_W + (cols - 1) * GAP
        left = (self.width() - used) / 2
        return QPointF(left + (i % cols) * (TILE_W + GAP), PAD + (i // cols) * (TILE_H + GAP))

    def relayout(self, snap: bool = False) -> None:
        live = [t for t in self.order if not t.removed]
        for i, tile in enumerate(live):
            if tile is self.drag_tile:
                continue
            pos = self.slot_pos(i)
            if snap or not tile.placed:
                tile.x.snap(pos.x())
                tile.y.snap(pos.y() + (12 if not tile.placed else 0))
                tile.placed = True
            tile.x.set(pos.x())
            tile.y.set(pos.y())
        rows = math.ceil(len(live) / self.columns()) if live else 1
        self.setMinimumHeight(int(2 * PAD + rows * TILE_H + (rows - 1) * GAP))
        self.anim.start()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.relayout()

    def _frame(self) -> None:
        self.order = [t for t in self.order if not (t.removed and t.appear.value < 0.02 and not t.appear.moving)]
        self.update()

    def live(self) -> list[Tile]:
        return [t for t in self.order if not t.removed]

    # -- hit testing -----------------------------------------------------------
    def tile_rect(self, tile: Tile) -> QRectF:
        return QRectF(tile.x.value, tile.y.value, TILE_W, TILE_H)

    def tile_at(self, pos: QPointF) -> Tile | None:
        for tile in reversed(self.live()):
            if self.tile_rect(tile).contains(pos):
                return tile
        return None

    def _button_rects(self, tile: Tile) -> tuple[QRectF, QRectF]:
        r = self.tile_rect(tile)
        return QRectF(r.right() - 34, r.top() + 6, 28, 28), QRectF(r.left() + 6, r.top() + 6, 28, 28)

    # -- actions -----------------------------------------------------------------
    def rotate(self, tiles: list[Tile], delta: int) -> None:
        for tile in tiles:
            tile.rotate = (tile.rotate + delta) % 360
            tile.rot.set(tile.rot.target + delta)
        self.anim.start()
        self.dialog.refresh()

    def remove(self, tiles: list[Tile]) -> None:
        for tile in tiles:
            tile.removed = True
            tile.selected = False
            tile.appear.stiffness = 420
            tile.appear.set(0)
        self.relayout()
        self.dialog.refresh()

    def select_all(self) -> None:
        for tile in self.live():
            tile.selected = True
            tile.sel.set(1)
        self.anim.start()
        self.dialog.refresh()

    def selected(self) -> list[Tile]:
        return [t for t in self.live() if t.selected]

    # -- mouse -------------------------------------------------------------------
    def mousePressEvent(self, event) -> None:
        self.setFocus()
        pos = event.position()
        tile = self.tile_at(pos)
        if tile is None:
            for t in self.live():
                t.selected = False
                t.sel.set(0)
            self.anim.start()
            self.dialog.refresh()
            return
        rot_rect, del_rect = self._button_rects(tile)
        if tile.hover.value > 0.5 and rot_rect.contains(pos):
            self.rotate([tile], 90)
            return
        if tile.hover.value > 0.5 and del_rect.contains(pos):
            self.remove([tile])
            return
        mods = event.modifiers()
        live = self.live()
        if mods & Qt.KeyboardModifier.ShiftModifier and self.anchor in live:
            a, b = sorted((live.index(self.anchor), live.index(tile)))
            for i, t in enumerate(live):
                t.selected = a <= i <= b
        elif mods & Qt.KeyboardModifier.ControlModifier:
            tile.selected = not tile.selected
            self.anchor = tile
        else:
            if not tile.selected:
                for t in live:
                    t.selected = t is tile
            self.anchor = tile
        for t in live:
            t.sel.set(1 if t.selected else 0)
        self.press_pos = pos
        self.drag_offset = pos - QPointF(tile.x.value, tile.y.value)
        self.drag_candidate = tile
        self.anim.start()
        self.dialog.refresh()

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        if self.press_pos is not None and self.drag_tile is None:
            if (pos - self.press_pos).manhattanLength() > 6:
                self.drag_tile = self.drag_candidate
        if self.drag_tile is not None:
            tile = self.drag_tile
            tile.x.snap(pos.x() - self.drag_offset.x())
            tile.y.snap(pos.y() - self.drag_offset.y())
            live = self.live()
            target = self._slot_at(pos)
            current = live.index(tile)
            if target != current:
                self.order.remove(tile)
                live.remove(tile)
                anchor = live[target] if target < len(live) else None
                if anchor is None:
                    self.order.append(tile)
                else:
                    self.order.insert(self.order.index(anchor), tile)
                self.relayout()
            self.update()
            return
        tile = self.tile_at(pos)
        if tile is not self.hovered:
            if self.hovered:
                self.hovered.hover.set(0)
            self.hovered = tile
            if tile:
                tile.hover.set(1)
            self.anim.start()

    def _slot_at(self, pos: QPointF) -> int:
        live = self.live()
        best, best_d = 0, float("inf")
        for i in range(len(live)):
            c = self.slot_pos(i) + QPointF(TILE_W / 2, TILE_H / 2)
            d = (c - pos).manhattanLength()
            if d < best_d:
                best, best_d = i, d
        return best

    def mouseReleaseEvent(self, event) -> None:
        if self.drag_tile is not None:
            self.drag_tile = None
            self.relayout()
            self.dialog.refresh()
        self.press_pos = None

    def leaveEvent(self, event) -> None:
        if self.hovered:
            self.hovered.hover.set(0)
            self.hovered = None
            self.anim.start()

    def keyPressEvent(self, event) -> None:
        key = event.key()
        if key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.remove(self.selected())
        elif key == Qt.Key.Key_R:
            self.rotate(self.selected(), -90 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 90)
        elif key == Qt.Key.Key_A and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.select_all()
        else:
            super().keyPressEvent(event)

    # -- painting ----------------------------------------------------------------
    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        tiles = [t for t in self.order if t is not self.drag_tile]
        if self.drag_tile:
            tiles.append(self.drag_tile)
        number = {id(t): i + 1 for i, t in enumerate(self.live())}
        # Only tiles near the exposed area: a long PDF has hundreds (the margin covers a page mid-rotation).
        area = QRectF(event.rect()).adjusted(-TILE_W / 2, -TILE_H / 2, TILE_W / 2, TILE_H / 2)
        for tile in tiles:
            if area.intersects(self.tile_rect(tile)):
                self._paint_tile(p, tile, number.get(id(tile), 0))

    def _paint_tile(self, p: QPainter, tile: Tile, number: int) -> None:
        t = theme()
        a = clamp(tile.appear.value)
        if a <= 0.01:
            return
        rect = self.tile_rect(tile)
        dragging = tile is self.drag_tile
        p.save()
        p.setOpacity(a)
        scale = (0.85 + 0.15 * a) * (1.04 if dragging else 1.0)
        p.translate(rect.center())
        p.scale(scale, scale)
        p.translate(-rect.center())
        h = clamp(tile.hover.value)
        s = clamp(tile.sel.value)
        card = QRectF(rect.left(), rect.top(), TILE_W, THUMB_H + 8)
        if s > 0.01 or h > 0.01:
            bg = QColor(255, 255, 255, int(70 * max(h, s))) if not t.dark else QColor(255, 255, 255, int(20 * max(h, s)))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(card.adjusted(-4, -4, 4, 4), 12, 12)
        page_area = card.adjusted(10, 8, -10, -8)
        thumb = tile.thumb
        p.save()
        p.translate(page_area.center())
        p.rotate(tile.rot.value)
        if thumb is not None and not thumb.isNull():
            rotated = int(round(tile.rot.value / 90)) % 2 == 1
            bw, bh = (page_area.height(), page_area.width()) if rotated else (page_area.width(), page_area.height())
            sc = min(bw / thumb.width(), bh / thumb.height())
            w, hh = thumb.width() * sc, thumb.height() * sc
            img_rect = QRectF(-w / 2, -hh / 2, w, hh)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 40 if not dragging else 70))
            p.drawRoundedRect(img_rect.translated(0, 3 if not dragging else 7), 4, 4)
            p.setOpacity(p.opacity() * (0.4 + 0.6 * clamp(tile.fade.value)))
            p.drawImage(img_rect, thumb)
        else:
            w, hh = page_area.width() * 0.72, page_area.height()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 150))
            p.drawRoundedRect(QRectF(-w / 2, -hh / 2, w, hh), 4, 4)
        p.restore()
        if s > 0.01:
            p.setPen(QPen(color(t.accent), 2.5 * s))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(card.adjusted(-4, -4, 4, 4), 12, 12)
        # page number badge
        p.setFont(font(11.5, 700))
        badge = QRectF(rect.center().x() - 18, rect.bottom() - 18, 36, 18)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color(t.accent) if s > 0.5 else QColor(255, 255, 255, 140))
        p.drawRoundedRect(badge, 9, 9)
        p.setPen(QColor("#FFFFFF") if s > 0.5 else color(t.text))
        p.drawText(badge, Qt.AlignmentFlag.AlignCenter, str(number))
        if h > 0.05 and not dragging:
            rot_rect, del_rect = self._button_rects(tile)
            for r, name in ((rot_rect, "rotate"), (del_rect, "trash")):
                p.setOpacity(a * h)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(255, 255, 255, 230))
                p.drawEllipse(r)
                icons.paint(p, name, r.adjusted(7, 7, -7, -7), color(t.danger) if name == "trash" else color(t.text),
                            stroke=2.2)
        p.restore()


class ThumbLoader:
    """Renders page thumbnails off the GUI thread, only for the pages in view: a long PDF has hundreds, and
    rendering them all would hold the GIL against the GUI for seconds.

    Plain Python state, so a render still running after the dialog is gone can see `stop`.
    """

    def __init__(self, path: Path):
        self.path = path
        self.ready: deque[tuple[int, QImage]] = deque()
        self.requested: set[int] = set()
        self.busy = False
        self.stop = False

    def request(self, indices: list[int]) -> None:
        todo = [i for i in indices if i not in self.requested]
        if self.busy or not todo:
            return
        self.requested.update(todo)
        self.busy = True
        run_async(lambda: self._render(todo))

    def _render(self, indices: list[int]) -> None:
        import pymupdf

        try:
            doc = pdf.open_pdf(self.path)  # once: reopening it for every page costs more than the render
            try:
                for index in indices:
                    if self.stop:
                        break
                    try:
                        page = doc[index]
                        zoom = THUMB_W / max(1.0, page.rect.width)
                        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
                    except Exception:
                        continue  # a broken page keeps its placeholder
                    self.ready.append((index, QImage(pix.samples, pix.width, pix.height, pix.stride,
                                                     QImage.Format.Format_RGB888).copy()))
            finally:
                doc.close()
        finally:
            self.busy = False


class OrganizeDialog(ToolDialog):
    def __init__(self, controller, op, files: list[Path]):
        super().__init__(controller, op, files, _("Organize pages"), 820, 700)
        self.count = pdf.page_count(files[0])
        self.info = label("", 12.5, 550, dim=True)
        rot_l = IconButton("rotate_left", 34, tooltip=_("Rotate left") + " (Shift+R)")
        rot_r = IconButton("rotate", 34, tooltip=_("Rotate right") + " (R)")
        delete = IconButton("trash", 34, tooltip=_("Delete") + " (Del)")
        select_all = Button(_("Select all"), "secondary")
        self.body_layout.addWidget(row(self.info, None, select_all, rot_l, rot_r, delete, spacing=6))
        self.grid = PageGrid(self, self.count)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(self.grid)
        self.body_layout.addWidget(scroll, 1)
        rot_l.clicked.connect(lambda: self.grid.rotate(self.grid.selected(), -90))
        rot_r.clicked.connect(lambda: self.grid.rotate(self.grid.selected(), 90))
        delete.clicked.connect(lambda: self.grid.remove(self.grid.selected()))
        select_all.clicked.connect(self.grid.select_all)
        self.extract_btn = Button(_("Extract selected"), "secondary")
        self.extract_btn.clicked.connect(self._extract)
        self.standard_footer(_("Save"), extra_left=[self.extract_btn])
        self.grid.relayout(snap=True)
        self.refresh()
        self._load_thumbs()

    def _load_thumbs(self) -> None:
        self.thumbs = ThumbLoader(self.file)
        self.thumb_timer = QTimer(self)
        self.thumb_timer.setInterval(60)
        self.thumb_timer.timeout.connect(self._take_thumbs)
        self.thumb_timer.start()

    def _take_thumbs(self) -> None:
        grid = self.grid
        if self.thumbs.ready:
            while self.thumbs.ready:
                index, img = self.thumbs.ready.popleft()
                tile = grid.tiles[index]
                tile.thumb = img
                tile.fade.snap(0)
                tile.fade.set(1)
            grid.anim.start()
        # The visible pages and a row beyond, top first.
        near = QRectF(grid.visibleRegion().boundingRect()).adjusted(0, -TILE_H, 0, TILE_H)
        self.thumbs.request([t.index for t in grid.live() if t.thumb is None and near.intersects(grid.tile_rect(t))])

    def closeEvent(self, event) -> None:
        self.thumbs.stop = True
        self.thumb_timer.stop()
        super().closeEvent(event)

    def refresh(self) -> None:
        live = self.grid.live()
        sel = self.grid.selected()
        text = _("{n} pages").format(n=len(live))
        if sel:
            text += " · " + _("{n} selected").format(n=len(sel))
        self.info.setText(text)
        self.extract_btn.setEnabled(bool(sel))
        if self.primary:
            self.primary.setEnabled(bool(live))

    def _extract(self) -> None:
        sel = self.grid.selected()
        if not sel or self._closing:
            return
        self.accepted.emit({"pages": [{"index": t.index, "rotate": t.rotate} for t in sel], "extract": True})
        self.close_animated()

    def params(self) -> dict | None:
        live = self.grid.live()
        if not live:
            return None
        return {"pages": [{"index": t.index, "rotate": t.rotate} for t in live]}

