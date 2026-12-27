# SPDX-License-Identifier: MIT
"""Local, projected mesh edits in world coordinates."""

from __future__ import annotations

from itertools import chain
from math import fsum, isfinite

import bmesh
from mathutils import Vector

from .boundary import integer, polygon_normal, positive, report, xyz
from .document import edit_mesh
from .projection import projector


def _edge_length(bm):
    return fsum(edge.calc_length() for edge in bm.edges) / max(1, len(bm.edges))


def merge_by_distance(obj: str, dist: float | None = None) -> dict:
    with edit_mesh(obj) as bm:
        distance = 0.3 * _edge_length(bm) if dist is None else positive(dist, "dist")
        before = len(bm.verts)
        bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=distance)
        return report(bm, merged_verts=before - len(bm.verts), dist=distance)


def _valid_update(changes, faces):
    for face in faces:
        old = polygon_normal([v.co for v in face.verts])
        new = polygon_normal([changes.get(v, v.co) for v in face.verts])
        if not new.length_squared or old.dot(new) <= 0:
            return False
    return True


def move_vertex(obj: str, target: str, near, to) -> dict:
    query = xyz(near, "near")
    surface = projector(target)
    destination = surface.nearest(xyz(to, "to"))[0]
    with edit_mesh(obj) as bm:
        selected = min(bm.verts, key=lambda v: (v.co - query).length_squared, default=None)
        if selected is None:
            raise ValueError("There are no vertices to move")
        if any(v != selected and (v.co - destination).length <= surface.diag * 1e-7 for v in bm.verts):
            raise ValueError("Moving onto another vertex would collapse the mesh")
        if not _valid_update({selected: destination}, selected.link_faces):
            raise ValueError("The move would collapse or flip a face")
        distance = (selected.co - query).length
        selected.co = destination
        return report(bm, moved_from_dist=distance)


def delete_region(obj: str, center, radius: float) -> dict:
    center = xyz(center, "center")
    radius = positive(radius, "radius")
    with edit_mesh(obj) as bm:
        removed = [f for f in bm.faces if (f.calc_center_median() - center).length <= radius]
        if removed:
            bmesh.ops.delete(bm, geom=removed, context="FACES")
        loose = [v for v in bm.verts if not v.link_faces and (v.co - center).length <= radius]
        if loose:
            bmesh.ops.delete(bm, geom=loose, context="VERTS")
        return report(bm, deleted_faces=len(removed), deleted_loose_verts=len(loose))


def relax(obj: str, target: str, iterations: int = 5, factor: float = 0.5,
          center=None, radius: float | None = None) -> dict:
    integer(iterations, "iterations", 1)
    if positive(factor, "factor") > 1:
        raise ValueError("factor must be at most one")
    if (center is None) != (radius is None):
        raise ValueError("Local relaxation needs both center and radius")
    if center is not None:
        center = xyz(center, "center")
        radius = positive(radius, "radius")
    surface = projector(target)
    with edit_mesh(obj) as bm:
        neighbors = {v: tuple(e.other_vert(v) for e in v.link_edges)
                     for v in bm.verts if v.is_manifold and not v.is_boundary and v.link_faces
                     and (center is None or (v.co - center).length <= radius)}
        touched = {f for vertex in neighbors for f in vertex.link_faces}
        for _ in range(iterations):
            # Jacobi updates use the previous row of coordinates for every vertex.
            averages = {v: sum((w.co for w in ring), Vector()) / len(ring)
                        for v, ring in neighbors.items()}
            strength = factor
            for _ in range(6):
                changes = {v: surface.nearest(v.co.lerp(p, strength))[0] for v, p in averages.items()}
                if _valid_update(changes, touched):
                    break
                strength *= 0.5
            else:
                raise ValueError("Relaxation would collapse or flip a face")
            for vertex, point in changes.items():
                vertex.co = point
        return report(bm, relaxed_verts=len(neighbors))


def symmetrize(obj: str, target: str, axis: str = "X", keep: str = "positive",
               threshold: float | None = None, plane: float | None = None) -> dict:
    if axis.upper() not in ("X", "Y", "Z") or keep not in ("positive", "negative"):
        raise ValueError("Use X, Y or Z and keep either positive or negative")
    direction = "XYZ".index(axis.upper())
    sign = 1 if keep == "positive" else -1
    surface = projector(target)
    if plane is None:
        plane = surface.sym_plane(direction)
    if type(plane) not in (float, int) or not isfinite(plane):
        raise ValueError("plane must be a finite coordinate")
    with edit_mesh(obj) as bm:
        distances = {v: sign * (v.co[direction] - plane) for v in bm.verts}
        if threshold is None:
            threshold = 0.1 * _edge_length(bm)
            # Measure across each face so a slightly tilted rim can still weld at
            # both ends. A transverse face must keep its far side off the seam.
            for element in chain(bm.faces, (edge for edge in bm.edges if edge.is_wire)):
                offsets = [distances[v] for v in element.verts]
                low, high = min(offsets), max(offsets)
                if high - low > surface.diag * 1e-7:
                    threshold = min(threshold, 0.5 * max(abs(low), abs(high)))
        if type(threshold) not in (float, int) or not isfinite(threshold) or threshold < 0:
            raise ValueError("threshold must be non-negative and finite")

        discarded = {v for v, d in distances.items() if d < -threshold}
        removed = [face for face in bm.faces if any(v in discarded for v in face.verts)]
        kept_count = len(bm.faces) - len(removed)
        crossed = sum(any(distances[v] > threshold for v in f.verts) for f in removed)
        if removed:
            bmesh.ops.delete(bm, geom=removed, context="FACES")
        remnants = [v for v in discarded if v.is_valid]
        if remnants:
            bmesh.ops.delete(bm, geom=remnants, context="VERTS")

        # Seam vertices belong to both halves. Reuse them in reversed face cycles.
        seam = [v for v in bm.verts if distances[v] <= threshold]
        if seam:
            changes = {v: v.co.copy() for v in seam}
            for point in changes.values():
                point[direction] = plane
            touched = {f for v in seam for f in v.link_faces}
            if not _valid_update(changes, touched):
                raise ValueError("The mirror threshold would collapse or flip a kept face")
            for vertex, point in changes.items():
                vertex.co = point
            bmesh.ops.remove_doubles(bm, verts=seam, dist=surface.diag * 1e-7)
        if len(bm.faces) != kept_count:
            raise ValueError("Welding the seam would remove a kept face")
        welded = {v for v in seam if v.is_valid}
        source_faces = list(bm.faces)
        source_wires = [edge for edge in bm.edges if edge.is_wire]
        mirror = {}
        for vertex in list(bm.verts):
            if vertex in welded:
                mirror[vertex] = vertex
            else:
                point = vertex.co.copy()
                point[direction] = 2 * plane - point[direction]
                mirror[vertex] = bm.verts.new(surface.nearest(point)[0])
        for edge in source_wires:
            a, b = edge.verts
            if mirror[a] != a or mirror[b] != b:
                bm.edges.new((mirror[a], mirror[b]))
        for face in source_faces:
            if any(mirror[v] != v for v in face.verts):
                reverse = [mirror[v] for v in reversed(list(face.verts))]
                if not polygon_normal([v.co for v in reverse]).length_squared:
                    raise ValueError("The reflected face collapsed after projection")
                bm.faces.new(reverse)
        return report(bm, mirror_plane=plane, replaced_faces_on_mirrored_side=len(removed) - crossed,
                      lost_faces_straddling_plane=crossed)
