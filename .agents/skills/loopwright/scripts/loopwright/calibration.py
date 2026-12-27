# SPDX-License-Identifier: MIT
"""Fit fixed orthographic cameras from independently marked world and source points."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from .config import PKG, find_blender
from .refine import number, validate
from .store import digest, dump, locked, read


def commands(subs):
    p = subs.add_parser("calibrate", help="Calibrate BLEND cameras from known world and image points",
                        allow_abbrev=False)
    p.add_argument("asset", metavar="MODEL", help="Read-only BLEND, one unit per metre")
    p.add_argument("--spec", required=True, help="Refine manifest with span_m and anchors or face_frame")
    p.add_argument("--detector", help="Local face landmark task for face_frame, overrides LOOPWRIGHT_FACE_TASK")
    p.add_argument("--output", required=True, help="New output directory")
    p.add_argument("--timeout", type=int, default=1200, help="Blender timeout in seconds")


def solve(anchors, span_m):
    """World XYZ in metres, source XY in pixels from the top left. No mesh or render is used."""
    import numpy as np

    number(span_m, "span_m", 1e-5, 1e6)
    if not isinstance(anchors, list) or len(anchors) < 6:
        raise ValueError("At least six measured anchors are required per camera")
    for a in anchors:
        if not isinstance(a, dict) or set(a) != {"xyz", "xy"}:
            raise ValueError("Each anchor requires exactly xyz and xy arrays")
        for key, count in (("xyz", 3), ("xy", 2)):
            if not isinstance(a[key], list) or len(a[key]) != count:
                raise ValueError(f"Anchor {key} must have {count} coordinates")
            for value in a[key]:
                number(value, key, -1e7 if key == "xyz" else 0, 1e7)
    world = np.asarray([a["xyz"] for a in anchors], dtype=float)
    pixels = np.asarray([a["xy"] for a in anchors], dtype=float)
    n = len(world)
    if len(np.unique(world, axis=0)) != n:
        raise ValueError("Use distinct world anchors")

    def full_rank(points):
        singular = np.linalg.svd(points - points.mean(axis=0), compute_uv=False)
        return singular[-1] > max(1e-12, singular[0] * 1e-5)

    if not full_rank(world) or not full_rank(pixels):
        raise ValueError("Use non-coplanar world anchors and non-collinear image measurements")

    def orthogonal(m):
        u, _, vt = np.linalg.svd(m, full_matrices=False)
        return u @ vt

    def fit(ids, weights=None):
        x, y = world[ids], pixels[ids]
        pos = np.average(x, axis=0, weights=weights)
        centre = np.average(y, axis=0, weights=weights)
        x, y = x - pos, y - centre
        if weights is not None:
            w = np.sqrt(weights[:, None])
            x, y = x * w, y * w
        # Polar projection initializes the rotation. Fit the actual pixel error,
        # including under anisotropic point coverage, using a tangent rotation.
        axes = orthogonal(np.linalg.lstsq(x, y, rcond=None)[0].T)
        for _ in range(14):
            uv = x @ axes.T
            scale = float(np.sum(y * uv) / np.sum(uv * uv))
            if scale <= 0:
                return None
            delta = y / scale - uv
            jac = np.cross(axes[None, :, :], x[:, None, :])
            jac = np.concatenate((jac, uv[:, :, None]), axis=2)
            spin = np.linalg.lstsq(jac.reshape(-1, 4), delta.ravel(), rcond=None)[0][:3]
            if np.linalg.norm(spin) < 1e-10:
                break
            axes = orthogonal(axes + np.cross(spin, axes))
        uv = x @ axes.T
        scale = float(np.sum(y * uv) / np.sum(uv * uv))
        projected = (world - pos) @ axes.T * scale + centre
        error = np.linalg.norm(projected - pixels, axis=1)
        return error, pos, centre, axes, scale

    # Deterministic trimmed hypotheses reject even a high-leverage mislabel.
    ids = np.arange(n)
    keep = max(5, (2 * n + 2) // 3)

    def cost(result):
        if result is None:
            return float("inf")
        return np.linalg.norm(np.partition(result[0], keep - 1)[:keep])

    best = fit(ids)
    if cost(best) > 1e-7:
        rng = np.random.default_rng(0)
        subsets = [np.delete(ids, i) for i in range(n)] if n <= 16 else []
        if n > 6:
            subsets.extend(rng.choice(n, 5, replace=False) for _ in range(48))
        for subset in subsets:
            if full_rank(world[subset]) and full_rank(pixels[subset]):
                trial = fit(subset)
                if cost(trial) < cost(best):
                    best = trial
    for _ in range(10):
        if best is None:
            raise ValueError("Could not estimate a positive camera scale")
        error = best[0]
        # Guard against a tiny five-point hypothesis setting the cutoff for
        # an entire noisy view. The final spread check still rejects poor fits.
        cutoff = max(.5, 4.2 * float(np.median(error)),
                     1.75 * float(np.partition(error, keep - 1)[keep - 1]))
        weights = np.maximum(0., 1. - (error / cutoff) ** 2) ** 2
        inliers = weights > 0
        if (inliers.sum() < keep or not full_rank(world[inliers]) or not full_rank(pixels[inliers])):
            raise ValueError("Too few reliable non-coplanar calibration anchors")
        updated = fit(ids, weights)
        if updated is None:
            raise ValueError("Unstable camera estimate")
        best = updated
        if np.max(np.abs(error - best[0])) < 1e-7:
            break
    error, target, centre, axes, scale = best
    # Blender local Y is up, local +Z points back toward the camera.
    right, down = axes
    rotation = np.column_stack((right, -down, np.cross(right, -down)))
    if (not np.isfinite(rotation).all() or not np.isfinite(error).all()
            or np.linalg.det(rotation) <= 0 or not np.allclose(rotation.T @ rotation, np.eye(3))):
        raise ValueError("Invalid camera orientation or projection")
    number(scale, "pixels_per_m", 1, 1e8)
    spread = np.linalg.norm(pixels[inliers] - pixels[inliers].mean(axis=0))
    ratio = float(np.linalg.norm(error[inliers]) / spread)
    if not np.isfinite(ratio) or ratio > .25:
        raise ValueError(f"Inconsistent anchor reprojection (relative inlier RMS {ratio:.3f})")
    depth = max(1., 3 * span_m, 2 * float(np.linalg.norm(world[inliers] - target, axis=1).max()))
    location = target + rotation[:, 2] * depth
    return dict(centre=centre.tolist(), pixels_per_m=scale, location=location.tolist(),
                rotation=rotation.tolist(), target_m=target.tolist(), det=float(np.linalg.det(rotation)),
                rms_px=float(np.sqrt(np.mean(error**2))), max_px=float(error.max()),
                inlier_rms_px=float(np.sqrt(np.mean(error[inliers]**2))), relative_rms=ratio,
                excluded=np.flatnonzero(~inliers).tolist(), residual_px=error.tolist())


def prepare(spec, base, detector=None):
    from PIL import Image
    import numpy as np

    if not isinstance(spec, dict) or not isinstance(spec.get("views"), list):
        raise ValueError("Expected a calibration manifest with views")
    fields = dict(spec)
    span = fields.pop("span_m", None)
    number(span, "span_m", 1e-5, 1e6)
    guide = None
    if "face_frame" in fields:
        from .automatic_anchors import infer
        fields, guide = infer(fields, base, detector)
    elif detector:
        raise ValueError("--detector is only used with face_frame")
    views = fields["views"]
    fields["views"] = []
    cameras = {}
    for raw in views:
        if not isinstance(raw, dict) or "centre" in raw or "pixels_per_m" in raw:
            raise ValueError("Supply anchors instead of centre and pixels_per_m")
        view = dict(raw)
        name = view["camera"]
        if (not isinstance(name, str) or not name.strip() or "\0" in name
                or len(name.encode("utf-8")) > 63 or name in cameras):
            raise ValueError("Use unique Blender camera names up to 63 UTF-8 bytes")
        anchors = view.pop("anchors", None)
        try:
            solution = solve(anchors, span)
        except (np.linalg.LinAlgError, ValueError) as exc:
            raise ValueError(f"{name}: {exc}") from exc
        view.update(centre=solution["centre"], pixels_per_m=solution["pixels_per_m"])
        fields["views"].append(view)
        cameras[name] = dict(solution, anchors=anchors)
    config = validate(fields, base)
    frames, fit = set(), []
    for view in config["views"]:
        name = view["camera"]
        cam = cameras[name]
        with Image.open(view["source"]) as im:
            w, h = im.size
        for a in cam["anchors"]:
            x, y = a["xy"]
            number(x, "anchor x", 0, w - 1)
            number(y, "anchor y", 0, h - 1)
        cam.update(role=view["role"], source=view["source"], source_sha256=view["sha256"])
        axes = np.asarray(cam["rotation"])[:, :2].T
        frame = tuple(axes.round(6).ravel())
        if frame in frames:
            raise ValueError("Repeated camera orientation")
        frames.add(frame)
        if view["role"] == "fit":
            fit.extend(axes)
    if np.linalg.svd(fit, compute_uv=False)[-1] < .14:
        raise ValueError("Fitting views have insufficient angular separation")
    report = dict(span_m=span, views=cameras)
    if guide is not None:
        report["guide"] = guide
    return config, report


def run(args):
    asset, spec, root = (Path(p).resolve() for p in (args.asset, args.spec, args.output))
    if not asset.is_file() or asset.suffix.lower() != ".blend":
        raise ValueError("Select an existing .blend")
    if args.timeout < 1:
        raise ValueError("Use a positive timeout")
    sources = {str(path): digest(path) for path in (asset, spec)}
    try:
        config, report = prepare(read(spec), spec.parent, getattr(args, "detector", None))
    except ImportError as exc:
        raise ValueError("Install NumPy and Pillow to use calibrate") from exc
    sources.update({v["source"]: v["sha256"] for v in config["views"]})
    if "guide" in report:
        guide = report["guide"]
        sources[guide["detector"]] = guide["detector_sha256"]
    if any(Path(p).is_relative_to(root) for p in sources):
        raise ValueError("Keep source material outside the output directory")
    cli = shutil.which(find_blender())
    if not cli:
        raise ValueError("Set BLENDER_BIN to Blender")
    model = root / "calibrated.blend"
    with locked(root):
        if any(f.name != ".session.lock" for f in root.iterdir()):
            raise ValueError("Select a new calibration directory")
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            request = Path(tmp) / "request.json"
            dump(request, dict(report, objects=config["objects"], output=str(model)))
            command = [cli, "-b", "--factory-startup", "--disable-autoexec", "--offline-mode", str(asset),
                       "--python-exit-code", "19", "--python", str(PKG / "blender" / "calibration_worker.py"),
                       "--", str(request)]
            try:
                result = subprocess.run(command, timeout=args.timeout, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError("Blender calibration timed out") from exc
            if result.returncode or not model.is_file():
                raise RuntimeError("Camera creation failed: " + result.stdout.decode("utf8", "replace")[-1200:])
        if any(digest(Path(p)) != sig for p, sig in sources.items()):
            raise ValueError("A calibration source changed during processing")
        dump(root / "spec.json", config)
        report.update(inputs=sources, model=str(model), sha256=digest(model), spec=str(root / "spec.json"))
        dump(root / "report.json", report)
    return report


def execute(args):
    report = run(args)
    print(json.dumps({k: report[k] for k in ("model", "spec", "sha256")}, ensure_ascii=False))
    return 0
