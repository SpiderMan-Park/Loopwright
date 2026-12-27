# SPDX-License-Identifier: MIT
"""Surface drawing, row construction and rectangular patches."""

from __future__ import annotations

from math import cos, sin, tau

import bmesh
from mathutils import Vector

from .boundary import (Path, add_path, integer, pairs, paths, positive, report,
                       resolve, trace_edges, xyz)
from .document import edit_mesh, read_mesh
from .lattice import QuadGrid, resample, validate_curve
from .projection import projector
from .viewport import pick_points


def _controls(target, points, view, xy, frame):
    if points is None:
        if not view or not xy:
            raise ValueError("Supply 3D points or a view and screen coordinates")
        points = pick_points(view, xy, frame=frame or target, target=target)
        if any(p is None for p in points):
            raise ValueError("A screen coordinate missed the target")
    return [xyz(p) for p in points]


def _draw(obj, points, closed, **details):
    validate_curve(points, closed)
    with edit_mesh(obj) as bm:
        _, result = add_path(bm, points, closed)
        return {**result, **details}


def add_loop(obj: str, target: str, n: int, closed: bool = True,
             points=None, view: str | None = None, xy=None, frame: str | None = None) -> dict:
    points = _controls(target, points, view, xy, frame)
    samples, _ = resample(points, closed, n)
    surface = projector(target)
    return _draw(obj, [surface.nearest(p)[0] for p in samples], closed)


def _unit(direction, label):
    if not direction.length_squared:
        raise ValueError(f"Cannot determine {label} from a zero vector")
    return direction.normalized()


def add_contour(obj: str, target: str, plane_co, plane_no, n: int) -> dict:
    center = xyz(plane_co, "plane_co")
    normal = _unit(xyz(plane_no, "plane_no"), "cutting plane")
    surface = projector(target)
    with read_mesh(target) as source:
        # Bisect the disposable world-space copy, including pre-existing edges on the plane.
        cut = bmesh.ops.bisect_plane(
            source, geom=[*source.verts, *source.edges, *source.faces],
            plane_co=center, plane_no=normal, dist=surface.diag * 1e-7,
        )
        source.verts.index_update()
        edges = (item for item in cut["geom_cut"] if isinstance(item, bmesh.types.BMEdge))
        sections = [Path(tuple(vs), closed, "wire") for vs, closed in trace_edges(edges)]
        if not sections:
            raise ValueError("The plane did not cut a contour on the target")
        section = min(sections, key=lambda path: path.distance_sq(center))
        closed = section.closed
        points, length = resample((v.co for v in section.vertices), closed, n)
    return _draw(obj, [surface.nearest(p)[0] for p in points], closed,
                 contour_closed=closed, contour_length=length)


def add_ring(obj: str, target: str, n: int, radius: float, center=None,
             view: str | None = None, xy=None, radius2: float | None = None,
             axis=None, frame: str | None = None) -> dict:
    integer(n, "n", 3)
    a = positive(radius, "radius")
    b = a if radius2 is None else positive(radius2, "radius2")
    location, = _controls(target, [center] if center is not None else None,
                          view, [xy] if xy is not None else None, frame)
    surface = projector(target)
    center = surface.nearest(location)[0]
    normal = _unit(surface.normal(center, min(a, b) / 2), "surface normal")
    if axis is None:
        axis = Vector((1, 0, 0)) if abs(normal.x) < 0.9 else Vector((0, 1, 0))
    else:
        axis = xyz(axis, "axis")
    major = _unit(axis - normal * normal.dot(axis), "tangent axis")
    minor = normal.cross(major)
    angles = (tau * i / n for i in range(n))
    samples = [surface.along(center + major * (a * cos(t)) + minor * (b * sin(t)),
                             normal, 2 * max(a, b))[0]
               for t in angles]
    return _draw(obj, samples, True, center=list(center))


def _tangent(row, i, closed):
    previous = row[i - 1] if i or closed else row[i]
    following = row[(i + 1) % len(row)] if closed or i + 1 < len(row) else row[i]
    return _unit(following - previous, "path tangent")


def add_strip(obj: str, target: str, n_segments: int, width: float,
              points=None, view: str | None = None, xy=None, frame: str | None = None) -> dict:
    half = positive(width, "width") / 2
    points = _controls(target, points, view, xy, frame)
    samples, _ = resample(points, False, integer(n_segments, "n_segments", 1) + 1)
    grid = QuadGrid(projector(target))
    row = [grid.surface.nearest(p)[0] for p in samples]
    validate_curve(row, False)
    left, right = [], []
    for i, point in enumerate(row):
        normal = grid.surface.normal(point, half)
        side = _unit(normal.cross(_tangent(row, i, False)), "strip width direction") * half
        left.append(grid.projected(grid.surface.along(point + side, normal, width)[0]))
        right.append(grid.projected(grid.surface.along(point - side, normal, width)[0]))
    grid.band(left, right, False)
    with edit_mesh(obj) as bm:
        added, _ = grid.commit(bm)
        return report(bm, added_faces=added)


def _outward(bm, path, row, sides, toward):
    """Choose one side for the whole row to avoid local flips near inflection points."""
    score = 0.0
    if toward is not None:
        destination = xyz(toward, "toward")
        score = sum(side.dot(destination - point) for point, side in zip(row, sides))
    elif path.kind == "boundary":
        for i, (a, b) in enumerate(pairs(path.vertices, path.closed)):
            face = bm.edges.get((a, b)).link_faces[0]
            score += sides[i].dot(a.co.lerp(b.co, 0.5) - face.calc_center_median())
    return -1 if score < 0 else 1


def extrude_chain(obj: str, target: str, chain, steps: int = 1, distance: float | None = None,
                  vrange: list[int] | None = None, toward=None, flip: bool = False,
                  smooth: int = 2) -> dict:
    integer(steps, "steps", 1)
    integer(smooth, "smooth")
    surface = projector(target)
    with edit_mesh(obj) as bm:
        path = resolve(paths(bm), chain).section(vrange)
        closed, previous = path.closed, path.vertices
        row = [v.co.copy() for v in previous]
        if distance is None:
            lengths = [(a - b).length for a, b in pairs(row, closed)]
            distance = sum(lengths) / len(lengths)
        size = positive(distance, "distance")
        grid = QuadGrid(surface)
        for step in range(steps):
            sides = [_unit(_tangent(row, i, closed).cross(surface.normal(p, size / 2)),
                           "extrusion direction") for i, p in enumerate(row)]
            if step == 0:
                sign = _outward(bm, path, row, sides, toward) * (-1 if flip else 1)
            row = [surface.nearest(p + side * (sign * size))[0] for p, side in zip(row, sides)]
            # Redistribute along the new row, without shrinking the extrusion across its width.
            for _ in range(smooth):
                relaxed = row.copy()
                for i in range(0 if closed else 1, len(row) if closed else len(row) - 1):
                    tangent = _tangent(row, i, closed)
                    delta = row[i - 1].lerp(row[(i + 1) % len(row)], 0.5) - row[i]
                    relaxed[i] = surface.nearest(row[i] + tangent * (0.5 * tangent.dot(delta)))[0]
                row = relaxed
            current = [grid.projected(p) for p in row]
            grid.band(previous, current, closed)
            previous = current
        added, _ = grid.commit(bm)
        return report(bm, added_faces=added)


def _aligned(first, second, closed):
    """Match rows by squared travel, allowing cyclic shifts only for closed rows."""
    n = len(first)
    if not closed:
        # A shared endpoint is an exact constraint even when the opposite ends diverge.
        if first[0] == second[0] or first[-1] == second[-1]:
            return second
        if first[0] == second[-1] or first[-1] == second[0]:
            return second[::-1]
    # Bound the work per candidate when aligning dense imported outlines.
    probes = range(0, n, max(1, n // 64))

    def cost(candidate):
        row, shift = candidate
        return sum((first[i].co - row[(i + shift) % n].co).length_squared for i in probes)

    choices = ((row, shift) for row in (second, second[::-1]) for shift in range(n if closed else 1))
    row, shift = min(choices, key=cost)
    return row[shift:] + row[:shift]


def bridge_chains(obj: str, target: str, a, b, a_range: list[int] | None = None,
                  b_range: list[int] | None = None, cuts: int = 0) -> dict:
    integer(cuts, "cuts")
    grid = QuadGrid(projector(target))
    with edit_mesh(obj) as bm:
        catalog = paths(bm)
        first = resolve(catalog, a).section(a_range)
        second = resolve(catalog, b).section(b_range)
        if first.closed != second.closed or len(first.vertices) != len(second.vertices):
            raise ValueError("Bridged chains must have equal sizes and matching closure")
        closed = first.closed
        start = first.vertices
        end = _aligned(start, second.vertices, closed)
        shared = set(start).intersection(end)
        if shared and (closed or shared - {start[0], start[-1]} or shared - {end[0], end[-1]}):
            raise ValueError("Only endpoints may be shared between the two rows")
        previous = start
        for i in range(1, cuts + 1):
            t = i / (cuts + 1)
            current = [u if u == v else grid.sample(u.co.lerp(v.co, t)) for u, v in zip(start, end)]
            grid.band(previous, current, closed)
            previous = current
        grid.band(previous, end, closed)
        added, skipped = grid.commit(bm, allow_skips=True)
        return report(bm, added_faces=added, skipped_degenerate=skipped)


def fill_chain(obj: str, target: str, chain, span: int | None = None, offset: int = 0) -> dict:
    grid = QuadGrid(projector(target))
    with edit_mesh(obj) as bm:
        path = resolve(paths(bm), chain)
        count = len(path.vertices)
        if not path.closed or count < 4 or count % 2:
            raise ValueError("A quad patch needs an even closed chain of at least four vertices")
        if type(offset) is not int:
            raise ValueError("offset must be an integer")
        width = count // 4 if span is None else integer(span, "span", 1)
        height = count // 2 - width
        if height < 1:
            raise ValueError("span must be less than half the boundary size")
        start = offset % count
        rim = path.vertices[start:] + path.vertices[:start]
        # Lay the rim around a rectangle. Blend opposite chords with weights
        # that recover every boundary sample and keep the interior in its convex hull.
        top = rim[:width + 1]
        bottom = [rim[2 * width + height - i] for i in range(width + 1)]
        previous = top
        for j in range(1, height):
            left, right = rim[-j], rim[width + j]
            row = [left]
            v = j / height
            for i in range(1, width):
                u = i / width
                horizontal = left.co.lerp(right.co, u)
                vertical = top[i].co.lerp(bottom[i].co, v)
                weight = u * (1 - u) / (u * (1 - u) + v * (1 - v))
                row.append(grid.sample(horizontal.lerp(vertical, weight)))
            row.append(right)
            grid.band(previous, row, False)
            previous = row
        grid.band(previous, bottom, False)
        added, _ = grid.commit(bm)
        return report(bm, added_faces=added, patch=f"{width}x{height}")


def add_quad(obj: str, target: str, points, snap_dist: float | None = None) -> dict:
    if len(points) != 4:
        raise ValueError("A quad needs four ordered corners")
    grid = QuadGrid(projector(target))
    threshold = grid.surface.diag * 0.001 if snap_dist is None else positive(snap_dist, "snap_dist")
    with edit_mesh(obj) as bm:
        corners = []
        for point in points:
            index = grid.sample(xyz(point))
            position = grid.samples[index]
            near = min(bm.verts, key=lambda v: (v.co - position).length_squared, default=None)
            corners.append(near if near and (near.co - position).length <= threshold else index)
        grid.cells.append(corners)
        added, _ = grid.commit(bm)
        return report(bm, added_faces=added,
                      reused_verts=sum(isinstance(v, bmesh.types.BMVert) for v in corners))
