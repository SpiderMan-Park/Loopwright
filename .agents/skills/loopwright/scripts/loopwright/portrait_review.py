# SPDX-License-Identifier: MIT
"""Read-only portrait measurements bound to the retained face and two camera proofs."""
from __future__ import annotations

from argparse import Namespace
from copy import deepcopy
import tempfile
import hashlib
import json
import math
from pathlib import Path, PureWindowsPath
import re

from . import __version__, orthocheck, refine, retention
from .store import digest, dump, read


# MediaPipe's 468-point topology. Sides are the subject's own in an unmirrored view.
REGIONS = {
    "right_brow": [70,63,105,66,107,55,65,52,53,46],
    "left_brow": [300,293,334,296,336,285,295,282,283,276],
    "right_eye": [33,7,163,144,145,153,154,155,133,173,157,158,159,160,161,246],
    "left_eye": [263,249,390,373,374,380,381,382,362,398,384,385,386,387,388,466],
    "right_eye_corners": [33,133], "left_eye_corners": [263,362],
    "nose_bridge": [168,6,197,195,5], "nose_tip": [4,1,19,94,2],
    "right_ala": [64,98,45,129], "left_ala": [294,327,275,358],
    "upper_lip": [61,185,40,39,37,0,267,269,270,409,291,78,191,80,81,82,13,312,311,310,415,308],
    "lower_lip": [61,146,91,181,84,17,314,405,321,375,291,78,95,88,178,87,14,317,402,318,324,308],
    "mouth_corners": [61,291],
    "right_cheek": [50,101,117,205,123,147], "left_cheek": [280,330,346,425,352,376],
    "right_jaw": [58,172,136,150,149,176,148], "left_jaw": [377,400,378,379,365,397,288],
    "chin": [152,175,199],
}
LENGTHS = {
    "right_eye_width": [33,133], "left_eye_width": [263,362],
    "right_eye_opening": [159,145], "left_eye_opening": [386,374],
    "inner_eye_span": [133,362], "outer_eye_span": [33,263],
    "nose_width": [98,327], "nose_bridge_length": [168,4],
    "mouth_width": [61,291], "lip_gap": [13,14],
    "upper_lip_height": [0,13], "lower_lip_height": [14,17],
}


def commands(subs):
    p = subs.add_parser("portrait", allow_abbrev=False,
                        help="Recheck facial projections and whole-head evidence for a retained face")
    p.add_argument("--run", required=True, help="Original face refinement directory")
    p.add_argument("--head", help="inspect-ortho directory using --include for the whole head")
    p.add_argument("--body", help="inspect-ortho directory for the full model")
    p.add_argument("--include", nargs="+", help="Render a fresh head and body. List every head mesh including hair.")
    p.add_argument("--size", type=int, help="Head pixels per side with --include (default 1024)")
    p.add_argument("--body-size", type=int, help="Body pixels per side with --include (default 1536)")
    p.add_argument("--samples", type=int, help="Samples with --include (default 16)")
    p.add_argument("--side-view", choices=("left","right"), help="Camera side with --include, left from -X by default")
    p.add_argument("--output", required=True, help="New review directory")


def _names(items):
    if (not isinstance(items, list) or not items or not all(isinstance(n, str) and n.strip() for n in items)
            or len(set(items)) != len(items)):
        raise ValueError("Missing or repeated object names in orthographic proof")
    return set(items)


def _proof(folder, selected, role, images):
    from PIL import Image
    report = folder / "report.json"
    data = read(report)
    if (data.get("version") != __version__ or data.get("sha256") != selected["sha256"]
            or data.get("geometry_verified") is not True):
        raise ValueError("Require verified orthographic views of the retained BLEND: " + role)
    if data.get("selection") != ("explicit" if role == "head" else "all"):
        raise ValueError("Use --include only for the head, with a separate full-body run")
    names, inventory = _names(data["objects"]), _names(data.get("renderable_meshes"))
    if not (names < inventory if role == "head" else names == inventory):
        raise ValueError("Invalid mesh selection or incomplete body")
    side = data["side_view"]
    if side not in ("left", "right") or data["character_side"] != ("right" if side == "left" else "left"):
        raise ValueError("Inconsistent orthographic side convention")
    if not (data["span_m"] > 0 and math.isclose(data["pixels_per_m"], data["size"]/data["span_m"], rel_tol=1e-6)):
        raise ValueError("Invalid orthographic scale")
    # The containing directory may have moved. Resolve only the fixed PNG names beside this report.
    verified = deepcopy(data)
    orthocheck._verify(verified, dict(data, include=data["objects"]), folder, folder)
    if (not verified["geometry_verified"] or verified["checks"] != data["checks"]
            or not all(flag is True for flag in data["checks"].values())):
        raise ValueError("Orthographic checks changed: " + role)
    hashes = {}
    for key, view in verified["views"].items():
        old = data["views"][key]
        path = folder / (key + ".png")
        if (path.resolve().parent != folder or PureWindowsPath(old["render"]).name != path.name
                or old.get("axes_ok") is not True or old.get("clipped") is not False
                or view["sha256"] != old["sha256"] or view["alpha_bounds_px"] != old["alpha_bounds_px"]):
            raise ValueError("Changed orthographic image or projection: " + role + "/" + key)
        with Image.open(path) as im:
            if im.format != "PNG" or im.mode != "RGBA":
                raise ValueError("Require original RGBA PNGs")
            pixel_id = (im.size, hashlib.sha256(im.tobytes()).digest())
        if pixel_id in images:
            raise ValueError("Duplicate pixels across head/body orthographic views")
        images.add(pixel_id)
        hashes[key] = view["sha256"]
    return dict(report_sha256=digest(report), selection=data["selection"], objects=data["objects"],
                renderable_meshes=data["renderable_meshes"], side_view=side, character_side=data["character_side"],
                size=data["size"], span_m=data["span_m"], center_m=data["center_m"], checks=data["checks"],
                png_sha256=hashes)


def _stats(values):
    import numpy as np
    return dict(count=len(values), mean_mm=round(float(np.mean(values)), 6),
                p90_mm=round(float(np.quantile(values, .90)), 6), max_mm=round(float(np.max(values)), 6))


def _view(view, cam, marks, cfg, render_sha):
    import numpy as np
    from .correspondence import observe
    source = np.asarray(marks["target_px"], float)
    if source.shape != (468, 2) or not np.isfinite(source).all():
        raise ValueError("Expected 468 source landmarks")
    row = dict(role=view["role"], source_file=PureWindowsPath(view["source"]).name, source_sha256=view["sha256"],
               target_sha256=refine.signature(marks["target_px"]), render_sha256=render_sha,
               camera_sha256=refine.signature(cam), measured=marks["measured_px"] is not None)
    if not row["measured"]:
        row["issue"] = "Missing render landmarks"
        return row
    measured = np.asarray(marks["measured_px"], float)
    if measured.shape != (468, 2):
        raise ValueError("Expected 468 measured landmarks")
    original, residual, observed = observe(view, cam, source, measured)
    distances = np.linalg.norm(residual, axis=1) * 1000
    regions = {k:_stats(distances[ids]) for k, ids in REGIONS.items()}
    target = (source-view["centre"]) / view["pixels_per_m"]
    lengths = {}
    for name, (i,j) in LENGTHS.items():
        a, b = [float(np.linalg.norm(points[i]-points[j]))*1000 for points in (target, observed)]
        lengths[name] = dict(source_mm=round(a, 6), model_mm=round(b, 6), delta_mm=round(b-a, 6))
    all_landmarks = _stats(distances)
    row.update(all_landmarks=all_landmarks, regions=regions, lengths=lengths,
               over_all_landmarks=all_landmarks["mean_mm"] > cfg["mean_mm"],
               original_mean_mm=original["mean_mm"], over_mean=original["mean_mm"] > cfg["mean_mm"],
               over_original_regions=[k for k,v in original["groups"].items() if v["mean_mm"] > cfg["region_mm"]],
               over_detail_regions=[k for k,v in regions.items() if v["mean_mm"] > cfg["region_mm"]])
    return row


def run(a):
    include = getattr(a, "include", None)
    if not include:
        if not a.head or not a.body:
            raise ValueError("Supply --include with head mesh names or both --head and --body with inspected directories")
        if any(getattr(a, name, None) is not None for name in ("size","body_size","samples","side_view")):
            raise ValueError("Render options require --include")
        return _review(a)
    if a.head or a.body:
        raise ValueError("Choose --include for fresh renders or --head and --body to reuse the same model's views")
    root = Path(a.run).expanduser().resolve()
    out = Path(a.output).expanduser().resolve()
    if out.exists() or out.is_relative_to(root):
        raise ValueError("Choose a new output directory outside the face refinement run")
    cfg, _, selected = retention._load(root)
    if cfg["mode"] != "face":
        raise ValueError("Require a face refinement run")
    out.parent.mkdir(parents=True, exist_ok=True)
    defaults = {"size":1024,"body_size":1536,"samples":16,"side_view":"left"}
    opts = {k:v if getattr(a,k) is None else getattr(a,k) for k,v in defaults.items()}
    with tempfile.TemporaryDirectory(prefix=".portrait-", dir=out.parent) as scratch:
        staging = Path(scratch).resolve()
        bundle = staging / "review"
        for key, parts, size in (("Head",include,opts["size"]),("Body",None,opts["body_size"])):
            job = Namespace(asset=selected["model"], output=str(staging/key), include=parts, portable=True,
                            side_view=opts["side_view"], size=size, samples=opts["samples"], span_m=None, center_m=None)
            results = orthocheck.run(job)
            if not results["geometry_verified"] or results["sha256"] != selected["sha256"]:
                raise ValueError("Retained mesh or orthographic geometry changed during capture")
        report = _review(Namespace(run=root, head=staging/"Head", body=staging/"Body", output=bundle))
        for key in ("Head","Body"):
            (staging / key).rename(bundle / key)
        if out.exists():
            raise ValueError("Output directory appeared during inspection")
        bundle.rename(out)
    return report


def _review(a):
    paths = [Path(v).expanduser().resolve() for v in (a.run, a.head, a.body, a.output)]
    root, head, body, out = paths
    if out.exists() or any(out.is_relative_to(p) for p in paths[:3]):
        raise ValueError("Choose a new review directory outside the evidence directories")
    cfg, fingerprint, selected = retention._load(root)
    if cfg["mode"] != "face":
        raise ValueError("Require a face refinement run")
    images = set()
    proofs = {role:_proof(folder, selected, role, images) for role, folder in (("head",head),("body",body))}
    if set(proofs["head"]["renderable_meshes"]) != set(proofs["body"]["renderable_meshes"]):
        raise ValueError("Head and body mesh inventories differ")
    required = {name for name in cfg["objects"] if not re.search(r"(?i)(?<![a-z])neck(?![a-z])|颈", name)}
    if not required or not required.issubset(proofs["head"]["objects"]):
        raise ValueError("Whole head must include the measured face meshes, optional neck excepted")
    folder = Path(selected["model"]).parent
    raw = read(folder / "observations.json")["views"]
    pins = read(folder / "pins.json")
    views = {}
    for v in cfg["views"]:
        key = v["camera"]
        camera = raw[key]
        image = folder / camera["render"]
        if image.resolve().parent != folder:
            raise ValueError("Invalid retained view")
        views[key] = _view(v, camera, pins[key], cfg, digest(image))
    unavailable = [key for key, row in views.items() if not row["measured"]]
    over = [key for key, row in views.items() if row["measured"] and
            (row["over_mean"] or row["over_all_landmarks"] or row["over_original_regions"]
             or row["over_detail_regions"])]
    missing_check = not any(v["role"] == "check" and v["measured"] for v in views.values())
    if retention._load(root) != (cfg, fingerprint, selected):
        raise ValueError("Refinement changed during portrait review")
    for role, proof in proofs.items():
        base = head if role == "head" else body
        if (digest(base/"report.json") != proof["report_sha256"]
                or any(digest(base/(name+".png")) != h for name,h in proof["png_sha256"].items())):
            raise ValueError("Orthographic evidence changed during portrait review")
    report = dict(version=__version__, accepted=False, diagnostic_only=True,
                  model_sha256=selected["sha256"], target_sha256=fingerprint, run_id=selected["id"],
                  pins_sha256=digest(folder/"pins.json"), observations_sha256=digest(folder/"observations.json"),
                  thresholds=dict(mean_mm=cfg["mean_mm"], region_mm=cfg["region_mm"]),
                  original_scores={key:selected[key] for key in ("fit","check")}, orthographic=proofs,
                  region_indices=REGIONS, length_indices=LENGTHS, views=views,
                  over_threshold_views=over, unmeasured_views=unavailable, missing_check=missing_check,
                  manual_review=["hair", "ears", "back_of_head", "identity"],
                  scope="Subject left/right. Projected lengths in mm, delta = model minus source. "
                        "Per-view and detailed-region alerts do not change the original fit/check scores.")
    out.mkdir(parents=True, exist_ok=False)
    dump(out / "report.json", report)
    return report


def execute(a):
    report = run(a)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 3 if report["over_threshold_views"] or report["unmeasured_views"] or report["missing_check"] else 0
