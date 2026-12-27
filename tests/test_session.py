# SPDX-License-Identifier: MIT
"""Offline CLI integration with real Blender. Run with: python tests/test_session.py.

Each run owns its temporary files and its Blender processes. The review inputs
are scripted fixtures, so this exercises the workflow and the geometric checks.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / ".agents" / "skills" / "loopwright" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from loopwright.blender_client import BlenderClient, _pid_alive, load_token
from loopwright.config import Config

PLAN = json.loads((ROOT / "examples" / "sphere.plan.json").read_text(encoding="utf-8"))


def check(condition, message: str):
    if not condition:
        raise AssertionError(message)
    print(f"  ok   {message}")


def wait_for_exit(pid: int, timeout: float = 15):
    deadline = time.monotonic() + timeout
    while _pid_alive(pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    check(not _pid_alive(pid), "dedicated Blender exited")


class Scenario:
    def __init__(self, run: Path):
        self.run = run

    @property
    def state(self):
        return json.loads((self.run / "session.json").read_text(encoding="utf-8"))

    def cli(self, command: str, *args: str, data=None, expect: int = 0):
        cmd = [sys.executable, "-B", "-X", "utf8", str(SCRIPTS / "rt.py"), "detail", command]
        if command != "tools":
            cmd.extend(["--run", str(self.run)])
        cmd.extend(args)
        proc = subprocess.run(cmd, capture_output=True, encoding="utf-8", timeout=600,
                              input=json.dumps(data) if data is not None else "")
        if proc.returncode != expect:
            raise AssertionError(f"{command} returned {proc.returncode}, expected {expect}\n"
                                 f"{proc.stdout[-1600:]}\n{proc.stderr[-1600:]}")
        return proc.stdout

    def tool(self, name, **kwargs):
        return self.cli("tool", name, json.dumps(kwargs))

    def client(self):
        return BlenderClient(Config(blender_port=self.state["port"]), token=load_token(self.run))

    def plan(self):
        tools = json.loads(self.cli("tools", "--json"))
        names = {item["function"]["name"] for item in tools}
        check({"add_contour", "shape_check", "finish"} <= names, "tool schema lists construction and review")
        self.cli("start", str(ROOT / "examples" / "sphere_high.obj"), "--faces", "144",
                 "--rounds", "3", "--steps", "8", "--idle-timeout", "600")
        check(self.state["phase"] == "plan" and self.state["config"]["target_faces"] == 144,
              "new session starts with a 144-quad target")
        key = load_token(self.run)
        check(key and "token" not in self.state and key not in self.cli("status", "--json"),
              "bridge key stays out of public session data")
        self.cli("plan-render")
        plan = self.run / "plan"
        front = plan / "high_front.png"
        check(front.is_file() and not list(plan.glob("*_grid.*")), "clean planning renders")
        reference = self.run / "reference.png"
        reference.write_bytes(front.read_bytes())
        self.cli("plan-overlay", "--view", "front", str(reference))
        check((plan / "plan_front.png").read_bytes() == reference.read_bytes(), "overlay remains unchanged")
        self.cli("plan-set", "-", data={"symmetry": "none", "build_steps": []}, expect=2)
        check(self.state["phase"] == "plan", "an invalid plan cannot start a round")
        self.cli("plan-set", "-", data=PLAN)
        s = self.state
        check(s["plan_id"] and s["phase"] == "build" and s["round"] == 1, "validated plan starts round 1")

    def band(self):
        for z in (-0.7, 0.7):
            self.tool("add_contour", plane_co=[0, 0, z], plane_no=[0, 0, 1], n=16)
        self.tool("bridge_chains", a=[0, 0, -0.7], b=[0, 0, 0.7], cuts=6)
        self.tool("render", views=["front"])
        check(any((self.run / "steps").glob("*front.*")), "executor render written")
        before = self.state["revision"]
        self.tool("fill_chain", chain=99)
        check(self.state["revision"] == before, "failed edit does not advance the mesh revision")
        self.tool("finish", summary="Band with two open ends")
        s = self.state
        review = s["review"]
        check(s["phase"] == "review" and review["stats"]["faces"] == 112 and review["gate"],
              "the incomplete band reaches review and fails the metric gate")
        check(review["sha256"] == s["snapshots"][-1]["sha256"] and review["plan_id"] == s["plan_id"],
              "review refers to the exact snapshot and plan")
        verdict = {"passed": False, "score": 6, "summary": "Missing caps", "issues": [], "next_focus": "caps",
                   "revision": review["revision"], "sha256": review["sha256"], "review_id": review["review_id"]}
        self.cli("verdict", "-", data={**verdict, "review_id": "different-session"}, expect=2)
        check(self.state["phase"] == "review", "same OBJ from a different review rejected")
        self.cli("verdict", "-", data={**verdict, "revision": before - 1}, expect=2)
        check(self.state["phase"] == "review", "stale verdict rejected")
        self.cli("verdict", "-", data=verdict)
        check(self.state["phase"] == "build" and self.state["round"] == 2, "verdict starts round 2")

    def recover(self):
        s = self.state
        key = load_token(self.run)
        pong = self.client().ping()
        pid = s["pid"]
        if not pid or not key or not pong or pong["pid"] != pid:
            raise AssertionError("Cannot identify the Blender launched by this test")
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, check=True, timeout=30)
        else:
            os.kill(pid, signal.SIGKILL)
        wait_for_exit(pid)
        self.cli("tool", "get_stats", expect=1)
        self.cli("revive")
        retopo = self.client().state()
        check(retopo["faces"] == 112 and self.state["revision"] == s["revision"],
              "revive restores the last committed 112-face band")
        check(load_token(self.run) != key and self.state["plan_id"] == s["plan_id"],
              "new bridge key with the original plan")

    def caps(self):
        before = self.client().state()
        self.tool("fill_chain", chain=99)
        check(self.client().state() == before and self.state["pending"] is None,
              "rejected edit after revive leaves a usable revision")
        for z in (-1, 1):
            self.tool("fill_chain", chain=[0, 0, z])
        self.tool("relax", iterations=4)
        raw = self.tool("shape_check", view="top", xy=[0.5, 0.5])
        check("hausdorff95_rel" in raw and "high_samples" in raw, "local shape check returns measurements")
        self.tool("finish", summary="Both caps closed")
        review = self.state["review"]
        check(review["stats"]["faces"] == 144 and not review["gate"],
              f"closed sphere passes the geometric checks, failures={review['gate']}")
        self.cli("verdict", "-", data={"passed": True, "score": 8, "summary": "Closed sphere",
                                       "revision": review["revision"], "sha256": review["sha256"],
                                       "review_id": review["review_id"]})
        check(self.state["accepted"] and self.state["phase"] == "done", "review accepts this revision")
        pid = self.state["pid"]
        self.cli("export")
        result = json.loads((self.run / "result.json").read_text(encoding="utf-8"))
        data = (self.run / "retopo.obj").read_bytes()
        check(result["accepted"] and result["rounds"] == 2 and result["stats"]["quad_ratio"] == 1.0
              and result["budget"]["actual_quads"] == result["budget"]["target_quads"] == 144,
              "two rounds produced 144 quads on target")
        check(result["sha256"] == review["sha256"] == hashlib.sha256(data).hexdigest()
              and result["reviewed_revision"] == result["exported_revision"],
              "exported OBJ matches the reviewed bytes")
        wait_for_exit(pid)


def check_idle_timeout():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        cfg = Config(blender_port=s.getsockname()[1])
    bridge = BlenderClient(cfg)
    bridge.launch(detach=True, idle_timeout=3)
    try:
        check(bridge.proc is None and bridge.ping(), "detached bridge ready for idle timeout")
        wait_for_exit(bridge.pid, 30)
    finally:
        if _pid_alive(bridge.pid) and bridge.ping():
            bridge.stop_detached(bridge.pid)


def main():
    with tempfile.TemporaryDirectory(prefix="loopwright-session-") as tmp:
        scenario = Scenario(Path(tmp).resolve())
        try:
            scenario.plan()
            scenario.band()
            scenario.recover()
            scenario.caps()
        finally:
            if (scenario.run / "session.json").is_file() and scenario.client().ping():
                scenario.cli("stop")
    check_idle_timeout()
    print("SESSION TEST PASSED")


if __name__ == "__main__":
    main()
