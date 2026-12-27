# SPDX-License-Identifier: MIT
"""Fit separate garments in world space, then check the evaluated skinned result."""

import math
import bpy

from .cloth_contact import Mesh, Surface, contact, diagonal, fit, nearest
from .cloth_skin import poses, transfer


def _settings(job, size, names):
    opts = job.get("options") or {}
    attempt = min(5, max(1, int(job.get("attempt", 1))))

    def number(key, default, low=0, high=math.inf):
        val = opts.get(key, default)
        if type(val) not in (int,float) or not math.isfinite(val) or not low <= val <= high:
            raise ValueError(f"{key} 参数无效")
        return val

    def strings(key):
        items = opts.get(key, [])
        if not isinstance(items,list) or not all(isinstance(n,str) and n for n in items):
            raise ValueError(f"{key} 必须是名称列表")
        return list(dict.fromkeys(items))

    rigid = set(strings("rigid_parts"))
    if not rigid <= names:
        raise ValueError("rigid_parts 含未选中的对象")
    bones = strings("pose_bones")
    if len(bones) > 6:
        raise ValueError("一次最多试动六根骨骼")
    clearance = number("clearance", size*.002)
    thickness = number("thickness", 0)
    iterations = number("iterations", 6+attempt, 1, 30)
    if type(iterations) is not int or not isinstance(opts.get("require_rig",False), bool):
        raise ValueError("iterations 必须为整数，require_rig 必须为布尔值")
    return dict(clearance=clearance, thickness=thickness, epsilon=size*1e-5,
                gap=clearance*(1+.15*(attempt-1)) + thickness*.5,
                fit_distance=number("fit_distance", size*.09, size*1e-6),
                fit_strength=number("fit_strength", .25,0,1), max_shift=number("max_shift", size*.08),
                seam_tolerance=number("seam_tolerance",size*.0005),
                shell_radius=number("shell_radius", max(size*.005, thickness*1.5)),
                iterations=iterations, rigid_parts=rigid, pose_bones=bones,
                pose_degrees=number("pose_degrees",15,1,90),
                influences=min(4, job.get("max_influences") or 4),
                require_rig=opts.get("require_rig",False) or bool(bones) or job.get("require_rig",False))


def _check(parts, targets):
    if not parts or not targets:
        raise ValueError("需要至少一件衣装和一个人体参考网格")
    if set(parts) & set(targets) or len(set(parts)) != len(parts):
        raise ValueError("衣装、参考人体和各分件必须是不同对象")
    for obj in [*parts,*targets]:
        if obj.type != "MESH" or not obj.data.polygons or obj.mode != "OBJECT":
            raise ValueError(f"{obj.name} 必须为物体模式下的网格")
        if not obj.matrix_world.to_3x3().determinant():
            raise ValueError(f"{obj.name} 存在零缩放")
        if any(m.show_viewport and m.type != "ARMATURE" for m in obj.modifiers):
            raise ValueError(f"{obj.name} 请先在副本中应用非骨骼修改器")
        if len([m for m in obj.modifiers if m.type == "ARMATURE"]) > 1:
            raise ValueError(f"{obj.name} 有多个骨骼修改器，请先指定单一骨架")
        if obj.data.shape_keys and (obj in parts or any(k.value for k in obj.data.shape_keys.key_blocks)):
            raise ValueError(f"{obj.name} 含形态键，请使用已烘焙的副本")
    rigs = {obj.find_armature() for obj in targets} - {None}
    if len(rigs) > 1:
        raise ValueError("参考人体使用多个不同骨架，请分开处理")
    return next(iter(rigs), None)


def run(job, parts, targets):
    """Modify only the passed source objects. The caller decides which attempt to save."""
    metrics = dict(pose_status="untested", poses=[], bound=False, rig=None)
    failures, notes = [], []
    rig = previous = None
    score = 0.0
    try:
        parts, targets = list(parts), list(targets)
        bpy.context.view_layer.update()
        rig = _check(parts,targets)
        if rig:
            previous = rig.data.pose_position
            rig.data.pose_position = "REST"
            bpy.context.view_layer.update()
        surfaces = [Surface(Mesh.read(obj)) for obj in targets]
        if any(s.mesh.conflicts for s in surfaces):
            raise ValueError("人体参考网格存在非流形边或相邻面方向冲突")
        if any(not s.mesh.closed for s in surfaces):
            notes.append("参考网格未闭合，穿模深度按局部外法线估计。请复核开口附近。")
        size = diagonal([p for s in surfaces for p in s.mesh.points])
        if size <= 1e-8:
            raise ValueError("参考人体尺度过小")
        opt = _settings(job, size, {o.name for o in parts})
        if rig and any(not rig.pose.bones.get(n) for n in opt["pose_bones"]):
            raise ValueError("pose_bones 含未知骨骼")
        meshes = [Mesh.read(obj) for obj in parts]
        for m in meshes:
            if m.conflicts:
                raise ValueError(f"{m.obj.name} 存在非流形边或相邻面方向冲突")
            if min(abs(nearest(surfaces,p)[0]) for p in m.points) > opt["fit_distance"]:
                raise ValueError(f"{m.obj.name} 距人体太远，请先对齐或检查单位")
        eps = opt["epsilon"]
        requested = opt["clearance"] + opt["thickness"]*.5
        metrics.update(parts=[obj.name for obj in parts], rigid_parts=sorted(opt["rigid_parts"]),
                       body_diagonal=size, clearance=opt["clearance"], thickness=opt["thickness"],
                       requested_gap=requested, fit_gap=opt["gap"], tolerance=eps)
        metrics["before"], _ = contact(meshes, surfaces, requested, eps)
        deformation, seams = fit(meshes, surfaces, opt)
        metrics.update(deformation)
        if deformation["flipped_or_collapsed_triangles"] or deformation["extreme_edges"]:
            failures.append("变形造成翻面、塌陷或极端边长变化")
        if deformation["seam_after"] > eps or deformation["shell_drift"] > eps:
            failures.append("接缝或双层间距未保持")
        if deformation["max_shift"] > opt["max_shift"]+eps:
            failures.append("接缝调整后位移超过限制")
        for m in meshes:
            obj = m.obj
            if obj.data.users > 1:
                obj.data = obj.data.copy()
            inv = obj.matrix_world.inverted()
            for v,p in zip(obj.data.vertices,m.points):
                v.co = inv @ p
            obj.data.update()
        bpy.context.view_layer.update()
        active = []
        if rig:
            binding, active = transfer(meshes, surfaces, rig, opt)
            metrics.update(binding)
            if not active:
                failures.append("参考权重缺失，未完成绑定")
        else:
            notes.append("人体没有骨架，权重转移与多姿态穿模检查未测。")
            if opt["require_rig"]:
                failures.append("当前任务要求提供可变形的骨架")
        rest = [Mesh.read(m.obj,True) for m in meshes]
        metrics["after"], _ = contact(rest, surfaces, requested, eps)
        after = metrics["after"]
        if after["penetrating_samples"] or after["triangle_hits"]:
            failures.append("静止姿态仍有穿模或相交面")
        if after["clearance_misses"]:
            failures.append("静止姿态局部间距不足")
        if active:
            trial = poses(rest,surfaces,rig,active,seams,opt)
            metrics["poses"] = trial
            verified = sum(t["active"] for t in trial)
            metrics["verified_poses"] = verified
            if verified != len(trial) or verified < 2:
                failures.append("试动未产生足够的实际变形，不能确认蒙皮")
            if any(t["penetrating_samples"] or t["triangle_hits"] or t["clearance_misses"] for t in trial):
                failures.append("试动姿态出现穿模、相交面或间距不足")
            if any(t["seam_max"] > 2*eps for t in trial):
                failures.append("试动姿态接缝分离")
            if any(t["rigid_strain"] > .001 for t in trial):
                failures.append("试动姿态刚性装备边长变化超过 0.1%")
            metrics["pose_status"] = "passed" if len(trial) >= 2 and all(
                t["active"] and not t["triangle_hits"] and not t["clearance_misses"]
                and t["seam_max"] <= 2*eps and t["rigid_strain"] <= .001 for t in trial) else "failed"
        misses = max(x["clearance_misses"] / max(1,x["samples"]) for x in [after,*metrics["poses"]])
        score = max(0,1 - min(.25,deformation["edge_strain_p95"]*.5) - min(.5,misses)
                    - (.1 if not active else 0) - min(.7,.2*len(failures)))
    except (ValueError,RuntimeError,ArithmeticError,IndexError,TypeError) as exc:
        failures.append(f"适配未完成：{exc}")
    finally:
        if rig and previous is not None:
            rig.data.pose_position = previous
            bpy.context.view_layer.update()
    return dict(metrics=metrics, failures=failures, score=round(score,6), notes=notes)
