# SPDX-License-Identifier: MIT
"""Paired visibility diagnostic for one retained face. Never submit a candidate."""
from __future__ import annotations
import json
from pathlib import Path

from . import __version__, refine, retention
from .face_features import REGIONS, LENGTHS, RELATIONS
from .store import digest, dump, read


def commands(subs):
    p = subs.add_parser("occlusion", allow_abbrev=False,
                        help="Measure how hiding specified meshes affects a retained face's landmarks")
    p.add_argument("--run", required=True, help="Measured face refinement directory")
    p.add_argument("--hide", nargs="+", required=True, help="Exact mesh names outside the measured face")
    p.add_argument("--output", required=True, help="New directory outside the refinement run")
    p.add_argument("--detector", help="Same local detector as the run, checked by SHA256")


def _pair(full, hidden):
    delta = round(hidden - full, 6) if full is not None and hidden is not None else None
    return dict(full_mm=full, hidden_mm=hidden, delta_mm=delta)


def _measure(cfg, best, original, raw, pins, folder, out, engine):
    from .correspondence import GROUPS, landmarks, observe
    from PIL import Image
    views = {}
    if set(raw["views"]) != set(original["views"]):
        raise ValueError("Diagnostic view set changed")
    for index, view in enumerate(cfg["views"]):
        name = view["camera"]
        camera = raw["views"][name]
        previous = original["views"][name]
        if any(camera[key] != previous[key] for key in ("location", "axes", "span", "size")):
            raise ValueError("Camera changed during diagnostic: " + name)
        render = out / f"view-{index:02}.png"
        if camera["render"] != render.name or render.resolve().parent != out:
            raise ValueError("Unexpected diagnostic render")
        with Image.open(render) as image:
            if image.size != (cfg["size"], cfg["size"]):
                raise ValueError("Diagnostic resolution changed")
        full = best["views"][name]
        issues = {"full": full["unmeasured"]} if "unmeasured" in full else {}
        try:
            points = landmarks(engine, render)
        except ValueError as exc:
            issues["hidden"] = str(exc)
            hidden = {}
        else:
            hidden, _, _ = observe(view, camera, pins[name]["target_px"], points)
        row = _pair(full.get("mean_mm"), hidden.get("mean_mm"))
        groups = {key: _pair(full.get("groups", {}).get(key, {}).get("mean_mm"),
                             hidden.get("groups", {}).get(key, {}).get("mean_mm")) for key in GROUPS}
        a, b = full.get("features", {}), hidden.get("features", {})
        features = _pair(a.get("mean_mm"), b.get("mean_mm"))
        for field, names in (("groups_mm", RELATIONS), ("regions_mm", REGIONS), ("vectors_mm", LENGTHS)):
            features[field] = {key: _pair(a.get(field, {}).get(key), b.get(field, {}).get(key)) for key in names}
        row.update(role=view["role"], groups=groups, features=features, primary=name==cfg.get("primary_view"),
                   source_sha256=view["sha256"], unmeasured=issues,
                   full_render=str(folder / previous["render"]), hidden_render=str(render),
                   full_render_sha256=best["hashes"][previous["render"]], hidden_render_sha256=digest(render))
        views[name] = row
    return views


def run(a):
    from .correspondence import face_detector
    root = Path(a.run).expanduser().resolve()
    out = Path(a.output).expanduser().resolve()
    if out.exists() or out.is_relative_to(root):
        raise ValueError("Choose a new output directory outside the refinement run")
    cfg, target, selected = retention._load(root)
    if cfg["mode"] != "face":
        raise ValueError("Occlusion requires a face refinement run")
    names = a.hide
    if not names or len(set(names)) != len(names) or any(not name.strip() for name in names):
        raise ValueError("Select unique mesh names to hide")
    if set(names).intersection(cfg["objects"]):
        raise ValueError("Cannot hide measured face objects")
    state_hash = digest(root / "state.json")
    state = read(root / "state.json")
    best = state["history"][state["best"]]
    asset = Path(selected["model"])
    if state["id"] != selected["id"] or asset.parent != root / best["folder"]:
        raise ValueError("Selected candidate changed before diagnostic")
    # retention._load has verified the ordered ledger, calibration and frozen targets.
    recorded = next(reversed(state["files"]))
    detector = Path(a.detector or recorded).expanduser().resolve()
    detector_hash = state["files"][recorded]
    if not detector.is_file() or digest(detector) != detector_hash:
        raise ValueError("Use the same detector as the original refinement")
    original = read(asset.parent / "observations.json")
    pins = read(asset.parent / "pins.json")
    job = dict(cfg, fields=[], max_total_m=cfg["max_total_mm"] * .001, save=False, occlusion_hide=names)
    with face_detector(detector) as engine:
        out.mkdir(parents=True, exist_ok=False)
        raw = refine.launch(asset, job, out, 1200)
        if (raw.get("occlusion_hide") != names or raw["peak_mm"] != 0 or (out / "model.blend").exists()
                or any(raw[k] != original[k] for k in ("counts", "mesh_id", "dependencies"))):
            raise ValueError("Diagnostic must preserve the selected geometry and resources")
        views = _measure(cfg, best, original, raw, pins, asset.parent, out, engine)
    if (digest(root / "state.json") != state_hash or digest(detector) != detector_hash
            or retention._load(root) != (cfg, target, selected)):
        raise ValueError("Inputs or retained face changed during diagnostic")
    report = dict(version=__version__, diagnostic_only=True, accepted=False,
                  complete=all(not row["unmeasured"] for row in views.values()), report=str(out / "report.json"),
                  run=str(root), id=selected["id"], model=str(asset), sha256=selected["sha256"],
                  target=target, detector_sha256=detector_hash, hidden=names, size=cfg["size"],
                  samples=cfg["samples"], views=views,
                  metric="delta_mm = hidden_mm - full_mm. Visibility and lighting may both affect detection.")
    dump(out / "report.json", report)
    return report


def execute(a):
    result = run(a)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["complete"] else 3
