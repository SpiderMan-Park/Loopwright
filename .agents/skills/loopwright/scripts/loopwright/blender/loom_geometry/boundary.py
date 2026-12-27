# SPDX-License-Identifier: MIT
"""Ordered walks over exposed edges and the chain references used by the tools."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from math import fsum, isfinite

from bmesh.types import BMVert
from mathutils import Vector

from .document import read_mesh


def xyz(value, label="point") -> Vector:
    try:
        result = Vector(value)
    except (TypeError, ValueError, OverflowError):
        result = ()
    if len(result) != 3 or not all(map(isfinite, result)):
        raise ValueError(f"{label} needs three finite coordinates")
    return result


def integer(value, label, minimum=0) -> int:
    if type(value) is not int or value < minimum:
        raise ValueError(f"{label} must be an integer >= {minimum}")
    return value


def positive(value, label) -> float:
    if type(value) not in (int, float) or not isfinite(value) or value <= 0:
        raise ValueError(f"{label} must be positive and finite")
    return float(value)


def pairs(items, closed):
    yield from zip(items, items[1:])
    if closed:
        yield items[-1], items[0]


def _vertex_key(vertex):
    return vertex.index, *vertex.co


def trace_edges(edges) -> list[tuple[list[BMVert], bool]]:
    """Visit each edge once. Junctions delimit paths even on a branched mesh."""
    links = defaultdict(set)
    for edge in edges:
        a, b = edge.verts
        links[a].add(b)
        links[b].add(a)

    # Keep the original junctions fixed as other incident paths are consumed.
    stops = {v for v, neighbors in links.items() if len(neighbors) != 2}
    walks = []
    for start in sorted(links, key=lambda v: (v not in stops, _vertex_key(v))):
        for neighbor in sorted(links[start], key=_vertex_key):
            if neighbor not in links[start]:
                continue
            vertices = [start]
            current = start
            while True:
                links[current].remove(neighbor)
                links[neighbor].remove(current)
                if neighbor == start:
                    break
                vertices.append(neighbor)
                if neighbor in stops:
                    break
                current = neighbor
                neighbor = next(iter(links[current]))
            walks.append((vertices, neighbor == start))
    return walks


def polygon_normal(points):
    """Return a translation-invariant area vector, or zero for a collapsed polygon."""
    origin = points[0]
    area = Vector()
    longest = 0.0
    for a, b in pairs(points, True):
        length_sq = (a - b).length_squared
        if length_sq == 0:
            return Vector()
        longest = max(longest, length_sq)
        area += (a - origin).cross(b - origin)
    if not isfinite(area.length) or area.length <= longest * 1e-7:
        return Vector()
    if len(points) == 4:
        # Crossing edges have opposing turns across both diagonals. Include zero
        # turns so an endpoint touching the opposite edge also fails this test.
        turns = []
        for i, point in enumerate(points):
            incoming = point - points[i - 1]
            outgoing = points[(i + 1) % 4] - point
            turn = incoming.cross(outgoing).dot(area)
            tolerance = incoming.length * outgoing.length * area.length * 1e-7
            turns.append(0 if abs(turn) <= tolerance else (1 if turn > 0 else -1))
        if turns[0] * turns[2] <= 0 and turns[1] * turns[3] <= 0:
            return Vector()
    return area


def is_degenerate(face) -> bool:
    return not polygon_normal([v.co for v in face.verts]).length_squared


def _distance_sq(point, a, b):
    delta = b - a
    if not delta.length_squared:
        return (a - point).length_squared
    fraction = (point - a).dot(delta) / delta.length_squared
    return (a + delta * max(0.0, min(1.0, fraction)) - point).length_squared


@dataclass(frozen=True)
class Path:
    vertices: tuple[BMVert, ...]
    closed: bool
    kind: str

    def section(self, bounds):
        if bounds is None:
            return self
        if not isinstance(bounds, (tuple, list)) or len(bounds) != 2:
            raise ValueError("A range needs start and end indices")
        first, last = (integer(i, "chain index") for i in bounds)
        n = len(self.vertices)
        if first == last or max(first, last) >= n or (first > last and not self.closed):
            raise ValueError(f"Invalid range {bounds} for a chain of {n} vertices")
        nodes = self.vertices[first:last + 1] if first < last else (
            self.vertices[first:] + self.vertices[:last + 1])
        return Path(nodes, False, self.kind)

    @property
    def center(self):
        n = len(self.vertices)
        return [fsum(v.co[i] for v in self.vertices) / n for i in range(3)]

    def distance_sq(self, point):
        return min(_distance_sq(point, a.co, b.co) for a, b in pairs(self.vertices, self.closed))

    def summary(self, index):
        nodes = self.vertices
        n = len(nodes)
        middle = (n if self.closed else n - 1) // 2
        ref = nodes[middle].co.lerp(nodes[(middle + 1) % n].co, 0.5)
        return dict(id=index, kind=self.kind, n_verts=n, closed=self.closed,
                    center=self.center, ref=list(ref), start=list(nodes[0].co), end=list(nodes[-1].co),
                    length=fsum((a.co - b.co).length for a, b in pairs(nodes, self.closed)))


def paths(bm):
    bm.verts.index_update()
    # A wire touching a face at a vertex does not interrupt its boundary.
    result = [Path(tuple(vertices), closed, kind)
              for kind, edges in (("boundary", (e for e in bm.edges if e.is_boundary)),
                                  ("wire", (e for e in bm.edges if e.is_wire)))
              for vertices, closed in trace_edges(edges)]
    return sorted(result, key=lambda p: (-len(p.vertices), *(round(c, 3) for c in p.center)))


def resolve(catalog, reference) -> Path:
    if type(reference) is int:
        if 0 <= reference < len(catalog):
            return catalog[reference]
        raise ValueError(f"Chain {reference} is unavailable, found {len(catalog)} chains")
    if not catalog:
        raise ValueError("There are no boundary or wire chains")
    point = xyz(reference, "chain reference")
    return min(catalog, key=lambda p: p.distance_sq(point))


def count_chains(bm) -> int:
    return len(paths(bm))


def summaries(bm, limit):
    return [path.summary(i) for i, path in enumerate(paths(bm)[:limit])]


def report(bm, **details):
    return dict(verts=len(bm.verts), faces=len(bm.faces),
                non_quads=sum(len(face.verts) != 4 for face in bm.faces),
                open_chains=summaries(bm, 12), **details)


def add_path(bm, points, closed):
    coordinates = [xyz(p) for p in points]
    if len(coordinates) < (3 if closed else 2):
        raise ValueError("Too few points for this chain")
    if len(set(map(tuple, coordinates))) != len(coordinates):
        raise ValueError("A chain cannot revisit a vertex")
    vertices = [bm.verts.new(p) for p in coordinates]
    for a, b in pairs(vertices, closed):
        bm.edges.new((a, b))
    return vertices, report(bm, added_verts=len(vertices))


def chains(obj: str, limit: int = 25) -> list[dict]:
    with read_mesh(obj) as bm:
        return summaries(bm, integer(limit, "limit"))


def chain_points(obj: str, chain) -> dict:
    with read_mesh(obj) as bm:
        path = resolve(paths(bm), chain)
        return dict(closed=path.closed, n_verts=len(path.vertices),
                    points=[list(v.co) for v in path.vertices])
