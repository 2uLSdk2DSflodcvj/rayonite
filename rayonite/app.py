"""Application entry point and the controller wiring every part together."""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
import traceback
from pathlib import Path

from rayonite import APP_NAME, __version__
from rayonite.config import config_dir, settings

log = logging.getLogger("rayonite")


def _setup_logging() -> None:
    path = config_dir() / "rayonite.log"
    try:
        if path.exists() and path.stat().st_size > 2_000_000:
            path.replace(path.with_suffix(".log.old"))
    except OSError:
        pass
    handler = logging.FileHandler(path, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    # Windowed builds have no console: keep stray prints & tracebacks in the log.
    if sys.stdout is None or sys.stderr is None:
        stream = open(path, "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        sys.stdout = sys.stdout or stream
        sys.stderr = sys.stderr or stream

    def hook(exc_type, exc, tb):
        log.error("Unhandled exception:\n%s", "".join(traceback.format_exception(exc_type, exc, tb)))
    sys.excepthook = hook


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="rayonite", description="Drag a file, hold a key, drop it on a format.")
    parser.add_argument("files", nargs="*", help="files to open in the wheel")
    parser.add_argument("--mode", choices=["convert", "tools", "actions"], help="wheel to open the files with")
    parser.add_argument("--background", action="store_true", help="start without showing a window")
    parser.add_argument("--settings", action="store_true", help="open the settings window")
    parser.add_argument("--orb", action="store_true", help="show the floating drop orb")
    parser.add_argument("--quit", action="store_true", help="quit the running instance")
    parser.add_argument("--convert", metavar="FORMAT", help="convert the files without any window (e.g. --convert png)")
    parser.add_argument("--list-formats", action="store_true", help="print the input formats the app supports, then exit")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    return parser.parse_args(argv)


def message_from_args(args: argparse.Namespace) -> dict:
    if args.quit:
        return {"cmd": "quit"}
    if args.files:
        files = [str(Path(f).expanduser().resolve()) for f in args.files]
        return {"cmd": "open", "files": files, "mode": args.mode}
    if args.settings:
        return {"cmd": "settings"}
    if args.orb:
        return {"cmd": "orb"}
    if args.background:
        return {"cmd": "background"}
    return {"cmd": "show"}


# ---------------------------------------------------------------------------
# Controller
# ---------------------------------------------------------------------------

def _make_controller_class():
    from PySide6.QtCore import QMimeData, QObject, Qt, QTimer, QUrl
    from PySide6.QtGui import QAction, QCursor
    from PySide6.QtWidgets import QApplication, QFileDialog, QMenu, QSystemTrayIcon

    from rayonite import platform
    from rayonite.engine import actions, registry
    from rayonite.engine.registry import Operation
    from rayonite.i18n import _
    from rayonite.jobs import JobManager
    from rayonite.trigger import GlobalInput
    from rayonite.ui import appicon, dialogs
    from rayonite.ui import theme as theme_mod
    from rayonite.ui.float_window import FloatWindow
    from rayonite.ui.orb import Orb, orb_menu
    from rayonite.ui.toast import ToastHost
    from rayonite.ui.wheel import WheelWindow

    class Controller(QObject):
        def __init__(self, app: QApplication):
            super().__init__()
            self.app = app
            self.settings = settings()
            self.jobs = JobManager(self)
            self.toast = ToastHost()
            self.toast.attach(self.jobs)
            self.toast.reveal_requested.connect(actions.reveal)
            self.jobs.completed.connect(self._job_completed)
            self.wheel = WheelWindow()
            # Queued: a drop must complete before any dialog opens, or the drag source hangs (Windows).
            self.wheel.chosen.connect(self.run_operation, Qt.ConnectionType.QueuedConnection)
            self.wheel.release_tracked = lambda: self.input.active and not self.paused
            self.windows: list = []
            self.home = None
            self.settings_window = None
            self.orb: Orb | None = None
            self.paused = False

            self.input = GlobalInput(self)
            self.input.drag_armed.connect(self._drag_armed)
            self.input.modifier_during_drag.connect(self._modifier_during_drag)
            self.input.released.connect(self.wheel.global_release)
            self.input.hotkey.connect(self._hotkey)
            self.input.failed.connect(self._input_failed)
            if self.settings.get("trigger_enabled"):
                self.input.start()
            self._clip_backup: QMimeData | None = None
            self._clip_waiting = False
            self._clip_late = False
            self._clip_presses = 0
            self._clip_timer = QTimer(self)
            self._clip_timer.setSingleShot(True)
            self._clip_timer.timeout.connect(self._hotkey_timeout)
            QApplication.clipboard().dataChanged.connect(self._clipboard_changed)
            self._cli_open: tuple[float, str | None, list[Path]] | None = None

            self.tray = None
            self._setup_tray()
            self.update_orb()

        # -- status ---------------------------------------------------------------
        def trigger_status(self) -> tuple[bool, str]:
            session = platform.session_type()
            if not self.settings.get("trigger_enabled"):
                return False, _("Drag detection is turned off in Settings.")
            if self.input.active:
                where = "Windows" if session == "windows" else "X11"
                return True, _("Ready: hold a key while dragging a file anywhere ({where}).").format(where=where)
            if session == "wayland":
                return False, _("Wayland does not let apps watch global drags. Drop files on the floating orb, "
                                "this window, or use “Open with Rayonite”.")
            return False, _("Global drag detection is unavailable. Use the floating orb or this window.")

        def _input_failed(self, message: str) -> None:
            log.warning("global input unavailable: %s", message)
            self.update_orb()

        def restart_input(self) -> None:
            self.input.stop()
            if self.settings.get("trigger_enabled"):
                self.input.start()
            self.update_orb()

        # -- triggers ---------------------------------------------------------------
        def _drag_armed(self, mode: str) -> None:
            if self.paused or not self.settings.get("trigger_enabled") or self.wheel.is_busy():
                if self.wheel.state == "open":
                    self.wheel.set_mode(mode)
                return
            pos = QCursor.pos()
            own = QApplication.topLevelAt(pos)
            if own is not None and own is not self.wheel and own is not self.orb:
                return  # dragging inside one of our own windows
            if platform.IS_WINDOWS and _foreground_fullscreen():
                return
            self.wheel.arm(pos, mode)

        def _modifier_during_drag(self, mode: str) -> None:
            if self.wheel.state == "open":
                self.wheel.set_mode(mode)
            else:
                self.wheel.pending_mode = mode

        def _orb_files_entered(self, center) -> None:
            if not self.wheel.is_busy():
                self.wheel.arm(center, "convert")

        # Keyboard shortcut: copy the file manager's selection and open the wheel.
        def _hotkey(self) -> None:
            if self.paused or self.wheel.is_busy():
                return
            if self._clip_backup is not None:
                if not (self._clip_late and self._clip_waiting):
                    return  # the previous press is still being handled
                self._clip_timer.stop()  # it already said "No files selected": start over
                self._clip_waiting = self._clip_late = False
            clipboard = QApplication.clipboard()
            original = clipboard.mimeData()
            backup = QMimeData()
            for fmt in original.formats() if original else []:
                backup.setData(fmt, original.data(fmt))
            self._clip_backup = backup
            self._hotkey_started = time.monotonic()
            QTimer.singleShot(20, self._hotkey_wait)

        def _hotkey_wait(self) -> None:
            if self.input.modifiers_held() and time.monotonic() - self._hotkey_started < 1.5:
                QTimer.singleShot(25, self._hotkey_wait)
                return
            if not platform.file_manager_focused():
                # Ctrl+C would interrupt a program running in a terminal.
                self._clip_backup = None
                self._no_files_selected()
                return
            self._clip_waiting = True
            try:
                self.input.send_copy()
            except Exception as exc:
                log.warning("could not send Ctrl+C: %s", exc)
                self._clip_waiting = False
                self._clip_backup = None
                return
            self._clip_timer.start(1500)

        def _clipboard_changed(self) -> None:
            if self._clip_waiting:
                self._clip_waiting = False
                self._clip_timer.stop()
                QTimer.singleShot(50, self._hotkey_read)

        def _hotkey_timeout(self) -> None:
            if not self._clip_late:
                # No change yet: most likely nothing was selected, but a slow copy (network share) may still land.
                self._clip_late = True
                self._clip_presses = self.input.presses
                self._no_files_selected()
                self._clip_timer.start(3000)
                return
            self._clip_waiting = self._clip_late = False
            self._clip_backup = None

        def _hotkey_read(self) -> None:
            backup, self._clip_backup = self._clip_backup, None
            late, self._clip_late = self._clip_late, False
            if late and self.input.presses != self._clip_presses:
                return  # the user has done something since "No files selected": this copy is theirs
            clipboard = QApplication.clipboard()
            mime = clipboard.mimeData()
            files = [Path(u.toLocalFile()) for u in (mime.urls() if mime else []) if u.isLocalFile()]
            if backup is not None and (files or not late):  # a late copy of anything else is the user's own
                clipboard.setMimeData(backup)
            files = [f for f in files if f.exists()]
            if files:
                self.wheel.open_with(files, QCursor.pos(), click_mode=True)
            elif not late:
                self._no_files_selected()

        def _no_files_selected(self) -> None:
            self.toast.notify(_("No files selected"), _("Select files in your file manager, then press the shortcut."))

        # -- operations ---------------------------------------------------------------
        def run_operation(self, op: Operation, files: list[Path], params: dict | None = None) -> None:
            log.info("operation %s on %d file(s)", op.id, len(files))
            if op.instant:
                self._instant(op, files)
                return
            if op.dialog and params is None:
                self.open_dialog(op, files)
                return
            self.jobs.submit(op, files, params or {})

        def open_dialog(self, op: Operation, files: list[Path]) -> None:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            dlg = None
            try:
                dlg = dialogs.create(op.dialog, self, op, files)
                dlg.show_animated()
            except Exception as exc:
                log.exception("dialog %s failed", op.dialog)
                self.toast.notify(_("Something went wrong"), str(exc), "error")
                if dlg is not None:
                    dlg.close()
                return
            finally:
                QApplication.restoreOverrideCursor()
            dlg.accepted.connect(lambda params, op=op, files=files: self.jobs.submit(op, files, params))
            self._keep(dlg)

        def _keep(self, window) -> None:
            self.windows.append(window)
            window.destroyed.connect(lambda *_a, w=window: self.windows.remove(w) if w in self.windows else None)

        def _instant(self, op: Operation, files: list[Path]) -> None:
            key = op.id.split(":", 1)[1]
            try:
                if key == "float":
                    win = FloatWindow(files)
                    win.show_float()
                elif key == "copy":
                    mime = QMimeData()
                    urls = [QUrl.fromLocalFile(str(f)) for f in files]
                    mime.setUrls(urls)
                    gnome = "copy\n" + "\n".join(u.toString() for u in urls)
                    mime.setData("x-special/gnome-copied-files", gnome.encode("utf-8"))
                    mime.setText("\n".join(str(f) for f in files))
                    QApplication.clipboard().setMimeData(mime)
                    self.toast.notify(_("Copied"), _("Paste in any folder or app."))
                elif key == "copy_path":
                    QApplication.clipboard().setText("\n".join(str(f) for f in files))
                    self.toast.notify(_("Path copied"), str(files[0]) if len(files) == 1 else
                                      _("{n} paths").format(n=len(files)))
                elif key in ("move", "copy_to"):
                    title = _("Move to…") if key == "move" else _("Copy to…")
                    folder = QFileDialog.getExistingDirectory(None, title, str(files[0].parent))
                    if folder:
                        run = actions.move_to if key == "move" else actions.copy_to
                        job_op = registry.custom_op(key, op.label, op.verb, op.done,
                                                    lambda ctx, fs, params, run=run: run(ctx, fs, params),
                                                    per_file=False)
                        self.jobs.submit(job_op, files, {"folder": folder})
                elif key == "terminal":
                    actions.open_terminal(files[0])
                elif key == "reveal":
                    actions.reveal(files)
            except Exception as exc:
                log.exception("action %s failed", key)
                self.toast.notify(_("Something went wrong"), str(exc), "error")

        def _job_completed(self, job) -> None:
            if job.state == "failed":
                log.warning("job %s failed: %s", job.op.id, job.error)
            if job.state == "done" and self.settings.get("reveal_after") and job.result and job.result.outputs:
                actions.reveal(job.result.outputs)

        # -- windows ----------------------------------------------------------------
        def show_home(self) -> None:
            from rayonite.ui.home import HomeWindow

            if self.home is not None:
                try:
                    if self.home.isVisible():
                        self.home.raise_()
                        self.home.activateWindow()
                        return
                except RuntimeError:
                    pass
            self.home = HomeWindow(self)
            self.home.closed.connect(lambda: setattr(self, "home", None))
            self.home.show_animated()

        def show_settings(self) -> None:
            from rayonite.ui.settings_window import SettingsWindow

            if self.settings_window is not None:
                try:
                    self.settings_window.raise_()
                    self.settings_window.activateWindow()
                    return
                except RuntimeError:
                    pass
            self.settings_window = SettingsWindow(self)
            self.settings_window.closed.connect(lambda: setattr(self, "settings_window", None))
            self.settings_window.show_animated()

        def apply_theme(self) -> None:
            theme_mod.set_theme(self.settings.get("theme"))
            self.app.setStyleSheet(theme_mod.stylesheet())
            for widget in QApplication.topLevelWidgets():
                if hasattr(widget, "_shadow"):
                    widget._shadow = None
                widget.update()
                for child in widget.findChildren(QObject):
                    if hasattr(child, "update"):
                        child.update()
            self.wheel._shadow_cache.clear()

        # -- orb & tray -------------------------------------------------------------
        def orb_wanted(self) -> bool:
            choice = self.settings.get("show_orb")
            if choice is None:
                return not self.input.active
            return bool(choice)

        def update_orb(self) -> None:
            if self.orb_wanted():
                if self.orb is None:
                    self.orb = Orb()
                    self.orb.clicked.connect(self.show_home)
                    self.orb.files_entered.connect(self._orb_files_entered)
                    self.orb.menu_requested.connect(lambda pos: orb_menu(self.orb, self).exec(pos))
                self.orb.show_orb()
            elif self.orb is not None:
                self.orb.hide()

        def set_orb(self, visible: bool) -> None:
            self.settings.set("show_orb", visible)
            self.update_orb()

        def _setup_tray(self) -> None:
            if not QSystemTrayIcon.isSystemTrayAvailable():
                return
            self.tray = QSystemTrayIcon(appicon.tray_icon(), self)
            self.tray.setToolTip(APP_NAME)
            menu = QMenu()
            menu.addAction(_("Open Rayonite"), self.show_home)
            orb_action = QAction(_("Floating orb"), menu)
            orb_action.setCheckable(True)
            orb_action.setChecked(self.orb_wanted())
            orb_action.toggled.connect(self.set_orb)
            menu.addAction(orb_action)
            pause = QAction(_("Pause shortcuts"), menu)
            pause.setCheckable(True)
            pause.toggled.connect(lambda v: (setattr(self, "paused", v), setattr(self.input, "paused", v)))
            menu.addAction(pause)
            menu.addAction(_("Settings…"), self.show_settings)
            menu.addSeparator()
            menu.addAction(_("Quit Rayonite"), self.quit)
            self.tray.setContextMenu(menu)
            self.tray.activated.connect(lambda reason: self.show_home()
                                        if reason == QSystemTrayIcon.ActivationReason.Trigger else None)
            self._tray_menu = menu
            self.tray.show()

        # -- messages from other launches -----------------------------------------------
        def handle_message(self, msg: dict, first: bool = False) -> None:
            cmd = msg.get("cmd")
            if cmd == "open":
                files = [Path(f) for f in msg.get("files", []) if Path(f).exists()]
                if files:
                    mode = msg.get("mode")
                    last = self._cli_open
                    if (last and time.monotonic() - last[0] < 3.0 and last[1] == mode and self.wheel.state == "open"
                            and self.wheel.click_mode and self.wheel.files == last[2]):
                        # Explorer starts one process per selected file: stragglers join the open wheel.
                        files = last[2] + [f for f in files if f not in last[2]]
                    self.wheel.close_wheel(immediate=True)
                    self.wheel.open_with(files, QCursor.pos(), mode=mode, click_mode=True)
                    self._cli_open = (time.monotonic(), mode, files)
            elif cmd == "settings":
                self.show_settings()
            elif cmd == "orb":
                self.set_orb(True)
            elif cmd == "quit":
                self.quit()
            elif cmd == "show":
                self.show_home()
            elif cmd == "background" and first and self.settings.get("first_run"):
                self.show_home()
            if first:
                self.settings.set("first_run", False)

        def quit(self) -> None:
            self.jobs.cancel_all()
            self.input.stop()
            if self.tray:
                self.tray.hide()
            self.app.quit()

    return Controller


def _foreground_fullscreen() -> bool:
    """Windows: is a full-screen app (game, video) in front? Then stay out of the way."""
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd or hwnd in (user32.GetDesktopWindow(), user32.GetShellWindow()):
            return False
        cls = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(hwnd, cls, 64)
        if cls.value in ("Progman", "WorkerW", "CabinetWClass"):
            return False
        # Maximized windows overhang the screen by their invisible borders: full-screen ones have no frame.
        style = user32.GetWindowLongW(hwnd, -16)
        ws_caption, ws_thickframe = 0x00C00000, 0x00040000
        if (style & ws_caption) == ws_caption or style & ws_thickframe:
            return False
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        monitor = user32.MonitorFromWindow(hwnd, 2)

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                        ("dwFlags", wintypes.DWORD)]

        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        user32.GetMonitorInfoW(monitor, ctypes.byref(info))
        m = info.rcMonitor
        return (rect.left <= m.left and rect.top <= m.top and rect.right >= m.right and rect.bottom >= m.bottom)
    except Exception:
        return False


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def run_headless(target: str, paths: list[str]) -> int:
    """`rayonite --convert png a.jpg b.heic`: convert without showing anything."""
    if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QGuiApplication

    from rayonite.engine import registry
    from rayonite.engine.base import Context, EngineError
    from rayonite.i18n import set_language

    QGuiApplication.instance() or QGuiApplication([sys.argv[0]])
    set_language(settings().get("language"))
    status = 0
    for raw in paths:
        path = Path(raw).expanduser().resolve()
        if not path.is_file():
            print(f"{raw}: file not found", file=sys.stderr)
            status = 1
            continue
        ops = {op.id: op for op in registry.convert_ops([path])}
        op = ops.get(f"convert:{target.lower().lstrip('.')}")
        if op is None:
            print(f"{path.name}: cannot convert to {target.upper()}", file=sys.stderr)
            status = 1
            continue
        ctx = Context()
        try:
            result = registry.run_operation(ctx, op, [path], {})
            for out in result.outputs:
                print(out)
        except EngineError as exc:
            ctx.rollback()
            print(f"{path.name}: {exc}", file=sys.stderr)
            status = 1
        finally:
            ctx.finish()
    return status


def print_supported_formats() -> None:
    """Print the input formats Rayonite knows about, one line per category.

    Added for the --list-formats option: it was not easy to find what the app
    accepts without reading the source, so this prints it straight away.
    """
    from rayonite.filetypes import _EXTENSIONS

    labels = {
        "image": "Images",
        "video": "Videos",
        "audio": "Audio",
        "pdf": "PDF",
        "document": "Documents",
        "slides": "Slides",
        "sheet": "Spreadsheets",
        "subtitle": "Subtitles",
        "archive": "Archives",
        "data": "Data",
    }
    for category, extensions in _EXTENSIONS.items():
        label = labels.get(category, category)
        print(f"{label}: " + ", ".join("." + ext for ext in extensions))


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    args = parse_args(argv)
    if args.list_formats:
        print_supported_formats()
        return 0
    _setup_logging()
    if args.convert:
        return run_headless(args.convert, args.files)

    from rayonite import platform

    if platform.session_type() == "wayland" and "QT_QPA_PLATFORM" not in os.environ:
        # XWayland lets us place the wheel under the cursor and see more drags.
        os.environ["QT_QPA_PLATFORM"] = "xcb;wayland"

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QApplication

    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication.instance() or QApplication([sys.argv[0]])
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setDesktopFileName("rayonite")
    app.setQuitOnLastWindowClosed(False)

    from rayonite.single_instance import InstanceServer, send_to_running

    message = message_from_args(args)
    if send_to_running(message):
        return 0
    if message.get("cmd") == "quit":
        return 0
    server = InstanceServer()
    deadline = time.monotonic() + 10
    while not server.claim():
        # Another launch won the race (Explorer starts one per selected file): hand it our files once it listens.
        if send_to_running(message):
            return 0
        if time.monotonic() > deadline:
            log.warning("another instance holds the lock but does not answer")
            return 1
        time.sleep(0.1)

    from rayonite.i18n import set_language
    from rayonite.ui import appicon, theme, workers

    set_language(settings().get("language"))
    theme.load_fonts()
    theme.set_theme(settings().get("theme"))
    app.setStyleSheet(theme.stylesheet())
    app.setWindowIcon(appicon.icon())
    workers.init()

    if not server.listen():
        log.warning("could not start the single-instance server")
    Controller = _make_controller_class()
    controller = Controller(app)
    server.message.connect(controller.handle_message)
    controller.handle_message(message, first=True)
    log.info("%s %s started (%s)", APP_NAME, __version__, platform.session_type())
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
