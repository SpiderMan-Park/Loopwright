# SPDX-License-Identifier: MIT
"""Non-rigid point-to-plane fitting on a temporary graph of coincident samples."""
from __future__ import annotations

import numpy as np
from mathutils.bvhtree import BVHTree

from .native_alignment import face_mask, ramp, require
from .native_bending import Bending


def lengths(x):
    return np.linalg.norm(x, axis=1)


def normals(p, t):
    a, b, c = p[t[:, 0]], p[t[:, 1]], p[t[:, 2]]
    return np.cross(b - a, c - a)


def unit_vectors(v):
    return v / np.maximum(lengths(v)[:, None], 1e-30)


def sample(tree, points):
    xyz, direction = [], []
    for p in points:
        q, n, _, _ = tree.find_nearest(p)
        require(q is not None, "Target has no usable surface near the selected mesh.")
        xyz.append(q)
        direction.append(n)
    return np.asarray(xyz), np.asarray(direction)


def graph(p, triangles, locked, mask, metrics):
    """Measure real openings after identifying UV duplicates, without welding the mesh."""
    edges = np.concatenate([triangles[:, [0, 1]], triangles[:, [1, 2]], triangles[:, [2, 0]]])
    edges, hits = np.unique(np.sort(edges, axis=1), axis=0, return_counts=True)
    border = np.unique(edges[hits != 2])
    locked[border] = True
    n = normals(p, triangles)
    normal = np.zeros_like(p)
    for corner in triangles.T:
        np.add.at(normal, corner, n)
    normal = unit_vectors(normal)
    locked[lengths(normal) < 0.5] = True
    # Two sides of a touching fold can occupy one position. Never move such a junction.
    fn = unit_vectors(n)
    for corner in triangles.T:
        locked[corner[(fn * normal[corner]).sum(1) < -0.05]] = True
    a, b = edges.T
    length = lengths(p[a] - p[b])
    require((length > 0).all() and (lengths(n) > 0).all(),
            "Source has collapsed edges or triangles. Repair the input first.")
    # A one-ring falloff prevents a hinge at a pinned seam.
    mask[locked] = 0
    neighbors = np.concatenate([a[locked[b]], b[locked[a]]])
    mask[neighbors] *= 0.4
    metrics.update(boundary_vertices=len(border), locked_positions=int((mask == 0).sum()))
    return edges, length, normal


def _neighbor_filter(edges, length, normal):
    i, j = np.concatenate([edges, edges[:, ::-1]]).T
    cosine = np.sum(normal[i] * normal[j], axis=1)
    weight = (0.05 + np.maximum(0, cosine) ** 2) / np.tile(length, 2)
    degree = np.bincount(i, weight, minlength=len(normal))
    weight /= np.maximum(1e-30, degree[i])

    def average(x):
        return np.column_stack([np.bincount(i, weight * x[j, k], minlength=len(x)) for k in range(3)])
    return average


def quality(before, after, tri, edges, original_length, unit, bending=None):
    old, new = normals(before, tri), normals(after, tri)
    direction = (unit_vectors(old) * unit_vectors(new)).sum(1)
    ratio = lengths(new) / lengths(old)
    stretch = lengths(after[edges[:, 0]] - after[edges[:, 1]]) / original_length
    report = dict(flipped_triangles=int((direction <= 0).sum()),
                  collapsed_triangles=int((ratio < 0.25).sum()),
                  min_normal_dot=float(direction.min()), min_area_ratio=float(ratio.min()),
                  min_edge_ratio=float(stretch.min()), max_edge_ratio=float(stretch.max()),
                  max_shift_rel=float(lengths(after - before).max() / unit))
    ok = (direction.min() > 0.45 and ratio.min() >= 0.35 and ratio.max() <= 2.35 and
          stretch.min() >= 0.66 and stretch.max() <= 1.45)
    if bending:
        changes = bending.changes(unit_vectors(old), unit_vectors(new))
        if len(changes):
            report.update(normal_jump_p95=float(np.percentile(changes, 95)),
                          normal_jump_max=float(changes.max()))
            ok = ok and report["normal_jump_p95"] <= 0.08 and report["normal_jump_max"] <= 0.24
    return ok, report


def _limit(field, limit):
    return field * np.minimum(1, limit / np.maximum(lengths(field), 1e-30))[:, None]


def _limit_gradient(delta, edges, length, mask):
    """Project overly steep displacement differences locally before global line search."""
    a, b = edges.T
    for _ in range(35):
        diff = delta[a] - delta[b]
        excess = lengths(diff) - 0.235 * length
        hot = excess > 0.002 * length
        if not hot.any():
            break
        i, j = a[hot], b[hot]
        correction = unit_vectors(diff[hot]) * excess[hot, None]
        mobility = (mask[i] + mask[j])[:, None]
        indices = np.concatenate([i, j])
        # Share a correction according to mobility. A locked endpoint stays fixed.
        offsets = np.concatenate([-correction, correction]) / np.tile(mobility, (2, 1))
        total = np.zeros_like(delta)
        np.add.at(total, indices, offsets)
        count = np.bincount(indices, minlength=len(delta))
        delta += total * (mask / np.maximum(count, 1))[:, None]
    return delta


def _landmark_delta(points, anchors, width):
    fixed, residual, weights = anchors
    out, mass = np.zeros_like(points), np.zeros(len(points))
    for location, delta, w in zip(fixed, residual, weights):
        kernel = w * np.exp(-0.5 * (lengths(points - location) / (width * 0.085)) ** 2)
        out += kernel[:, None] * delta
        mass += kernel
    return out / (0.32 + mass[:, None])


def solve(points, tri, ref, ref_tri, unit, frame, anchors, locked, options, metrics, splits):
    """Estimate a constrained displacement and accept only an independently remeasured improvement."""
    mask = face_mask(points, frame) if frame else np.ones(len(points))
    edges, length, normal = graph(points, tri, locked, mask, metrics)
    active = np.flatnonzero(mask > 0.05)
    require(len(active) >= 6, "Too few free surface samples. Check openings and protected regions.")
    tree = BVHTree.FromPolygons(ref, ref_tri, all_triangles=True)
    pos = points[active]
    projection, target_normal = sample(tree, pos)
    difference = projection - pos
    distances = lengths(difference) / unit
    cosine = np.sum(normal[active] * target_normal, axis=1)
    valid = (distances < 0.095) & (cosine > 0.22)
    coverage = float(np.mean(valid))
    metrics.update(samples=len(active), correspondences=int(valid.sum()), correspondence_ratio=coverage,
                   residual_before=float(np.mean(distances)), before_p95=float(np.percentile(distances, 95)))
    require(coverage >= 0.58 and metrics["before_p95"] < 0.16,
            "Insufficient compatible target surface. Check object selection, orientation and alignment.")
    average = _neighbor_filter(edges, length, normal)
    bending = Bending(points, tri, mask > 0, unit * 0.038, splits) if frame else None
    delta = np.zeros_like(points)
    best = None
    if metrics["residual_before"] <= 1e-6:
        _, report = quality(points, points, tri, edges, length, unit, bending)
        metrics.update(report)
        metrics.update(residual_after=metrics["residual_before"], after_p95=metrics["before_p95"],
                       improvement=0.0, moved_positions=0, passes=0, boundary_shift=0.0)
        return delta, coverage

    for stage in range(options["passes"]):
        if stage:
            difference = matched - (pos + delta[active])
            cosine = np.sum(normal[active] * target_normal, axis=1)
            distances = lengths(difference) / unit
        field, data_weight = np.zeros_like(points), np.zeros(len(points))
        plane = target_normal * (target_normal * difference).sum(axis=1)[:, None]
        data_weight[active] = valid * ramp((cosine - 0.2) / 0.48) * ramp((0.10 - distances) / 0.06)
        field[active] = 0.85 * plane + 0.15 * difference
        if anchors is not None and stage == 0:
            field[active] += 0.35 * _landmark_delta(pos, anchors, unit)
        field = _limit(field, unit * options["max_shift"])
        # Regularize displacements rather than smoothing the original mesh.
        w = data_weight[:, None]
        update = field * w * mask[:, None]
        for _ in range(options["iterations"]):
            update = mask[:, None] * (w * field + 3.0 * average(update)) / (w + 3.0)
        strength = options["strength"] * 0.8 ** stage
        proposal = _limit(delta + strength * update, unit * options["max_shift"])
        proposal[mask == 0] = 0
        proposal = _limit_gradient(proposal, edges, length, mask)
        if bending:
            proposal = _limit(bending.smooth(proposal), unit * options["max_shift"])
        # Backtrack from the last accepted iterate. All limits measure total change from rest.
        for step in (1.0, 0.75, 0.5, 0.3, 0.15, 0.075):
            displacement = delta + (proposal - delta) * step
            candidate = points + displacement
            ok, report = quality(points, candidate, tri, edges, length, unit, bending)
            if not ok:
                continue
            matched, target_normal = sample(tree, candidate[active])
            after = lengths(matched - candidate[active]) / unit
            improvement = 1.0 - float(after.mean()) / metrics["residual_before"]
            if improvement < 0.02 or after.mean() >= metrics.get("residual_after", float("inf")):
                continue
            p95 = float(np.percentile(after, 95))
            if p95 > metrics["before_p95"] * 1.05 + 1e-6:
                continue
            delta = displacement
            metrics.update(report, passes=stage + 1, last_step=strength * step,
                           residual_after=float(after.mean()), after_p95=p95, improvement=improvement,
                           moved_positions=int((lengths(delta) > unit * 1e-7).sum()))
            metrics["boundary_shift"] = float(lengths(delta[locked]).max(initial=0))
            best = (0.30 * coverage + 0.40 * np.exp(-after.mean() / 0.025)
                    + 0.15 * np.exp(-p95 / 0.055) + 0.15 * min(1, improvement * 2))
            if "normal_jump_p95" in report:
                continuity = np.exp(-report["normal_jump_p95"] / 0.20 - report["normal_jump_max"] / 0.75)
                best = 0.90 * best + 0.10 * continuity
            break
        else:
            break
    require(best is not None, "No safe step improved the fit while preserving orientation and edge lengths.")
    return delta, float(best)
