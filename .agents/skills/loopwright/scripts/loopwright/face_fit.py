# SPDX-License-Identifier: MIT
"""Robust triangulation and local feature correction using only fitting observations."""
from __future__ import annotations
import numpy as np

from .blender.deformation import contour_field
from .face_features import CONTROLS, REGIONS, LENGTHS


def _solve(axes, values, weights, ridge):
    matrix = np.einsum("ij,ika,ikb->jab", weights, axes, axes)
    rhs = np.einsum("ij,ika,ijk->ja", weights, axes, values)
    return np.linalg.solve(matrix + np.eye(3) * ridge, rhs[..., None])[..., 0]


def _robust(axes, values, weights, band, ridge):
    """Reweight projection disagreement, not the magnitude of a shared move."""
    current = weights
    for iteration in range(3):
        result = _solve(axes, values, current, ridge)
        if iteration < 2:
            error = np.linalg.norm(values - result @ axes.transpose(0, 2, 1), axis=2)
            current = weights / np.maximum(1., error / band)
    return result, current


def expression_weights(target, seen, primary, scale):
    """Attenuate isolated opens/blinks, preserving fit-view anchors and eye corners.

    Compare the *change* in each projected opening, so a perspective-shortened
    opening already reproduced by its camera needs no correction. These are
    fitting confidences only. All original points still count in all scores.
    """
    weight = np.ones(seen.shape[:2])
    for pair, group in (("lip_gap", "mouth"), ("left_eye_opening", "left_eye"),
                        ("right_eye_opening", "right_eye")):
        i, j = LENGTHS[pair]
        source = np.linalg.norm(target[:, i] - target[:, j], axis=1)
        model = np.linalg.norm(seen[:, i] - seen[:, j], axis=1)
        change = source - model
        reference = np.median(change) if primary is None else change[primary]
        influence = 1. / (1. + ((change - reference) / scale)**2)
        if group == "mouth":
            weight[:, CONTROLS["mouth"]] *= influence[:, None]
            weight[:, CONTROLS["jaw"]] *= .35 + .65 * influence[:, None]
        else:
            corners = REGIONS[group + "_corners"]
            lids = [i for i in REGIONS[group] if i not in corners]
            weight[:, lids] *= influence[:, None]
    return weight


def solve(train, axes, observed, projected, residuals, weights, step):
    """Separate the location of each *rendered* feature from its desired motion."""
    primary = next((i for i, s in enumerate(train) if s.get("primary")), None)
    # Use world distances derived from the scale of this face, including miniatures.
    left = observed[:, [263, 362]].mean(axis=1)
    right = observed[:, [33, 133]].mean(axis=1)
    span = float(np.median(np.linalg.norm(left - right, axis=1)))
    band = .025 * span if span > 1.e-8 else step
    centres, reliable = _robust(axes, projected, np.ones_like(weights), band, 1.e-12)
    gains = expression_weights(observed + residuals, observed, primary, band)
    prior = weights * gains * reliable
    if primary is not None:
        # Preserve the main view in its own image plane. Secondary directions
        # still determine depth, which cannot be read from a single photograph.
        prior[primary] *= max(2., len(train) - 1)
    shift, _ = _robust(axes, residuals, prior, band, .32)
    return centres, shift


def _opening(centres, shift, group):
    """Opposite displacements across the local gap. Leave the two corners fixed."""
    if group == "mouth":
        edges = [(REGIONS["inner_upper_lip"][1:-1], REGIONS["inner_lower_lip"][1:-1])]
    elif group == "eyes":
        edges = [(REGIONS[s + "_upper_lid"], REGIONS[s + "_lower_lid"]) for s in ("left", "right")]
    else:
        raise ValueError("Expected eyes or mouth for an opening correction")
    motion = np.zeros_like(shift)
    for upper, lower in edges:
        separation = centres[upper] - centres[lower]
        gap = np.linalg.norm(separation, axis=1, keepdims=True)
        axis = separation / np.maximum(gap, 1.e-9)
        request = np.sum((shift[upper] - shift[lower]) * axis, axis=1, keepdims=True)
        # Bound closure by half the existing gap. Coincident samples cannot
        # be split safely by a single-valued field.
        move = axis * np.clip(.5 * request, -.25 * gap, .5 * gap)
        motion[upper], motion[lower] = move, -move
    return motion


def detail(centres, shift, method, step, blur, symmetry):
    """Fit opposed contours with a compact regularized kernel.

    Zero-motion controls constrain nearby, unselected features. Shape-only
    trials remove common translation while retaining the two sides' differences.
    """
    group = method.partition(":")[2]
    if group and group not in CONTROLS:
        raise ValueError("Unknown contour region")
    ids = sorted(i for indices in CONTROLS.values() for i in indices)
    if method.startswith("opening:"):
        motion = _opening(centres, shift, group)
        # Keep the trial local even on a large or small head.
        span = np.linalg.norm(centres[[263, 362]].mean(axis=0) - centres[[33, 133]].mean(axis=0))
        radius = min(blur, .095 * span) if span > 1.e-8 else .35 * blur
        step = min(step, radius * .1)
    else:
        radius = blur * (1. if method == "shape" else 1.25)
        motion = np.zeros_like(shift)
        for name, indices in CONTROLS.items():
            if group and name != group:
                continue
            motion[indices] = shift[indices]
            if method == "shape":
                motion[indices] -= shift[indices].mean(axis=0)
    points = centres[ids]
    motion = motion[ids] * (.48 if method == "shape" else .72)
    motion /= np.maximum(1., np.linalg.norm(motion, axis=1, keepdims=True) / step)
    if symmetry:
        points = np.vstack((points, points * [-1, 1, 1]))
        motion = np.vstack((motion, motion * [-1, 1, 1]))
    return contour_field(points, motion, radius, step)
