# SPDX-License-Identifier: MIT
"""Reference-to-source similarities. No scene transforms are modified."""
from __future__ import annotations

import numpy as np


def require(condition, message):
    if not condition:
        raise ValueError(message)


def bounds(points):
    # A single scan spike should not determine the physical scale.
    lo, hi = np.quantile(points, [0.0005, 0.9995], axis=0) if len(points) > 1000 else (
        points.min(axis=0), points.max(axis=0))
    return (lo + hi) * 0.5, hi - lo


def face_frame(points):
    """Estimate a frontal depth anchor, with +Z up and -Y anterior."""
    center, span = bounds(points)
    w, d, h = span
    require(w > 0 and 0.7 < h / w < 2.6 and 0.35 < d / w < 2.0,
            "Expected an upright isolated head. For other forms select region=surface.")
    x, y, z = (points - center).T
    band = (z > -0.19 * h) & (z < 0.20 * h)
    mid = band & (np.abs(x) < 0.12 * w)
    sides = band & (np.abs(x) > 0.16 * w) & (np.abs(x) < 0.28 * w)
    require(mid.sum() >= 5 and sides.sum() >= 4,
            "Cannot locate a stable face frame. Use a denser head or region=surface.")
    depth = np.quantile(y[mid], 0.003)
    tip = np.median(points[mid & (y <= depth + 0.012 * w)], axis=0)
    prominence = (np.quantile(y[sides], 0.02) - depth) / w
    return center, span, tip, prominence


def _similarity(fixed, moving, weights):
    """Weighted least-squares similarity without a reflection or anisotropic scaling."""
    w = weights / weights.sum()
    a, b = w @ fixed, w @ moving
    X, Y = fixed - a, moving - b
    U, sig, V = np.linalg.svd((Y * w[:, None]).T @ X)
    require(sig[0] > 0 and sig[1] > sig[0] * 1e-5, "Landmarks must span at least two directions.")
    sign = np.array([1, 1, np.sign(np.linalg.det(U @ V))])
    rot = (U * sign) @ V
    scale = (sig @ sign) / np.sum(w * np.sum(Y * Y, axis=1))
    require(np.isfinite(scale) and scale > 0, "Invalid landmark scale.")
    return scale * rot, a - b @ (scale * rot)


def _landmarks(pairs, unit):
    require(isinstance(pairs, list) and 3 <= len(pairs) <= 128, "Supply 3 to 128 landmark pairs.")
    fixed = np.asarray([p["source"] for p in pairs], dtype=float)
    moving = np.asarray([p["target"] for p in pairs], dtype=float)
    require(fixed.shape == moving.shape == (len(pairs), 3) and np.isfinite([fixed, moving]).all(),
            "Landmark pairs require two finite 3D coordinates.")
    weights = np.ones(len(fixed))
    for _ in range(5):
        A, b = _similarity(fixed, moving, weights)
        residual = moving @ A + b - fixed
        error = np.linalg.norm(residual, axis=1) / unit
        weights = np.minimum(1.0, max(np.median(error) * 2, 0.01) / np.maximum(1e-12, error))
    require(np.median(error) < 0.08 and np.max(error) < 0.22,
            "Landmarks disagree. Check left/right labels, units and world coordinates.")
    return A, b, (fixed, residual, weights), float(np.median(error))


def align(src, ref, face, opts, metrics):
    """Return transformed reference positions, scale unit, optional anchors and facial frame."""
    center, span = bounds(src)
    other, extent = bounds(ref)
    width = float(span[0] if face else max(span))
    require(width > 0 and max(extent) > 0, "Degenerate mesh bounds.")
    frame = face_frame(src) if face else None
    mode = opts.get("alignment", "auto")
    if mode == "auto":
        mode = "landmarks" if opts.get("landmarks") else ("face" if face else "world")
    require(not opts.get("landmarks") or mode == "landmarks", "Landmarks require alignment=landmarks or auto.")
    A, b, anchors = np.eye(3), np.zeros(3), None
    if mode == "landmarks":
        A, b, anchors, metrics["landmark_median_rel"] = _landmarks(opts.get("landmarks"), width)
    elif mode == "bounds":
        A *= max(span) / max(extent)
        b = center - other @ A
    elif mode == "face" and face:
        _, _, nose, prominence = frame
        _, _, tip, detail = face_frame(ref)
        require(min(prominence, detail) > 0.045,
                "Face direction is ambiguous. Provide world-space landmarks or choose surface mode.")
        # Uniform scale. A fringe or a cropped neck should not dominate the fit.
        A *= np.median(span / extent)
        mix = np.array([0.18, 0.72, 0.82])
        b = (1 - mix) * (center - other @ A) + mix * (nose - tip @ A)
    elif mode != "world":
        raise ValueError("alignment must be auto, world, bounds or landmarks.")
    matrix = np.eye(4)
    matrix[:3, :3], matrix[:3, 3] = A.T, b
    metrics.update(alignment=mode, target_to_source=matrix.tolist(), unit=width)
    return ref @ A + b, width, anchors, frame


def ramp(x):
    t = np.clip(x, 0, 1)
    return t * t * (3 - 2 * t)


def face_mask(points, frame):
    """Conservative mid-face workspace, preserving eye and lip margins."""
    center, span, tip, _ = frame
    x = np.abs(points[:, 0] - center[0]) / span[0]
    y = (points[:, 1] - tip[1]) / span[0]
    z = (points[:, 2] - tip[2]) / span[0]
    mask = ramp((0.404 - x) / 0.115) * ramp((0.365 - y) / 0.16)
    mask *= ramp((0.46 - z) / 0.155) * ramp((z + 0.535) / 0.105)
    eyes = np.hypot((x - 0.168) / 0.095, (z - 0.186) / 0.045)
    lips = np.hypot(x / 0.172, (z + 0.198) / 0.038)
    return mask * ramp((eyes - 1) / 0.75) * ramp((lips - 1) / 0.82)
