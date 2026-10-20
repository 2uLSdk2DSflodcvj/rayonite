"""Colors, fonts and helpers shared by every painted surface."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QColor, QFont, QFontDatabase, QLinearGradient, QPainter

ASSETS = Path(__file__).resolve().parents[1] / "assets"
FONT_FAMILY = "Inter"


@dataclass(frozen=True)
class Theme:
    id: str
    label: str
    dark: bool
    accent: str
    accent_hi: str
    accent_lo: str
    bg_top: str
    bg_mid: str
    bg_bottom: str
    text: str
    text_dim: str
    seg_top: str
    seg_bottom: str
    ring_center: str
    ring_edge: str
    rim: str
    surface: str = "rgba(255,255,255,0.22)"
    track: str = "rgba(255,255,255,0.40)"
    field: str = "#FFFFFF"
    field_text: str = "#1D1410"
    shadow: str = "rgba(70,30,10,0.30)"
    on_accent: str = "#FFFFFF"
    danger: str = "#E5484D"
    success: str = "#2FA36B"


THEMES: dict[str, Theme] = {
    "tangerine": Theme(
        "tangerine", "Tangerine", False, accent="#FF5A1A", accent_hi="#FF8D3F", accent_lo="#E9440B",
        bg_top="#FDBB45", bg_mid="#FDA35C", bg_bottom="#FF9E80", text="#2A1A10", text_dim="rgba(42,26,16,0.60)",
        seg_top="#FFEAD3", seg_bottom="#FFD0B0", ring_center="rgba(255,232,210,0.72)",
        ring_edge="rgba(255,196,150,0.86)", rim="rgba(255,250,242,0.95)"),
    "grapefruit": Theme(
        "grapefruit", "Grapefruit", False, accent="#F2365A", accent_hi="#FF6A84", accent_lo="#D61F45",
        bg_top="#FFB199", bg_mid="#FF9AA8", bg_bottom="#F6A6C9", text="#2D1018", text_dim="rgba(45,16,24,0.60)",
        seg_top="#FFE9EC", seg_bottom="#FFD0D8", ring_center="rgba(255,230,234,0.72)",
        ring_edge="rgba(255,186,198,0.86)", rim="rgba(255,248,250,0.95)"),
    "lime": Theme(
        "lime", "Lime", False, accent="#3E9B22", accent_hi="#6CC24A", accent_lo="#2F7F16",
        bg_top="#E2F79A", bg_mid="#BDEFA6", bg_bottom="#9EE6C4", text="#13240C", text_dim="rgba(19,36,12,0.60)",
        seg_top="#F3FCE6", seg_bottom="#DDF3C6", ring_center="rgba(240,252,226,0.74)",
        ring_edge="rgba(196,236,160,0.86)", rim="rgba(252,255,246,0.95)"),
    "blueberry": Theme(
        "blueberry", "Blueberry", False, accent="#4361FF", accent_hi="#7B8FFF", accent_lo="#2C46E0",
        bg_top="#93C8FF", bg_mid="#A9B6FD", bg_bottom="#C6B4FC", text="#121733", text_dim="rgba(18,23,51,0.60)",
        seg_top="#EDF1FF", seg_bottom="#D6DEFF", ring_center="rgba(234,240,255,0.74)",
        ring_edge="rgba(176,192,255,0.86)", rim="rgba(248,250,255,0.95)"),
    "grape": Theme(
        "grape", "Grape", False, accent="#8E3CF5", accent_hi="#B07CFF", accent_lo="#7424DE",
        bg_top="#F3B0F5", bg_mid="#D5B4FB", bg_bottom="#B8B9FA", text="#22113A", text_dim="rgba(34,17,58,0.60)",
        seg_top="#F7EDFF", seg_bottom="#E6D3FF", ring_center="rgba(246,236,255,0.74)",
        ring_edge="rgba(214,186,255,0.86)", rim="rgba(252,248,255,0.95)"),
    "midnight": Theme(
        "midnight", "Midnight", True, accent="#FF6B24", accent_hi="#FF9550", accent_lo="#E9500F",
        bg_top="#2E2621", bg_mid="#231D1A", bg_bottom="#191513", text="#F7EEE7", text_dim="rgba(247,238,231,0.58)",
        seg_top="#40362F", seg_bottom="#2F2823", ring_center="rgba(46,39,34,0.88)",
        ring_edge="rgba(30,25,22,0.92)", rim="rgba(255,255,255,0.16)", surface="rgba(255,255,255,0.06)",
        track="rgba(255,255,255,0.09)", field="#3A322C", field_text="#F7EEE7", shadow="rgba(0,0,0,0.55)"),
}

_current = THEMES["tangerine"]


def theme() -> Theme:
    return _current


def set_theme(theme_id: str) -> Theme:
    global _current
    _current = THEMES.get(theme_id, THEMES["tangerine"])
    return _current


def color(value: str, alpha: float | None = None) -> QColor:
    """Parse '#RRGGBB' or 'rgba(r,g,b,a)' (a in 0..1)."""
    value = value.strip()
    if value.startswith("rgba("):
        parts = [p.strip() for p in value[5:-1].split(",")]
        c = QColor(int(parts[0]), int(parts[1]), int(parts[2]))
        c.setAlphaF(float(parts[3]))
    else:
        c = QColor(value)
    if alpha is not None:
        c.setAlphaF(alpha)
    return c


def mix(a: QColor, b: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, t))
    return QColor.fromRgbF(
        a.redF() + (b.redF() - a.redF()) * t,
        a.greenF() + (b.greenF() - a.greenF()) * t,
        a.blueF() + (b.blueF() - a.blueF()) * t,
        a.alphaF() + (b.alphaF() - a.alphaF()) * t,
    )


def load_fonts() -> None:
    folder = ASSETS / "fonts"
    for path in sorted(folder.glob("*.otf")) + sorted(folder.glob("*.ttf")):
        QFontDatabase.addApplicationFont(str(path))


def font(px: float, weight: int = 500, spacing: float = 0.0) -> QFont:
    f = QFont(FONT_FAMILY)
    f.setPixelSize(max(1, round(px)))
    f.setWeight(QFont.Weight(weight))
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    if spacing:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing)
    return f


def paint_window_background(p: QPainter, rect: QRectF, radius: float = 22.0) -> None:
    t = theme()
    grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    grad.setColorAt(0.0, color(t.bg_top))
    grad.setColorAt(0.55, color(t.bg_mid))
    grad.setColorAt(1.0, color(t.bg_bottom))
    p.setPen(color("rgba(255,255,255,0.55)") if not t.dark else color("rgba(255,255,255,0.10)"))
    p.setBrush(grad)
    p.drawRoundedRect(rect, radius, radius)
    # Soft sheen at the top for a glassy feel
    sheen = QLinearGradient(rect.topLeft(), QPointF(rect.left(), rect.top() + rect.height() * 0.35))
    sheen.setColorAt(0.0, color("rgba(255,255,255,0.20)" if not t.dark else "rgba(255,255,255,0.04)"))
    sheen.setColorAt(1.0, color("rgba(255,255,255,0)"))
    p.setPen(QColor(0, 0, 0, 0))
    p.setBrush(sheen)
    p.drawRoundedRect(rect, radius, radius)


def stylesheet() -> str:
    t = theme()
    return f"""
    QWidget {{ font-family: '{FONT_FAMILY}'; color: {t.text}; }}
    QToolTip {{ background: {t.field}; color: {t.field_text}; border: 1px solid rgba(0,0,0,0.08);
               border-radius: 6px; padding: 5px 8px; font-size: 12px; }}
    QLineEdit, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QTextEdit {{
        background: {t.field}; color: {t.field_text}; border: 1px solid rgba(0,0,0,0.08);
        border-radius: 8px; padding: 6px 9px; font-size: 13px; selection-background-color: {t.accent};
        selection-color: white; }}
    QLineEdit:focus, QSpinBox:focus, QPlainTextEdit:focus {{ border: 1.5px solid {t.accent}; }}
    QSpinBox::up-button, QSpinBox::down-button {{ width: 0; border: none; }}
    QComboBox {{ background: {t.field}; color: {t.field_text}; border: 1px solid rgba(0,0,0,0.08);
        border-radius: 8px; padding: 5px 10px; font-size: 13px; min-height: 20px; }}
    QComboBox::drop-down {{ border: none; width: 22px; }}
    QComboBox QAbstractItemView {{ background: {t.field}; color: {t.field_text}; border-radius: 8px;
        selection-background-color: {t.accent}; selection-color: white; padding: 4px; outline: none; }}
    QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 4px 2px; }}
    QScrollBar::handle:vertical {{ background: rgba(0,0,0,0.22); border-radius: 3px; min-height: 30px; }}
    QScrollBar::handle:vertical:hover {{ background: rgba(0,0,0,0.35); }}
    QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px 4px; }}
    QScrollBar::handle:horizontal {{ background: rgba(0,0,0,0.22); border-radius: 3px; min-width: 30px; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
    QMenu {{ background: {t.field}; color: {t.field_text}; border: 1px solid rgba(0,0,0,0.10);
             border-radius: 10px; padding: 6px; font-size: 13px; }}
    QMenu::item {{ padding: 6px 18px; border-radius: 6px; }}
    QMenu::item:selected {{ background: {t.accent}; color: white; }}
    QMenu::separator {{ height: 1px; background: rgba(0,0,0,0.08); margin: 4px 8px; }}
    QTableWidget {{ background: transparent; border: none; gridline-color: rgba(0,0,0,0.06); font-size: 12px; }}
    QHeaderView::section {{ background: transparent; border: none; font-weight: 600; padding: 4px; }}
    QLabel {{ background: transparent; }}
    QLabel[dim="true"] {{ color: {t.text_dim}; }}
    """
