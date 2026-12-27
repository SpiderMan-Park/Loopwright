# SPDX-License-Identifier: MIT
"""Topology and bidirectional surface measurements for editing and reconstruction."""
from __future__ import annotations

import math
from collections import Counter
from itertools import product
from typing import NamedTuple

import numpy as np
from mathutils.bvhtree import BVHTree

from .boundary import count_chains, is_degenerate
from .document import read_mesh
from .projection import projector, sample_triangles, tessellation


def _scalar(x):
    return round(float(x), 8) if math.isfinite(x) else None


def topology_report(bm, name) -> dict:
    """Separate defects in adjacency from defects in face winding or geometry."""
    sides = Counter()
    bad_faces = 0
    corner_error = []
    for face in bm.faces:
        size = len(face.verts)
        sides[size] += 1
        if is_degenerate(face):
            bad_faces += 1
        elif size == 4:
            corner_error.extend(abs(math.degrees(loop.calc_angle()) - 90) for loop in face.loops)

    incidence = Counter()
    conflicts = 0
    for edge in bm.edges:
        linked = len(edge.link_faces)
        incidence[linked] += 1
        if linked == 2 and not edge.is_contiguous:
            conflicts += 1

    poles = Counter()
    isolated = 0
    for vertex in bm.verts:
        degree = len(vertex.link_edges)
        if not degree:
            isolated += 1
        elif degree != 4 and vertex.link_faces and not vertex.is_boundary:
            poles[str(degree)] += 1

    lengths = np.fromiter((edge.calc_length() for edge in bm.edges), float)
    mean = float(lengths.mean()) if len(lengths) else 0.
    nv, nf = len(bm.verts), len(bm.faces)
    return dict(
        object=name, verts=nv, faces=nf, tris=sides[3], quads=sides[4],
        ngons=nf - sides[3] - sides[4], quad_ratio=_scalar(sides[4] / max(1, nf)),
        poles=dict(poles), pole_ratio=_scalar(sum(poles.values()) / max(1, nv)),
        non_manifold_edges=sum(n for k, n in incidence.items() if k > 2),
        boundary_edges=incidence[1], wire_edges=incidence[0],
        winding_conflicts=conflicts, degenerate_faces=bad_faces,
        loose_verts=isolated, open_chains=count_chains(bm),
        avg_edge_length=mean if len(lengths) and math.isfinite(mean) else None,
        edge_length_cv=_scalar(lengths.std() / mean) if mean > 0 else None,
        quad_angle_dev_mean_deg=_scalar(np.mean(corner_error)) if corner_error else None,
    )


class _Field(NamedTuple):
    """Positions, unsigned relative distances and signed normal agreement."""

    points: np.ndarray
    distance: np.ndarray
    cosine: np.ndarray

    def select(self, mask):
        return _Field(*(column[mask] for column in self))

    @classmethod
    def compare(cls, samples, target, diag):
        points, normals = samples
        deviations = np.full(len(points), np.inf)
        agreement = np.zeros(len(points))
        if target is not None:
            for i, point in enumerate(points):
                _, normal, _, distance = target.find_nearest(point)
                if distance is not None:
                    deviations[i] = distance / diag
                    agreement[i] = normal.dot(normals[i])
        return cls(points, deviations, np.clip(agreement, -1, 1))


def _crop(samples, tree, center, radius):
    points, normals = samples
    inside = np.linalg.norm(points - center, axis=1) <= radius
    if not inside.any() and tree is not None:
        # A tiny patch can fall between samples. Report one actual intersection
        # of the surface with the ball instead of declaring the region empty.
        location, normal, _, distance = tree.find_nearest(center)
        if location is not None and distance <= radius:
            return np.array([location[:]]), np.array([normal[:]])
    return points[inside], normals[inside]


def measure_surfaces(source, bm, bvh, n, *, region=None) -> dict:
    """Off measures the candidate against the source. Missed reverses that query."""
    reference = source.samples(n)
    if bvh is None:
        candidate = (np.empty((0, 3)), np.empty((0, 3)))
    else:
        vertices, triangles = tessellation(bm)
        candidate = sample_triangles(vertices[triangles], n, np.random.default_rng(2))
        if not len(candidate[0]):
            bvh = None
    if region is not None:
        reference = _crop(reference, source.bvh, *region)
        candidate = _crop(candidate, bvh, *region)
    return {
        "off": _Field.compare(candidate, source.bvh, source.diag),
        "missed": _Field.compare(reference, bvh, source.diag),
    }


def _summary(pairs):
    # Each direction gets equal weight even if one local region is sampled more densely.
    measured = [f for f in pairs.values() if len(f.distance) and np.isfinite(f.distance).all()]
    close = [f.cosine[f.distance <= 0.02] for f in measured]
    count = sum(map(len, close))
    inverted = sum(int(np.count_nonzero(c < 0)) for c in close)
    return dict(
        chamfer_rel=_scalar(np.mean([f.distance.mean() for f in measured])) if measured else None,
        hausdorff95_rel=_scalar(max(np.percentile(f.distance, 95) for f in measured)) if measured else None,
        normal_consistency=_scalar(np.mean([np.abs(f.cosine).mean() for f in measured])) if measured else None,
        reversed_ratio=_scalar(inverted / count) if count else None,
    )


def summarize_surfaces(pairs) -> dict:
    summary = _summary({k: _Field(*v) for k, v in pairs.items()})
    return {("shape_" + k if k != "reversed_ratio" else k): v for k, v in summary.items()}


def _distances(points, tree, diag):
    if tree is None:
        return np.full(len(points), np.inf)
    return np.fromiter((tree.find_nearest(p)[3] / diag for p in points), float, count=len(points))


def _partition(points, count):
    """Farthest-first seeds cover thin appendages as well as dense regions."""
    if count <= 0 or not len(points):
        return np.empty((0, 3))
    indices = []
    squared = np.full(len(points), np.inf)
    index = np.argmax(np.linalg.norm(points - points.mean(axis=0), axis=1))
    for _ in range(min(count, len(points))):
        indices.append(index)
        delta = points - points[index]
        np.minimum(squared, np.einsum("ij,ij->i", delta, delta), out=squared)
        index = np.argmax(squared)
        if not squared[index]:
            break
    return points[indices]


def _assign(points, seeds):
    labels = np.empty(len(points), dtype=np.int32)
    best = np.full(len(points), np.inf)
    for i, seed in enumerate(seeds):
        delta = points - seed
        dist = np.einsum("ij,ij->i", delta, delta)
        changed = dist < best
        labels[changed] = i
        best[changed] = dist[changed]
    return labels


def _region(points):
    center = points[np.argmin(np.linalg.norm(points - points.mean(axis=0), axis=1))]
    return dict(center=center.tolist(), bbox_min=points.min(axis=0).tolist(),
                bbox_max=points.max(axis=0).tolist())


def _gaps(vertices, covered, step):
    missed = vertices[~covered]
    if not len(missed):
        return []
    # Connected occupied cells avoid splitting a continuous gap into a fixed
    # number of clusters. Support follows the candidate edge scale.
    cells = {}
    for i, key in enumerate(np.floor((missed - missed.min(axis=0)) / step).astype(int)):
        cells.setdefault(tuple(key), []).append(i)
    neighbors = tuple(product((-1, 0, 1), repeat=3))
    regions = []
    while cells:
        key, indices = cells.popitem()
        stack = [key]
        while stack:
            x, y, z = stack.pop()
            for dx, dy, dz in neighbors:
                adjacent = (x + dx, y + dy, z + dz)
                if adjacent in cells:
                    stack.append(adjacent)
                    indices.extend(cells.pop(adjacent))
        points = missed[indices]
        regions.append(dict(**_region(points), share=_scalar(len(points) / len(vertices))))
    return sorted(regions, key=lambda region: -region["share"])[:5]


def _local_report(reference, source, pairs, patches):
    from .viewport import locate_point

    seeds = _partition(pairs["missed"].points, patches)
    labels = {k: _assign(f.points, seeds) for k, f in pairs.items()}
    regions = []
    for i in range(len(seeds)):
        group = {k: f.select(labels[k] == i) for k, f in pairs.items()}
        points = group["missed"].points
        scores = _summary(group)
        errors = {k: np.percentile(f.distance, 95) for k, f in group.items() if len(f.distance)}
        peak = max(f.distance.max() for f in group.values() if len(f.distance))
        regions.append(dict(
            patch=i, **_region(points), area_share=_scalar(len(points) / len(pairs["missed"].points)),
            chamfer_rel=scores["chamfer_rel"], hausdorff95_rel=scores["hausdorff95_rel"],
            max_dev_rel=_scalar(peak), worse=max(errors, key=errors.get),
        ))
    median = _scalar(np.median([r["hausdorff95_rel"] for r in regions])) if regions else None
    worst = sorted(regions, key=lambda r: (r["hausdorff95_rel"], r["max_dev_rel"]), reverse=True)[:6]
    for region in worst:
        _, normal, _ = source.nearest(region["center"])
        region["view"], region["xy"] = locate_point(reference, region["center"], normal)
    return dict(shape_local=worst, shape_local_median_hausdorff95_rel=median)


def _half_report(source, vertices, covered, half):
    side = half.strip().upper()
    if len(side) == 2 and side[1] in "+-":
        side = side[::-1]
    if len(side) != 2 or side[0] not in "+-" or side[1] not in "XYZ":
        raise ValueError("Expected a half such as +X or -Z")
    axis = "XYZ".index(side[1])
    plane = source.sym_plane(axis)
    sign = 1 if side[0] == "+" else -1
    selected = sign * (vertices[:, axis] - plane) >= -source.diag * 1e-7
    return dict(coverage_half=_scalar(covered[selected].mean()) if selected.any() else None,
                half_note=f"{side} relative to {side[1]}={plane:.8g}, {int(selected.sum())} vertices")


def mesh_stats(obj: str, reference: str | None = None, samples: int = 3000,
               half: str | None = None, patches: int = 24) -> dict:
    with read_mesh(obj) as bm:
        report = topology_report(bm, obj)
        if reference is None:
            return report
        if samples <= 0 or patches < 0:
            raise ValueError("Expected positive samples and a nonnegative patch count")
        source = projector(reference)
        valid = report["faces"] > report["degenerate_faces"]
        tree = BVHTree.FromBMesh(bm) if valid else None
        pairs = measure_surfaces(source, bm, tree, samples)
        low = [vertex.co for vertex in bm.verts]
        dev = _distances(low, source.bvh, source.diag)
        report.update(surface_dev_mean_rel=_scalar(dev.mean()) if len(dev) else None,
                      surface_dev_max_rel=_scalar(dev.max()) if len(dev) else None)
    threshold = max(0.003, (report["avg_edge_length"] or 0) / (2 * source.diag))
    vertices = source.vertices
    if len(vertices) > samples:
        vertices = vertices[np.random.default_rng(3).choice(len(vertices), samples, replace=False)]
    covered = _distances(vertices, tree, source.diag) <= threshold
    report.update(coverage=_scalar(covered.mean()),
                  coverage_area=_scalar(np.mean(pairs["missed"].distance <= threshold)),
                  uncovered_regions=_gaps(vertices, covered, source.diag * max(0.04, 2 * threshold)),
                  shape_local=[], shape_local_median_hausdorff95_rel=None)
    if half is not None:
        report.update(_half_report(source, vertices, covered, half))
    report.update(summarize_surfaces(pairs))
    if valid and patches and len(pairs["off"].points):
        report.update(_local_report(reference, source, pairs, patches))
    return report


def _worst_examples(pairs, spacing):
    candidates = [(float(dist), kind, point) for kind, field in pairs.items()
                  for point, dist in zip(field.points, field.distance) if math.isfinite(dist)]
    chosen = []
    for deviation, kind, point in sorted(candidates, key=lambda sample: -sample[0]):
        if all(np.linalg.norm(point - ex["point"]) >= spacing for ex in chosen):
            chosen.append(dict(kind=kind, point=point.tolist(), dev_rel=_scalar(deviation)))
            if len(chosen) == 5:
                break
    return chosen


def shape_check(obj: str, reference: str, center: list[float] | None = None,
                radius: float | None = None, view: str | None = None,
                xy: list[float] | None = None, samples: int = 20000) -> dict:
    """Inspect the samples within a world-space ball, including both directions."""
    if center is None:
        if view is None or xy is None:
            raise ValueError("Provide a center or a view and xy")
        from .viewport import pick_points
        center, = pick_points(view, [xy], frame=reference, target=reference)
        if center is None:
            raise ValueError("The selected pixel misses the reference mesh")
    elif view is not None or xy is not None:
        raise ValueError("Choose either a center or a view and xy")
    center = np.asarray(center, dtype=float)
    if center.shape != (3,) or not np.isfinite(center).all():
        raise ValueError("Expected three finite center coordinates")
    source = projector(reference)
    radius = source.diag / 10 if radius is None else float(radius)
    if not (0 < radius < math.inf) or samples <= 0:
        raise ValueError("Expected positive radius and sample count")
    with read_mesh(obj) as bm:
        valid = any(not is_degenerate(face) for face in bm.faces)
        tree = BVHTree.FromBMesh(bm) if valid else None
        local = measure_surfaces(source, bm, tree, samples, region=(center, radius))
    worst = _worst_examples(local, 0.2 * radius)
    return dict(center=center.tolist(), radius=radius,
                high_samples=len(local["missed"].points), retopo_samples=len(local["off"].points),
                **_summary(local), max_rel=worst[0]["dev_rel"] if worst else None, worst=worst)
