# SPDX-License-Identifier: MIT
"""Arc-length sampling and a quad grid with a single BMesh commit step."""

from __future__ import annotations

from math import fsum

from bmesh.types import BMVert

from .boundary import integer, pairs, polygon_normal, xyz


def validate_curve(points, closed):
    if len(points) < (3 if closed else 2):
        raise ValueError("Not enough points to define a path")
    if len(set(map(tuple, points))) != len(points):
        raise ValueError("The path revisits a point")
    for i in range(0 if closed else 1, len(points) if closed else len(points) - 1):
        before = points[i] - points[i - 1]
        after = points[(i + 1) % len(points)] - points[i]
        if before.normalized().dot(after.normalized()) < -0.999999:
            raise ValueError("The path doubles back on itself")


def resample(points, closed, n):
    """Equal distance along the input polyline. Include each endpoint exactly once."""
    integer(n, "n", 3 if closed else 2)
    points = [xyz(p) for p in points]
    if closed and len(points) > 1 and points[0] == points[-1]:
        points.pop()
    validate_curve(points, closed)
    segments = [(a, b, (b - a).length) for a, b in pairs(points, closed)]
    length = fsum(item[2] for item in segments)
    step = length / (n if closed else n - 1)
    start, segment = 0.0, 0
    output = []
    for i in range(n):
        distance = i * step
        while segment + 1 < len(segments) and start + segments[segment][2] < distance:
            start += segments[segment][2]
            segment += 1
        a, b, size = segments[segment]
        output.append(a.lerp(b, min(1.0, (distance - start) / size)))
    if not closed:
        output[-1] = points[-1]
    return output, length


class QuadGrid:
    """Rows can mix existing BMVerts and indices into the new surface samples."""

    def __init__(self, surface):
        self.surface = surface
        self.samples = []
        self.cells = []

    def sample(self, point):
        return self.projected(self.surface.nearest(point)[0])

    def projected(self, point):
        self.samples.append(point)
        return len(self.samples) - 1

    def band(self, row, following, closed):
        if len(row) != len(following):
            raise ValueError("Both rows need the same vertex count")
        for (a, b), (d, c) in zip(pairs(row, closed), pairs(following, closed)):
            self.cells.append((a, b, c, d))

    def _position(self, corner):
        return corner.co if isinstance(corner, BMVert) else self.samples[corner]

    def commit(self, bm, allow_skips=False):
        """Require a common winding consistent with both the rim and the target."""
        cells = []
        flip = None
        for corners in self.cells:
            positions = [self._position(v) for v in corners]
            area = polygon_normal(positions)
            if len(set(corners)) != 4 or not area.length_squared:
                if allow_skips:
                    continue
                raise ValueError("A quad is collapsed or self-intersecting after projection")
            if all(isinstance(v, BMVert) for v in corners) and bm.faces.get(corners):
                raise ValueError("This face already exists")
            for a, b in pairs(corners, True):
                if not isinstance(a, BMVert) or not isinstance(b, BMVert):
                    continue
                edge = bm.edges.get((a, b))
                if not edge or edge.is_wire:
                    continue
                if not edge.is_boundary:
                    raise ValueError("An edge already has two or more incident faces")
                existing = next(iter(edge.link_loops))
                required = existing.vert == a
                if flip is not None and flip != required:
                    raise ValueError("Incompatible winding on the patch boundaries")
                flip = required
            center = sum(positions[1:], positions[0]) * 0.25
            alignment = area.dot(self.surface.nearest(center)[1])
            if abs(alignment) > area.length * 1e-6:
                required = alignment < 0
                if flip is not None and flip != required:
                    raise ValueError("Patch winding would face away from the target")
                flip = required
            cells.append(corners)
        if not cells:
            raise ValueError("The patch has no usable quads")
        # Skipped cells may leave unused samples. Only materialize referenced ones.
        used = {v for face in cells for v in face if isinstance(v, int)}
        created = {i: bm.verts.new(point) for i, point in enumerate(self.samples) if i in used}
        for face in cells:
            bm.faces.new([created.get(v, v) for v in (face[::-1] if flip else face)])
        return len(cells), len(self.cells) - len(cells)
