# SPDX-License-Identifier: MIT
"""Recognize one level of four-way quad subdivision by connectivity.

A child face has one parent corner and, across the diagonal, the center
of its parent. The remaining two vertices are edge midpoints. Propagating
these roles from a single face detects the subdivision phase for a shell
without relying on the vertex order used by the exporter.
"""
from __future__ import annotations

import bmesh


def _phase(seed):
    roles = {seed: "corner"}
    pending = [seed]
    regions = []
    for point in pending:
        is_center = roles[point] == "center"
        if is_center:
            if point.is_boundary or len(point.link_faces) != 4:
                return None
            regions.append(point)
        opposite_role = "corner" if is_center else "center"
        for loop in point.link_loops:
            edge_point = loop.link_loop_next.vert
            if edge_point not in roles:
                expected = 3 if edge_point.is_boundary else 4
                if len(edge_point.link_edges) != expected:
                    return None
                roles[edge_point] = "edge"
            elif roles[edge_point] != "edge":
                return None
            diagonal = loop.link_loop_next.link_loop_next.vert
            if diagonal in roles:
                if roles[diagonal] != opposite_role:
                    return None
            else:
                roles[diagonal] = opposite_role
                pending.append(diagonal)
    return regions


def _cycle(center):
    # Traverse around the center in the winding of the source faces.
    ring = {loop.link_loop_next.vert: (loop.link_loop_next.link_loop_next.vert,
                                     loop.link_loop_prev.vert)
            for loop in center.link_loops}
    start = step = next(iter(ring))
    corners = []
    while step in ring:
        point, step = ring.pop(step)
        corners.append(point)
    if step != start or len(set(corners)) != 4:
        return None
    return corners


def collapse_level(mesh):
    """Return a coarser scratch mesh, or None if any shell is ambiguous."""
    if len(mesh.faces) % 4 or not mesh.faces or any(len(f.verts) != 4 for f in mesh.faces):
        return None
    assigned = set()
    cells = []
    for face in mesh.faces:
        if face in assigned:
            continue
        for corner in face.verts:
            centers = _phase(corner)
            if centers:
                break
        else:
            return None
        for center in centers:
            ring = _cycle(center)
            if ring is None or any(f in assigned for f in center.link_faces):
                return None
            cells.append(ring)
            assigned.update(center.link_faces)
    if len(assigned) != len(mesh.faces):
        return None

    result = bmesh.new()
    parents = {}
    try:
        for cell in cells:
            for vertex in cell:
                if vertex not in parents:
                    parents[vertex] = result.verts.new(vertex.co)
            result.faces.new([parents[v] for v in cell])
        result.normal_update()
    except ValueError:
        result.free()
        return None
    except BaseException:
        result.free()
        raise
    return result
