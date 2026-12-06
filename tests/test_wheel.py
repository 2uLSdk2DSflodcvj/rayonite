"""Regression tests for the wheel, triggers, hotkey and single-instance review fixes (offscreen Qt)."""

from __future__ import annotations

import ctypes
import math
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QMimeData, QPoint, QPointF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QWidget

from rayonite.engine import registry

ACTIONS = Qt.DropAction.CopyAction | Qt.DropAction.MoveAction
LEFT = Qt.MouseButton.LeftButton
NO_MODS = Qt.KeyboardModifier.NoModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier


@pytest.fixture
def wheel(qapp):
    from rayonite.ui import theme, workers
    from rayonite.ui.wheel import WheelWindow

    theme.load_fonts()
    workers.init()
    w = WheelWindow()
    yield w
    w.close_wheel(immediate=True)
    w.deleteLater()


@pytest.fixture
def controller(qapp):
    from rayonite.app import _make_controller_class
    from rayonite.config import settings
    from rayonite.ui import theme, workers

    theme.load_fonts()
    workers.init()
    settings().set("trigger_enabled", False)  # never hook the real mouse and keyboard
    ctl = _make_controller_class()(qapp)
    yield ctl
    ctl.jobs.cancel_all()
    ctl.input.stop()
    ctl.wheel.close_wheel(immediate=True)
    for window in [*ctl.windows, ctl.orb, ctl.wheel, ctl.toast]:
        if isinstance(window, QWidget):
            window.hide()
            window.deleteLater()
    ctl.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _mime(files: list[Path]) -> QMimeData:
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(f)) for f in files])
    return mime


def _send(widget, event):
    QApplication.sendEvent(widget, event)
    return event


def _enter(w, mime: QMimeData, pos: QPoint | None = None, mods=NO_MODS, buttons=LEFT):
    return _send(w, QDragEnterEvent(pos or w.c.toPoint(), ACTIONS, mime, buttons, mods))


def _drop(w, mime: QMimeData, pos: QPointF):
    return _send(w, QDropEvent(pos, ACTIONS, mime, LEFT, NO_MODS))


def _key(w, key, mods=NO_MODS, text: str = "", release: bool = False) -> None:
    kind = QEvent.Type.KeyRelease if release else QEvent.Type.KeyPress
    _send(w, QKeyEvent(kind, key, mods, text))


def _segment_point(w, index: int) -> QPointF:
    angle = -math.pi / 2 + index * 2 * math.pi / len(w.segments)
    r = (w.ri + w.ro) / 2
    return QPointF(w.c.x() + r * math.cos(angle), w.c.y() + r * math.sin(angle))


def _wait_for(predicate, timeout: float = 2.0) -> bool:
    end = time.monotonic() + timeout
    while not predicate() and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.005)
    return bool(predicate())


# -- wheel sessions nobody else will end ---------------------------------------------------------

def test_untracked_wheel_closes_after_the_drag_leaves(wheel, workdir):
    wheel.release_tracked = lambda: False  # e.g. Wayland, or shortcuts paused
    wheel.arm(QPoint(500, 400), registry.CONVERT)
    assert wheel._release_timer.isActive()  # gives up if no file drag ever reaches it
    mime = _mime([workdir / "photo.jpg"])
    _enter(wheel, mime)
    assert wheel.state == "open" and not wheel._release_timer.isActive()
    _send(wheel, QDragLeaveEvent())
    _enter(wheel, mime)  # coming back in time keeps it open
    assert not wheel._release_timer.isActive()
    _send(wheel, QDragLeaveEvent())
    assert _wait_for(lambda: wheel.state != "open")


def test_tracked_wheel_waits_for_the_release(wheel, workdir):
    wheel.arm(QPoint(500, 400), registry.CONVERT)
    assert not wheel._release_timer.isActive()
    _enter(wheel, _mime([workdir / "photo.jpg"]))
    _send(wheel, QDragLeaveEvent())
    assert wheel.state == "open" and not wheel._release_timer.isActive()


def test_right_button_drag_closes_after_leaving(wheel, workdir):
    # The listener runs but follows the left button only (e.g. a right-drag over Home's drop zone).
    wheel.arm(QPoint(500, 400), registry.CONVERT)
    _enter(wheel, _mime([workdir / "photo.jpg"]), buttons=Qt.MouseButton.RightButton)
    assert wheel.state == "open"
    _send(wheel, QDragLeaveEvent())
    assert _wait_for(lambda: wheel.state != "open")


def test_web_links_neither_arm_nor_hold_the_wheel(controller, workdir):
    link = QMimeData()
    link.setUrls([QUrl("https://example.com/picture.png")])
    event = _send(controller.orb, QDragEnterEvent(QPoint(48, 48), ACTIONS, link, LEFT, NO_MODS))
    assert not event.isAccepted() and controller.wheel.state == "idle"
    controller.wheel.arm(QPoint(400, 400), registry.CONVERT)  # e.g. a Shift+drag of a link
    event = _enter(controller.wheel, link)
    assert not event.isAccepted() and controller.wheel.state == "idle"

    files = _mime([workdir / "photo.jpg"])
    event = _send(controller.orb, QDragEnterEvent(QPoint(48, 48), ACTIONS, files, LEFT, NO_MODS))
    assert event.isAccepted() and controller.wheel.state == "armed"
    assert controller.wheel._release_timer.isActive()  # no global listener in tests


def test_click_on_a_leftover_armed_wheel_closes_it(wheel):
    wheel.arm(QPoint(500, 400), registry.CONVERT)
    centre = QPointF(wheel.c)
    _send(wheel, QMouseEvent(QEvent.Type.MouseButtonPress, centre, wheel.mapToGlobal(centre), LEFT, LEFT, NO_MODS))
    assert wheel.state == "idle"


# -- stale operations and closing wheels ------------------------------------------------------------

def test_files_dragged_onto_an_open_wheel_get_their_own_operations(wheel, workdir):
    chosen = []
    wheel.chosen.connect(lambda op, files: chosen.append((op.id, files)))
    wheel.open_with([workdir / "photo.jpg"], QPoint(400, 400), click_mode=True)
    notes = workdir / "plain.txt"
    mime = _mime([notes])
    _enter(wheel, mime, _segment_point(wheel, 0).toPoint())
    assert wheel.files == [notes] and not wheel.click_mode
    ids = {op.id for op in registry.ops_for(wheel.mode, [notes])}
    assert {s.op.id for s in wheel.segments if s.op} <= ids
    _drop(wheel, mime, _segment_point(wheel, 0))
    assert chosen == [(wheel.segments[0].op.id, [notes])]


def test_rebuilt_wheel_still_closes_on_release(wheel, workdir):
    wheel.open_with([workdir / "photo.jpg"], QPoint(400, 400), click_mode=True)
    mime = _mime([workdir / "photo.jpg"])
    _enter(wheel, mime)
    wheel.bar_s.snap(1.0)
    _drop(wheel, mime, QPointF(wheel.chip_rects()[1].center()))  # a drop on a mode chip: pick by clicking
    assert wheel._drop_seen and wheel.click_mode and wheel.mode == registry.TOOLS
    _enter(wheel, _mime([workdir / "plain.txt"]))  # then another file is dragged over it
    wheel.global_release()  # ...and dropped elsewhere
    assert _wait_for(lambda: wheel.state != "open")


def test_a_closing_wheel_refuses_new_drags(wheel, workdir):
    chosen = []
    wheel.chosen.connect(lambda op, files: chosen.append(op.id))
    mime = _mime([workdir / "photo.jpg"])
    wheel.arm(QPoint(500, 400), registry.CONVERT)
    _enter(wheel, mime, mods=SHIFT)
    _drop(wheel, mime, _segment_point(wheel, 0))
    assert len(chosen) == 1
    wheel.open_s.snap(1.0)
    wheel.close_wheel()
    assert wheel.state == "closing"
    other = _mime([workdir / "plain.txt"])
    _enter(wheel, other)  # another drag, with no key held, passes over the fading wheel
    assert not _send(wheel, QDragMoveEvent(_segment_point(wheel, 0).toPoint(), ACTIONS, other, LEFT,
                                           NO_MODS)).isAccepted()
    _drop(wheel, other, _segment_point(wheel, 0))
    assert wheel.state == "closing" and len(chosen) == 1 and wheel.files == [workdir / "photo.jpg"]
    # A modifier pressed during such a drag arms the wheel: the drag is already over it, so only moves follow.
    _enter(wheel, other)
    wheel.arm(QPoint(500, 400), registry.TOOLS)
    _send(wheel, QDragMoveEvent(wheel.c.toPoint(), ACTIONS, other, LEFT, SHIFT))
    assert wheel.state == "open" and wheel.files == [workdir / "plain.txt"] and wheel.mode == registry.TOOLS


# -- keyboard ----------------------------------------------------------------------------------

def test_modifier_switches_only_when_tapped_alone(wheel, workdir):
    chosen = []
    wheel.chosen.connect(lambda op, files: chosen.append(op.id))
    wheel.open_with([workdir / "photo.jpg"], QPoint(400, 400), mode=registry.TOOLS, click_mode=True)
    # Shift+Tab steps back from Tools to Convert instead of landing on Actions.
    _key(wheel, Qt.Key.Key_Shift, SHIFT)
    _key(wheel, Qt.Key.Key_Backtab, SHIFT)
    _key(wheel, Qt.Key.Key_Backtab, SHIFT, release=True)
    _key(wheel, Qt.Key.Key_Shift, release=True)
    assert wheel.mode == registry.CONVERT
    # A Ctrl tap opens the Tools wheel.
    _key(wheel, Qt.Key.Key_Control, Qt.KeyboardModifier.ControlModifier)
    _key(wheel, Qt.Key.Key_Control, release=True)
    assert wheel.mode == registry.TOOLS
    # AZERTY: "1" is Shift+&, and must pick the first tool.
    first = wheel.segments[0].op.id
    _key(wheel, Qt.Key.Key_Shift, SHIFT)
    _key(wheel, Qt.Key.Key_1, SHIFT, "1")
    assert chosen == [first] and wheel.mode == registry.TOOLS


def test_dwell_counts_real_time_whatever_the_animation_speed(wheel, workdir):
    from rayonite.config import settings
    from rayonite.ui.wheel import DWELL_SECONDS

    settings().set("reduce_motion", True)
    mime = _mime([workdir / "doc.pdf"])
    wheel.arm(QPoint(500, 400), registry.CONVERT)
    _enter(wheel, mime)
    more = len(wheel.segments) - 1
    assert wheel.segments[more].more
    _send(wheel, QDragMoveEvent(_segment_point(wheel, more).toPoint(), ACTIONS, mime, LEFT, NO_MODS))
    assert wheel.dwell_target == ("more", more)
    wheel.anim.time += 5 * DWELL_SECONDS  # the animation clock runs faster with reduced motion
    wheel._dwell_tick()
    assert wheel.page == 0
    wheel.dwell_started -= DWELL_SECONDS  # real time passes
    wheel._dwell_tick()
    assert wheel.page == 1


# -- controller -----------------------------------------------------------------------------------

def test_chosen_operation_runs_after_the_drop_returns(controller, workdir, monkeypatch):
    from PySide6.QtWidgets import QFileDialog

    asked = []
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: asked.append(args) or "")
    wheel = controller.wheel
    photo = workdir / "photo.jpg"
    wheel.open_with([photo], QPoint(400, 400), mode=registry.ACTIONS, click_mode=True)
    index = next(i for i, s in enumerate(wheel.segments) if s.op and s.op.id == "action:move")
    mime = _mime([photo])
    _enter(wheel, mime)
    _drop(wheel, mime, _segment_point(wheel, index))
    assert not asked  # the folder picker must not open inside the drop handler
    assert _wait_for(lambda: asked)


def test_dialog_that_fails_to_show_is_closed_and_reported(controller, workdir, monkeypatch):
    from rayonite.ui import dialogs

    class Broken(QWidget):
        accepted = Signal(dict)

        def show_animated(self):
            self.show()
            raise RuntimeError("no screen")

    made, toasts = [], []
    monkeypatch.setattr(dialogs, "create", lambda *args: made.append(Broken()) or made[-1])
    monkeypatch.setattr(controller.toast, "notify", lambda title, text="", kind="info": toasts.append(text))
    op = next(op for op in registry.tool_ops([workdir / "photo.jpg"]) if op.dialog)
    controller.open_dialog(op, [workdir / "photo.jpg"])
    assert toasts == ["no screen"] and controller.windows == [] and not made[0].isVisible()


def test_late_per_file_launches_join_the_open_wheel(controller, workdir):
    a, b, c = workdir / "photo.jpg", workdir / "alpha.png", workdir / "anim.gif"
    controller.handle_message({"cmd": "open", "files": [str(a)], "mode": None}, first=True)
    controller.handle_message({"cmd": "open", "files": [str(b), str(c), str(a)], "mode": None})
    assert controller.wheel.files == [a, b, c]
    controller.wheel.close_wheel(immediate=True)  # used or dismissed: the next launch starts afresh
    controller.handle_message({"cmd": "open", "files": [str(b)], "mode": None})
    assert controller.wheel.files == [b]


def test_listener_dying_at_start_brings_back_the_orb(controller):
    stopped = []

    class Dead:
        def is_alive(self):
            return False

        def stop(self):
            stopped.append(self)  # pynput's would wait forever for a listener that never became ready

    listener = controller.input
    listener.active = True
    controller.update_orb()
    assert not controller.orb.isVisible()
    listener._mouse, listener._keyboard = Dead(), Dead()  # e.g. an X server without RECORD
    failed = []
    listener.failed.connect(failed.append)
    listener._check_alive()
    assert failed and not listener.active and controller.orb.isVisible()
    assert stopped == []


def test_closed_home_window_ignores_finished_jobs(controller, monkeypatch):
    from rayonite.ui.home import HomeWindow

    errors = []
    monkeypatch.setattr(sys, "excepthook", lambda kind, exc, tb: errors.append(exc))
    for _ in range(2):
        home = HomeWindow(controller)
        home.show()
        home.close()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    controller.jobs.completed.emit(SimpleNamespace(state="done", op=None, result=None))
    assert errors == []


# -- keyboard shortcut ----------------------------------------------------------------------------

@pytest.fixture
def hotkey(controller, monkeypatch):
    from rayonite import platform

    seen = SimpleNamespace(toasts=[], copies=[])

    def copy():
        seen.copies.append(True)
        controller.input.presses += 2  # the listener sees our own Ctrl+C too

    monkeypatch.setattr(controller.toast, "notify", lambda title, *args: seen.toasts.append(title))
    monkeypatch.setattr(controller.input, "modifiers_held", lambda: False)
    monkeypatch.setattr(controller.input, "send_copy", copy)
    monkeypatch.setattr(platform, "file_manager_focused", lambda: True)
    return seen


def _clipboard_files(files: list[Path]) -> None:
    QApplication.clipboard().setMimeData(_mime(files))


def _hotkey_times_out(controller) -> None:
    controller._clip_timer.stop()
    controller._hotkey_timeout()


def test_hotkey_ignores_files_already_on_the_clipboard(controller, hotkey, workdir):
    _clipboard_files([workdir / "photo.jpg"])
    controller._hotkey()
    assert _wait_for(lambda: hotkey.copies)
    _hotkey_times_out(controller)  # Ctrl+C copied nothing
    assert hotkey.toasts == ["No files selected"] and controller.wheel.state == "idle"
    _hotkey_times_out(controller)  # ...and nothing came late either
    assert controller._clip_backup is None and hotkey.toasts == ["No files selected"]


def test_hotkey_copy_landing_after_the_reminder(controller, hotkey, workdir):
    photo = workdir / "photo.jpg"
    clipboard = QApplication.clipboard()
    clipboard.setText("USER TEXT")
    controller._hotkey()
    assert _wait_for(lambda: hotkey.copies)
    _hotkey_times_out(controller)
    _clipboard_files([photo])  # the file manager answers at last (network share)
    assert _wait_for(lambda: controller.wheel.state == "open")
    assert controller.wheel.files == [photo] and clipboard.text() == "USER TEXT"

    controller.wheel.close_wheel(immediate=True)
    controller._hotkey()
    assert _wait_for(lambda: len(hotkey.copies) == 2)
    _hotkey_times_out(controller)
    clipboard.setText("COPIED BY THE USER")  # after the reminder: their own copy, not ours
    assert _wait_for(lambda: controller._clip_backup is None)  # read, and left alone
    assert clipboard.text() == "COPIED BY THE USER" and controller.wheel.state == "idle"

    controller._hotkey()
    assert _wait_for(lambda: len(hotkey.copies) == 3)
    _hotkey_times_out(controller)
    controller.input._on_press(SimpleNamespace(char="c"))  # the user selects a file and presses Ctrl+C
    _clipboard_files([photo])
    assert _wait_for(lambda: controller._clip_backup is None)
    assert controller.wheel.state == "idle" and clipboard.mimeData().urls() == [QUrl.fromLocalFile(str(photo))]


def test_hotkey_waits_for_a_slow_copy_and_restores_the_clipboard(controller, hotkey, workdir, monkeypatch):
    photo = workdir / "photo.jpg"
    clipboard = QApplication.clipboard()
    clipboard.setText("USER TEXT")

    def slow_copy():
        hotkey.copies.append(True)
        QTimer.singleShot(400, lambda: _clipboard_files([photo]))

    monkeypatch.setattr(controller.input, "send_copy", slow_copy)
    controller._hotkey()
    controller._hotkey()  # pressed again while the first press is still handled
    assert _wait_for(lambda: controller.wheel.state == "open")
    assert hotkey.copies == [True] and controller.wheel.files == [photo]
    assert clipboard.text() == "USER TEXT"


def test_hotkey_sends_no_ctrl_c_outside_file_managers(controller, hotkey, monkeypatch):
    from rayonite import platform

    monkeypatch.setattr(platform, "file_manager_focused", lambda: False)  # e.g. a terminal
    controller._hotkey()
    assert _wait_for(lambda: hotkey.toasts)
    assert hotkey.copies == [] and controller._clip_backup is None


def test_hotkey_survives_a_file_it_cannot_check(controller, hotkey, workdir, monkeypatch):
    photo = workdir / "photo.jpg"
    real_exists = Path.exists

    def exists(path, *args, **kwargs):
        if path == photo:
            raise PermissionError(13, "Access is denied", str(path))  # Python 3.13 re-raises it
        return real_exists(path, *args, **kwargs)

    errors = []
    monkeypatch.setattr(sys, "excepthook", lambda kind, exc, tb: errors.append(exc))
    monkeypatch.setattr(Path, "exists", exists)
    clipboard = QApplication.clipboard()
    clipboard.setText("USER TEXT")
    controller._hotkey()
    assert _wait_for(lambda: hotkey.copies)
    _clipboard_files([photo])
    assert _wait_for(lambda: errors)
    assert controller._clip_backup is None and clipboard.text() == "USER TEXT"
    controller._hotkey()  # the next press still works
    assert _wait_for(lambda: len(hotkey.copies) == 2)


# -- global input --------------------------------------------------------------------------------

def test_modifiers_released_out_of_sight_are_forgotten(qapp, monkeypatch):
    from rayonite import trigger

    down: set[int] = set()
    user32 = SimpleNamespace(GetAsyncKeyState=lambda vk: 0x8000 if vk in down else 0)
    monkeypatch.setattr(trigger, "IS_WINDOWS", True)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
    listener = trigger.GlobalInput()
    armed = []
    listener.drag_armed.connect(armed.append)
    left = SimpleNamespace(name="left")
    # Ctrl+Alt+Del: the key-ups happen on the secure desktop, out of the hook's sight.
    listener._on_press(SimpleNamespace(name="ctrl_l"))
    listener._on_press(SimpleNamespace(name="alt_l"))
    listener._on_click(10, 10, left, True)
    listener._on_move(40, 40)
    assert armed == [] and not listener.modifiers_held()
    listener._on_click(40, 40, left, False)
    down.add(0x11)
    listener._on_press(SimpleNamespace(name="ctrl_l"))
    listener._on_click(10, 10, left, True)
    listener._on_move(40, 40)
    assert armed == ["tools"]


def test_stuck_modifiers_do_not_complete_the_shortcut(qapp, monkeypatch):
    from collections import namedtuple

    from rayonite import trigger

    Key = namedtuple("Key", "name")

    class HotKey:  # pynput.keyboard.HotKey, which cannot be imported without a display
        def __init__(self, keys, on_activate):
            self._keys, self._state, self._on_activate = set(keys), set(), on_activate

        @staticmethod
        def parse(combo):
            return [Key(part.strip("<>")) for part in combo.split("+")]

        def press(self, key):
            if key in self._keys and key not in self._state:
                self._state.add(key)
                if self._state == self._keys:
                    self._on_activate()

        def release(self, key):
            self._state.discard(key)

    down: set[int] = set()
    user32 = SimpleNamespace(GetAsyncKeyState=lambda vk: 0x8000 if vk in down else 0)
    monkeypatch.setattr(trigger, "IS_WINDOWS", True)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
    monkeypatch.setitem(sys.modules, "pynput", SimpleNamespace(keyboard=SimpleNamespace(HotKey=HotKey)))
    listener = trigger.GlobalInput()
    listener._keyboard = SimpleNamespace(canonical=lambda key: Key(key.name.removesuffix("_l")))
    listener._configure_hotkey()
    fired = []
    listener.hotkey.connect(lambda: fired.append(True))
    ctrl, alt, space = Key("ctrl_l"), Key("alt_l"), Key("space")
    listener._on_press(ctrl)
    listener._on_press(alt)  # Ctrl+Alt+Del: their key-ups happen on the secure desktop
    for _ in range(3):
        listener._on_press(space)
        listener._on_release(space)
    assert fired == []
    # A real Ctrl+Alt+Space: Windows updates a key's state only after the hook has seen it.
    for key, vk in ((ctrl, 0x11), (alt, 0x12)):
        listener._on_press(key)
        down.add(vk)
    listener._on_press(space)
    assert fired == [True]


def test_desktop_and_plain_window_managers_allow_the_copy(monkeypatch):
    pytest.importorskip("Xlib.display")
    from Xlib import display

    from rayonite import platform

    class Window:
        def __init__(self, parent=None, wm_class=None):
            self.parent, self.wm_class = parent, wm_class

        def get_wm_class(self):
            return self.wm_class

        def query_tree(self):
            return SimpleNamespace(parent=self.parent)

        def get_full_property(self, atom, kind):
            return None  # no _NET_ACTIVE_WINDOW (twm, plain dwm), no window type

    root = Window()
    focus = SimpleNamespace(focus=None)
    monkeypatch.setattr(platform, "IS_WINDOWS", False)
    monkeypatch.setattr(display, "Display", lambda: SimpleNamespace(
        screen=lambda: SimpleNamespace(root=root), intern_atom=lambda name: name,
        get_input_focus=lambda: focus, close=lambda: None))
    for wm_class, expected in ((("plasmashell", "plasmashell"), True), (("konsole", "konsole"), False)):
        focus.focus = Window(Window(root, wm_class))  # focus on a child of the application's window
        assert platform.file_manager_focused() is expected


def test_maximized_windows_are_not_full_screen(monkeypatch):
    from rayonite import app

    def get_window_rect(hwnd, ref):
        ref._obj.left, ref._obj.top, ref._obj.right, ref._obj.bottom = -8, -8, 1928, 1088  # invisible borders

    def get_monitor_info(monitor, ref):
        m = ref._obj.rcMonitor
        m.left, m.top, m.right, m.bottom = 0, 0, 1920, 1080  # auto-hide taskbar: work area = monitor
        return 1

    style = {"value": 0x15CF0000}  # WS_OVERLAPPEDWINDOW | WS_VISIBLE | WS_MAXIMIZE
    user32 = SimpleNamespace(
        GetForegroundWindow=lambda: 42, GetDesktopWindow=lambda: 1, GetShellWindow=lambda: 2,
        GetClassNameW=lambda hwnd, buf, size: setattr(buf, "value", "Chrome_WidgetWin_1"),
        GetWindowLongW=lambda hwnd, index: style["value"], GetWindowRect=get_window_rect,
        MonitorFromWindow=lambda hwnd, flags: 7, GetMonitorInfoW=get_monitor_info)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
    assert not app._foreground_fullscreen()
    style["value"] = 0x90000000 - (1 << 32)  # WS_POPUP | WS_VISIBLE, as the signed LONG Windows returns
    assert app._foreground_fullscreen()


# -- single instance -------------------------------------------------------------------------------

@pytest.fixture
def runtime_dir(tmp_path, monkeypatch):
    if sys.platform == "win32":
        pytest.skip("Unix socket location")
    path = tmp_path / "run"
    path.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(path))
    return path


def test_instance_endpoint_is_private_and_exclusive(qapp, runtime_dir):
    from rayonite.single_instance import InstanceServer, send_to_running, server_name

    assert Path(server_name()).parent == runtime_dir  # not in the shared temp folder
    server = InstanceServer()
    assert server.claim() and server.listen()
    try:
        assert not InstanceServer().claim()  # a concurrent launch cannot become a second instance
        got = []
        server.message.connect(got.append)
        assert send_to_running({"cmd": "show"})
        assert _wait_for(lambda: got) and got == [{"cmd": "show"}]
    finally:
        server.server.close()
        server._lock.unlock()


def test_lock_left_by_a_crash_is_taken_over(qapp, runtime_dir):
    from rayonite.single_instance import InstanceServer

    lock = runtime_dir / "rayonite.lock"
    code = ("import os, sys\nfrom PySide6.QtCore import QLockFile\nlock = QLockFile(sys.argv[1])\n"
            "assert lock.tryLock(0)\nos._exit(0)")  # dies holding the lock
    subprocess.run([sys.executable, "-c", code, str(lock)], check=True, timeout=60)
    assert lock.exists()
    server = InstanceServer()
    assert server.claim()
    server._lock.unlock()


def test_instance_that_cannot_listen_lets_later_launches_start(qapp, runtime_dir, monkeypatch):
    from rayonite import single_instance

    monkeypatch.setattr(single_instance, "server_name", lambda: str(runtime_dir / "missing" / "rayonite.sock"))
    server = single_instance.InstanceServer()
    assert server.claim() and not server.listen()
    later = single_instance.InstanceServer()
    assert later.claim()  # instead of waiting for an answer that never comes, then giving up
    later._lock.unlock()


def test_each_windows_session_has_its_own_instance(qapp, tmp_path, monkeypatch):
    from rayonite import single_instance

    session = SimpleNamespace(id=1)

    def process_id_to_session_id(pid, ref):
        ref._obj.value = session.id
        return 1

    kernel32 = SimpleNamespace(GetCurrentProcessId=lambda: 4321, ProcessIdToSessionId=process_id_to_session_id)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(kernel32=kernel32), raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    console = single_instance.InstanceServer()
    session.id = 2  # the same user over Remote Desktop
    remote = single_instance.InstanceServer()
    try:
        assert console.claim() and remote.claim()
        assert single_instance.server_name().endswith("-2")
    finally:
        console._lock.unlock()
        remote._lock.unlock()
