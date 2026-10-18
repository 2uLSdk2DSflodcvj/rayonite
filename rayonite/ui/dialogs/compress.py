"""Compression settings with a live size estimate for images."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QWidget

from rayonite import filetypes
from rayonite.i18n import _
from rayonite.ui.anim import Animator, clamp
from rayonite.ui.dialogs.base import ImageCanvas, ToolDialog, load_preview, paint_panel
from rayonite.ui.theme import color, font, theme
from rayonite.ui.widgets import Debouncer, Segmented, SliderRow, Toggle, label, row
from rayonite.ui.workers import Latest


class SizeMeter(QWidget):
    """Two bars comparing the original size with the estimated result."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(64)
        self.anim = Animator(self)
        self.anim.frame.connect(self.update)
        self.ratio = self.anim.spring(1.0, 200, 0.9)
        self.before = 0
        self.after: int | None = None
        self.busy = False

    def set_sizes(self, before: int, after: int | None) -> None:
        self.before = before
        self.after = after
        if after is not None and before:
            self.ratio.set(min(1.2, after / before))
        self.anim.start()
        self.update()

    def paintEvent(self, event) -> None:
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        paint_panel(p, QRectF(self.rect()), 12)
        left = 16
        width = self.width() - 32 - 150
        p.setFont(font(12, 600))
        p.setPen(color(t.text_dim))
        p.drawText(QRectF(left, 10, 120, 18), Qt.AlignmentFlag.AlignVCenter, _("Original"))
        p.drawText(QRectF(left, 34, 120, 18), Qt.AlignmentFlag.AlignVCenter, _("Estimated"))
        bar_x = left + 90
        bar_w = width - 90
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color(t.track))
        p.drawRoundedRect(QRectF(bar_x, 15, bar_w, 8), 4, 4)
        p.drawRoundedRect(QRectF(bar_x, 39, bar_w, 8), 4, 4)
        p.setBrush(color(t.text_dim, 0.45))
        p.drawRoundedRect(QRectF(bar_x, 15, bar_w, 8), 4, 4)
        r = clamp(self.ratio.value, 0.0, 1.0)
        p.setBrush(color(t.accent))
        p.drawRoundedRect(QRectF(bar_x, 39, max(8.0, bar_w * r), 8), 4, 4)
        p.setPen(color(t.text))
        p.setFont(font(12.5, 650))
        x = self.width() - 16 - 140
        p.drawText(QRectF(x, 10, 140, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                   filetypes.human_size(self.before))
        if self.after is None:
            text = "…"
        else:
            saved = 1 - self.after / self.before if self.before else 0
            text = f"{filetypes.human_size(self.after)}  ({'−' if saved >= 0 else '+'}{abs(saved):.0%})"
        p.setPen(color(t.accent_lo) if not t.dark else color(t.accent_hi))
        p.drawText(QRectF(x, 34, 140, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, text)


class CompressDialog(ToolDialog):
    def __init__(self, controller, op, files: list[Path]):
        self.cat = filetypes.category(files[0])
        height = 640 if self.cat == filetypes.IMAGE else 360
        super().__init__(controller, op, files, _("Compress"), 560, height)
        self.body_layout.addWidget(label(self.subtitle_text(), 12.5, 550, dim=True))
        self.latest = Latest()
        if self.cat == filetypes.IMAGE:
            self._build_image()
        else:
            self._build_preset()
        self.standard_footer(_("Compress"))

    # -- images -------------------------------------------------------------
    def _build_image(self) -> None:
        image, _size = load_preview(self.file, 900)
        canvas = ImageCanvas(image, padding=12, radius=14)
        canvas.setMinimumHeight(240)
        self.body_layout.addWidget(canvas, 1)
        self.quality = SliderRow(_("Quality"), 10, 100, 75, 1, lambda v: f"{v:.0f}")
        own = filetypes.normalized_format(self.file)
        formats = [("keep", _("Keep") + f" ({own.upper()})"), ("jpg", "JPG"), ("webp", "WEBP"), ("avif", "AVIF")]
        if own in ("jpg", "webp", "avif"):
            formats = [f for f in formats if f[0] != own]
        self.format = Segmented(formats, "keep", compact=True)
        self.max_side = Segmented([(0, _("Original")), (3840, "4K"), (2560, "2560"), (1920, "1920"),
                                   (1280, "1280")], 0, compact=True)
        self.strip = Toggle(True)
        self.meter = SizeMeter()
        self.body_layout.addWidget(self.quality)
        self.body_layout.addWidget(row(self._lbl(_("Format")), None, self.format))
        self.body_layout.addWidget(row(self._lbl(_("Max size")), None, self.max_side))
        self.body_layout.addWidget(row(self._lbl(_("Remove metadata")), None, self.strip))
        self.body_layout.addWidget(self.meter)
        self.estimate = Debouncer(220, self._estimate)
        self.quality.changed.connect(self.estimate)
        self.format.changed.connect(self.estimate)
        self.max_side.changed.connect(self.estimate)
        self.strip.toggled.connect(self.estimate)
        self.meter.set_sizes(self.file.stat().st_size, None)
        self._estimate()

    def _lbl(self, text: str):
        lbl = label(text, 13, 550)
        lbl.setFixedWidth(130)
        return lbl

    def _estimate(self) -> None:
        from rayonite.engine import images

        params = self.params()
        src = self.file
        self.meter.set_sizes(src.stat().st_size, None)
        self.latest.run(lambda: len(images.compress_bytes(src, params)[0]),
                        lambda size: self.meter.set_sizes(src.stat().st_size, size))

    # -- video / audio / pdf -------------------------------------------------------
    def _build_preset(self) -> None:
        names = {"high": _("High quality"), "balanced": _("Balanced"), "small": _("Smallest")}
        self.preset = Segmented([(k, v) for k, v in names.items()], "balanced")
        self.body_layout.addWidget(row(self._lbl(_("Preset")), None, self.preset))
        hints = {
            filetypes.VIDEO: _("H.264 MP4, plays everywhere. Smaller presets lower the bitrate."),
            filetypes.AUDIO: _("192, 128 or 96 kb/s. Lossless files become AAC (M4A)."),
            filetypes.PDF: _("Images are downsampled to 200, 150 or 96 DPI. Text stays sharp."),
        }
        if self.cat == filetypes.VIDEO:
            self.max_height = Segmented([(0, _("Original")), (1080, "1080p"), (720, "720p"), (480, "480p")], 0,
                                        compact=True)
            self.body_layout.addWidget(row(self._lbl(_("Resolution")), None, self.max_height))
            self.no_audio = Toggle(False)
            self.body_layout.addWidget(row(self._lbl(_("Remove audio")), None, self.no_audio))
        hint = label(hints.get(self.cat, ""), 12, 500, dim=True, wrap=True)
        self.body_layout.addWidget(hint)
        size = filetypes.human_size(filetypes.total_size(self.files))
        self.body_layout.addWidget(label(_("Current size: {size}").format(size=size), 12.5, 600))
        self.body_layout.addStretch(1)

    def params(self) -> dict:
        if self.cat == filetypes.IMAGE:
            return {"quality": int(self.quality.value), "format": self.format.value,
                    "max_side": int(self.max_side.value), "strip_metadata": self.strip.isChecked()}
        params = {"preset": self.preset.value}
        if self.cat == filetypes.VIDEO:
            params["max_height"] = int(self.max_height.value)
            params["remove_audio"] = self.no_audio.isChecked()
        return params
