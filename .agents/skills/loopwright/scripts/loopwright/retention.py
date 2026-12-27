# SPDX-License-Identifier: MIT
"""Recheck and compare successive sculpts measured against one locked source set."""
from __future__ import annotations
import json
from pathlib import Path
from . import __version__, refine
from .store import read, locked, digest


def commands(subs):
    p = subs.add_parser("retain", help="Compare measured sculpt revisions without using check views to choose",
                        allow_abbrev=False)
    p.add_argument("--runs", nargs="+", required=True, help="Two or more refine directories, incumbent first")


def _load(root):
    path = root / "state.json"
    if not path.is_file():
        raise ValueError("Missing refinement run: " + str(root))
    with locked(root):
        state = read(path)
        if not state.get("history"):
            raise ValueError("No measured candidates in " + str(root))
        files = state["files"]
        if any(digest(Path(f)) != h for f, h in files.items()):
            raise ValueError("A source, asset, specification or detector has changed")
        name = state["history"][0]["folder"]
        first = root / name
        if first.resolve().parent != root or first.name != name:
            raise ValueError("Invalid first candidate directory")
        req = read(first / "request.json")
        cfg = {k:v for k,v in req.items() if k not in {"fields","max_total_m","save","seen_geometry"}}
        cfg = refine.validate(cfg, root)
        if state["id"] != refine.signature([__version__, cfg, files]):
            raise ValueError("Changed refinement job")
        # In refine the input file ledger contains asset, spec, each original and optional detector.
        paths = list(files)
        photos = [v["source"] for v in cfg["views"]]
        face = cfg["mode"] == "face"
        if (len(paths) != 2 + len(photos) + int(face) or not paths[0].lower().endswith(".blend")
                or paths[2:2+len(photos)] != photos):
            raise ValueError("Incomplete input ledger")
        refine.verify_history(root, state, cfg)
        best = state["history"][state["best"]]
        directory = root / best["folder"]
        cameras = read(directory / "observations.json")["views"]
        marks = read(directory / "pins.json")
        # The lens basis and metre scale must be identical. Never compare two different crops.
        frames = {k:{t:v[t] for t in ("location","axes","span","size")} for k,v in cameras.items()}
        targets = {k:v["target_px"] for k,v in marks.items()}
        if set(frames) != set(targets) or set(frames) != {v["camera"] for v in cfg["views"]}:
            raise ValueError("Incomplete calibrated views")
        fixed = dict(cfg)
        fixed["views"] = [{k:v for k,v in row.items() if k != "source"} for row in cfg["views"]]
        detector = files[paths[-1]] if face else None
        fingerprint = refine.signature([fixed, frames, targets, detector])
        summary = refine.summarize(root,state,cfg)
        data = {k:summary[k] for k in ("id","model","sha256","reason","rounds")}
        if digest(Path(data["model"])) != data["sha256"]:
            raise ValueError("Candidate changed during comparison")
        data.update(run=str(root), source_asset_sha256=files[paths[0]], fit=best["fit"], check=best["check"],
                    counts=best["counts"], fit_within_tolerance=summary["fit_within_tolerance"],
                    check_within_tolerance=summary["check_within_tolerance"])
        return cfg, fingerprint, data


def select(directories):
    from .correspondence import ranking
    paths = [Path(s).resolve() for s in directories]
    if len(paths) < 2 or len(set(paths)) != len(paths):
        raise ValueError("Use at least two distinct refine directories, incumbent first")
    candidates = []
    winner = 0
    target = None
    for index, path in enumerate(paths):
        cfg, key, item = _load(path)
        if target is None:
            target = key
        elif key != target:
            raise ValueError("Originals, detector, targets, cameras, protection or scoring settings differ")
        item["fit_rank_mm"] = round(ranking(item["fit"]), 9)
        better = not candidates or refine.improve(item["fit"], candidates[winner]["fit"], cfg)
        item["retained_at_step"] = better
        candidates.append(item)
        if better:
            winner = index
    selected = candidates[winner]
    for row in candidates:
        if digest(Path(row["model"])) != row["sha256"]:
            raise ValueError("Candidate changed. Repeat comparison.")
    return dict(version=__version__, target=target, selected_index=winner, model=selected["model"],
                sha256=selected["sha256"], accepted=False, scope="calibrated_regions",
                candidates=candidates,
                next_action="Recheck technical constraints, silhouette and visual evidence on the selected file.")


def execute(a):
    result = select(a.runs)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0
