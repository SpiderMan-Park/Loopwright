# SPDX-License-Identifier: MIT
"""Local, authenticated JSON transport shared by Blender and the Loopwright CLI.

Each connection carries one request. Both sides prove possession of the per-launch
key using fresh challenges. The key never appears in a message. Only the allowlisted
geometry operations run in Blender, always on its main thread.
"""

from __future__ import annotations

import argparse
import contextlib
import hmac
import io
import json
import os
from pathlib import Path
import queue
import secrets
import socket
import sys
import threading
import time
import traceback

sys.dont_write_bytecode=True

HOST = "127.0.0.1"
KEY_ENV = "LOOPWRIGHT_BRIDGE_KEY"
HELLO = b"LW1\0"
SIZE = 32  # bytes per random nonce and SHA-256 tag
MAX_REQUEST = 2 * 1024 * 1024
MAX_RESPONSE = 64 * 1024 * 1024


def _read(conn: socket.socket, size: int) -> bytes:
    buf = bytearray()
    while len(buf) < size:
        part = conn.recv(min(65536, size - len(buf)))
        if not part:
            raise ConnectionError("Bridge closed the connection")
        buf.extend(part)
    return bytes(buf)


def _send(conn, key: bytes, context: bytes, message: dict, limit: int) -> None:
    raw = json.dumps(message, separators=(",", ":"), allow_nan=False).encode()
    if len(raw) > limit:
        raise ValueError("Bridge message exceeds the size limit")
    tag = hmac.digest(key, context + raw, "sha256")
    conn.sendall(len(raw).to_bytes(4, "big") + tag + raw)


def _receive(conn, key: bytes, context: bytes, limit: int) -> dict:
    size = int.from_bytes(_read(conn, 4), "big")
    if not 0 < size <= limit:
        raise ValueError("Invalid bridge message length")
    tag, raw = _read(conn, SIZE), _read(conn, size)
    if not hmac.compare_digest(tag, hmac.digest(key, context + raw, "sha256")):
        raise PermissionError("Bridge authentication failed")
    message = json.loads(raw)
    if not isinstance(message, dict):
        raise ValueError("Expected a JSON object")
    return message


def exchange(conn: socket.socket, key: bytes, request: dict) -> dict:
    """Client side. Verify this Blender before sending any operation or file path."""
    challenge = secrets.token_bytes(SIZE)
    conn.sendall(HELLO + challenge)
    pair = challenge + _read(conn, SIZE)
    if not hmac.compare_digest(_read(conn, SIZE), hmac.digest(key, HELLO + pair, "sha256")):
        raise PermissionError("Different Blender session")
    _send(conn, key, b"request" + pair, request, MAX_REQUEST)
    return _receive(conn, key, b"reply" + pair, MAX_RESPONSE)


def _accept(conn: socket.socket, key: bytes) -> tuple[dict, bytes]:
    if _read(conn, len(HELLO)) != HELLO:
        raise ValueError("Unknown protocol")
    nonce = secrets.token_bytes(SIZE)
    pair = _read(conn, SIZE) + nonce
    conn.sendall(nonce + hmac.digest(key, HELLO + pair, "sha256"))
    return _receive(conn, key, b"request" + pair, MAX_REQUEST), pair


def process_alive(pid: int) -> bool:
    """Probe without sending a signal on Windows or relying on localized tasklist text."""
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not handle:
            return ctypes.get_last_error() == 5  # access denied
        try:
            return kernel.WaitForSingleObject(handle, 0) != 0
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def dispatch(ops: dict, req: dict) -> dict:
    """Execute a registered operation. No source, expressions, or module paths are accepted."""
    out = io.StringIO()
    try:
        fn = req.get("fn")
        if req.get("type") != "call" or not isinstance(fn, str) or fn not in ops:
            raise ValueError("Unsupported bridge operation")
        kwargs = req.get("kwargs", {})
        if not isinstance(kwargs, dict):
            raise ValueError("Operation arguments must be a JSON object")
        with contextlib.redirect_stdout(out):
            result = ops[fn](**kwargs)
        return {"ok": True, "result": result}
    except Exception:
        return {"ok": False, "error": traceback.format_exc()[-4000:], "stdout": out.getvalue()[-8000:]}


class Bridge:
    """One listener per dedicated Blender process. Only valid requests extend the idle timer."""

    def __init__(self, key: bytes, version: str, *, parent: int = 0, idle: float = 0):
        if len(key) != SIZE:
            raise ValueError("Invalid bridge key")
        self._key = key
        self.version = version
        self.parent = parent
        self.idle = idle
        self.closed = threading.Event()
        self.stopping = False
        self.last = time.monotonic()

    def handle(self, conn: socket.socket, submit) -> None:
        conn.settimeout(5)
        req, pair = _accept(conn, self._key)
        try:
            if req == {"type": "shutdown"}:
                self.stopping = True
                reply = {"ok": True, "result": "bye"}
            elif req == {"type": "ping"}:
                reply = {"ok": True, "result": {"blender": self.version, "pid": os.getpid()}}
            else:
                reply = submit(req)
            try:
                _send(conn, self._key, b"reply" + pair, reply, MAX_RESPONSE)
            except (ValueError, TypeError, RecursionError):
                _send(conn, self._key, b"reply" + pair,
                      {"ok": False, "error": "Invalid or oversized operation result"}, MAX_RESPONSE)
        finally:
            self.last = time.monotonic()

    def serve(self, listener: socket.socket, submit) -> None:
        try:
            with listener:
                listener.settimeout(0.5)
                while not self.stopping:
                    if self.idle and time.monotonic() - self.last >= self.idle:
                        break
                    if self.parent and not process_alive(self.parent):
                        break
                    try:
                        conn, _ = listener.accept()
                    except TimeoutError:
                        continue
                    with conn:
                        try:
                            self.handle(conn, submit)
                        except (OSError, ValueError, RecursionError, queue.Empty):
                            # A disconnected or invalid peer cannot terminate the Blender session.
                            continue
        finally:
            self.closed.set()


def serve_ui(bridge: Bridge, listener: socket.socket, ops: dict, bpy) -> None:
    """Move socket waits off Blender's UI thread. The timer alone invokes bpy."""
    jobs = queue.Queue()

    def submit(req):
        done = queue.Queue(maxsize=1)
        jobs.put((req, done))
        return done.get(timeout=600)

    def pump():
        if bridge.closed.is_set():
            bpy.ops.wm.quit_blender()
            return None
        try:
            req, done = jobs.get_nowait()
        except queue.Empty:
            return 0.05
        done.put(dispatch(ops, req))
        return 0.01

    bpy.app.timers.register(pump, persistent=True)
    threading.Thread(target=bridge.serve, args=(listener, submit), daemon=True).start()


def main() -> None:
    key = bytes.fromhex(os.environ.pop(KEY_ENV, ""))
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--parent-pid", type=int, default=0)
    parser.add_argument("--idle-timeout", type=float, default=0)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])

    import bpy
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from mesh_workspace import Workspace

    bridge = Bridge(key, bpy.app.version_string, parent=args.parent_pid, idle=args.idle_timeout)
    ops = Workspace().routes()
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if os.name == "nt":
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind((HOST, args.port))
    listener.listen(8)
    if bpy.app.background:
        bridge.serve(listener, lambda req: dispatch(ops, req))
    else:
        serve_ui(bridge, listener, ops, bpy)


if __name__ == "__main__":
    main()
