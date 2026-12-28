# SPDX-License-Identifier: MIT
"""Read-only surface review on the current frame's evaluated Blender loop triangles."""
import json
from pathlib import Path
import sys

import bpy
import numpy as np


EPS = 1.e-9  # Relative to the longest local triangle edge, not scene units.
SAMPLES = 10


def shells(mesh):
    """Connect source polygons across shared mesh edges, including non-manifold edges."""
    parent = list(range(len(mesh.polygons)))
    first = [-1] * len(mesh.edges)
    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for face in mesh.polygons:
        for i in face.loop_indices:
            e = mesh.loops[i].edge_index
            if first[e] == -1:
                first[e] = face.index
            else:
                parent[root(face.index)] = root(first[e])
    mapping = {}
    return np.asarray([mapping.setdefault(root(i), len(mapping)) for i in range(len(parent))])


def candidates(points, shell, valid):
    """Same-shell AABB sweep in bounded batches, including coplanar candidates."""
    lower = points.min(axis=1)
    upper = points.max(axis=1)
    order = np.flatnonzero(valid)
    order = order[np.argsort(shell[order], kind="stable")]
    for group in np.split(order, np.flatnonzero(np.diff(shell[order])) + 1):
        if len(group) < 2:
            continue
        lo, hi = lower[group], upper[group]
        ratio = (hi.max(axis=0)-lo.min(axis=0))/np.maximum((hi-lo).mean(axis=0), 1.e-100)
        axis = int(ratio.argmax())
        ids = group[np.argsort(lo[:,axis], kind="stable")]
        # For each sorted box enumerate only later boxes starting before it ends.
        limits = np.searchsorted(lower[ids,axis], upper[ids,axis], side="right")
        offsets = np.r_[0, np.cumsum(limits - np.arange(1, len(ids)+1), dtype=np.int64)]
        for start in range(0, int(offsets[-1]), 65536):
            pos = np.arange(start, min(start+65536, int(offsets[-1])))
            i = np.searchsorted(offsets, pos, side="right") - 1
            j = i + 1 + pos - offsets[i]
            a, b = ids[i], ids[j]
            keep = np.ones(len(a), bool)
            for k in range(3):
                if k != axis:
                    keep &= (upper[a,k] >= lower[b,k]) & (upper[b,k] >= lower[a,k])
            if keep.any():
                yield a[keep], b[keep]


def interval(projection, distances, eps):
    # Intersect this triangle with the opposite plane, along the common line.
    hits = []
    for i in range(3):
        j = (i+1) % 3
        if abs(distances[i]) <= eps:
            hits.append(projection[i])
        if distances[i]*distances[j] < 0:
            t = distances[i]/(distances[i]-distances[j])
            hits.append(projection[i] + t*(projection[j]-projection[i]))
    return min(hits), max(hits)


def planar(a, b, normal, eps):
    # Test separating axes of both triangles in their shared plane.
    edges = np.vstack((a-np.roll(a,1,axis=0), b-np.roll(b,1,axis=0)))
    axes = np.cross(edges, normal)
    axes /= np.linalg.norm(axes,axis=1)[:,None]
    x, y = a @ axes.T, b @ axes.T
    overlap = np.minimum(x.max(axis=0), y.max(axis=0))-np.maximum(x.min(axis=0), y.min(axis=0))
    if overlap.min() < -eps:
        return None
    return "coplanar_overlaps" if overlap.min() > eps else "contacts"


def intersections(points, faces, faceverts, a, b, normals, lengths):
    # Exclude vertex neighbours at the original polygon level, not just a split triangle.
    keep = np.fromiter((faces[i] != faces[j] and faceverts[faces[i]].isdisjoint(faceverts[faces[j]])
                        for i,j in zip(a,b)), dtype=bool, count=len(a))
    a, b = a[keep], b[keep]
    if not len(a):
        return
    x, y = points[a], points[b]
    da = np.einsum("ijk,ik->ij", x-y[:,:1], normals[b])
    db = np.einsum("ijk,ik->ij", y-x[:,:1], normals[a])
    eps = EPS * np.maximum(lengths[a], lengths[b])
    low = np.maximum(da.min(axis=1), db.min(axis=1))
    high = np.minimum(da.max(axis=1), db.max(axis=1))
    axes = np.cross(normals[a], normals[b])
    angles = np.linalg.norm(axes, axis=1)
    for k in np.flatnonzero((low <= eps) & (high >= -eps)):
        tol = eps[k]
        if angles[k] <= EPS:
            issue = planar(x[k], y[k], normals[a[k]], tol)
            if issue:
                yield a[k], b[k], issue, 0.
            continue
        axis = axes[k] / angles[k]
        start, end = interval(x[k] @ axis, da[k], tol)
        left, right = interval(y[k] @ axis, db[k], tol)
        length = min(end,right) - max(start,left)
        if length < -tol:
            continue
        # Only strict two-sided plane crossings with a finite common interior segment count.
        crossing = low[k] < -tol and high[k] > tol and length > tol
        yield a[k], b[k], "intersections" if crossing else "contacts", max(0.,float(length))


def examine(obj, mesh, transform, unit):
    if not len(mesh.polygons):
        raise ValueError("No evaluated polygon surface on " + obj.name)
    mesh.calc_loop_triangles()
    count = len(mesh.loop_triangles)
    if not count:
        raise ValueError("No evaluated triangles on " + obj.name)
    vertices = np.empty(len(mesh.vertices)*3, np.float32)
    mesh.vertices.foreach_get("co", vertices)
    # A common translation is immaterial. Avoid losing precision far from the origin.
    xyz = vertices.reshape(-1,3) @ np.asarray(transform.to_3x3(),float).T * unit
    if not np.isfinite(xyz).all():
        raise ValueError("Non-finite coordinates on " + obj.name)
    xyz -= xyz.mean(axis=0)
    tris = np.empty(count*3, np.int32)
    faces = np.empty(count, np.int32)
    mesh.loop_triangles.foreach_get("vertices", tris)
    mesh.loop_triangles.foreach_get("polygon_index", faces)
    tris = tris.reshape(-1,3)
    points = xyz[tris]
    facesets = [set(p.vertices) for p in mesh.polygons]
    shell = shells(mesh)
    edges = points - np.roll(points,1,axis=1)
    lengths = np.linalg.norm(edges,axis=2).max(axis=1)
    normals = np.cross(edges[:,1], edges[:,2])
    area2 = np.linalg.norm(normals,axis=1)
    zero = area2 == 0.
    skinny = (area2 <= EPS*lengths**2) & ~zero
    normals[~zero] /= area2[~zero,None]
    samples = {}
    for label, mask in (("zero_area_triangles",zero), ("near_zero_triangles",skinny)):
        samples[label] = [dict(face=int(faces[t]), shell=int(shell[faces[t]]), triangle=int(t),
                               vertices=tris[t].tolist(), area_m2=float(area2[t]/2))
                          for t in np.flatnonzero(mask)[:SAMPLES]]

    # Compare the two normals on Blender's actual diagonal, not an assumed 0-2 split.
    quad = np.asarray([p.loop_total == 4 for p in mesh.polygons])
    q = np.flatnonzero(quad[faces])
    q = q[np.argsort(faces[q], kind="stable")].reshape(-1,2)
    cosine = np.einsum("ij,ij->i", normals[q[:,0]], normals[q[:,1]])
    folds = np.flatnonzero(cosine < -EPS)
    samples["folded_quads"] = [dict(face=int(faces[q[k,0]]), shell=int(shell[faces[q[k,0]]]),
                  triangles=q[k].tolist(), angle_deg=round(float(np.degrees(np.arccos(np.clip(cosine[k],-1,1)))),4))
                  for k in folds[:SAMPLES]]
    # Count one finding per unordered polygon pair, preserving the strongest evidence.
    rank = {"contacts":0, "coplanar_overlaps":1, "intersections":2}
    pairs = {}
    crossings = 0
    for a,b in candidates(points, shell[faces], ~zero):
        for i,j,issue,length in intersections(points, faces, facesets, a,b,normals,lengths):
            if faces[i] > faces[j]:
                i,j = j,i
            key = (int(faces[i]),int(faces[j]))
            crossings += int(issue == "intersections")
            if key not in pairs or (rank[issue],length) > (rank[pairs[key][0]],pairs[key][1]):
                pairs[key] = (issue,length,int(i),int(j))
    counts = dict.fromkeys(rank,0)
    for label in rank:
        samples[label] = []
    for pair, (label,length,i,j) in sorted(pairs.items()):
        counts[label] += 1
        if len(samples[label]) < SAMPLES:
            samples[label].append(dict(faces=list(pair), shell=int(shell[pair[0]]), triangles=[i,j],
                                       vertices=tris[[i,j]].tolist(), segment_m=length))
    return dict(name=obj.name, source_faces=len(obj.data.polygons), faces=len(mesh.polygons),
                triangles=count, shells=int(shell.max())+1, triangle_intersections=crossings,
                zero_area_triangles=int(zero.sum()), near_zero_triangles=int(skinny.sum()),
                folded_quads=len(folds), samples=samples, **counts)


def main(request):
    if not bpy.data.filepath or Path(bpy.data.filepath).resolve() != Path(request["asset"]):
        raise ValueError("Blender did not open the requested input")
    scene = bpy.context.scene
    available = {o.name:o for o in bpy.context.view_layer.objects if o.type == "MESH"}
    selected = request["include"] or list(available)
    if not selected or set(selected)-available.keys():
        raise ValueError("Select existing meshes in the active view layer: " + ", ".join(sorted(set(selected)-available.keys())))
    deps = bpy.context.evaluated_depsgraph_get()
    unit = float(scene.unit_settings.scale_length)
    rows = []
    for name in selected:
        source = available[name]
        obj = source.evaluated_get(deps)
        mesh = obj.to_mesh()
        try:
            rows.append(examine(source, mesh, obj.matrix_world, unit))
        finally:
            obj.to_mesh_clear()
    return dict(frame=scene.frame_current, blender=bpy.app.version_string, relative_epsilon=EPS,
                unit_scale=unit, objects=rows)


if __name__ == "__main__":
    path = Path(sys.argv[sys.argv.index("--")+1])
    try:
        result = main(json.loads(path.read_text(encoding="utf-8")))
        (path.parent/"surfaces.json").write_text(json.dumps(result,allow_nan=False),encoding="utf-8")
    except ValueError as exc:
        (path.parent/"error.txt").write_text(str(exc),encoding="utf-8")
        raise
