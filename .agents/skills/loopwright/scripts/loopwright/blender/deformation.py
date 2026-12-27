# SPDX-License-Identifier: MIT
"""World-space displacement fields, shared by Blender and the numerical solver."""
import numpy as np


def compact(points, centres, radius):
    """Wendland C2 basis with zero displacement and slope at the support boundary."""
    d = np.linalg.norm(points[:, None, :] - centres[None, :, :], axis=-1) / radius
    return np.maximum(1. - d, 0.)**4 * (4. * d + 1.)


def contour_field(centres, shift, radius, limit):
    # Neighbouring lid/lip samples may ask for opposite motions. Solve for
    # coefficients instead of averaging them together. The diagonal stabilizes
    # closed contours, coincident constraints and mirrored midline samples.
    kernel = compact(centres, centres, radius)
    coefficients = np.linalg.solve(kernel + .16 * np.eye(len(kernel)), shift)
    return dict(points=centres.tolist(), offsets=coefficients.tolist(), radius=radius,
                kernel="wendland", limit_m=limit)


def displacement(points, field):
    centres = np.asarray(field["points"], float)
    delta = np.asarray(field["offsets"], float)
    radius = field["radius"]
    contour = field.get("kernel") == "wendland"
    result = np.zeros_like(points, dtype=float)
    reach = radius if contour else 3 * radius
    nearby = np.flatnonzero(np.all((points >= centres.min(axis=0) - reach) &
                                   (points <= centres.max(axis=0) + reach), axis=1))
    for start in range(0, len(nearby), 512):
        ids = nearby[start:start+512]
        q = points[ids]
        if contour:
            # Coefficients are not displacements. Apply the step bound to the
            # evaluated field, including between and outside the control points.
            move = compact(q, centres, radius) @ delta
            result[ids] = move / np.maximum(1., np.linalg.norm(move, axis=1, keepdims=True) / field["limit_m"])
        else:
            v = np.sum((q[:, None, :] - centres[None, :, :])**2, axis=-1) / (radius * radius)
            weights = np.maximum(0., np.exp(-v) - np.exp(-9.))
            result[ids] = (weights @ delta) / (weights.sum(axis=1, keepdims=True) + .64)
    return result


def collapsed_triangles(coords, triangles, linear):
    """Check the actual diagonal in stored precision, including tiny quad caps."""
    # Subtract translation before transforming, avoiding far-origin cancellation.
    a, b, c = np.asarray(coords, float)[triangles].transpose(1, 0, 2)
    u, v = (b - a) @ linear.T, (c - a) @ linear.T
    longest2 = np.maximum.reduce([np.sum(e*e, axis=1) for e in (u, v, u-v)])
    area2 = np.linalg.norm(np.cross(u, v), axis=1)
    return triangles[area2 <= 1.e-9 * longest2]


def preserve_cap(source, stored, triangle, linear, fixed, limit):
    """Preserve a tiny source triangle when independent float32 rounding flattens it.

    Permit only an almost rigid translation. Never introduce thickness or move
    protected geometry. Larger deformations must be rejected by the caller.
    """
    if fixed[triangle].any():
        return False
    start, end = source[triangle], stored[triangle]
    unit = np.spacing(np.maximum(np.abs(start), np.abs(end))).max(axis=0).astype(float)
    start = start.astype(float)
    shift = (end - start).mean(axis=0)
    shared = np.rint(shift / unit) * unit
    proposed = (start + shared).astype(np.float32)
    residual = (proposed.astype(float) - end) @ linear.T
    # Four representable increments, never more than half a micrometre.
    tolerance = min(5.e-7, 4. * np.linalg.norm(np.abs(linear) @ unit))
    if (np.linalg.norm(residual, axis=1).max() > tolerance or
            np.linalg.norm((proposed - start) @ linear.T, axis=1).max() > limit or
            len(collapsed_triangles(proposed, np.array([[0, 1, 2]]), linear))):
        return False
    stored[triangle] = proposed
    return True
