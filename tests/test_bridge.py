# SPDX-License-Identifier: MIT
"""Local, in-memory protocol checks. No installed skill or Blender required."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import secrets
import socket
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents" / "skills" / "loopwright" / "scripts"))

from loopwright.blender.bridge_server import Bridge, SIZE, dispatch, exchange
from loopwright.blender_client import BlenderClient, KEY_FILE, load_token, save_token
from loopwright.config import Config


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.key = secrets.token_bytes(SIZE)
        self.bridge = Bridge(self.key, "test")
        self.ops = {"sample": Mock(return_value={"faces": 144})}

    def roundtrip(self, request, key=None):
        caller, peer = socket.socketpair()

        def serve_once():
            with peer:
                self.bridge.handle(peer, lambda req: dispatch(self.ops, req))

        with ThreadPoolExecutor(max_workers=1) as thread:
            job = thread.submit(serve_once)
            with caller:
                caller.settimeout(5)
                reply = exchange(caller, self.key if key is None else key, request)
            job.result(timeout=5)
        return reply

    def test_ping_has_no_key_and_shutdown_acknowledges(self):
        result = self.roundtrip({"type": "ping"})["result"]
        self.assertEqual(result, {"pid": os.getpid(), "blender": "test"})
        self.assertEqual(self.roundtrip({"type": "shutdown"})["result"], "bye")
        self.assertTrue(self.bridge.stopping)

    def test_different_session_cannot_stop_or_edit(self):
        for payload in [{"type": "shutdown"}, {"type": "call", "fn": "sample"}]:
            with self.assertRaises(PermissionError):
                self.roundtrip(payload, key=secrets.token_bytes(SIZE))
        self.ops["sample"].assert_not_called()
        self.assertFalse(self.bridge.stopping)

    def test_only_registered_operations_run(self):
        for payload in [{"type": "unknown"}, {"type": "call", "fn": "missing"},
                        {"type": "call", "fn": "sample", "kwargs": []}]:
            self.assertFalse(self.roundtrip(payload)["ok"])
        result = self.roundtrip({"type": "call", "fn": "sample", "kwargs": {"obj": "球体"}})
        self.assertEqual(result["result"], {"faces": 144})
        self.ops["sample"].assert_called_once_with(obj="球体")

    def test_key_storage_and_rotation(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            self.assertIsNone(load_token(run))
            save_token(run, self.key.hex())
            self.assertEqual(load_token(run), self.key.hex())
            if os.name != "nt":
                self.assertEqual((run / KEY_FILE).stat().st_mode & 0o777, 0o600)
            replacement = secrets.token_hex(SIZE)
            save_token(run, replacement)
            self.assertEqual(load_token(run), replacement)
            self.assertEqual([p.name for p in run.iterdir()], [KEY_FILE])
            (run / KEY_FILE).write_bytes(b"truncated")
            self.assertIsNone(load_token(run))

    @patch("subprocess.Popen")
    def test_existing_listener_is_left_alone(self, launch):
        with socket.socket() as busy:
            busy.bind(("127.0.0.1", 0))
            busy.listen()
            cfg = Config(blender_bin=sys.executable, blender_port=busy.getsockname()[1])
            with self.assertRaisesRegex(RuntimeError, "port"):
                BlenderClient(cfg).launch()
        launch.assert_not_called()

    def test_cannot_stop_a_different_process(self):
        client = BlenderClient(Config(), token=self.key.hex())
        with patch.object(client, "ping", return_value={"pid": 10}), patch.object(client, "_request") as send:
            with self.assertRaises(ConnectionError):
                client.stop_detached(11)
            send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
