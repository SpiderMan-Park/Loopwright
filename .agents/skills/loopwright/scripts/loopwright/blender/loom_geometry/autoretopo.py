# SPDX-License-Identifier: MIT
"""Per-component geometry, quality checks and quad reconstruction for mesh_policy."""
from __future__ import annotations

import math

import bpy
import bmesh
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

from . import quad_charts as charts
from . import quad_rebuild as rebuild
from .boundary import trace_edges
from .evaluation import measure_surfaces, summarize_surfaces, topology_report
from .projection import sample_triangles


def _boundaries(bm):
    paths = trace_edges({edge for edge in bm.edges if edge.is_boundary})
    return [np.asarray([v.co[:] for v in vs]) for vs, closed in paths if closed], all(c for _, c in paths)


def _shell_count(bm):
    remaining = set(bm.verts)
    count = 0
    while remaining:
        v = remaining.pop()
        if not v.link_faces:
            continue
        count += 1
        stack = [v]
        while stack:
            v = stack.pop()
            for e in v.link_edges:
                w = e.other_vert(v)
                if w in remaining and e.link_faces:
                    remaining.remove(w)
                    stack.append(w)
    return count


def _category(obj, category, crease):
    if category != "auto":
        return category
    name = obj.name.casefold()
    if any(s in name for s in ("shirt","coat","dress","cloth","vest","pants","jacket","garment","衣","裙","袖","布")):
        return "garment"
    if any(s in name for s in ("body","head","face","hand","forearm","upperarm","头部","身体","手部","角色")):
        return "character"
    if crease > 1.8:
        return "hard-surface"
    return "prop"


class Source:
    """One source in a translated, uniformly normalized world-space coordinate system."""

    def __init__(self, obj, job):
        if obj.type != "MESH" or not len(obj.data.polygons):
            raise ValueError(f"{obj.name} 没有可用的网格面")
        self.obj = obj
        self.transform = obj.matrix_world.to_3x3()
        self.inverse = self.transform.inverted()
        self.bm = bmesh.new()
        try:
            self._measure(job)
        except Exception:
            self.bm.free()
            raise

    def _measure(self, job):
        obj, bm = self.obj, self.bm
        bm.from_mesh(obj.data)
        bm.verts.index_update()
        coordinates = np.empty(3 * len(obj.data.vertices), dtype=np.float64)
        obj.data.vertices.foreach_get("co", coordinates)
        world = coordinates.reshape(-1,3) @ np.array(self.transform).T
        lo, hi = world.min(axis=0), world.max(axis=0)
        self.origin = Vector(.5*(lo+hi))
        self.scale = float(np.linalg.norm(hi-lo))
        if not math.isfinite(self.scale) or self.scale <= 0:
            raise ValueError(f"{obj.name} 尺寸无效")
        self.extent = (hi-lo)/self.scale
        self.coords = (world-(lo+hi)*.5)/self.scale
        for v, p in zip(bm.verts, self.coords):
            v.co = p
        bm.normal_update()
        self.area = sum(f.calc_area() for f in bm.faces)
        if not math.isfinite(self.area) or self.area <= 1e-14:
            raise ValueError(f"{obj.name} 缺少有效表面积")
        self.rims, loops = _boundaries(bm)
        self.euler = len(bm.verts)-len(bm.edges)+len(bm.faces)
        self.shells = _shell_count(bm)
        self.clean = (loops and all(v.is_manifold for v in bm.verts)
                      and all(f.calc_area()>1e-15 for f in bm.faces)
                      and all(e.is_boundary or e.is_contiguous for e in bm.edges))
        bending = creases = 0.
        for edge in bm.edges:
            if edge.is_manifold:
                length = edge.calc_length()
                angle = edge.calc_face_angle(0.)
                bending += length * angle
                if angle >= math.radians(35) or not edge.smooth:
                    creases += length
        self.bend = bending / math.sqrt(self.area)
        self.crease = creases / math.sqrt(self.area)
        self.category = _category(obj, job.get("category","auto"), self.crease)
        focus = (job.get("focus") or "").casefold()
        label = obj.name.casefold().split(".")[0]
        self.focused = bool(label and label in focus)
        self.chart = charts.identify(self)
        self.diag = 1.0
        self.bvh = BVHTree.FromBMesh(bm)
        self.cache = {}

    def samples(self, n):
        if n not in self.cache:
            data = self.obj.data
            data.calc_loop_triangles()
            idx = np.empty((len(data.loop_triangles)*3,), dtype=np.int32)
            data.loop_triangles.foreach_get("vertices", idx)
            tri = self.coords[idx.reshape(-1,3)]
            self.cache[n] = sample_triangles(tri,n,np.random.default_rng(1))
        return self.cache[n]

    def object_mesh(self, bm):
        bm.verts.index_update()
        mesh = bpy.data.meshes.new(self.obj.name + ".Retopo")
        # Convert back to local coordinates. Keep the original object's hierarchy and transform.
        mesh.from_pydata([self.inverse @ (self.origin + self.scale*v.co) for v in bm.verts], [],
                         [[v.index for v in face.verts] for face in bm.faces])
        mesh.update()
        return mesh


def _border_error(a,b):
    if len(a) != len(b):
        return 1.
    if not a:
        return 0.
    def points(rims):
        return np.vstack([charts.samples(rim, max(24, min(768, math.ceil(charts.perimeter(rim)*300))))
                          for rim in rims])
    def deviation(first, second):
        tree = KDTree(len(second))
        for i, point in enumerate(second):
            tree.insert(point,i)
        tree.balance()
        return max(tree.find(point)[2] for point in first)
    x, y = points(a), points(b)
    return max(deviation(x,y),deviation(y,x))


def _assess(s, bm, shells, target, count, *, triangles=False):
    """Evaluate each part independently so a missing small component is never diluted."""
    stats = topology_report(bm,s.obj.name)
    rims, closed = _boundaries(bm)
    stats.update(source_open_chains=len(s.rims), boundary_error_rel=round(_border_error(s.rims,rims),6),
                 source_components=s.shells, components=shells, euler=len(bm.verts)-len(bm.edges)+len(bm.faces),
                 source_euler=s.euler)
    pairs = measure_surfaces(s,bm,BVHTree.FromBMesh(bm),count)
    if not pairs or not all(len(vals[1]) and np.isfinite(vals[1]).all() for vals in pairs.values()):
        raise ValueError("双向表面采样失败")
    stats.update(summarize_surfaces(pairs))
    stats["coverage_area"] = round(float(np.mean(pairs["missed"][1] <= .02)),5)
    failed = []
    for key in ("non_manifold_edges","winding_conflicts","degenerate_faces","loose_verts","wire_edges"):
        if stats[key]:
            failed.append(f"{key}={stats[key]}")
    if shells != s.shells or (s.clean and stats["euler"] != s.euler):
        failed.append("连通分量或欧拉特征发生变化")
    if not closed or len(rims)!=len(s.rims) or stats["boundary_error_rel"] > .025:
        failed.append("原生开口数量、闭环性或位置不符合要求")
    for key, limit in (("shape_chamfer_rel",.008),("shape_hausdorff95_rel",.02)):
        if stats[key] > limit:
            failed.append(f"{key}={stats[key]} 超过 {limit}")
    if stats["coverage_area"] < .95 or stats["shape_normal_consistency"] < .8:
        failed.append("面积覆盖或法向一致性不足")
    if stats["reversed_ratio"] is None or stats["reversed_ratio"] > .01:
        failed.append("面朝向反转或缺少可比较样本")
    if triangles and stats["tris"] != stats["faces"]:
        failed.append("存在非三角面")
    if not triangles and stats["quad_ratio"] < .97:
        failed.append("四边面占比低于 97%")
    if not s.clean:
        failed.append("输入含异常边界、退化面、非流形结构或不一致绕序，需结合视图复核")
    deviation = abs(stats["tris" if triangles else "quads"]-target)/target
    loss = (.30*min(1.,deviation) + .25*min(1.,stats["shape_chamfer_rel"]/.008)
            + .15*min(1.,stats["shape_hausdorff95_rel"]/.02)
            + .1*min(1.,stats["boundary_error_rel"]/.025)
            + (0. if triangles else .1*min(1.,stats["pole_ratio"]) + .1*min(1.,(stats["quad_angle_dev_mean_deg"] or 0)/45)))
    return stats, failed, max(0.,1-loss)

def _correct(request,target,actual):
    return max(1, round(request*max(.5,min(2., target / max(1,actual)))))


def _solve(s, target, job, backend, samples, rounds, notes):
    previous = (job.get("previous") or {}).get("metrics",{}).get("parts",[])
    prev = next((p for p in previous if p.get("name")==s.obj.name), {})
    request = target
    if prev.get("quads") and prev.get("backend") in ("quadriflow","fallback"):
        request = _correct(prev.get("request") or target, target, prev["quads"])
    hard = job.get("face_limit") is not None
    tolerance = job.get("face_tolerance")
    best = chosen = None
    trials = []
    engines = []
    if s.chart and backend != "quadriflow":
        engines.append(s.chart)
    if (backend != "quadriflow" and s.clean and len(s.bm.faces)>target
            and all(len(f.verts)==4 for f in s.bm.faces)):
        engines.append("strip-flow")
    if backend != "fallback" and s.clean and len(s.bm.faces)>=12 and target>=8:
        engines.extend(["quadriflow"] * rounds)
    engines.extend(["fallback"] * rounds)
    for step, engine in enumerate(engines):
        if chosen and chosen[0] == 0:
            break
        bm = None
        try:
            seed = (int(job.get("attempt",1))-1)*7 + step
            if engine == "quadriflow":
                bm = rebuild.native(s, request, seed)
            elif engine == "fallback":
                bm = rebuild.fallback(s, request)
            elif engine == "strip-flow":
                bm = rebuild.simplify_flow(s, target)
            else:
                bm = charts.chart(s, target, hard)
            smooth = engine == "fallback" and s.category in {"character","garment"}
            shells = rebuild.align(s,bm,smooth)
            stats, failed, score = _assess(s, bm, shells, target, samples)
            actual = stats["quads"]
            delta = abs(actual-target)/target
            too_many = hard and stats["faces"] > target
            too_far = (100*delta > tolerance if tolerance is not None else delta > .04)
            triangle = bool(job.get("strict_quads") and actual != stats["faces"])
            rank = (len(failed)*4 + int(too_many)*3 + int(triangle)*3 + int(too_far),
                    delta if too_far else 0., -score)
            trials.append(dict(backend=engine,request=request,faces=stats["faces"],quads=actual,
                               score=round(score,5),failures=failed))
            if chosen is None or rank < chosen:
                if best:
                    best[0].free()
                stats.update(name=s.obj.name,category=s.category,target=target,backend=engine,request=request,
                             source_area=round(s.area*s.scale**2,9),source_faces=len(s.bm.faces),
                             curvature=round(s.bend,5),crease=round(s.crease,5),focus=s.focused,
                             score=round(score,5),failures=failed,trials=trials)
                best = (bm,stats)
                bm = None
                chosen = rank
            if step+1 < len(engines) and engines[step+1] == engine:
                request = _correct(request,target,actual)
                if too_many:
                    request = max(1,math.floor(request*.98))
            else:
                request = target
        except (RuntimeError,ValueError,ArithmeticError,AttributeError) as exc:
            notes.append(f"{s.obj.name} / {engine} 候选不可用，{exc}")
            trials.append(dict(backend=engine,request=request,error=str(exc)))
            request = target
        finally:
            if bm is not None:
                bm.free()
    if best is None:
        raise ValueError(f"{s.obj.name} 没有可用候选")
    return best


def _bound(obj):
    return bool(obj.data.shape_keys or obj.vertex_groups or obj.find_armature())


def _attributes(obj):
    losses = []
    if obj.data.uv_layers:
        losses.append("UV")
    if obj.data.materials:
        losses.append("材质分配")
    if obj.data.color_attributes:
        losses.append("顶点色")
    return losses
