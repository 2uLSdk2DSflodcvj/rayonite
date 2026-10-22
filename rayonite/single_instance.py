"""Make sure only one Rayonite runs per user; later launches forward their files."""

from __future__ import annotations

import getpass
import hashlib
import json
import os
import sys
from pathlib import Path

from PySide6.QtCore import QByteArray, QLockFile, QObject, QStandardPaths, QTimer, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from rayonite.config import config_dir


def runtime_dir() -> Path:
    """A per-user folder other users cannot write to (a name in the shared /tmp could be taken over)."""
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        if not local:
            return config_dir()
        path = Path(local) / "Rayonite"
        path.mkdir(parents=True, exist_ok=True)
        return path
    # $XDG_RUNTIME_DIR, or a private /tmp/runtime-<user>; empty if neither is safe.
    runtime = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.RuntimeLocation)
    return Path(runtime) if runtime else config_dir()


def _session_id() -> int | None:
    """Windows logon session: one user can be logged on twice (Remote Desktop), with an instance in each."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        session = wintypes.DWORD()
        if kernel32.ProcessIdToSessionId(kernel32.GetCurrentProcessId(), ctypes.byref(session)):
            return session.value
    except Exception:
        pass
    return None


def _session_suffix() -> str:
    session = _session_id()
    return "" if session is None else f"-{session}"


def server_name() -> str:
    if sys.platform != "win32":
        return str(runtime_dir() / "rayonite.sock")
    # Pipe names are machine-wide: one per user and session, and send_to_running checks the server's session.
    try:
        user = getpass.getuser()
    except Exception:
        user = "user"
    return "rayonite-" + hashlib.sha1(user.encode("utf-8")).hexdigest()[:12] + _session_suffix()


def _server_in_our_session(socket: QLocalSocket) -> bool:
    ours = _session_id()
    try:
        import ctypes
        from ctypes import wintypes

        theirs = wintypes.ULONG()
        if ours is None or not ctypes.windll.kernel32.GetNamedPipeServerSessionId(
                wintypes.HANDLE(socket.socketDescriptor()), ctypes.byref(theirs)):
            return True
        return theirs.value == ours
    except Exception:
        return True


def send_to_running(message: dict, timeout_ms: int = 800) -> bool:
    """Deliver a message to an already running instance. False if none answers."""
    socket = QLocalSocket()
    socket.connectToServer(server_name())
    if not socket.waitForConnected(timeout_ms):
        return False
    if sys.platform == "win32":
        if not _server_in_our_session(socket):
            socket.abort()
            return False
        try:
            import ctypes

            ctypes.windll.user32.AllowSetForegroundWindow(-1)  # let the running instance take focus
        except Exception:
            pass
    socket.write(QByteArray(json.dumps(message).encode("utf-8") + b"\n"))
    socket.flush()
    socket.waitForBytesWritten(timeout_ms)
    socket.disconnectFromServer()
    return True


class InstanceServer(QObject):
    message = Signal(dict)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.server.newConnection.connect(self._accept)
        self._batch: dict | None = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._flush)
        self._lock = QLockFile(str(runtime_dir() / f"rayonite{_session_suffix()}.lock"))

    def claim(self) -> bool:
        """Atomically become the instance. False while another launch holds the lock (running or starting)."""
        return self._lock.tryLock(0)

    def listen(self) -> bool:
        """Call after claim(): holding the lock proves that a leftover socket belongs to no live instance."""
        name = server_name()
        if self.server.listen(name):
            return True
        QLocalServer.removeServer(name)  # stale socket from a crash
        if self.server.listen(name):
            return True
        self._lock.unlock()  # nobody can reach us: later launches must start on their own, not wait for us
        return False

    def _accept(self) -> None:
        while self.server.hasPendingConnections():
            socket = self.server.nextPendingConnection()
            socket.readyRead.connect(lambda s=socket: self._read(s))
            socket.disconnected.connect(socket.deleteLater)

    def _read(self, socket: QLocalSocket) -> None:
        while socket.canReadLine():
            raw = bytes(socket.readLine().data()).strip()
            if not raw:
                continue
            try:
                msg = json.loads(raw.decode("utf-8"))
            except ValueError:
                continue
            self._queue(msg)

    def _queue(self, msg: dict) -> None:
        # Explorer launches one process per selected file: gather them into one wheel.
        if msg.get("cmd") == "open" and msg.get("files"):
            if self._batch and self._batch.get("mode") == msg.get("mode"):
                self._batch["files"] += [f for f in msg["files"] if f not in self._batch["files"]]
            else:
                self._flush()
                self._batch = dict(msg)
            self._timer.start(280)
            return
        self.message.emit(msg)

    def _flush(self) -> None:
        if self._batch:
            batch, self._batch = self._batch, None
            self.message.emit(batch)
