# SPDX-License-Identifier: MIT
"""Shared landmark definitions for correction, scoring and portrait inspection."""
from __future__ import annotations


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

# Keep the original six-region measure comparable to existing asset reports.
# Opposed contours need independent observations even when their centroid is exact.
REGIONS.update({
    "right_upper_lid": [246,161,160,159,158,157,173],
    "right_lower_lid": [7,163,144,145,153,154,155],
    "left_upper_lid": [466,388,387,386,385,384,398],
    "left_lower_lid": [249,390,373,374,380,381,382],
    "inner_upper_lip": REGIONS["upper_lip"][11:],
    "inner_lower_lip": REGIONS["lower_lip"][11:],
})
LENGTHS.update({
    "right_brow_span": [70,107], "left_brow_span": [300,336],
    "right_brow_clearance": [105,159], "left_brow_clearance": [334,386],
    "right_ala_to_tip": [98,1], "left_ala_to_tip": [327,1],
    "right_cupid_bow": [37,0], "left_cupid_bow": [267,0],
})

# Fold the two sides back into families only after measuring each curve.
CURVES = {
    "brows": ("right_brow", "left_brow"),
    "eyes": ("right_eye_corners", "left_eye_corners", "right_upper_lid", "right_lower_lid",
             "left_upper_lid", "left_lower_lid"),
    "nose": ("nose_bridge", "nose_tip", "right_ala", "left_ala"),
    "mouth": ("upper_lip", "lower_lip", "inner_upper_lip", "inner_lower_lip", "mouth_corners"),
    "cheeks": ("right_cheek", "left_cheek"),
    "jaw": ("right_jaw", "left_jaw", "chin"),
}
RELATIONS = {
    "eyes": ("right_eye_width", "left_eye_width", "right_eye_opening", "left_eye_opening",
             "inner_eye_span", "outer_eye_span"),
    "nose": ("nose_width", "nose_bridge_length", "right_ala_to_tip", "left_ala_to_tip"),
    "mouth": ("mouth_width", "lip_gap", "upper_lip_height", "lower_lip_height",
              "right_cupid_bow", "left_cupid_bow"),
    "brows": ("right_brow_span", "left_brow_span", "right_brow_clearance", "left_brow_clearance"),
}
CONTROLS = {key: sorted({i for name in names for i in REGIONS[name]}) for key, names in CURVES.items()}


def measure(residual):
    """Use vector errors as well as positions. A tilted eye can have the right width."""
    import numpy as np
    delta = np.asarray(residual, float) * 1000
    if delta.shape != (468, 2) or not np.isfinite(delta).all():
        raise ValueError("Expected 468 paired facial landmarks")
    errors = np.linalg.norm(delta, axis=1)
    regions = {key: round(float(errors[ids].mean()), 6) for key, ids in REGIONS.items()}
    pairs = {key: round(float(np.linalg.norm(delta[i] - delta[j])), 6)
             for key, (i, j) in LENGTHS.items()}

    def mean(values):
        return round(sum(values) / len(values), 6)

    groups = {}
    for key, names in RELATIONS.items():
        contour = mean([regions[name] for name in CURVES[key]])
        shape = mean([pairs[name] for name in names])
        groups[key] = mean([contour, shape])
    return dict(mean_mm=mean(groups.values()), groups_mm=groups, regions_mm=regions, vectors_mm=pairs)


def summarize(rows):
    """Aggregate a single role. No weighting or outlier removal from the measurements."""
    region, camera, part = max((d, camera, part) for camera, row in rows
                               for part, d in row["features"]["regions_mm"].items())
    vector, view, pair = max((d, camera, pair) for camera, row in rows
                             for pair, d in row["features"]["vectors_mm"].items())
    mean = sum(row["features"]["mean_mm"] for _, row in rows) / len(rows)
    summary = dict(mean_mm=round(mean, 6), max_region_mm=region, worst_region=part, worst_view=camera,
                   max_vector_mm=vector, worst_vector=pair, worst_vector_view=view)
    for name, row in rows:
        if row.get("primary"):
            summary["primary"] = dict(camera=name, mean_mm=row["mean_mm"], features_mm=row["features"]["mean_mm"],
                                      groups_mm=row["features"]["groups_mm"])
    return summary
