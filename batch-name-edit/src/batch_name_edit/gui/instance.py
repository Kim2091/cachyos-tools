"""One window per user (PLAN §7.7, M9).

The first instance listens on a local socket in ``$XDG_RUNTIME_DIR`` (a 0700 directory of this
user; the socket itself is user-only too). A second invocation sends its request there and
exits; the running window brings itself forward and asks what to do with it. Nothing is ever
selected or renamed by a forwarded request on its own (S4: items added to a list are not
selected). While a batch runs the request is refused, and the second invocation says so.
"""
from __future__ import annotations

import json
import os
import socket
import stat

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer

MAX_REQUEST = 64 * 1024 * 1024


def socket_path() -> str | None:
    """None without a private runtime folder: then every invocation opens its own window (this
    module creates no folders; front ends never change files, PLAN §3.1)."""
    run = os.environ.get("XDG_RUNTIME_DIR")
    if not run or not os.path.isabs(run):
        return None
    try:
        st = os.stat(run)
    except OSError:
        return None
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        return None
    return os.path.join(run, "batch-name-edit.sock")


def _enc(paths: list[bytes]) -> list[str]:
    return [os.fsdecode(p) for p in paths]       # surrogateescape: JSON keeps \\udcXX, fsencode restores


def send(request: dict, timeout_s: float = 5.0) -> dict | None:
    """Give a request to the running window. None: no window runs (become the first instance).
    A plain AF_UNIX client (QLocalServer listens on one): no event loop needed."""
    path = socket_path()
    if path is None:
        return None
    sk = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sk.settimeout(timeout_s)
    try:
        try:
            sk.connect(path)
        except (FileNotFoundError, ConnectionRefusedError):
            return None
        except OSError:
            return None
        sk.sendall(json.dumps(request).encode() + b"\n")
        buf = b""
        try:
            while not buf.endswith(b"\n"):
                chunk = sk.recv(65536)
                if not chunk:
                    break
                buf += chunk
        except socket.timeout:
            pass
    finally:
        sk.close()
    try:
        return json.loads(buf) if buf else {"ok": False, "why": "the running window did not answer"}
    except ValueError:
        return {"ok": False, "why": "the running window sent an unreadable answer"}


def items_request(paths: list[bytes]) -> dict:
    return {"items": _enc(paths)}


def folder_request(path: bytes) -> dict:
    return {"folder": os.fsdecode(path)}


class InstanceServer(QObject):
    """Receives requests; ``request`` carries {"items": [bytes...]} or {"folder": bytes}."""
    request = Signal(dict)

    def __init__(self, busy, parent=None):
        super().__init__(parent)
        self.busy = busy                      # callable: a batch is running (requests are refused)
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.UserAccessOption)
        self.server.newConnection.connect(self._accept)
        self._bufs: dict = {}

    def listen(self) -> bool:
        path = socket_path()
        if path is None:
            return False
        if not self.server.listen(path):
            # a stale socket of a crashed instance (nobody answered send()): remove it, but only
            # if that fixed name really is a socket of this user, then retry once
            try:
                st = os.lstat(path)
            except OSError:
                return False
            if not stat.S_ISSOCK(st.st_mode) or st.st_uid != os.getuid():
                return False
            QLocalServer.removeServer(path)
            if not self.server.listen(path):
                return False
        return True

    def close(self) -> None:
        self.server.close()

    def _accept(self) -> None:
        while self.server.hasPendingConnections():
            c = self.server.nextPendingConnection()
            self._bufs[c] = b""
            c.readyRead.connect(lambda c=c: self._read(c))
            c.disconnected.connect(lambda c=c: (self._bufs.pop(c, None), c.deleteLater()))
            if c.bytesAvailable():
                self._read(c)               # the request may have arrived with the connection

    def _read(self, c) -> None:
        self._bufs[c] = self._bufs.get(c, b"") + bytes(c.readAll().data())
        buf = self._bufs[c]
        if len(buf) > MAX_REQUEST:
            self._answer(c, {"ok": False, "why": "request too large"})
            return
        if not buf.endswith(b"\n"):
            return
        try:
            req = json.loads(buf)
            if "items" in req:
                parsed = {"items": [os.fsencode(p) for p in req["items"] if isinstance(p, str) and os.path.isabs(p)]}
            elif "folder" in req and isinstance(req["folder"], str) and os.path.isabs(req["folder"]):
                parsed = {"folder": os.fsencode(req["folder"])}
            else:
                parsed = {}
        except (ValueError, TypeError, AttributeError):
            parsed = {}
        if self.busy():
            self._answer(c, {"ok": False, "why": "Batch Name Edit is renaming right now; try again when it has "
                                                 "finished"})
            return
        self._answer(c, {"ok": True})
        self.request.emit(parsed)

    def _answer(self, c, rec: dict) -> None:
        c.write(json.dumps(rec).encode() + b"\n")
        c.flush()
