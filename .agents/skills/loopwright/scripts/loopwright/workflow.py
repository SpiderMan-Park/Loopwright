# SPDX-License-Identifier: MIT
"""Plan validation, single-region tasks and the state transitions after a review."""
from __future__ import annotations
import json
from .quality import finite
from .blender.command_catalog import REGISTRY

MOVES = {k for k,v in REGISTRY.items() if v.kind == "edit"}



def require(s, phase):
    if s["phase"] != phase:
        raise ValueError(f"expected phase {phase}, current phase {s['phase']}")
    if s.get("pending"):
        raise RuntimeError("Unsaved edit detected. Run detail revive to return to the last persisted revision.")


def parse_object(text):
    text = text.strip().lstrip("\ufeff")
    if text.startswith("\x60\x60\x60") and text.endswith("\x60\x60\x60"):
        text = "\n".join(text.splitlines()[1:-1])
    value = json.loads(text)
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    json.dumps(value, allow_nan=False)
    return value


def validate_plan(p):
    if not isinstance(p, dict) or p.get("symmetry") not in ("x", "none"):
        raise ValueError("symmetry must be x or none")
    steps = p.get("build_steps")
    if not isinstance(steps, list) or not steps:
        raise ValueError("build_steps must be a nonempty array")
    for i, step in enumerate(steps, 1):
        if (not isinstance(step, dict) or type(step.get("step")) is not int or step["step"] != i
                or not isinstance(step.get("region"),str) or not step["region"].strip()):
            raise ValueError(f"step {i} must have matching step number and region")
        move = step.get("move")
        if not isinstance(move, str) or move not in MOVES:
            raise ValueError(f"unknown move at step {i}")
        if move == "symmetrize" and p["symmetry"] != "x":
            raise ValueError("symmetrize requires an X-symmetric plan")
    return p


def validate_verdict(v):
    if type(v.get("passed")) is not bool:
        raise ValueError("passed must be a boolean")
    if not finite(v.get("score")) or not 0 <= v["score"] <= 10:
        raise ValueError("score must be a number from 0 to 10")
    if not isinstance(v.get("summary"),str) or not v["summary"].strip():
        raise ValueError("summary is required")
    issues = v.get("issues", [])
    if not isinstance(issues, list) or not all(isinstance(x,dict) for x in issues):
        raise ValueError("issues must be an array of objects")
    if v["passed"] and any(str(i.get("severity","")).strip().lower() == "high" for i in issues):
        raise ValueError("a passing verdict cannot contain a high-severity issue")
    if not isinstance(v.get("next_focus",""), str):
        raise ValueError("next_focus must be text")
    return v


def advance(s, verdict, source):
    require(s, "review")
    validate_verdict(verdict)
    review = s["review"]
    if (review["revision"] != s["revision"] or review["plan_id"] != s["plan_id"]
            or review["sha256"] != s["snapshots"][-1]["sha256"]):
        raise ValueError("review is stale")
    if source != "unavailable" and (type(verdict.get("revision")) is not int
                                    or not verdict.get("sha256") or not verdict.get("review_id")):
        raise ValueError("Include review_id, revision and sha256 from this round's review.json.")
    for key in ("review_id","revision","sha256","plan_id"):
        if key in verdict and verdict[key] != review[key]:
            raise ValueError(f"wrong {key} for this review")
    review.update(source=source, passed=verdict["passed"], score=verdict["score"])
    ok = verdict["passed"] and not review["gate"] and source != "unavailable"
    s.update(accepted=ok, score=verdict["score"], verdict=verdict)
    if ok or s["round"] >= s["config"]["max_rounds"]:
        s["phase"] = "done"
        return
    s["progress"].append(dict(round=s["round"], summary=s["summary"], region=s["region"]))
    next_region = verdict.get("next_focus","").strip()
    s.update(phase="build", round=s["round"]+1, steps_used=0, round_log=[],
             region=(s["region"] if s["violations"] else next_region or s["region"]))
