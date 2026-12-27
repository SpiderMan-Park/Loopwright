# SPDX-License-Identifier: MIT
"""World-space surface queries and deterministic, area-stratified sampling."""
from __future__ import annotations

import math

import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from .document import geometry_cache, object_mesh, read_mesh


def tessellation(bm):
    """Copy coordinates and triangle indices so the BMesh can be released."""
    bm.verts.index_update()
    vertices = np.fromiter(
        (value for vertex in bm.verts for value in vertex.co), dtype=np.float64,
        count=3 * len(bm.verts),
    ).reshape(-1, 3)
    triangles = bm.calc_loop_triangles()
    indices = np.fromiter(
        (loop.vert.index for triangle in triangles for loop in triangle),
        dtype=np.int32, count=3 * len(triangles),
    ).reshape(-1, 3)
    return vertices, indices


def sample_triangles(tris, n, rng):
    """Draw one sample per equal-area stratum, preserving triangle winding."""
    faces = np.asarray(tris, dtype=np.float64).reshape(-1, 3, 3)
    empty = np.empty((0, 3))
    if not len(faces) or not n:
        return empty, empty.copy()

    cross = np.cross(faces[:, 1] - faces[:, 0], faces[:, 2] - faces[:, 0])
    mass = np.linalg.norm(cross, axis=1)
    valid = np.flatnonzero(np.isfinite(mass) & (mass > 0))
    if not len(valid):
        return empty, empty.copy()

    cumulative = np.cumsum(mass[valid])
    # Scaling the CDF to [0, n] keeps the last stratum inside the search range.
    cumulative = cumulative / cumulative[-1] * n
    offsets = np.arange(n) + rng.random(n)
    chosen = valid[np.searchsorted(cumulative, offsets, side="right").clip(max=len(valid) - 1)]
    # A square folded on its diagonal gives uniform barycentric coordinates.
    uv = rng.random((n, 2))
    outside = uv.sum(axis=1) > 1
    uv[outside] = 1 - uv[outside]
    weights = np.column_stack((1 - uv.sum(axis=1), uv))
    points = np.einsum("ij,ijk->ik", weights, faces[chosen])
    return points, cross[chosen] / mass[chosen, None]


def _signature(obj):
    return (obj.as_pointer(), obj.data.as_pointer(), len(obj.data.vertices),
            len(obj.data.polygons), tuple(tuple(row) for row in obj.matrix_world))


class _Projection:
    """A snapshot owns the BVH, vertex positions, and reusable reference samples."""

    def __init__(self, name, signature):
        self.signature = signature
        with read_mesh(name) as bm:
            if not bm.faces:
                raise ValueError(f"{name} has no faces to project onto")
            bm.normal_update()
            self.vertices, self._indices = tessellation(bm)
            self.diag = float(np.linalg.norm(np.ptp(self.vertices, axis=0)))
            self._areas = np.fromiter((f.calc_area() for f in bm.faces), float)
            if not (0 < self.diag < math.inf and np.any(self._areas > 0)):
                raise ValueError(f"{name} has no measurable surface")
            self.bvh = BVHTree.FromBMesh(bm)
        self._planes = {}
        self._last_sample = (None, None)

    def samples(self, n):
        if self._last_sample[0] != n:
            draw = sample_triangles(self.vertices[self._indices], n, np.random.default_rng(1))
            self._last_sample = (n, draw)
        return self._last_sample[1]

    def nearest(self, xyz):
        point, normal, _, distance = self.bvh.find_nearest(xyz)
        if point is None:
            raise ValueError("Cannot project onto an empty surface")
        return point, normal, distance

    def along(self, xyz, direction, max_dist):
        ray = Vector(direction)
        if ray.length_squared and max_dist > 0:
            ray.normalize()
            hits = (self.bvh.ray_cast(xyz, axis, max_dist) for axis in (ray, -ray))
            best = min((h for h in hits if h[0] is not None), key=lambda h: h[3], default=None)
            if best is not None:
                return best[0], best[1], best[3]
        return self.nearest(xyz)

    def normal(self, xyz, radius):
        """Smooth an anchored normal with a compact, area-weighted kernel."""
        center, base, _ = self.nearest(xyz)
        if radius <= 0:
            return base
        # A BVH built from polygons reports one hit per internal triangle.
        # Apply a polygon's area once, at the closest of those intersections.
        closest = {}
        for _, normal, index, distance in self.bvh.find_nearest_range(center, radius):
            if normal.dot(base) >= 0 and (index not in closest or distance < closest[index][0]):
                closest[index] = distance, normal
        average = Vector()
        for index, (distance, normal) in closest.items():
            weight = self._areas[index] * max(0, 1 - (distance / radius) ** 2) ** 2
            average += normal * weight
        return average.normalized() if average.length_squared else base

    def sym_plane(self, axis_index):
        return self.reflection(axis_index)[0]

    def reflection(self, axis):
        """Fit an axis-aligned plane using robust point-to-surface correspondences."""
        if axis in self._planes:
            return self._planes[axis]
        samples, _ = self.samples(1024)
        spans = self.vertices[self._indices, axis]
        middle = (spans.min() + spans.max()) / 2
        # A second seed limits the influence of isolated vertices or small details.
        low, high = np.percentile(samples[:, axis], (5, 95))
        candidates = (middle, (low + high) / 2)
        score = math.inf
        for plane in candidates:
            reflection = samples.copy()
            for _ in range(6):
                reflection[:, axis] = 2 * plane - samples[:, axis]
                hits = [self.nearest(p) for p in reflection]
                distances = np.array([hit[2] for hit in hits]) / self.diag
                median, tail = np.percentile(distances, (50, 90))
                loss = median + tail + np.mean(np.minimum(distances, 0.1))
                if loss < score:
                    score = loss
                    self._planes[axis] = float(plane), float(median)
                if score < 1e-6:
                    return self._planes[axis]
                # Linearize the target by its tangent plane, suppressing outliers.
                normals = np.array([hit[1][:] for hit in hits])
                offsets = np.array([hit[0][:] for hit in hits]) - reflection
                residual = np.einsum("ij,ij->i", offsets, normals)
                slope = 2 * normals[:, axis]
                weights = 1 / (1 + (distances / max(median * 2, 1e-5)) ** 2)
                denom = np.dot(slope * weights, slope)
                if denom < 1e-8:
                    break
                correction = np.dot(residual * weights, slope) / denom
                if abs(correction) < self.diag * 1e-6:
                    break
                plane += correction
        return self._planes[axis]


def projector(target: str):
    """Document operations invalidate the cache, including in-place edits."""
    signature = _signature(object_mesh(target))
    value = geometry_cache.get(target)
    if not isinstance(value, _Projection) or value.signature != signature:
        value = geometry_cache[target] = _Projection(target, signature)
    return value


def symmetry_plane(obj: str, axis: str = "X") -> dict:
    axis = axis.upper()
    if axis not in ("X", "Y", "Z"):
        raise ValueError("Expected symmetry axis X, Y or Z")
    plane, error = projector(obj).reflection("XYZ".index(axis))
    return dict(axis=axis, plane=plane, median_error_rel=error)
