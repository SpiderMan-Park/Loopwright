# SPDX-License-Identifier: MIT
"""Launch a dedicated Blender process and reconnect only to its authenticated local bridge."""

from __future__ import annotations

import contextlib
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import tempfile
import time
from typing import Any

from .blender.bridge_server import HOST, KEY_ENV, SIZE, exchange, process_alive
from .config import Config

KEY_FILE = ".bridge-key"


class BlenderError(RuntimeError):
    """An operation reached Blender but failed in the scene."""

    def __init__(self, message: str, diagnostics: str = ""):
        self.diagnostics = diagnostics.strip()
        super().__init__(message.rstrip())


def _key(token: str | None) -> bytes:
    if not token or len(token) != SIZE * 2:
        raise ValueError("Missing or invalid session key")
    key = bytes.fromhex(token)
    if len(key) != SIZE:
        raise ValueError("Invalid session key")
    return key


def save_token(run: Path, token: str) -> None:
    """Persist the key separately from all printable session data. Use a private run directory."""
    key = _key(token)
    fd, temp = tempfile.mkstemp(prefix=".key-", dir=run)  # mode 0600 on POSIX
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(key)
        os.replace(temp, run / KEY_FILE)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def load_token(run: Path) -> str | None:
    path = run / KEY_FILE
    if path.is_symlink():
        return None
    try:
        with path.open("rb") as stream:
            key = stream.read(SIZE + 1)
    except FileNotFoundError:
        return None
    return key.hex() if len(key) == SIZE else None


def _pid_alive(pid: int) -> bool:
    if os.name != "nt":
        try:
            if os.waitpid(pid, os.WNOHANG) != (0, 0):
                return False
        except ChildProcessError:
            pass
    return process_alive(pid)


def _terminate_child(proc: subprocess.Popen) -> None:
    """Last resort for a process we still own. Never signal a PID from a session file."""
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


class BlenderClient:
    def __init__(self, cfg: Config, *, token: str | None = None):
        if cfg.blender_host != HOST:
            raise ValueError("Loopwright only supports local Blender sessions")
        self.cfg = cfg
        self.token = token
        self.pid: int | None = None
        self.proc: subprocess.Popen | None = None

    def launch(self, ui: bool = False, timeout: float = 60, detach: bool = False,
               idle_timeout: float = 0) -> None:
        """Start a clean Blender. Detached sessions survive the current CLI command."""
        if self.proc is not None or self.token:
            raise RuntimeError("Use a fresh client to launch a new session")
        binary = shutil.which(str(self.cfg.blender_bin))
        if binary is None:
            raise RuntimeError(f"Blender not found at {self.cfg.blender_bin!r}. Set BLENDER_BIN")
        if not Path(self.cfg.bridge_script).is_file():
            raise RuntimeError(f"Missing Blender bridge at {self.cfg.bridge_script}")
        port = self.cfg.blender_port
        if not 1 <= port <= 65535:
            raise ValueError("Expected a port between 1 and 65535")
        # Probe by binding. A Windows connection to an unused port can time out before being refused.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if os.name == "nt":
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind((HOST, port))
            except OSError as exc:
                raise RuntimeError(f"Local port {port} unavailable. Choose a free --port") from exc

        cmd = [binary, "--factory-startup", "--disable-autoexec"]
        if not ui:
            cmd.append("-b")
        cmd += ["--python-exit-code", "17", "--python", str(self.cfg.bridge_script), "--",
                "--port", str(port), "--parent-pid", "0" if detach else str(os.getpid()),
                "--idle-timeout", str(max(0.0, idle_timeout))]
        token = secrets.token_hex(SIZE)
        env = {k: v for k, v in os.environ.items()
               if not k.upper().endswith(("_TOKEN", "_SECRET", "_PASSWORD", "_API_KEY"))}
        env[KEY_ENV] = token
        self.proc = subprocess.Popen(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
            env=env, start_new_session=os.name != "nt",
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" and not ui else 0,
        )
        self.token = token
        deadline = time.monotonic() + timeout
        try:
            while time.monotonic() < deadline:
                if self.proc.poll() is not None:
                    raise RuntimeError(f"Blender exited during startup (code {self.proc.returncode})")
                pong = self.ping(timeout=0.5)
                if pong:
                    self.pid = pong["pid"]
                    if detach:
                        self.proc = None
                    return
                time.sleep(0.1)
            raise TimeoutError("Blender failed to start its local bridge")
        except BaseException:
            proc, self.proc, self.token = self.proc, None, None
            if proc is not None:
                _terminate_child(proc)
            raise

    def shutdown(self) -> None:
        """Close the owned subprocess when leaving a context manager."""
        if self.proc is None:
            return
        try:
            if self.proc.poll() is None:
                with contextlib.suppress(OSError, ValueError, BlenderError):
                    self._request({"type": "shutdown"}, timeout=5)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    self.proc.wait(timeout=10)
        finally:
            proc, self.proc, self.token = self.proc, None, None
            _terminate_child(proc)

    def stop_detached(self, pid: int | None, timeout: float = 10) -> None:
        """Request a graceful exit from the exact session, never a replacement process."""
        pong = self.ping()
        if not pid or not pong or pong["pid"] != pid:
            raise ConnectionError("Cannot confirm this session's Blender process")
        self._request({"type": "shutdown"}, timeout=5)
        deadline = time.monotonic() + timeout
        while _pid_alive(pid):
            if time.monotonic() >= deadline:
                raise TimeoutError("Blender acknowledged shutdown but has not exited")
            time.sleep(0.1)
        self.token = None

    def _task(self, route, **values):
        return self._request(dict(type="call", fn=route, kwargs=values))

    def initialize(self, run, source, resume, pixels):
        return self._task("initialize", directory=str(Path(run).resolve()), source=str(source),
                          resume=str(resume) if resume else None, pixels=pixels)

    def state(self):
        return self._task("state")

    def reference(self):
        return self._task("reference")

    def inspect(self, name, parameters, half=None):
        return self._task("inspect", name=name, parameters=parameters, half=half)

    def modify(self, name, parameters, expected):
        return self._task("modify", name=name, parameters=parameters, expected=expected)

    def preview(self, stage, number, views, display="overlay"):
        return self._task("preview", stage=stage, number=number, views=views, display=display)

    def restore(self, relative):
        return self._task("restore", relative=str(relative))

    def snapshot(self, filename):
        return self._task("snapshot", filename=filename)

    def ping(self, timeout: float = 2) -> dict | None:
        try:
            result = self._request({"type": "ping"}, timeout=timeout)
        except (OSError, ValueError, BlenderError):
            return None
        if isinstance(result, dict) and isinstance(result.get("pid"), int):
            return result
        return None

    def _request(self, payload: dict, timeout: float = 600) -> Any:
        if self.proc is not None and self.proc.poll() is not None:
            raise ConnectionError(f"Blender exited (code {self.proc.returncode})")
        key = _key(self.token)
        with socket.create_connection((HOST, self.cfg.blender_port), timeout=timeout) as conn:
            resp = exchange(conn, key, payload)
        if not resp.get("ok"):
            raise BlenderError(resp.get("error") or "Blender operation failed", resp.get("stdout", ""))
        return resp["result"]
