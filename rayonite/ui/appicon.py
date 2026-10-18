"""The Rayonite icon (a glossy tangerine wheel), drawn in code."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QLinearGradient, QPainter, QPainterPath, QPixmap, QRadialGradient


def render(size: int = 256, accent: str = "#FF6A1F", monochrome: bool = False) -> QImage:
    img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = size / 256.0
    c = QPointF(size / 2, size / 2)
    if monochrome:
        _wheel(p, c, 112 * s, 44 * s, QColor(255, 255, 255), QColor(255, 255, 255), s)
        p.end()
        return img
    # soft shadow
    for i, alpha in enumerate((28, 18, 10)):
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(120, 40, 0, alpha))
        p.drawEllipse(c + QPointF(0, 6 * s), (114 + i * 4) * s, (114 + i * 4) * s)
    body = QRadialGradient(c + QPointF(-30 * s, -40 * s), 170 * s)
    body.setColorAt(0.0, QColor("#FFC15A"))
    body.setColorAt(0.55, QColor(accent))
    body.setColorAt(1.0, QColor("#E2410C"))
    p.setBrush(body)
    p.drawEllipse(c, 116 * s, 116 * s)
    _wheel(p, c, 92 * s, 36 * s, QColor(255, 246, 236, 245), QColor(255, 226, 200, 235), s)
    # centre jewel
    jewel = QRadialGradient(c + QPointF(-6 * s, -8 * s), 30 * s)
    jewel.setColorAt(0, QColor("#FFE3B8"))
    jewel.setColorAt(1, QColor("#FF8A3D"))
    p.setBrush(jewel)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(c, 24 * s, 24 * s)
    # gloss
    gloss = QLinearGradient(QPointF(0, c.y() - 116 * s), QPointF(0, c.y()))
    gloss.setColorAt(0, QColor(255, 255, 255, 110))
    gloss.setColorAt(1, QColor(255, 255, 255, 0))
    path = QPainterPath()
    path.addEllipse(QRectF(c.x() - 100 * s, c.y() - 112 * s, 200 * s, 130 * s))
    p.fillPath(path, gloss)
    # leaf
    leaf = QPainterPath()
    lx, ly = c.x() + 54 * s, c.y() - 104 * s
    leaf.moveTo(lx, ly + 20 * s)
    leaf.cubicTo(lx + 8 * s, ly - 10 * s, lx + 40 * s, ly - 18 * s, lx + 58 * s, ly - 8 * s)
    leaf.cubicTo(lx + 44 * s, ly + 14 * s, lx + 18 * s, ly + 26 * s, lx, ly + 20 * s)
    lg = QLinearGradient(QPointF(lx, ly), QPointF(lx + 58 * s, ly))
    lg.setColorAt(0, QColor("#4CAF50"))
    lg.setColorAt(1, QColor("#8BD45E"))
    p.fillPath(leaf, lg)
    p.end()
    return img


def _wheel(p: QPainter, c: QPointF, ro: float, ri: float, top: QColor, bottom: QColor, s: float) -> None:
    from rayonite.ui.wheel import sector_path

    grad = QLinearGradient(QPointF(0, c.y() - ro), QPointF(0, c.y() + ro))
    grad.setColorAt(0, top)
    grad.setColorAt(1, bottom)
    step = 2 * math.pi / 8
    for i in range(8):
        mid = -math.pi / 2 + i * step
        path = sector_path(c.x(), c.y(), ri, ro, mid - step / 2, mid + step / 2, 9 * s, 12 * s, 6 * s)
        p.fillPath(path, grad)


def icon() -> QIcon:
    ic = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        ic.addPixmap(QPixmap.fromImage(render(size)))
    return ic


def tray_icon() -> QIcon:
    return icon()
