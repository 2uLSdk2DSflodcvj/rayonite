"""The Rayonite icon (a radiant crystal on a sunset disc), drawn in code."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QLinearGradient, QPainter, QPainterPath, QPixmap, QRadialGradient


def render(size: int = 256, accent: str = "#F2603A", monochrome: bool = False) -> QImage:
    img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    s = size / 256.0
    c = QPointF(size / 2, size / 2)
    detailed = size >= 32  # tiny tray sizes keep only the crystal and the long rays
    if monochrome:
        white = QColor(255, 255, 255)
        _rays(p, c, s, white, white, detailed)
        _crystal(p, c, s, (white, white, white, white))
        p.end()
        return img
    # soft shadow
    for i, alpha in enumerate((28, 18, 10)):
        p.setBrush(QColor(60, 20, 60, alpha))
        p.drawEllipse(c + QPointF(0, 6 * s), (114 + i * 4) * s, (114 + i * 4) * s)
    # sunset disc: amber at the top, through the accent, to violet at the bottom
    body = QLinearGradient(QPointF(0, c.y() - 116 * s), QPointF(0, c.y() + 116 * s))
    body.setColorAt(0.0, QColor("#FFC24B"))
    body.setColorAt(0.5, QColor(accent))
    body.setColorAt(1.0, QColor("#7B3FD1"))
    p.setBrush(body)
    p.drawEllipse(c, 116 * s, 116 * s)
    # glow behind the crystal
    glow = QRadialGradient(c, 96 * s)
    glow.setColorAt(0.0, QColor(255, 244, 214, 200))
    glow.setColorAt(1.0, QColor(255, 244, 214, 0))
    p.setBrush(glow)
    p.drawEllipse(c, 96 * s, 96 * s)
    _rays(p, c, s, QColor(255, 250, 238, 235), QColor(255, 250, 238, 40), detailed)
    _crystal(p, c, s, (QColor("#FFFFFF"), QColor("#FFE9D2"), QColor("#FFC9A8"), QColor("#F49A86")))
    # gloss
    gloss = QLinearGradient(QPointF(0, c.y() - 116 * s), QPointF(0, c.y()))
    gloss.setColorAt(0, QColor(255, 255, 255, 70))
    gloss.setColorAt(1, QColor(255, 255, 255, 0))
    path = QPainterPath()
    path.addEllipse(QRectF(c.x() - 100 * s, c.y() - 112 * s, 200 * s, 130 * s))
    p.fillPath(path, gloss)
    p.end()
    return img


def _rays(p: QPainter, c: QPointF, s: float, inner: QColor, outer: QColor, detailed: bool) -> None:
    """Thin tapered rays around the crystal: long ones on the diagonals and sides, short ones between."""
    for i in range(16):
        long = i % 2 == 0
        if not long and not detailed:
            continue
        angle = -math.pi / 2 + i * math.pi / 8
        if i % 8 == 0:  # straight up and down are hidden by the crystal's points
            continue
        r0, r1 = 40 * s, (104 if long else 78) * s
        half = (7 if long else 4.5) * s
        ux, uy = math.cos(angle), math.sin(angle)
        nx, ny = -uy, ux
        base = QPointF(c.x() + ux * r0, c.y() + uy * r0)
        tip = QPointF(c.x() + ux * r1, c.y() + uy * r1)
        ray = QPainterPath()
        ray.moveTo(base + QPointF(nx * half, ny * half))
        ray.lineTo(tip)
        ray.lineTo(base - QPointF(nx * half, ny * half))
        ray.closeSubpath()
        grad = QLinearGradient(base, tip)
        grad.setColorAt(0, inner)
        grad.setColorAt(1, outer)
        p.fillPath(ray, grad)


def _crystal(p: QPainter, c: QPointF, s: float, shades: tuple[QColor, QColor, QColor, QColor]) -> None:
    """A tall faceted crystal: four facets around a central ridge, lit from the top left."""
    top = QPointF(c.x(), c.y() - 92 * s)
    bottom = QPointF(c.x(), c.y() + 92 * s)
    left = QPointF(c.x() - 40 * s, c.y() - 6 * s)
    right = QPointF(c.x() + 40 * s, c.y() - 6 * s)
    ridge = QPointF(c.x() + 4 * s, c.y() - 6 * s)
    facets = ((top, left, ridge), (top, ridge, right), (left, bottom, ridge), (ridge, bottom, right))
    for shade, (a, b, d) in zip(shades, facets):
        path = QPainterPath()
        path.moveTo(a)
        path.lineTo(b)
        path.lineTo(d)
        path.closeSubpath()
        p.fillPath(path, shade)


def icon() -> QIcon:
    ic = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        ic.addPixmap(QPixmap.fromImage(render(size)))
    return ic


def tray_icon() -> QIcon:
    return icon()
