# SPDX-License-Identifier: MIT
"""Barycentric weight sampling and reversible evaluated pose checks."""

from collections import defaultdict
import math

import bpy
from mathutils import Matrix, Vector
from mathutils.geometry import barycentric_transform

from .cloth_contact import Mesh, Surface, contact


def transfer(meshes, surfaces, rig, options):
    names = {bone.name for bone in rig.data.bones if bone.use_deform}
    weights = {}
    for s in surfaces:
        obj = s.mesh.obj
        groups = {g.index:g.name for g in obj.vertex_groups if g.name in names}
        weights[s] = [[(groups[g.group], g.weight) for g in v.groups if g.group in groups and g.weight > 0]
                      for v in obj.data.vertices]

    def sample(p):
        s = min(surfaces, key=lambda x:x.bvh.find_nearest(p)[3])
        q, _, index, _ = s.bvh.find_nearest(p)
        tri = s.mesh.tris[index]
        coeff = barycentric_transform(q, *(s.mesh.points[i] for i in tri),
                                      Vector((1,0,0)), Vector((0,1,0)), Vector((0,0,1)))
        values = defaultdict(float)
        for i, t in zip(tri, coeff):
            for name,w in weights[s][i]:
                values[name] += max(0,t)*w
        top = sorted(((k,v) for k,v in values.items() if v > 1e-7),
                     key=lambda kv:-kv[1])[:options["influences"]]
        total = sum(v for _,v in top)
        return {k:v/total for k,v in top}

    planned, influence, rigid_bindings = [], defaultdict(float), {}
    missing = 0
    for m in meshes:
        assigned = [sample(p) for p in m.points]
        if m.obj.name in options["rigid_parts"]:
            scores = defaultdict(float)
            for values in assigned:
                for k,v in values.items():
                    scores[k] += v
            if scores:
                bone = max(scores, key=scores.get)
                rigid_bindings[m.obj.name] = bone
                assigned = [{bone:1.0}] * len(m.points)
        missing += sum(not w for w in assigned)
        planned.append((m,assigned))
    stats = dict(rig=rig.name, unweighted_vertices=missing, rigid_bindings=rigid_bindings,
                 bound=False, max_influences=0)
    if missing:
        return stats, []

    for mesh, assigned in planned:
        obj = mesh.obj
        world = obj.matrix_world.copy()
        if not obj.parent or obj.parent.type == "ARMATURE":
            obj.parent = rig
            obj.parent_type = "OBJECT"
            obj.matrix_parent_inverse = rig.matrix_world.inverted()
            obj.matrix_world = world
        modifier = next((m for m in obj.modifiers if m.type == "ARMATURE"), None)
        if modifier is None:
            modifier = obj.modifiers.new("Skin", "ARMATURE")
        modifier.object = rig
        modifier.show_viewport = modifier.show_render = True
        modifier.use_vertex_groups = True
        modifier.use_bone_envelopes = False
        modifier.use_multi_modifier = False
        modifier.vertex_group = ""
        modifier.use_deform_preserve_volume = False
        ids = list(range(len(mesh.points)))
        groups = {g.name:g for g in obj.vertex_groups if g.name in names}
        for group in groups.values():
            group.remove(ids)
        for i, values in enumerate(assigned):
            stats["max_influences"] = max(len(values), stats["max_influences"])
            for name, value in values.items():
                if name not in groups:
                    groups[name] = obj.vertex_groups.new(name=name)
                groups[name].add([i], value, "REPLACE")
                influence[name] += value
    bpy.context.view_layer.update()
    stats["bound"] = True
    active = sorted(influence, key=lambda name:(rig.data.bones[name].parent is not None, influence[name]),
                    reverse=True)
    return stats, active


def poses(meshes, surfaces, rig, active, seams, options):
    """Use actual deformation on evaluated geometry. Restore every changed basis, even on errors."""
    names = options.get("pose_bones") or active[:2]
    if not names or any(name not in active for name in names):
        raise ValueError("试动骨骼没有覆盖服装权重")
    rest = {pb.name:pb.matrix_basis.copy() for pb in rig.pose.bones}
    result = []
    def motion(current, previous):
        return max((p-q).length for a,b in zip(current,previous)
                   for p,q in zip(a.points,b.points))

    try:
        rig.data.pose_position = "POSE"
        for pb in rig.pose.bones:
            pb.matrix_basis = Matrix.Identity(4)
        for name in names:
            pb = rig.pose.bones[name]
            first = None
            for sign in (-1,1):
                angle = options["pose_degrees"] * sign
                pb.matrix_basis = Matrix.Rotation(math.radians(angle),4,"X")
                bpy.context.view_layer.update()
                cloth = [Mesh.read(m.obj,True) for m in meshes]
                body = [Mesh.read(s.mesh.obj,True) for s in surfaces]
                probes = [Surface(m) for m in body]
                info, _ = contact(cloth, probes, options["clearance"]+options["thickness"]*.5,
                                  options["epsilon"])
                body_motion = motion(body, [s.mesh for s in surfaces])
                cloth_motion = motion(cloth, meshes)
                active_pose = min(body_motion,cloth_motion)>options["epsilon"]
                if first is not None:
                    active_pose &= min(motion(body,first[0]),motion(cloth,first[1])) > options["epsilon"]
                else:
                    first = (body,cloth)
                rigid_error = 0.0
                for before,after in zip(meshes,cloth):
                    if before.obj.name in options["rigid_parts"]:
                        for i,j in before.edges:
                            length = (before.points[i]-before.points[j]).length
                            if length > options["epsilon"]:
                                error = abs((after.points[i]-after.points[j]).length/length-1)
                                rigid_error = max(rigid_error,error)
                seam = max(((cloth[i].points[j]-cloth[k].points[l]).length
                            for (i,j),(k,l) in seams), default=0.0)
                info.update(bone=name, degrees=angle, body_motion=body_motion, garment_motion=cloth_motion,
                            active=active_pose, seam_max=seam, rigid_strain=rigid_error)
                result.append(info)
                pb.matrix_basis = Matrix.Identity(4)
    finally:
        for name,basis in rest.items():
            rig.pose.bones[name].matrix_basis = basis
        rig.data.pose_position = "REST"
        bpy.context.view_layer.update()
    return result
