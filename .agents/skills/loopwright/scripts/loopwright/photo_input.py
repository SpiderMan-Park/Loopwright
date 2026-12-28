# SPDX-License-Identifier: MIT
"""Bind native-pixel measurements to original photographs and calibrated cameras."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import refine, retention
from .store import digest, read


def _unique(pairs):
    item = {}
    for k, v in pairs:
        if k in item:
            raise ValueError("Duplicate JSON key: " + k)
        item[k] = v
    return item


def unique_names(values, label):
    if (not isinstance(values, list) or not values or
            not all(isinstance(x, str) and x.strip() for x in values) or len(set(values)) != len(values)):
        raise ValueError("Expected unique nonempty names for " + label)
    return values


def _defaults(points, width, height):
    """Derive boxes once from the source landmarks. Never look at rendered pixels."""
    import numpy as np
    from .correspondence import GROUPS
    xy = np.asarray(points, float)
    if xy.shape != (468, 2) or not np.isfinite(xy).all():
        raise ValueError("Invalid original face targets")
    pad = max(1., float(np.ptp(xy[:, 0])) * .025)

    def box(a, margin):
        left, top = np.floor(a.min(axis=0) - margin).astype(int)
        right, bottom = np.ceil(a.max(axis=0) + margin).astype(int)
        return [max(int(left), 0), max(int(top), 0), min(int(right), width), min(int(bottom), height)]

    regions = {"face_box": box(xy, pad)}
    for k in ("brows", "eyes", "nose", "mouth", "jaw"):
        regions[k + "_box"] = box(xy[GROUPS[k]], pad)
    x, y, r, b = box(xy, max(pad * 4, 6))
    return [x, y, r - x, b - y], regions


def _spec(path, from_run):
    if path is None:
        if not from_run:
            raise ValueError("--asset requires a photo --spec with calibrated original views")
        return {}
    obj = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique)
    if (not isinstance(obj, dict) or set(obj) != {"views"} or not isinstance(obj["views"], list)
            or not obj["views"]):
        raise ValueError("Photo spec needs a nonempty views array")
    allowed = {"camera", "window", "regions", "contours", "matte_objects"}
    if not from_run:
        allowed.update(("role", "source", "sha256", "centre", "pixels_per_m"))
    result = {}
    for part in obj["views"]:
        if not isinstance(part, dict) or set(part) - allowed:
            raise ValueError("Unknown photo field or override of a locked camera, source or role")
        name = part.get("camera")
        if not isinstance(name, str) or not name.strip() or name in result:
            raise ValueError("Require unique named cameras")
        result[name] = part
    return result


def _original(path, expected, seen):
    from PIL import Image
    h = digest(path)
    if expected is not None and expected != h:
        raise ValueError("Original file digest changed: " + path.name)
    with Image.open(path) as image:
        if any(k.startswith("cycles.") for k in image.info):
            raise ValueError("Use an original reference, not a Cycles output")
        # Metadata-only rewrites must not turn one photograph into a holdout.
        key = (image.size, hashlib.sha256(image.convert("RGB").tobytes()).digest())
        if key in seen:
            raise ValueError("Duplicate reference pixels across views")
        seen.add(key)
        return h, image.size


def prepare(args):
    from .photo_metrics import region_masks, source_pixels, validate_contours
    root = Path(args.run).expanduser().resolve() if args.run else None
    spec = Path(args.spec).expanduser().resolve() if args.spec else None
    overrides = _spec(spec, root is not None)
    locked = pins = {}
    evidence = {}
    if root:
        config, fingerprint, retained = retention._load(root)
        if config["mode"] != "face":
            raise ValueError("Use a measured face run, or supply --asset and calibrated originals")
        asset = Path(retained["model"]).resolve()
        orig = config["views"]
        if set(overrides) - {v["camera"] for v in orig}:
            raise ValueError("Unknown view in photo spec")
        locked = read(asset.parent / "observations.json")["views"]
        pins = read(asset.parent / "pins.json")
        evidence = dict(run_id=retained["id"], targets_sha256=fingerprint,
                        primary=config.get("primary_view"), model_sha256=retained["sha256"])
    else:
        asset = Path(args.asset).expanduser().resolve()
        orig = list(overrides.values())
    if not asset.is_file() or asset.suffix.lower() != ".blend":
        raise ValueError("Use an existing local BLEND")
    sources, views, seen = [], [], set()
    for base in orig:
        camera = base["camera"]
        opt = overrides.get(camera, {})
        role = base.get("role")
        if role not in ("fit", "check"):
            raise ValueError("Give every original a fit or check role")
        centre = base.get("centre")
        if not isinstance(centre, list) or len(centre) != 2:
            raise ValueError("centre is the camera origin in original pixels")
        for v in centre:
            refine.number(v, "centre", -1e7, 1e7)
        density = base.get("pixels_per_m")
        refine.number(density, "pixels_per_m", 1, 1e8)
        if not isinstance(base.get("source"), str) or not base["source"].strip():
            raise ValueError("Each view needs an original image")
        source = Path(base["source"])
        if not root:
            source = spec.parent / source
        source = source.resolve()
        if root and source.is_relative_to(root):
            raise ValueError("Reference images cannot come from the candidate run")
        sha, (w, h) = _original(source, base.get("sha256"), seen)
        if root:
            window, regions = _defaults(pins[camera]["target_px"], w, h)
            cam = locked[camera]
            proof = {k:cam[k] for k in ("location", "axes", "span")}
        else:
            window, regions, proof = [0, 0, w, h], None, None
        window = opt.get("window", window)
        source_pixels(source, window)
        x, y, width, height = window
        if min(width, height) < 8:
            raise ValueError("Choose at least eight native pixels on each axis")
        regions = opt.get("regions", regions if regions is not None else {"window": [x, y, x+width, y+height]})
        region_masks(window, regions)
        contours = opt.get("contours", {})
        validate_contours(window, contours)
        matte = opt.get("matte_objects")
        if matte is not None:
            if not contours:
                raise ValueError("matte_objects only applies to annotated contours")
            unique_names(matte, "matte_objects")
        sources.append(source)
        views.append(dict(camera=camera, role=role, source_sha256=sha, dimensions=[w, h],
                          centre=centre, pixels_per_m=density, window=window, regions=regions,
                          contours=contours, matte_objects=matte, locked=proof))
    info = dict(views=views, evidence=evidence, asset_sha256=digest(asset))
    if root and info["asset_sha256"] != evidence["model_sha256"]:
        raise ValueError("Selected BLEND changed")
    if spec:
        info["spec_sha256"] = digest(spec)
    return asset, sources, info


def fitting(views, primary, names, view, region, steps, max_gain):
    if names is None:
        if any(v is not None for v in (view, region, steps, max_gain)):
            raise ValueError("Use --fit-material to create a separate calibrated appearance")
        return None
    unique_names(names, "--fit-material")
    steps = 3 if steps is None else steps
    max_gain = 2.0 if max_gain is None else max_gain
    if type(steps) is not int or not 1 <= steps <= 24:
        raise ValueError("Use 1 to 24 material steps")
    refine.number(max_gain, "max_gain", 1.01, 4.)
    eligible = {v["camera"]: i for i, v in enumerate(views) if v["role"] == "fit"}
    if view is None:
        view = primary or (next(iter(eligible)) if len(eligible) == 1 else None)
    if view not in eligible:
        raise ValueError("Choose one --fit-view with role fit. Check photographs are never optimized.")
    i = eligible[view]
    masks = views[i]["regions"]
    if region is None:
        if len(masks) == 1:
            region = next(iter(masks))
        elif "face_box" in masks:
            region = "face_box"
    if region not in masks:
        raise ValueError("Select a named --fit-region in the chosen view")
    return dict(objects=names, index=i, camera=view, region=region, steps=steps, max_gain=max_gain)
