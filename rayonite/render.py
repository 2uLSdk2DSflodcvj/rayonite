"""Qt-based renderers shared by the live previews and the final exports.

Only QtGui is used here (no widgets), so these functions are safe to call from
worker threads.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (QBrush, QColor, QFont, QImage, QImageReader, QLinearGradient, QPainter, QPainterPath,
                           QPainterPathStroker, QPen, QPolygonF, QRadialGradient)

# ---------------------------------------------------------------------------
# PIL <-> QImage
# ---------------------------------------------------------------------------


def pil_to_qimage(im) -> QImage:
    from rayonite.engine.images import _to_8bit

    im = _to_8bit(im)  # 16-bit and float data would clip to white
    if im.mode not in ("RGB", "RGBA"):
        im = im.convert("RGBA" if "A" in im.mode or im.mode == "P" else "RGB")
    if im.mode == "RGB":
        data = im.tobytes("raw", "RGB")
        img = QImage(data, im.width, im.height, im.width * 3, QImage.Format.Format_RGB888)
    else:
        data = im.tobytes("raw", "RGBA")
        img = QImage(data, im.width, im.height, im.width * 4, QImage.Format.Format_RGBA8888)
    return img.copy()


def qimage_to_pil(img: QImage, keep_alpha: bool | None = None):
    from PIL import Image

    if keep_alpha is None:
        keep_alpha = img.hasAlphaChannel()
    img = img.convertToFormat(QImage.Format.Format_RGBA8888)
    w, h = img.width(), img.height()
    buf = bytes(img.constBits())
    pil = Image.frombuffer("RGBA", (w, h), buf, "raw", "RGBA", img.bytesPerLine(), 1).copy()
    if not keep_alpha or pil.getchannel("A").getextrema()[0] == 255:
        pil = pil.convert("RGB")
    return pil


# ---------------------------------------------------------------------------
# Backgrounds
# ---------------------------------------------------------------------------

GRADIENTS: dict[str, dict] = {
    "sunset": {"base": ("#FF5E62", "#FF9A5A"), "angle": 35,
               "blobs": [("#FFD15C", 0.88, 0.05, 0.62), ("#8F7BFF", 0.95, 1.0, 0.6), ("#FF5FA8", 0.0, 0.35, 0.5)]},
    "cloud": {"base": ("#EEF4FF", "#FFFFFF"), "angle": 90,
              "blobs": [("#C9DCFF", 0.15, 0.85, 0.6), ("#FFE3F0", 0.85, 0.15, 0.55)]},
    "citrus": {"base": ("#FDE68A", "#A7F3D0"), "angle": 45,
               "blobs": [("#F9A8D4", 0.9, 0.85, 0.55), ("#93C5FD", 0.1, 0.95, 0.5), ("#FCD34D", 0.2, 0.05, 0.5)]},
    "blush": {"base": ("#FDE7F1", "#F1E8FF"), "angle": 60,
              "blobs": [("#FBCFE8", 0.1, 0.1, 0.6), ("#DDD6FE", 0.9, 0.9, 0.6)]},
    "lilac": {"base": ("#E9D5FF", "#FBCFE8"), "angle": 120,
              "blobs": [("#C4B5FD", 0.85, 0.2, 0.55), ("#F0ABFC", 0.15, 0.9, 0.55)]},
    "aurora": {"base": ("#141625", "#1E2235"), "angle": 90,
               "blobs": [("#F43F5E", 0.15, 0.25, 0.55), ("#22C55E", 0.85, 0.75, 0.5),
                         ("#F59E0B", 0.65, 0.05, 0.45), ("#3B82F6", 0.3, 0.95, 0.5)]},
    "ocean": {"base": ("#60A5FA", "#A78BFA"), "angle": 30,
              "blobs": [("#67E8F9", 0.05, 0.1, 0.55), ("#818CF8", 0.95, 0.95, 0.55)]},
    "lagoon": {"base": ("#22D3EE", "#3B82F6"), "angle": 70,
               "blobs": [("#A5F3FC", 0.15, 0.1, 0.5), ("#1D4ED8", 0.9, 0.95, 0.55)]},
    "frost": {"base": ("#F8FAFC", "#E0E7FF"), "angle": 90,
              "blobs": [("#FFFFFF", 0.2, 0.2, 0.6), ("#C7D2FE", 0.85, 0.9, 0.55)]},
}

SOLIDS = ["#FFFFFF", "#FACC15", "#84CC16", "#16A34A", "#0D9488", "#22D3EE", "#2563EB", "#1E293B", "#7C3AED"]


def paint_gradient(painter: QPainter, rect: QRectF, gradient_id: str) -> None:
    spec = GRADIENTS.get(gradient_id) or GRADIENTS["sunset"]
    angle = math.radians(spec.get("angle", 45))
    cx, cy = rect.center().x(), rect.center().y()
    half = max(rect.width(), rect.height()) / 2
    dx, dy = math.cos(angle) * half, math.sin(angle) * half
    lin = QLinearGradient(cx - dx, cy - dy, cx + dx, cy + dy)
    lin.setColorAt(0, QColor(spec["base"][0]))
    lin.setColorAt(1, QColor(spec["base"][1]))
    painter.fillRect(rect, lin)
    diag = math.hypot(rect.width(), rect.height())
    for color, fx, fy, fr in spec.get("blobs", []):
        center = QPointF(rect.left() + fx * rect.width(), rect.top() + fy * rect.height())
        radial = QRadialGradient(center, fr * diag)
        c = QColor(color)
        radial.setColorAt(0.0, c)
        c2 = QColor(c)
        c2.setAlphaF(0.45)
        radial.setColorAt(0.45, c2)
        c3 = QColor(c)
        c3.setAlpha(0)
        radial.setColorAt(1.0, c3)
        painter.fillRect(rect, radial)


def paint_background(painter: QPainter, rect: QRectF, spec: dict, image_cache: dict | None = None) -> None:
    kind = spec.get("type", "gradient")
    if kind == "gradient":
        paint_gradient(painter, rect, spec.get("id", "sunset"))
    elif kind == "solid":
        painter.fillRect(rect, QColor(spec.get("color", "#FFFFFF")))
    elif kind == "image":
        img = None
        if image_cache is not None:
            img = image_cache.get(spec.get("path"))
        if img is None:
            reader = QImageReader(spec.get("path", ""))
            reader.setAutoTransform(True)  # EXIF orientation of phone photos
            img = reader.read()
            if image_cache is not None:
                image_cache[spec.get("path")] = img
        if img.isNull():
            painter.fillRect(rect, QColor("#FFFFFF"))
            return
        scale = max(rect.width() / img.width(), rect.height() / img.height())
        w, h = img.width() * scale, img.height() * scale
        target = QRectF(rect.center().x() - w / 2, rect.center().y() - h / 2, w, h)
        painter.save()
        painter.setClipRect(rect)
        painter.drawImage(target, img)
        painter.restore()
    # 'transparent' paints nothing


RATIOS = {"auto": None, "1:1": 1.0, "16:9": 16 / 9, "4:5": 4 / 5, "9:16": 9 / 16, "4:3": 4 / 3}


def background_layout(w: float, h: float, params: dict) -> tuple[QSize, QRectF, float, float, float]:
    """Return canvas size, image rect, corner radius, shadow radius and scale factor."""
    k = max(w, h) / 1600.0
    pad = float(params.get("padding", 160)) * k
    radius = float(params.get("corners", 24)) * k
    shadow = float(params.get("shadow", 24)) * k
    cw, ch = w + 2 * pad, h + 2 * pad
    ratio = RATIOS.get(params.get("ratio", "auto"))
    if ratio:
        if cw / ch < ratio:
            cw = ch * ratio
        else:
            ch = cw / ratio
    size = QSize(max(1, round(cw)), max(1, round(ch)))
    rect = QRectF((size.width() - w) / 2, (size.height() - h) / 2, w, h)
    return size, rect, radius, shadow, k


def blurred_shadow(size: QSize, path: QPainterPath, radius: float, color: QColor) -> QImage:
    """A soft drop shadow for `path`, blurred at reduced resolution for speed."""
    from PIL import Image, ImageFilter

    factor = 4 if radius > 8 else 2
    sw, sh = max(1, size.width() // factor), max(1, size.height() // factor)
    mask = QImage(sw, sh, QImage.Format.Format_Grayscale8)
    mask.fill(0)
    p = QPainter(mask)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(1 / factor, 1 / factor)
    p.fillPath(path, QColor(255, 255, 255))
    p.end()
    buf = bytes(mask.constBits())
    pil = Image.frombuffer("L", (sw, sh), buf, "raw", "L", mask.bytesPerLine(), 1)
    pil = pil.filter(ImageFilter.GaussianBlur(radius=max(0.5, radius / factor)))
    data = pil.tobytes()
    alpha = QImage(data, sw, sh, sw, QImage.Format.Format_Alpha8).copy()
    tinted = QImage(sw, sh, QImage.Format.Format_ARGB32_Premultiplied)
    tinted.fill(color)
    p = QPainter(tinted)
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
    p.drawImage(0, 0, alpha)
    p.end()
    return tinted.scaled(size, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)


def compose_background(img: QImage, params: dict, final: bool = False, image_cache: dict | None = None) -> QImage:
    size, rect, radius, shadow, k = background_layout(img.width(), img.height(), params)
    canvas = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
    canvas.fill(Qt.GlobalColor.transparent)
    p = QPainter(canvas)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    paint_background(p, QRectF(0, 0, size.width(), size.height()), params.get("background", {"type": "gradient"}),
                     image_cache)
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    if shadow > 0.5:
        shadow_path = QPainterPath()
        shadow_path.addRoundedRect(rect.translated(0, shadow * 0.35), radius, radius)
        p.drawImage(0, 0, blurred_shadow(size, shadow_path, shadow, QColor(0, 0, 0, 110)))
    p.save()
    p.setClipPath(path)
    p.drawImage(rect, img)
    p.restore()
    p.end()
    return canvas


# ---------------------------------------------------------------------------
# Annotations & redaction
# ---------------------------------------------------------------------------

def _pt(v, w, h) -> QPointF:
    return QPointF(v[0] * w, v[1] * h)


def _rect(v, w, h) -> QRectF:
    x, y, rw, rh = v
    return QRectF(x * w, y * h, rw * w, rh * h).normalized()


def smooth_path(points: list[QPointF]) -> QPainterPath:
    path = QPainterPath()
    if not points:
        return path
    path.moveTo(points[0])
    if len(points) == 1:
        path.lineTo(points[0] + QPointF(0.01, 0.01))
        return path
    for i in range(1, len(points) - 1):
        mid = (points[i] + points[i + 1]) / 2
        path.quadTo(points[i], mid)
    path.lineTo(points[-1])
    return path


def arrow_path(a: QPointF, b: QPointF, width: float) -> QPainterPath:
    dx, dy = b.x() - a.x(), b.y() - a.y()
    length = math.hypot(dx, dy)
    path = QPainterPath()
    if length < 1:
        return path
    ux, uy = dx / length, dy / length
    nx, ny = -uy, ux
    head = min(length * 0.6, max(width * 4.2, 12))
    half = head * 0.55
    base = QPointF(b.x() - ux * head, b.y() - uy * head)
    notch = QPointF(b.x() - ux * head * 0.78, b.y() - uy * head * 0.78)
    tail_w = width * 0.35
    shaft_w = width * 0.5
    poly = QPolygonF([
        QPointF(a.x() + nx * tail_w, a.y() + ny * tail_w),
        QPointF(notch.x() + nx * shaft_w, notch.y() + ny * shaft_w),
        QPointF(base.x() + nx * half, base.y() + ny * half),
        b,
        QPointF(base.x() - nx * half, base.y() - ny * half),
        QPointF(notch.x() - nx * shaft_w, notch.y() - ny * shaft_w),
        QPointF(a.x() - nx * tail_w, a.y() - ny * tail_w),
    ])
    path.addPolygon(poly)
    path.closeSubpath()
    return path


def _region_effect(base: QImage, rect: QRectF, kind: str, strength: float) -> QImage | None:
    r = rect.toAlignedRect().intersected(base.rect())
    if r.width() < 2 or r.height() < 2:
        return None
    region = base.copy(r)
    if kind == "pixelate":
        block = max(4, int(max(base.width(), base.height()) / 90 * strength))
        small = region.scaled(max(1, r.width() // block), max(1, r.height() // block),
                              Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        return small.scaled(r.width(), r.height(), Qt.AspectRatioMode.IgnoreAspectRatio,
                            Qt.TransformationMode.FastTransformation)
    factor = max(6, int(14 * strength))
    small = region.scaled(max(1, r.width() // factor), max(1, r.height() // factor),
                          Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    for _ in range(2):
        small = small.scaled(max(1, small.width() // 2), max(1, small.height() // 2),
                             Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        small = small.scaled(max(1, small.width() * 2), max(1, small.height() * 2),
                             Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    return small.scaled(r.width(), r.height(), Qt.AspectRatioMode.IgnoreAspectRatio,
                        Qt.TransformationMode.SmoothTransformation)


def paint_shapes(p: QPainter, shapes: list[dict], w: float, h: float, base: QImage | None = None) -> None:
    """Paint shapes given in normalised coordinates onto a w×h surface."""
    unit = max(w, h) / 1000.0
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    for shape in shapes:
        kind = shape.get("type")
        color = QColor(shape.get("color", "#FF4D1A"))
        width = float(shape.get("width", 6)) * unit
        if kind in ("pixelate", "blur") and base is not None:
            rect = _rect(shape["rect"], w, h)
            sx, sy = base.width() / w, base.height() / h
            src_rect = QRectF(rect.x() * sx, rect.y() * sy, rect.width() * sx, rect.height() * sy)
            effect = _region_effect(base, src_rect, kind, float(shape.get("strength", 1.0)))
            if effect is not None:
                aligned = src_rect.toAlignedRect().intersected(base.rect())
                p.drawImage(QRectF(aligned.x() / sx, aligned.y() / sy, aligned.width() / sx, aligned.height() / sy),
                            effect)
            continue
        if kind == "redact":
            p.fillRect(_rect(shape["rect"], w, h), QColor(shape.get("color", "#000000")))
            continue
        if kind in ("pen", "highlighter"):
            pts = [_pt(v, w, h) for v in shape.get("points", [])]
            path = smooth_path(pts)
            pen = QPen(color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            if kind == "highlighter":
                c = QColor(color)
                c.setAlphaF(0.38)
                pen = QPen(c, width * 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap, Qt.PenJoinStyle.RoundJoin)
                p.save()
                p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
                p.strokePath(path, pen)
                p.restore()
            else:
                p.strokePath(path, pen)
            continue
        if kind in ("arrow", "line"):
            pts = shape.get("points", [])
            if len(pts) < 2:
                continue
            a, b = _pt(pts[0], w, h), _pt(pts[-1], w, h)
            if kind == "arrow":
                path = arrow_path(a, b, max(width, 2))
                outline = QPainterPathStroker()
                outline.setWidth(max(2.0, width * 0.45))
                outline.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                p.fillPath(outline.createStroke(path), QColor(255, 255, 255, 150))
                p.fillPath(path, color)
            else:
                p.setPen(QPen(color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(a, b)
            continue
        if kind in ("rect", "ellipse"):
            rect = _rect(shape["rect"], w, h)
            pen = QPen(color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            if shape.get("fill"):
                fill = QColor(color)
                fill.setAlphaF(0.22)
                p.setBrush(fill)
            else:
                p.setBrush(Qt.BrushStyle.NoBrush)
            if kind == "rect":
                p.drawRoundedRect(rect, width * 1.2, width * 1.2)
            else:
                p.drawEllipse(rect)
            continue
        if kind == "text":
            pos = _pt(shape["points"][0], w, h)
            font = QFont("Inter")
            font.setPixelSize(max(6, int(float(shape.get("size", 36)) * unit)))
            font.setWeight(QFont.Weight.Bold)
            path = QPainterPath()
            for i, line in enumerate(str(shape.get("text", "")).split("\n")):
                path.addText(pos + QPointF(0, i * font.pixelSize() * 1.2), font, line)
            outline = QPainterPathStroker()
            outline.setWidth(max(2.0, font.pixelSize() * 0.16))
            outline.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            halo = QColor(255, 255, 255, 235) if color.lightnessF() < 0.6 else QColor(0, 0, 0, 200)
            p.fillPath(outline.createStroke(path), halo)
            p.fillPath(path, color)
            continue
        if kind == "step":
            center = _pt(shape["points"][0], w, h)
            radius = max(8.0, float(shape.get("size", 22)) * unit)
            p.setPen(QPen(QColor(255, 255, 255), max(1.5, radius * 0.14)))
            p.setBrush(color)
            p.drawEllipse(center, radius, radius)
            font = QFont("Inter")
            font.setPixelSize(max(6, int(radius * 1.1)))
            font.setWeight(QFont.Weight.Bold)
            p.setFont(font)
            p.setPen(QColor(255, 255, 255))
            p.drawText(QRectF(center.x() - radius, center.y() - radius, radius * 2, radius * 2),
                       Qt.AlignmentFlag.AlignCenter, str(shape.get("number", 1)))
            continue


def apply_shapes(img: QImage, shapes: list[dict]) -> QImage:
    base = img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    out = base.copy()
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    paint_shapes(p, shapes, out.width(), out.height(), base)
    p.end()
    return out


def checkerboard(painter: QPainter, rect: QRectF, cell: int = 8) -> None:
    painter.save()
    painter.setClipRect(rect)
    painter.fillRect(rect, QColor("#FFFFFF"))
    brush = QBrush(QColor("#E6E6E6"))
    y = int(rect.top())
    row = 0
    while y < rect.bottom():
        x = int(rect.left()) + (cell if row % 2 else 0)
        while x < rect.right():
            painter.fillRect(QRectF(x, y, cell, cell), brush)
            x += cell * 2
        y += cell
        row += 1
    painter.restore()
