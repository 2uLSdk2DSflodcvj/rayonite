"""True PDF redaction: draw boxes on pages and/or redact every occurrence of words."""

from __future__ import annotations

from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import QLineEdit

from rayonite.engine import pdf
from rayonite.i18n import _
from rayonite.ui import icons
from rayonite.ui.dialogs.base import ImageCanvas, ToolDialog, paint_panel
from rayonite.ui.theme import color, font, theme
from rayonite.ui.widgets import Button, IconButton, label, row
from rayonite.ui.workers import run_async

CACHED_PAGES = 5  # full-size page renders kept around (about 5 MB each)


class RedactCanvas(ImageCanvas):
    def __init__(self, dialog: "PdfRedactDialog"):
        super().__init__(QImage(), padding=14, radius=14)
        self.dialog = dialog
        self.drawing: list[float] | None = None
        self.origin = QPointF()
        self.hover_box = -1
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMinimumSize(520, 400)

    def boxes(self) -> list[list[float]]:
        return self.dialog.boxes.setdefault(self.dialog.page, [])

    def _box_at(self, pos: QPointF) -> int:
        r = self.image_rect()
        for i, (x, y, w, h) in enumerate(self.boxes()):
            if QRectF(r.left() + x * r.width(), r.top() + y * r.height(), w * r.width(), h * r.height()).contains(pos):
                return i
        return -1

    def mousePressEvent(self, event) -> None:
        idx = self._box_at(event.position())
        if idx >= 0:
            del self.boxes()[idx]
            self.hover_box = -1
            self.dialog.refresh()
            self.update()
            return
        if not self.image_rect().contains(event.position()):
            return
        n = self.to_norm(event.position())
        self.origin = n
        self.drawing = [n.x(), n.y(), 0, 0]

    def mouseMoveEvent(self, event) -> None:
        if self.drawing is None:
            idx = self._box_at(event.position())
            if idx != self.hover_box:
                self.hover_box = idx
                self.setCursor(Qt.CursorShape.PointingHandCursor if idx >= 0 else Qt.CursorShape.CrossCursor)
                self.update()
            return
        n = self.to_norm(event.position())
        x0, y0 = self.origin.x(), self.origin.y()
        x1, y1 = max(0.0, min(1.0, n.x())), max(0.0, min(1.0, n.y()))
        self.drawing = [min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0)]
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        box, self.drawing = self.drawing, None
        if box and box[2] > 0.003 and box[3] > 0.003:
            self.boxes().append(box)
            self.dialog.refresh()
        self.update()

    def paintEvent(self, event) -> None:
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        paint_panel(p, QRectF(self.rect()), 14)
        if self.image.isNull():
            p.setPen(color(t.text_dim))
            p.setFont(font(13, 550))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, _("Loading page…"))
            return
        r = self.image_rect()
        p.fillRect(r.translated(0, 3), QColor(0, 0, 0, 30))
        p.drawImage(r, self.image)

        def to_rect(b):
            return QRectF(r.left() + b[0] * r.width(), r.top() + b[1] * r.height(), b[2] * r.width(),
                          b[3] * r.height())

        for hit in self.dialog.matches.get(self.dialog.page, []):
            p.setPen(QPen(color(t.accent), 1.5))
            p.setBrush(QColor(0, 0, 0, 200))
            p.drawRect(to_rect(hit))
        for i, box in enumerate(self.boxes()):
            rect = to_rect(box)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 225))
            p.drawRect(rect)
            if i == self.hover_box:
                p.setBrush(QColor(255, 255, 255, 40))
                p.drawRect(rect)
                s = min(18.0, rect.height() - 4, rect.width() - 4)
                if s > 6:
                    icons.paint(p, "close", QRectF(rect.center().x() - s / 2, rect.center().y() - s / 2, s, s),
                                QColor("#FFFFFF"), stroke=2.5)
        if self.drawing:
            p.setPen(QPen(color(t.accent), 1.5, Qt.PenStyle.DashLine))
            p.setBrush(QColor(0, 0, 0, 150))
            p.drawRect(to_rect(self.drawing))


class PdfRedactDialog(ToolDialog):
    def __init__(self, controller, op, files: list[Path]):
        super().__init__(controller, op, files, _("Redact PDF"), 720, 820)
        self.count = pdf.page_count(files[0])
        self.page = 0
        self.boxes: dict[int, list[list[float]]] = {}
        self.terms: list[str] = []
        self.matches: dict[int, list[list[float]]] = {}
        self.cache: OrderedDict[int, QImage] = OrderedDict()
        self.search = QLineEdit()
        self.search.setPlaceholderText(_("Redact every occurrence of… (name, email, number)"))
        self.search.returnPressed.connect(self._add_term)
        add = Button(_("Add"), "secondary", "plus")
        add.clicked.connect(self._add_term)
        self.body_layout.addWidget(row(self.search, add, stretch_last=False))
        self.terms_label = label("", 12, 550, dim=True, wrap=True)
        self.body_layout.addWidget(self.terms_label)
        self.canvas = RedactCanvas(self)
        self.body_layout.addWidget(self.canvas, 1)
        self.prev_btn = IconButton("chevron_left", 32, round=True)
        self.next_btn = IconButton("chevron_right", 32, round=True)
        self.page_label = label("", 13, 650)
        self.prev_btn.clicked.connect(lambda: self.show_page(self.page - 1))
        self.next_btn.clicked.connect(lambda: self.show_page(self.page + 1))
        hint = label(_("Drag to cover an area · click a box to remove it"), 11.5, 500, dim=True)
        self.body_layout.addWidget(row(self.prev_btn, self.page_label, self.next_btn, None, hint, spacing=8))
        self.primary = Button(_("Redact permanently"), "danger", "eye_off")
        self.primary.clicked.connect(self.on_accept)
        self.set_footer([label(_("Covered content is removed from the file, not just hidden."), 11.5, 550,
                               dim=True)], [self.primary])
        self.show_page(0)
        self.refresh()

    def show_page(self, index: int) -> None:
        if not 0 <= index < self.count:
            return
        self.page = index
        self.page_label.setText(_("Page {a} of {b}").format(a=index + 1, b=self.count))
        self.prev_btn.setEnabled(index > 0)
        self.next_btn.setEnabled(index < self.count - 1)
        if index in self.cache:
            self.cache.move_to_end(index)
            self.canvas.set_image(self.cache[index])
        else:
            self.canvas.set_image(QImage())
            path = self.file

            def done(img, i=index):
                self.cache[i] = img
                while len(self.cache) > CACHED_PAGES:
                    self.cache.popitem(last=False)
                if self.page == i:
                    self.canvas.set_image(img)
            run_async(lambda: pdf.render_page(path, index, 1100), done)

    def _add_term(self) -> None:
        term = self.search.text().strip()
        if not term or term in self.terms:
            return
        self.terms.append(term)
        self.search.clear()
        path = self.file
        terms = list(self.terms)
        run_async(lambda: find_matches(path, terms), self._matches_found)

    def _matches_found(self, matches) -> None:
        self.matches = matches
        self.refresh()
        self.canvas.update()

    def refresh(self) -> None:
        total_boxes = sum(len(v) for v in self.boxes.values())
        total_hits = sum(len(v) for v in self.matches.values())
        parts = []
        if self.terms:
            parts.append(_("Words: {terms} ({n} matches)").format(terms=", ".join(f"“{t}”" for t in self.terms),
                                                                  n=total_hits))
        if total_boxes:
            parts.append(_("{n} areas drawn").format(n=total_boxes))
        self.terms_label.setText(" · ".join(parts) if parts else _("Nothing selected yet."))
        self.primary.setEnabled(bool(total_boxes or self.terms))

    def params(self) -> dict | None:
        if not self.terms and not any(self.boxes.values()):
            return None
        return {"boxes": {str(k): v for k, v in self.boxes.items() if v}, "terms": list(self.terms)}


def find_matches(path: Path, terms: list[str]) -> dict[int, list[list[float]]]:
    doc = pdf.open_pdf(path)
    found: dict[int, list[list[float]]] = {}
    for i, page in enumerate(doc):
        w, h = page.rect.width, page.rect.height
        for term in terms:
            for hit in page.search_for(term):
                r = hit * page.rotation_matrix
                found.setdefault(i, []).append([r.x0 / w, r.y0 / h, r.width / w, r.height / h])
    doc.close()
    return found
