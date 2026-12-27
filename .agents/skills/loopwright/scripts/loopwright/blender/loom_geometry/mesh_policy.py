# SPDX-License-Identifier: MIT
"""Convert polygon types independently of the opt-in triangle-equivalent reduction."""
from __future__ import annotations

import math

import bmesh
import bpy

from . import autoretopo as auto


def _counts(mesh):
    faces = len(mesh.polygons)
    tris = sum(p.loop_total == 3 for p in mesh.polygons)
    quads = sum(p.loop_total == 4 for p in mesh.polygons)
    return dict(faces=faces, verts=len(mesh.vertices), tris=tris, quads=quads,
                ngons=faces-tris-quads, triangles=len(mesh.loops)-2*faces)


def _budgets(job, counts):
    """Return per-part reduction targets only when a lower aggregate budget requires it."""
    factor = 2 if job["topology"] == "quads" else 1
    limits = [job[k] for k in ("faces", "face_limit") if job.get(k) is not None]
    if job.get("max_triangles") is not None:
        limits.append(job["max_triangles"] // factor)
    if not job.get("reduce"):
        return [None] * len(counts)
    if not limits or job["topology"] == "keep":
        raise ValueError("减面需要指定三角面或四边面及面数预算")
    budget = min(limits)
    if budget < len(counts) or budget*factor >= sum(c["triangles"] for c in counts):
        return [None] * len(counts)
    # Reserve one face per part, then distribute by existing density. Never upsample a small piece.
    spare = [max(0, c["triangles"]//factor - 1) for c in counts]
    total = sum(spare)
    pool = min(budget-len(counts), total)
    ratios = [divmod(v*pool, max(1, total)) for v in spare]
    result = [1+n for n, _ in ratios]
    for i in sorted(range(len(result)), key=lambda i: -ratios[i][1])[:budget-sum(result)]:
        if ratios[i][1]:
            result[i] += 1
    return [n if n*factor < c["triangles"] else None for n,c in zip(result,counts)]


def _convert(mesh, triangles):
    """Keep all original vertices and their order. Join only compatible triangle pairs."""
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        split = [f for f in bm.faces if len(f.verts) > (3 if triangles else 4)]
        if split:
            bmesh.ops.triangulate(bm, faces=split, quad_method="BEAUTY", ngon_method="EAR_CLIP")
        if not triangles:
            bm.normal_update()
            bmesh.ops.join_triangles(bm, faces=[f for f in bm.faces if len(f.verts)==3],
                                     cmp_seam=True, cmp_sharp=True, cmp_uvs=True,
                                     cmp_vcols=True, cmp_materials=True,
                                     angle_face_threshold=math.radians(35),
                                     angle_shape_threshold=math.radians(60))
        bm.to_mesh(mesh)
        mesh.update()
    finally:
        bm.free()


def _collapse(mesh, target):
    """Evaluate a temporary decimation modifier with the original mesh data layers."""
    tmp = bpy.data.objects.new("Loopwright.Reduce", mesh)
    bpy.context.scene.collection.objects.link(tmp)
    try:
        mod = tmp.modifiers.new("Reduction", "DECIMATE")
        mod.decimate_type = "COLLAPSE"
        mod.ratio = min(1., (target + .5) / len(mesh.polygons))
        mod.use_collapse_triangulate = True
        bpy.context.view_layer.update()
        deps = bpy.context.evaluated_depsgraph_get()
        return bpy.data.meshes.new_from_object(tmp.evaluated_get(deps),
                                              preserve_all_data_layers=True, depsgraph=deps)
    finally:
        bpy.data.objects.remove(tmp, do_unlink=True)


def _inspect(source, mesh, target, triangles):
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        for v in bm.verts:
            v.co = (source.transform @ v.co - source.origin) / source.scale
        bm.normal_update()
        stats, failures, score = auto._assess(source, bm, auto._shell_count(bm), target, 2048,
                                               triangles=triangles)
        return dict(stats, failures=failures, score=round(score, 6))
    finally:
        bm.free()


def _build(source, job, original, target, staged, notes):
    obj = source.obj
    triangles = job["topology"] == "triangles"
    if target is not None and not source.rims and target < (4 if triangles else 6):
        notes.append(f"{obj.name} 闭合体预算过低，跳过几何简化。")
        target = None
    if not triangles and target is not None:
        request = dict(job, faces=target, strict_quads=True, face_limit=target)
        backend = (job.get("options") or {}).get("auto_backend", "auto")
        bm, report = auto._solve(source, target, request, backend, 2048, 2, notes)
        try:
            if sum(len(f.verts)-2 for f in bm.faces) < original["triangles"]:
                mesh = source.object_mesh(bm)
                staged.append(mesh)
                losses = auto._attributes(obj)
                report["lost_attributes"] = losses
                if losses:
                    notes.append(f"{obj.name} 四边面重建未迁移" + "、".join(losses))
                if report["backend"] == "fallback":
                    notes.append(f"{obj.name} 已使用简化与共边划分，请检查极点及关节布线。")
                return mesh, report
        finally:
            bm.free()
        notes.append(f"{obj.name} 重建未减少三角面等价值，改用保点转换。")
    mesh = obj.data.copy()
    staged.append(mesh)
    _convert(mesh, triangles)
    result = _counts(mesh)
    if (result["triangles"] != original["triangles"] or result["verts"] != original["verts"]
            or any(tuple(x.co) != tuple(y.co) for x,y in zip(obj.data.vertices, mesh.vertices))):
        raise ValueError(f"{obj.name} 转换改动了顶点、点序或三角面等价值")
    backend = "triangulate" if triangles else "join-triangles"
    if triangles and target is not None:
        low = _collapse(mesh, target)
        staged.append(low)
        if 0 < len(low.polygons) < result["triangles"]:
            mesh, backend = low, "decimate"
    if ([uv.name for uv in mesh.uv_layers] != [uv.name for uv in obj.data.uv_layers]
            or list(mesh.materials) != list(obj.data.materials)
            or set(mesh.color_attributes.keys()) != set(obj.data.color_attributes.keys())):
        raise ValueError(f"{obj.name} 转换导致 UV 层、材质槽或顶点色层丢失")
    report = _inspect(source, mesh, target or len(mesh.polygons), triangles)
    report.update(backend=backend, target=target, lost_attributes=[])
    if auto._attributes(obj):
        notes.append(f"{obj.name} 保留 UV、材质和顶点色层结构。请复核面角数据、贴图接缝和材质边界。")
    if not triangles and report["quads"] != report["faces"]:
        report["failures"].append("兼容三角面无法全部配对，保留剩余面供人工处理")
    return mesh, report


def run(job, parts, targets):
    """Stage all candidates before committing. A missed budget is reviewable, never a bypass."""
    staged, plans, reports, failures, notes = [], [], [], [], []
    topology = job["topology"]
    try:
        if not parts or targets or topology not in ("keep", "triangles", "quads"):
            raise ValueError("请提供待处理的源网格和有效的拓扑策略")
        bpy.context.view_layer.update()
        counts = [_counts(o.data) for o in parts]
        budgets = _budgets(job, counts)
        key = "tris" if topology == "triangles" else "quads"
        changed = [topology != "keep" and (n is not None or c[key] != c["faces"])
                   for n,c in zip(budgets, counts)]
        protected = [o.name for o, edit in zip(parts, changed) if edit and
                     (o.mode != "OBJECT" or o.library or o.data.library or o.data.users > 1
                      or o.modifiers or auto._bound(o))]
        if protected:
            return dict(metrics=dict(blocked=True, protected_parts=protected), score=0.,
                        failures=["拒绝改动绑定、形态键、修改器、共享或不可编辑网格：" + "、".join(protected)],
                        notes=["全部源分件保持不变。"])
        remaining = 0
        factor = 2 if topology == "quads" else 1
        for o, c, edit, planned in zip(parts, counts, changed, budgets):
            # Closed surfaces can force an even triangle count. Reuse the spare on the next part.
            target = max(1, planned + remaining) if planned is not None else None
            if target is not None and target*factor >= c["triangles"]:
                target = None
                edit = c[key] != c["faces"]
            if edit:
                source = auto.Source(o, job)
                try:
                    mesh, report = _build(source, job, c, target, staged, notes)
                finally:
                    source.bm.free()
                plans.append((o, mesh))
            else:
                mesh = o.data
                report = dict(backend="keep", score=1., failures=[], lost_attributes=[])
            report.update(_counts(mesh))
            if planned is not None and topology == "triangles":
                remaining = int(target is not None and report["faces"] == target - 1)
            report.update(name=o.name, source_faces=c["faces"], source_triangles=c["triangles"],
                          source_verts=c["verts"], reduced=report["triangles"] < c["triangles"])
            reports.append(report)
            failures.extend(f"{o.name} · {msg}" for msg in report["failures"])
        metrics = {k:sum(r[k] for r in reports) for k in
                   ("faces","tris","quads","ngons","verts","triangles","source_faces","source_triangles")}
        metrics.update(parts=reports, part_count=len(parts), topology=topology,
                       reduce=job.get("reduce", False), reduced=any(r["reduced"] for r in reports),
                       target_faces=job.get("faces"))
        faces, goal = metrics["faces"], job.get("faces")
        if topology != "keep" and faces != metrics[key]:
            failures.append(f"仍有不符合 {topology} 要求的面")
        if goal is not None and abs(faces-goal)*100 > goal*(job.get("face_tolerance") or 0):
            failures.append(f"实际 {faces} 面，未满足目标 {goal} 的允许偏差")
        for flag, field in (("face_limit","faces"),("max_triangles","triangles")):
            if job.get(flag) is not None and metrics[field] > job[flag]:
                failures.append(f"{field} {metrics[field]} > {job[flag]}")
        if job.get("reduce") and not metrics["reduced"]:
            notes.append("未执行额外简化，保留源网格三角面等价值。")
        score = sum(r["score"] for r in reports) / len(reports)
        for obj, mesh in plans:
            obj.data = mesh
        bpy.context.view_layer.update()
        return dict(metrics=metrics, score=round(score*(.5 if failures else 1.), 6),
                    failures=failures, notes=notes, terminal=not (topology=="quads" and any(budgets)))
    except (ValueError, ArithmeticError, RuntimeError) as exc:
        return dict(metrics=dict(blocked=True, parts=reports), score=0., failures=[str(exc)], notes=notes)
    finally:
        for mesh in staged:
            if not mesh.users:
                bpy.data.meshes.remove(mesh)
