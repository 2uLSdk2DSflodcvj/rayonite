"""Make sure only one Rayonite runs per user; later launches forward their files."""

from __future__ import annotations

import getpass
import hashlib
import json
import sys

from PySide6.QtCore import QByteArray, QObject, QTimer, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket


def server_name() -> str:
    try:
        user = getpass.getuser()
    except Exception:
        user = "user"
    return "rayonite-" + hashlib.sha1(user.encode("utf-8")).hexdigest()[:12]


def send_to_running(message: dict, timeout_ms: int = 800) -> bool:
    """Deliver a message to an already running instance. False if none answers."""
    socket = QLocalSocket()
    socket.connectToServer(server_name())
    if not socket.waitForConnected(timeout_ms):
        return False
    if sys.platform == "win32":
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

    def listen(self) -> bool:
        name = server_name()
        if self.server.listen(name):
            return True
        QLocalServer.removeServer(name)  # stale socket from a crash
        return self.server.listen(name)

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
