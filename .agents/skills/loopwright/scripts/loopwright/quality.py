# SPDX-License-Identifier: MIT
"""Pure checks. Never interpret a missing measurement as evidence of a good mesh."""
from __future__ import annotations

import math
from .config import Config


def finite(x):
    return type(x) in (float, int) and math.isfinite(x)


def budget(s: dict, cfg: Config) -> dict:
    q = s.get("quads")
    return dict(target_quads=cfg.target_faces, actual_quads=q, face_limit=cfg.face_limit,
                tolerance_percent=cfg.face_tolerance, strict_quads=cfg.strict_quads,
                deviation_percent=round((q-cfg.target_faces)*100 / cfg.target_faces, 3) if finite(q) and cfg.target_faces else None)


def assess(s: dict, cfg: Config, high_open: int, violations=()) -> list[str]:
    failures = [f"PROCESS RULE: {v['tool']} at step {v['step']} added {v['faces']} faces. "
                f"Rollback to {v['restore']} before continuing." for v in violations]

    def check(key, lo=0, hi=1, *, count=False):
        value = s.get(key)
        if not finite(value) or (count and type(value) is not int):
            failures.append(f"{key}: unmeasured or invalid")
            return False
        if not lo <= value <= hi:
            failures.append(f"{key}={value}, expected [{lo}, {hi}]")
            return False
        return True

    check("faces", 1, cfg.face_limit if cfg.face_limit is not None else math.inf, count=True)
    if check("quads", 1, s["faces"] if finite(s.get("faces")) else math.inf, count=True):
        if cfg.target_faces and cfg.face_tolerance is not None and abs(s["quads"] - cfg.target_faces)*100 > cfg.face_tolerance*cfg.target_faces:
            failures.append(f"quad target {cfg.target_faces} ±{cfg.face_tolerance}%, got {s['quads']}")
        if cfg.strict_quads and s.get("faces") != s["quads"]:
            failures.append("strict-quads requires all faces to be quads")
    check("quad_ratio", 1 if cfg.strict_quads else .97)
    check("pole_ratio", hi=.1)
    check("open_chains", hi=high_open, count=True)
    for metric in ("wire_edges", "non_manifold_edges", "winding_conflicts", "degenerate_faces", "loose_verts"):
        check(metric, hi=0, count=True)
    complete = check("coverage", .97)
    check("coverage_area", .97)
    if complete:
        check("surface_dev_max_rel", hi=.015)
        check("shape_chamfer_rel", hi=.005)
        check("shape_hausdorff95_rel", hi=.01)
        check("shape_normal_consistency", .85)
        # Adjacent winding always matters. The absolute orientation of open scans can be ambiguous.
        if high_open == 0:
            check("reversed_ratio", hi=.01)
    return failures


def violation(name: str, delta: int, step: int, cfg: Config) -> dict | None:
    if name in {"rollback", "symmetrize"} or delta <= max(128, round((cfg.target_faces or 0) * .04)):
        return None
    return dict(tool=name, faces=delta, step=step, restore=f"before-{step}")
