# SPDX-License-Identifier: MIT
"""World-space contact queries. Blender's evaluated meshes are copied before freeing."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import math

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.geometry import closest_point_on_tri
from mathutils.kdtree import KDTree


@dataclass
class Mesh:
    obj: object
    points: list
    tris: list
    edges: list
    border: set
    closed: bool
    conflicts: int

    @classmethod
    def read(cls, obj, evaluated=False):
        eo = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()) if evaluated else None
        me = eo.to_mesh() if evaluated else obj.data
        try:
            matrix = (eo or obj).matrix_world
            points = [matrix @ v.co for v in me.vertices]
            if not all(math.isfinite(x) for p in points for x in p):
                raise ValueError(f"{obj.name} 包含无效坐标")
            me.calc_loop_triangles()
            mirrored = matrix.to_3x3().determinant() < 0
            tris = [tuple(reversed(t.vertices)) if mirrored else tuple(t.vertices) for t in me.loop_triangles]
            if not tris:
                raise ValueError(f"{obj.name} 无有效面")
            counts, signs = defaultdict(int), defaultdict(int)
            for a, b, c in tris:
                for i, j in ((a,b), (b,c), (c,a)):
                    edge = (i,j) if i < j else (j,i)
                    counts[edge] += 1
                    signs[edge] += 1 if i < j else -1
            border = {v for e, n in counts.items() if n == 1 for v in e}
            conflicts = sum(n > 2 or (n == 2 and signs[e] != 0) for e, n in counts.items())
            return cls(obj, points, tris, [tuple(e.vertices) for e in me.edges], border,
                       not border and not conflicts, conflicts)
        finally:
            if eo:
                eo.to_mesh_clear()


def diagonal(points):
    return math.sqrt(sum((max(p[i] for p in points)-min(p[i] for p in points))**2 for i in range(3)))


def normal(points, tri):
    i, j, k = tri
    return (points[j]-points[i]).cross(points[k]-points[i])


class Surface:
    def __init__(self, mesh):
        self.mesh = mesh
        if mesh.closed:
            # Orient each connected shell independently, even for mirrored assets.
            by_vertex = defaultdict(list)
            for i, tri in enumerate(mesh.tris):
                for v in tri:
                    by_vertex[v].append(i)
            unseen = set(range(len(mesh.tris)))
            while unseen:
                todo = [unseen.pop()]
                component = []
                while todo:
                    i = todo.pop()
                    component.append(i)
                    for v in mesh.tris[i]:
                        for j in by_vertex.pop(v, []):
                            if j in unseen:
                                todo.append(j)
                                unseen.remove(j)
                ref = mesh.points[mesh.tris[component[0]][0]]
                volume = sum((mesh.points[mesh.tris[i][0]] - ref).dot(normal(mesh.points,mesh.tris[i]))
                             for i in component)
                if volume < 0:
                    for i in component:
                        mesh.tris[i] = mesh.tris[i][::-1]
        self.bvh = BVHTree.FromPolygons(mesh.points, mesh.tris, all_triangles=True)
        if not any(normal(mesh.points,t).length_squared > 0 for t in mesh.tris):
            raise ValueError(f"{mesh.obj.name} 参考面全部退化")

    def gap(self, p):
        q, n, _, dist = self.bvh.find_nearest(p)
        delta = p - q
        # An open patch does not constrain points far outside its rim.
        behind = delta.dot(n) < 0 and (self.mesh.closed or -delta.dot(n) >= dist * .7)
        if not dist:
            return 0.0, n
        return (-dist, -delta/dist) if behind else (dist, delta/dist)


def nearest(surfaces, p):
    return min((s.gap(p) for s in surfaces), key=lambda x: x[0])


def contact(meshes, surfaces, gap, eps, collect=False):
    """Check vertices, edge midpoints, face centroids and actual triangle intersections."""
    corrections = {}
    samples = below = inside = hits = 0
    minimum = math.inf
    for pi, mesh in enumerate(meshes):
        xyz = mesh.points

        def sample(point, ids, crossing=False):
            nonlocal samples, minimum, below, inside
            d, direction = nearest(surfaces, point)
            samples += 1
            minimum = min(minimum, d)
            inside += int(d < -eps)
            below += int(d < gap-eps)
            if collect and (d < gap-eps or crossing):
                push = direction * max(gap-d+2*eps, eps*4)
                for index in ids:
                    key = (pi, index)
                    if key not in corrections or corrections[key].length_squared < push.length_squared:
                        corrections[key] = push

        for i, p in enumerate(xyz):
            sample(p, (i,))
        for i,j in mesh.edges:
            sample((xyz[i]+xyz[j])*.5, (i,j))
        for tri in mesh.tris:
            i,j,k = tri
            sample((xyz[i]+xyz[j]+xyz[k])/3, tri)
        tree = BVHTree.FromPolygons(xyz, mesh.tris, all_triangles=True)
        for ref in surfaces:
            overlaps = tree.overlap(ref.bvh)
            hits += len(overlaps)
            if collect:
                body = ref.mesh.points
                for ci, bi in overlaps:
                    a,b,c = ref.mesh.tris[bi]
                    tri = mesh.tris[ci]
                    point = closest_point_on_tri((body[a]+body[b]+body[c])/3, *(xyz[v] for v in tri))
                    sample(point, tri, True)
    return dict(samples=samples, penetrating_samples=inside, clearance_misses=below,
                min_gap=minimum, penetration_depth=max(0, -minimum), triangle_hits=hits), corrections


def matches(meshes, rigid, tolerance, shell_radius):
    """Mutual nearest seam vertices across objects and opposed shell layers within objects."""
    seams, layers, border = [], [], []
    for pi, m in enumerate(meshes):
        if m.obj.name in rigid:
            continue
        border += [(pi, j) for j in sorted(m.border)]
        normals = [Vector() for _ in m.points]
        for tri in m.tris:
            n = normal(m.points, tri)
            for v in tri:
                normals[v] += n
        tree = KDTree(len(m.points))
        for i,p in enumerate(m.points):
            tree.insert(p, i)
            normals[i].normalize()
        tree.balance()
        links = {}
        for i,p in enumerate(m.points):
            for q,j,d in tree.find_n(p, min(12, len(m.points))):
                if d > shell_radius:
                    break
                if d and normals[i].dot(normals[j]) < -.65 and abs((p-q).dot(normals[i])) > .7*d:
                    links[i] = j
                    break
        layers += [((pi,i),(pi,j)) for i,j in links.items() if i < j and links.get(j) == i]
    if border and tolerance:
        tree = KDTree(len(border))
        for i, (pi,vi) in enumerate(border):
            tree.insert(meshes[pi].points[vi], i)
        tree.balance()
        links = {}
        for i, (pi,vi) in enumerate(border):
            candidates = tree.find_range(meshes[pi].points[vi], tolerance)
            for _,j,d in sorted(candidates, key=lambda x: (x[2], x[1])):
                if border[j][0] != pi:
                    links[i] = j
                    break
        seams = [(border[i],border[j]) for i,j in links.items() if i < j and links.get(j) == i]
    return seams, layers


def fit(meshes, surfaces, options):
    """Constrain displacement, keeping each rigid piece and each detected shell pair together."""
    eps, gap = options["epsilon"], options["gap"]
    rigid = options["rigid_parts"]
    seams, layers = matches(meshes, rigid, options["seam_tolerance"], options["shell_radius"])
    original = {(pi,i): p.copy() for pi,m in enumerate(meshes) for i,p in enumerate(m.points)}
    roots = {key:key for key in original}

    def root(key):
        while roots[key] != key:
            roots[key] = roots[roots[key]]
            key = roots[key]
        return key

    for a,b in seams + layers:
        roots[root(b)] = root(a)
    for pi, m in enumerate(meshes):
        if m.obj.name in rigid:
            for i in range(len(m.points)):
                roots[pi,i] = (pi,0)
    base = dict(original)
    for a,b in seams:
        base[a] = base[b] = (base[a] + base[b])*.5
    groups = defaultdict(list)
    for key in original:
        groups[root(key)].append(key)
    neighbours = defaultdict(set)
    for pi, m in enumerate(meshes):
        for i,j in m.edges:
            a,b = root((pi,i)), root((pi,j))
            if a != b:
                neighbours[a].add(b)
                neighbours[b].add(a)
    delta = {key:Vector() for key in groups}
    for key, members in groups.items():
        if meshes[key[0]].obj.name in rigid:
            continue
        d, n = min((nearest(surfaces, base[v]) for v in members), key=lambda x:x[0])
        if d < gap:
            delta[key] = n * (gap-d+3*eps)
        elif d < options["fit_distance"]:
            delta[key] = n * ((gap-d)*options["fit_strength"])

    def apply():
        for key, members in groups.items():
            length = delta[key].length
            if length > options["max_shift"]:
                delta[key] *= options["max_shift"]/length
            for pi,i in members:
                meshes[pi].points[i] = base[pi,i] + delta[key]

    def smooth():
        blended = {}
        for k, nearby in neighbours.items():
            avg = sum((delta[j] for j in nearby), Vector()) / len(nearby)
            blended[k] = delta[k].lerp(avg, .25)
        delta.update(blended)

    smooth()
    apply()
    steps = 0
    for step in range(options["iterations"]):
        _, corrections = contact(meshes, surfaces, gap, eps, True)
        if not corrections:
            break
        moves = {}
        for key, v in corrections.items():
            k = root(key)
            if k not in moves or moves[k].length_squared < v.length_squared:
                moves[k] = v
        for k,v in moves.items():
            delta[k] += v
        if step < options["iterations"]-2:
            smooth()
        apply()
        steps += 1
    moved = {(pi,i):p for pi,m in enumerate(meshes) for i,p in enumerate(m.points)}
    flips = bad_edges = 0
    strains = []
    for pi,m in enumerate(meshes):
        old = [original[pi,i] for i in range(len(m.points))]
        for tri in m.tris:
            a, b = normal(old,tri), normal(m.points,tri)
            flips += int(a.dot(b) <= 0 or b.length < .05*a.length)
        for i,j in m.edges:
            old_length = (old[i]-old[j]).length
            new_length = (m.points[i]-m.points[j]).length
            if old_length > eps:
                strains.append(abs(new_length / old_length - 1))
                bad_edges += int(new_length < .2 * old_length or new_length > 3 * old_length)
    strains.sort()

    def span(x, pair):
        return (x[pair[0]] - x[pair[1]]).length

    stats = dict(iterations=steps, flipped_or_collapsed_triangles=flips, extreme_edges=bad_edges,
                 edge_strain_p95=strains[int(.95*(len(strains)-1))] if strains else 0,
                 max_shift=max((moved[k]-original[k]).length for k in moved),
                 seam_pairs=len(seams), shell_pairs=len(layers),
                 seam_before=max((span(original,pair) for pair in seams), default=0.0),
                 seam_after=max((span(moved,pair) for pair in seams), default=0.0),
                 shell_drift=max((abs(span(moved,p)-span(original,p)) for p in layers), default=0.0))
    return stats, seams
