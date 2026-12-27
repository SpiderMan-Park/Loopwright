# SPDX-License-Identifier: MIT
"""Read-only checks of apparent iris position. Never transfer gaze to the skull."""
from __future__ import annotations
from pathlib import Path

import numpy as np

from . import correspondence
from .store import digest


# Subject sides in unmirrored images. The center is followed by four rim points.
_EYES = {"right": (468, 33, 133), "left": (473, 362, 263)}


def _eye(points, center, i, j):
    width = float(np.linalg.norm(points[i] - points[j]))
    radius = float(np.linalg.norm(points[center+1] - points[center+3])) / 2.
    offset = points[center] - (points[i] + points[j]) * .5
    if width < 1. or not 0. < 2. * radius < width or np.linalg.norm(offset) >= width * .5:
        raise ValueError("Indistinct eye corners or iris")
    return offset, 2. * radius, width


def compare(view, camera, source, render, marks, limit):
    for array, name in ((source, "target_px"), (render, "measured_px")):
        if array.shape != (478, 2) or not np.isfinite(array).all():
            raise ValueError("Expected both iris rings")
        if not np.allclose(array[:468], marks[name], rtol=0., atol=.01):
            raise ValueError("Face detections no longer match the stored observations")
    src_scale = 1000. / view["pixels_per_m"]
    dst_scale = 1000. * camera["span"] / camera["size"]
    eyes = {}
    for side, (center, i, j) in _EYES.items():
        try:
            a, da, width = _eye(source, center, i, j)
            b, db, _ = _eye(render, center, i, j)
        except ValueError as exc:
            eyes[side] = dict(measured=False, issue=str(exc))
            continue
        # Preserve the camera sign convention. Separate absolute iris drift
        # from movement of the entire eye, measured by its corner midpoint.
        absolute = ((render[center] - .5 * camera["size"]) * dst_scale -
                    (source[center] - view["centre"]) * src_scale)
        relative = b * dst_scale - a * src_scale
        error = round(float(np.linalg.norm(relative)), 6)
        diameter = round(db * dst_scale - da * src_scale, 6)
        eyes[side] = dict(measured=True, source_eye_width_px=round(width, 4),
                          source_diameter_px=round(da, 4), apparent_diameter_delta_mm=diameter,
                          center_delta_mm=absolute.round(6).tolist(),
                          relative_delta_mm=relative.round(6).tolist(), relative_error_mm=error,
                          over_limit=max(error, abs(diameter)) > limit)
    return eyes


def review(cfg, raw, pins, folder, files):
    """Use the same detector, original pixels, exposure, crops and retained renders."""
    # The validated face run's last file is the exact detector, including when
    # its path originally came from a CLI argument instead of local settings.
    task = Path(next(reversed(files)))
    if digest(task) != files[str(task)]:
        raise ValueError("Face detector changed")
    rows = {}
    with correspondence.face_detector(task) as engine:
        for v in cfg["views"]:
            key = v["camera"]
            camera = raw[key]
            row = dict(role=v["role"], primary=key == cfg.get("primary_view"))
            rows[key] = row
            if pins[key]["measured_px"] is None:
                row.update(measured=False, issue="Missing face measurement")
                continue
            try:
                src = correspondence.landmarks(engine, Path(v["source"]), v.get("crop"),
                                               v.get("exposure", 1.), with_iris=True)
                seen = correspondence.landmarks(engine, folder / camera["render"], with_iris=True)
            except ValueError:
                row.update(measured=False, issue="Unable to measure 478 landmarks")
                continue
            eyes = compare(v, camera, src, seen, pins[key], cfg["region_mm"])
            row.update(eyes=eyes, measured=all(eye["measured"] for eye in eyes.values()))
    return dict(detector_sha256=files[str(task)], views=rows,
                unmeasured_views=[key for key, row in rows.items() if not row["measured"]],
                over_threshold_views=[key for key, row in rows.items()
                                      if any(eye.get("over_limit") for eye in row.get("eyes", {}).values())],
                scope="Model minus photo, right/down positive. Relative to each projected corner midpoint. "
                      "Review image resolution, lighting, gaze and occlusion. No 3D gaze estimate or fit change.")
