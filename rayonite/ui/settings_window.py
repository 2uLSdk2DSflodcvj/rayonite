"""Settings window with a sidebar."""

from __future__ import annotations

import math
import sys

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QComboBox, QFileDialog, QGridLayout, QHBoxLayout, QLineEdit,
                               QScrollArea, QStackedWidget, QVBoxLayout, QWidget)

from rayonite import APP_NAME, __version__, integration
from rayonite.config import config_dir, settings
from rayonite.i18n import SUPPORTED, _
from rayonite.engine import actions
from rayonite.ui import appicon, icons
from rayonite.ui.anim import Animator, clamp
from rayonite.ui.theme import THEMES, color, font, theme
from rayonite.ui.wheel import sector_path
from rayonite.ui.widgets import Button, GlassWindow, Panel, Segmented, Slider, Toggle, label


class NavList(QWidget):
    changed = Signal(str)

    def __init__(self, items: list[tuple[str, str, str]]):
        super().__init__()
        self.items = items
        self.current = items[0][0]
        self.setFixedWidth(184)
        self.setMouseTracking(True)
        self.anim = Animator(self)
        self.anim.frame.connect(self.update)
        self.pos_s = self.anim.spring(0, 380, 0.82)
        self.hover = -1
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def _rect(self, i: int) -> QRectF:
        return QRectF(4, 6 + i * 40, self.width() - 8, 36)

    def mouseMoveEvent(self, event) -> None:
        idx = int((event.position().y() - 6) // 40)
        self.hover = idx if 0 <= idx < len(self.items) else -1
        self.update()

    def leaveEvent(self, event) -> None:
        self.hover = -1
        self.update()

    def mousePressEvent(self, event) -> None:
        idx = int((event.position().y() - 6) // 40)
        if 0 <= idx < len(self.items):
            self.select(self.items[idx][0])

    def select(self, key: str) -> None:
        self.current = key
        idx = [k for k, *_r in self.items].index(key)
        self.pos_s.set(idx)
        self.anim.start()
        self.changed.emit(key)

    def paintEvent(self, event) -> None:
        t = theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        sel = self._rect(0).translated(0, self.pos_s.value * 40)
        g = QLinearGradient(sel.topLeft(), sel.bottomLeft())
        g.setColorAt(0, color(t.accent_hi))
        g.setColorAt(1, color(t.accent))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(g)
        p.drawRoundedRect(sel, 10, 10)
        for i, (_key, text, icon_name) in enumerate(self.items):
            r = self._rect(i)
            weight = clamp(1 - abs(self.pos_s.value - i))
            if i == self.hover and weight < 0.5:
                p.setBrush(QColor(255, 255, 255, 60) if not t.dark else QColor(255, 255, 255, 14))
                p.drawRoundedRect(r, 10, 10)
            fg = QColor(t.on_accent) if weight > 0.5 else color(t.text)
            icons.paint(p, icon_name, QRectF(r.left() + 12, r.center().y() - 8.5, 17, 17), fg, stroke=2.1)
            p.setPen(fg)
            p.setFont(font(13, 650 if weight > 0.5 else 550))
            p.drawText(QRectF(r.left() + 38, r.top(), r.width() - 40, r.height()), Qt.AlignmentFlag.AlignVCenter,
                       text)


class ThemeCard(QAbstractButton):
    def __init__(self, theme_id: str):
        super().__init__()
        self.theme_id = theme_id
        self.setCheckable(True)
        self.setFixedSize(118, 104)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.anim = Animator(self)
        self.anim.frame.connect(self.update)
        self.sel = self.anim.spring(0, 420, 0.75)
        self.toggled.connect(lambda v: (self.sel.set(1 if v else 0), self.anim.start()))

    def paintEvent(self, event) -> None:
        th = THEMES[self.theme_id]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(4, 4, self.width() - 8, 72)
        g = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        g.setColorAt(0, color(th.bg_top))
        g.setColorAt(1, color(th.bg_bottom))
        p.setPen(QPen(QColor(255, 255, 255, 120), 1))
        p.setBrush(g)
        p.drawRoundedRect(rect, 12, 12)
        c = rect.center()
        step = 2 * math.pi / 6
        for i in range(6):
            mid = -math.pi / 2 + i * step
            path = sector_path(c.x(), c.y(), 9, 27, mid - step / 2, mid + step / 2, 3, 4, 2)
            p.fillPath(path, color(th.accent) if i == 1 else color(th.seg_top))
        s = clamp(self.sel.value)
        if s > 0.01:
            p.setPen(QPen(color(theme().accent), 2.5 * s))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(rect.adjusted(-2.5, -2.5, 2.5, 2.5), 14, 14)
        p.setPen(color(theme().text))
        p.setFont(font(12, 650 if s > 0.5 else 550))
        p.drawText(QRectF(0, 80, self.width(), 20), Qt.AlignmentFlag.AlignCenter, _(th.label))


class HotkeyEdit(QLineEdit):
    """Click, then press a key combination; stored in pynput's '<ctrl>+<alt>+x' format."""

    recorded = Signal(str)

    def __init__(self, value: str):
        super().__init__()
        self.value = value
        self.setReadOnly(True)
        self.setFixedWidth(200)
        self.setText(pretty(value))
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def focusInEvent(self, event) -> None:
        self.setText(_("Press keys…"))
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:
        self.setText(pretty(self.value))
        super().focusOutEvent(event)

    def keyPressEvent(self, event) -> None:
        key = event.key()
        if key in (Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt, Qt.Key.Key_Meta, Qt.Key.Key_AltGr):
            return
        if key == Qt.Key.Key_Escape:
            self.clearFocus()
            return
        mods = event.modifiers()
        parts = []
        if mods & Qt.KeyboardModifier.ControlModifier:
            parts.append("<ctrl>")
        if mods & Qt.KeyboardModifier.AltModifier:
            parts.append("<alt>")
        if mods & Qt.KeyboardModifier.ShiftModifier:
            parts.append("<shift>")
        if mods & Qt.KeyboardModifier.MetaModifier:
            parts.append("<cmd>")
        if not parts:
            return
        if key == Qt.Key.Key_Space:
            name = "<space>"
        elif Qt.Key.Key_F1 <= key <= Qt.Key.Key_F24:
            name = f"<f{key - Qt.Key.Key_F1 + 1}>"
        elif Qt.Key.Key_A <= key <= Qt.Key.Key_Z or Qt.Key.Key_0 <= key <= Qt.Key.Key_9:
            name = chr(key).lower()
        else:
            return
        self.value = "+".join(parts + [name])
        self.recorded.emit(self.value)
        self.clearFocus()


class AppIconView(QWidget):
    def __init__(self, size: int):
        super().__init__()
        self.setFixedSize(size, size)
        self.image = appicon.render(size * 2)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.drawImage(QRectF(self.rect()), self.image)


def pretty(combo: str) -> str:
    names = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "cmd": "Super", "space": _("Space")}
    parts = [p.strip("<>") for p in (combo or "").split("+") if p]
    return " + ".join(names.get(p, p.upper()) for p in parts) or _("None")


def setting_row(title: str, subtitle: str, *widgets: QWidget) -> QWidget:
    w = QWidget()
    layout = QHBoxLayout(w)
    layout.setContentsMargins(0, 2, 0, 2)
    layout.setSpacing(12)
    text = QWidget()
    tl = QVBoxLayout(text)
    tl.setContentsMargins(0, 0, 0, 0)
    tl.setSpacing(1)
    tl.addWidget(label(title, 13, 600))
    if subtitle:
        tl.addWidget(label(subtitle, 11.5, 500, dim=True, wrap=True))
    layout.addWidget(text, 1)
    for widget in widgets:
        layout.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)
    return w


class SettingsWindow(GlassWindow):
    def __init__(self, controller):
        super().__init__(_("Settings"), 820, 640, stay_on_top=False)
        self.controller = controller
        self.s = settings()
        body = QHBoxLayout()
        body.setSpacing(16)
        nav = NavList([
            ("general", _("General"), "settings"),
            ("shortcuts", _("Shortcuts"), "keyboard"),
            ("formats", _("Quality"), "sliders"),
            ("appearance", _("Appearance"), "sparkle"),
            ("integration", _("Integration"), "external"),
            ("about", _("About"), "info"),
        ])
        self.stack = QStackedWidget()
        self.pages: dict[str, int] = {}
        for key, builder in (("general", self._general), ("shortcuts", self._shortcuts), ("formats", self._formats),
                             ("appearance", self._appearance), ("integration", self._integration),
                             ("about", self._about)):
            self.pages[key] = self.stack.addWidget(self._page(builder()))
        nav.changed.connect(lambda k: self.stack.setCurrentIndex(self.pages[k]))
        body.addWidget(nav)
        body.addWidget(self.stack, 1)
        self.body_layout.addLayout(body)

    @staticmethod
    def _page(panels: list[QWidget]) -> QWidget:
        inner = QWidget()
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(0, 0, 8, 8)
        layout.setSpacing(12)
        for panel in panels:
            layout.addWidget(panel)
        layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(inner)
        return scroll

    def _panel(self, title: str, rows: list[QWidget]) -> Panel:
        panel = Panel(padding=16)
        panel.layout_.addWidget(label(title.upper(), 11, 750, dim=True))
        for r in rows:
            panel.layout_.addWidget(r)
        return panel

    def _bind_toggle(self, key: str, on_change=None) -> Toggle:
        toggle = Toggle(bool(self.s.get(key)))

        def changed(v: bool) -> None:
            self.s.set(key, v)
            if on_change:
                on_change(v)
        toggle.toggled.connect(changed)
        return toggle

    def _bind_segmented(self, key: str, options, cast=lambda v: v, on_change=None) -> Segmented:
        seg = Segmented(options, self.s.get(key), compact=True)

        def changed(v) -> None:
            self.s.set(key, cast(v))
            if on_change:
                on_change(v)
        seg.changed.connect(changed)
        return seg

    def _bind_slider(self, key: str, lo: float, hi: float, step: float = 1, fmt=lambda v: f"{v:.0f}",
                     on_change=None) -> QWidget:
        w = QWidget()
        layout = QHBoxLayout(w)
        layout.setContentsMargins(0, 0, 0, 0)
        slider = Slider(lo, hi, float(self.s.get(key)), step)
        slider.setFixedWidth(200)
        value = label(fmt(self.s.get(key)), 12.5, 600)
        value.setFixedWidth(52)
        value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        def changed(v: float) -> None:
            value.setText(fmt(v))

        def released(v: float) -> None:
            self.s.set(key, int(v) if step >= 1 else v)
            if on_change:
                on_change(v)
        slider.changed.connect(changed)
        slider.released.connect(released)
        layout.addWidget(slider)
        layout.addWidget(value)
        return w

    # -- pages -------------------------------------------------------------------
    def _general(self) -> list[QWidget]:
        lang = QComboBox()
        lang.addItem(_("Automatic"), "auto")
        for code, name in SUPPORTED.items():
            lang.addItem(name, code)
        lang.setCurrentIndex(max(0, lang.findData(self.s.get("language"))))
        lang.currentIndexChanged.connect(lambda _i: (self.s.set("language", lang.currentData()),
                                                     self.controller.toast.notify(_("Language changed"),
                                                                                  _("Restart Rayonite to apply."))))
        autostart = Toggle(integration.autostart_enabled())
        autostart.toggled.connect(self._autostart)
        orb_value = {None: "auto", True: "on", False: "off"}.get(self.s.get("show_orb"), "auto")
        orb = Segmented([("auto", _("Automatic")), ("on", _("Always")), ("off", _("Never"))], orb_value, compact=True)
        orb.changed.connect(lambda v: (self.s.set("show_orb", {"auto": None, "on": True, "off": False}[v]),
                                       self.controller.update_orb()))
        reveal = self._bind_toggle("reveal_after")
        self.folder_label = label(self.s.get("output_folder") or _("No folder chosen"), 11.5, 500, dim=True)
        mode = self._bind_segmented("output_mode", [("beside", _("Next to the original")),
                                                    ("folder", _("In a folder"))], on_change=self._output_mode)
        choose = Button(_("Choose…"), "secondary")
        choose.clicked.connect(self._choose_folder)
        return [
            self._panel(_("General"), [
                setting_row(_("Language"), "", lang),
                setting_row(_("Start at login"), _("Rayonite waits quietly in the background."), autostart),
                setting_row(_("Floating orb"), _("A bubble you can drop files on. Automatic = shown when global "
                                                 "drag detection is not available (Wayland)."), orb),
            ]),
            self._panel(_("Output"), [
                setting_row(_("Save results"), "", mode),
                setting_row(_("Output folder"), "", self.folder_label, choose),
                setting_row(_("Show results in the file manager"), _("Opens the folder after each conversion."),
                            reveal),
            ]),
        ]

    def _autostart(self, enabled: bool) -> None:
        try:
            integration.set_autostart(enabled)
            self.s.set("launch_at_login", enabled)
        except OSError as exc:
            self.controller.toast.notify(_("Something went wrong"), str(exc), "error")

    def _output_mode(self, value: str) -> None:
        if value == "folder" and not self.s.get("output_folder"):
            self._choose_folder()

    def _choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, _("Choose the output folder"), self.s.get("output_folder") or "")
        if folder:
            self.s.set("output_folder", folder)
            self.folder_label.setText(folder)

    def _shortcuts(self) -> list[QWidget]:
        keys = [("shift", "Shift"), ("ctrl", "Ctrl"), ("alt", "Alt"), ("super", "Super")]
        self.key_controls: dict[str, Segmented] = {}
        rows = []
        for setting, title in (("key_convert", _("Convert wheel")), ("key_tools", _("Tools wheel")),
                               ("key_actions", _("Actions wheel"))):
            seg = Segmented(keys, self.s.get(setting), compact=True)
            seg.changed.connect(lambda v, k=setting: self._set_key(k, v))
            self.key_controls[setting] = seg
            rows.append(setting_row(title, _("Hold this key while dragging a file."), seg))
        trigger = self._bind_toggle("trigger_enabled", lambda v: self.controller.restart_input())
        active, status = self.controller.trigger_status()
        hotkey_toggle = self._bind_toggle("hotkey_enabled", lambda v: self.controller.input.reload())
        hotkey = HotkeyEdit(self.s.get("hotkey"))
        hotkey.recorded.connect(lambda v: (self.s.set("hotkey", v), self.controller.input.reload()))
        return [
            self._panel(_("Drag + key"), [setting_row(_("Detect drags everywhere"), status, trigger)] + rows),
            self._panel(_("Keyboard"), [
                setting_row(_("Shortcut for selected files"),
                            _("Select files in your file manager, press the shortcut, pick with the arrow keys."),
                            hotkey_toggle),
                setting_row(_("Key combination"), _("Click, then press the keys."), hotkey),
                setting_row(_("In the wheel"), _("Arrows choose · Enter applies · Tab switches wheel · "
                                                 "Esc cancels · 1-9 picks directly"), QWidget()),
            ]),
        ]

    def _set_key(self, setting: str, value: str) -> None:
        old = self.s.get(setting)
        for other, seg in self.key_controls.items():
            if other != setting and self.s.get(other) == value:
                self.s.set(other, old)
                seg.set_value(old)
        self.s.set(setting, value)

    def _formats(self) -> list[QWidget]:
        return [
            self._panel(_("Images"), [
                setting_row(_("JPG quality"), "", self._bind_slider("jpg_quality", 40, 100)),
                setting_row(_("WEBP quality"), "", self._bind_slider("webp_quality", 40, 100)),
                setting_row(_("AVIF quality"), "", self._bind_slider("avif_quality", 30, 100)),
                setting_row(_("HEIC quality"), "", self._bind_slider("heic_quality", 30, 100)),
                setting_row(_("Keep metadata"), _("Camera info, date and location are kept when converting."),
                            self._bind_toggle("keep_metadata")),
                setting_row(_("PDF to image resolution"), "",
                            self._bind_segmented("pdf_dpi", [(150, "150"), (200, "200"), (300, "300"), (600, "600")],
                                                 int)),
            ]),
            self._panel(_("Video & audio"), [
                setting_row(_("Video quality (CRF)"), _("Lower is better and bigger. 18–23 is visually lossless."),
                            self._bind_slider("video_crf", 14, 32)),
                setting_row(_("Encoding speed"), _("Slower makes smaller files."),
                            self._bind_segmented("video_preset", [("veryfast", _("Fastest")), ("fast", _("Fast")),
                                                                  ("medium", _("Balanced")), ("slow", _("Slow"))])),
                setting_row(_("Copy streams when possible"),
                            _("MKV → MP4 and similar become instant and lossless."),
                            self._bind_toggle("prefer_remux")),
                setting_row(_("Audio bitrate"), "",
                            self._bind_segmented("audio_bitrate", [(128, "128"), (192, "192"), (256, "256"),
                                                                   (320, "320")], int)),
                setting_row(_("GIF frame rate"), "",
                            self._bind_segmented("gif_fps", [(10, "10"), (15, "15"), (24, "24")], int)),
                setting_row(_("GIF width"), "",
                            self._bind_segmented("gif_width", [(320, "320"), (480, "480"), (640, "640"),
                                                               (960, "960")], int)),
            ]),
        ]

    def _appearance(self) -> list[QWidget]:
        grid_host = QWidget()
        grid = QGridLayout(grid_host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(6)
        self.theme_cards = []
        for i, theme_id in enumerate(THEMES):
            card = ThemeCard(theme_id)
            card.setChecked(theme_id == self.s.get("theme"))
            card.clicked.connect(lambda _=False, tid=theme_id: self._pick_theme(tid))
            grid.addWidget(card, i // 4, i % 4)
            self.theme_cards.append(card)
        speed = self._bind_segmented("animation_speed", [(0.75, _("Relaxed")), (1.0, _("Normal")),
                                                         (1.5, _("Snappy"))], float)
        return [
            self._panel(_("Theme"), [grid_host]),
            self._panel(_("Motion"), [
                setting_row(_("Wheel size"), "", self._bind_slider("wheel_size", 280, 460, 10,
                                                                   fmt=lambda v: f"{v:.0f}px")),
                setting_row(_("Animation speed"), "", speed),
                setting_row(_("Reduce motion"), _("Animations become nearly instant."),
                            self._bind_toggle("reduce_motion")),
            ]),
        ]

    def _pick_theme(self, theme_id: str) -> None:
        for card in self.theme_cards:
            card.setChecked(card.theme_id == theme_id)
        self.s.set("theme", theme_id)
        self.controller.apply_theme()

    def _integration(self) -> list[QWidget]:
        self.menu_status = label("", 11.5, 500, dim=True, wrap=True)
        install = Button(_("Install"), "primary")
        remove = Button(_("Remove"), "secondary")
        install.clicked.connect(lambda: self._menu(True))
        remove.clicked.connect(lambda: self._menu(False))
        self._menu_status()
        if sys.platform == "win32":
            what = _("Adds “Open with Rayonite” to the Explorer right-click menu and to “Send to”.")
        else:
            what = _("Adds Rayonite to “Open with”, plus actions for Nautilus, Nemo, Caja and Dolphin.")
        tool_rows = []
        for name, path, purpose in integration.tool_status():
            status = label(_("Found") if path else _("Not installed"), 12, 650, dim=not path)
            if path:
                status.setStyleSheet(f"color: {theme().success};")
            status.setToolTip(path or "")
            tool_rows.append(setting_row(name, purpose, status))
        ffmpeg_path = QLineEdit(self.s.get("ffmpeg_path") or "")
        ffmpeg_path.setPlaceholderText(_("Automatic"))
        ffmpeg_path.setFixedWidth(240)
        ffmpeg_path.editingFinished.connect(lambda: self._set_ffmpeg(ffmpeg_path.text().strip()))
        tool_rows.append(setting_row(_("Custom FFmpeg path"), "", ffmpeg_path))
        return [
            self._panel(_("File manager"), [setting_row(_("Right-click menu"), what, remove, install),
                                            self.menu_status]),
            self._panel(_("Helper programs"), tool_rows),
        ]

    def _menu(self, install: bool) -> None:
        try:
            integration.install_menu() if install else integration.remove_menu()
        except Exception as exc:
            self.controller.toast.notify(_("Something went wrong"), str(exc), "error")
        self._menu_status()

    def _menu_status(self) -> None:
        self.menu_status.setText(_("Installed.") if integration.menu_installed() else _("Not installed."))

    def _set_ffmpeg(self, value: str) -> None:
        from rayonite.engine import ffmpeg

        self.s.set("ffmpeg_path", value)
        ffmpeg.find_tool.cache_clear()
        ffmpeg.encoders.cache_clear()

    def _about(self) -> list[QWidget]:
        icon_label = AppIconView(72)
        head = QWidget()
        hl = QHBoxLayout(head)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(14)
        hl.addWidget(icon_label)
        text = QVBoxLayout()
        text.addWidget(label(APP_NAME, 22, 750))
        text.addWidget(label(_("Version {v}").format(v=__version__), 12.5, 550, dim=True))
        text.addWidget(label(_("Drag a file, hold a key, drop it on a format."), 12.5, 550))
        hl.addLayout(text, 1)
        config = Button(_("Open settings folder"), "secondary", "folder")
        config.clicked.connect(lambda: actions.open_path(config_dir()))
        credits = label(
            _("Inspired by Tangerine for Mac by @th2049. Rayonite is an independent re-imagining for "
              "Windows and Linux.") + "\n\n" +
            _("Built with Qt (PySide6), FFmpeg, Pillow, pillow-heif, PyMuPDF, pdf2docx, python-docx, python-pptx, "
              "openpyxl, mammoth and more. Font: Inter (SIL OFL). Icons adapted from Lucide (ISC).") + "\n\n" +
            _("Everything runs on your computer: files are never uploaded."), 12, 500, wrap=True)
        return [self._panel(_("About"), [head, credits, config])]

