# SPDX-License-Identifier: MIT
"""Infer a shared metric facial guide from fit images. No mesh, render or held-out depth."""
from pathlib import Path

import numpy as np
from PIL import Image

from . import config, correspondence
from .calibration import solve
from .face_features import REGIONS
from .refine import number, validate
from .store import digest


# Paired landmarks distributed across forehead, canthi, nose, cheeks and chin.
# Avoid the inner lip curves, which move substantially with speech.
CONTROLS = (9, 10, 109, 338, 151, 108, 337, 55, 285, 133, 362, 33, 263, 158, 385,
            230, 450, 197, 168, 196, 419, 5, 4, 1, 6, 45, 275, 2, 98, 327, 64,
            294, 50, 280, 117, 346, 147, 376, 123, 352, 205, 425, 101, 330, 207,
            427, 57, 287, 61, 291, 18, 200, 199, 175)

# Forehead, eye corners, bridge and nose tip. Keep the expression being
# transferred out of both the pose estimate and the final camera solve.
RIGID = (9, 10, 109, 338, 151, 133, 362, 33, 263, 197, 168, 196, 419, 5, 4, 1, 6)


def eye_frame(frame):
    if not isinstance(frame, dict) or set(frame) != {"eye_midpoint_m", "eye_distance_mm"}:
        raise ValueError("face_frame requires eye_midpoint_m and eye_distance_mm")
    mid = frame["eye_midpoint_m"]
    if not isinstance(mid, list) or len(mid) != 3:
        raise ValueError("eye_midpoint_m requires three world coordinates")
    for x in mid:
        number(x, "eye_midpoint_m", -1e7, 1e7)
    number(frame["eye_distance_mm"], "eye_distance_mm", .001, 1e6)
    return np.asarray(mid, dtype=float), frame["eye_distance_mm"] * .001


def normalized(points):
    """Remove image roll, yaw, pitch and scale using 3-D eye and facial axes."""
    # Detector coordinates run right, down, away. Work in a right-handed
    # frame with +X to the right of a frontal photo and +Z toward the camera.
    p = points * [1., -1., -1.]
    eye_a = p[[33, 133]].mean(axis=0)
    eye_b = p[[362, 263]].mean(axis=0)
    right = eye_b - eye_a
    baseline = np.linalg.norm(right)
    if not np.isfinite(baseline) or baseline < 1e-6:
        raise ValueError("Degenerate eye baseline")
    right /= baseline
    up = p[9] - p[152]
    up -= right * (right @ up)
    height = np.linalg.norm(up)
    if not np.isfinite(height) or height < 1e-6:
        raise ValueError("Cannot infer an upright face frame")
    up /= height
    toward = np.cross(right, up)
    # A small neutral pitch relative to the glabella-to-chin line matches
    # the assumed standing frame. Absolute cranial pitch is not measured.
    tilt = np.deg2rad(5.)
    z = up * np.cos(tilt) - toward * np.sin(tilt)
    y = np.cross(z, right)
    q = (p - (eye_a + eye_b) * .5) @ np.column_stack((right, y, z)) / baseline
    if not np.isfinite(q).all() or q[1, 1] >= 0:
        raise ValueError("Invalid depth orientation. The nose must point toward -Y")
    return q


def _align_pitch(training, primary):
    """Remove relative pitch caused by jaw motion about the shared eye axis."""
    reference = training[primary][list(RIGID), 1:]
    for name, points in training.items():
        if name == primary:
            continue
        yz = points[list(RIGID), 1:]
        # Median signed rotation around X. Points on the axis carry no angle.
        dot = (yz * reference).sum(axis=1)
        cross = yz[:, 0] * reference[:, 1] - yz[:, 1] * reference[:, 0]
        valid = np.hypot(dot, cross) > 1e-6
        if not valid.any():
            raise ValueError(f"{name}: cannot align face pitch")
        angle = np.median(np.arctan2(cross[valid], dot[valid]))
        c, s = np.cos(angle), np.sin(angle)
        points[:, 1:] = points[:, 1:] @ [[c, s], [-s, c]]


def _expression(world, view, xy, inside, distance):
    """Match local offsets in the primary image plane, retaining consensus ray depth."""
    # Identical anchors to the final solve. Span affects only camera distance.
    try:
        cam = solve(view["anchors"], span_m=1.)
    except (np.linalg.LinAlgError, ValueError) as exc:
        raise ValueError(f"{view['camera']}: {exc}") from exc
    axes = np.asarray(cam["rotation"])[:, :2].T * [[1], [-1]]
    observed = (xy - cam["centre"]) / cam["pixels_per_m"]
    residual = observed - (world - cam["target_m"]) @ axes.T
    # A grossly displaced corner could otherwise drag its entire contour.
    limit = .25 * distance
    usable = inside & (np.linalg.norm(residual, axis=1) <= limit)
    regions = {}
    for key, parts, origin in (
            ("right_eye", ("right_eye", "right_brow"), "right_eye_corners"),
            ("left_eye", ("left_eye", "left_brow"), "left_eye_corners"),
            ("mouth", ("upper_lip", "lower_lip"), "mouth_corners")):
        ids = np.array(sorted({i for part in parts for i in REGIONS[part]} - set(RIGID)))
        corners = REGIONS[origin]
        delta = residual[ids] - residual[corners].mean(axis=0)
        lengths = np.linalg.norm(delta, axis=1)
        use = usable[corners].all() & usable[ids] & (lengths <= limit)
        world[ids[use]] += delta[use] @ axes
        regions[key] = dict(origin_indices=corners, unusable_origin_indices=[i for i in corners if not usable[i]],
                            used_indices=ids[use].tolist(),
                            skipped_indices=ids[~use].tolist(),
                            peak_shift_mm=float(lengths[use].max(initial=0.) * 1000))
    return dict(method="relative_2d", limit_mm=limit * 1000, regions=regions,
                note="Lids and brows use each eye's corner midpoint. Both lips use the mouth-corner "
                     "midpoint. Clipped or excessive corrections retain the fit median. A single view "
                     "cannot measure hidden contours or ray depth. Depth remains inferred from all fit "
                     "views. With only two views the median averages both and cannot reject a bad depth.")


def infer(fields, base, detector=None):
    """Return a validated measured-view manifest and an explicitly inferred guide."""
    if fields.get("mode") != "face":
        raise ValueError("face_frame is only supported for mode=face")
    frame = fields["face_frame"]
    mid, distance = eye_frame(frame)
    # Validate all photo identities, roles and settings before detector work.
    # These temporary intrinsics are removed before the independent solver runs.
    pending = dict(fields, views=[])
    del pending["face_frame"]
    for view in fields["views"]:
        if not isinstance(view, dict) or {"anchors", "centre", "pixels_per_m"}.intersection(view):
            raise ValueError("Do not mix face_frame with manual anchors or camera intrinsics")
        pending["views"].append(dict(view, centre=[0., 0.], pixels_per_m=1.))
    prepared = validate(pending, base)
    primary = prepared.get("primary_view")
    task = Path(detector).resolve() if detector else config.resource("LOOPWRIGHT_FACE_TASK")
    if not task or not task.is_file():
        raise ValueError("Supply --detector or configure LOOPWRIGHT_FACE_TASK for face_frame")
    task_hash = digest(task)
    measured, training = {}, {}
    with correspondence.face_detector(task) as engine:
        # Inference in image mode is stateless. Always process held-out photos last.
        for view in sorted(prepared["views"], key=lambda v: v["role"] != "fit"):
            name = view["camera"]
            points = np.asarray(correspondence.landmarks(
                engine, Path(view["source"]), view.get("crop"), view.get("exposure", 1.),
                with_depth=True), dtype=float)
            if points.shape != (468, 3) or not np.isfinite(points).all():
                raise ValueError(f"{name}: expected 468 finite XYZ landmarks")
            measured[name] = points[:, :2].copy()
            if view["role"] == "fit":
                try:
                    training[name] = normalized(points)
                except ValueError as exc:
                    raise ValueError(f"{name}: {exc}") from exc

    if primary:
        _align_pitch(training, primary)
    # Depth is an estimate. Median aggregation limits expression and lighting
    # outliers. Recenter and scale again since medians need not preserve means.
    points = np.median(np.stack(list(training.values())), axis=0)
    eyes = points[[33, 133, 362, 263]].reshape(2, 2, 3).mean(axis=1)
    width = np.linalg.norm(eyes[1] - eyes[0])
    if width < 1e-6 or eyes[1, 0] <= eyes[0, 0]:
        raise ValueError("Ambiguous eye orientation in inferred guide")
    world = mid + (points - eyes.mean(axis=0)) * (distance / width)
    if not np.isfinite(world).all() or world[1, 1] >= mid[1]:
        raise ValueError("Invalid inferred facial depth")

    selected = {}
    controls = RIGID if primary else CONTROLS
    for view in prepared["views"]:
        del view["centre"], view["pixels_per_m"]
        name = view["camera"]
        xy = measured[name]
        with Image.open(view["source"]) as im:
            w, h = im.size
        # A clipped forehead may be inferred off-frame. Never clamp these
        # coordinates to an image edge or label those pixels as observations.
        x, y, w, h = view["crop"] if primary and view.get("crop") else (0, 0, w, h)
        inside = ((x <= xy[:, 0]) & (xy[:, 0] <= x + w - 1)
                  & (y <= xy[:, 1]) & (xy[:, 1] <= y + h - 1))
        ids = [i for i in controls if inside[i]]
        if name in training:
            selected[name] = ids
        view["anchors"] = [dict(xyz=world[i].tolist(), xy=xy[i].tolist()) for i in ids]
        if name == primary:
            expression = _expression(world, view, xy, inside, distance)
    guide = dict(inferred=True, xyz_m=world.tolist(), fit_cameras=list(training), face_frame=frame,
                 detector=str(task), detector_sha256=task_hash, anchor_indices=selected,
                 note="Estimated from fit photos and relative depth, not measured ground truth. "
                      "468 indexed world XYZ points in metres, facing -Y with +Z up. "
                      "Assumes a 5 degree pitch from the glabella-to-chin axis.")
    if primary:
        guide.update(primary_view=primary, expression=expression)
        guide["note"] += " Fit pitches aligned to the primary view on rigid controls."
    return prepared, guide
