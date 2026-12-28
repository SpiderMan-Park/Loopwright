# SPDX-License-Identifier: MIT
"""Static, per-vertex diffuse corrections. No screen coordinates enter the shader."""
from __future__ import annotations

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

FIELD = "LW diffuse gain"


def renderable():
    """An object may belong to several collections. One visible path suffices."""
    names = set()

    def visit(layer):
        if layer.exclude or layer.collection.hide_render:
            return
        names.update(ob.name for ob in layer.collection.objects if not ob.hide_render and ob.visible_camera)
        for child in layer.children:
            visit(child)

    visit(bpy.context.view_layer.layer_collection)
    return names


def selected(names):
    visible = renderable()
    objects = []
    for name in names:
        obj = bpy.context.view_layer.objects.get(name)
        if (obj is None or obj.type != 'MESH' or name not in visible or
                not obj.data.polygons or obj.data.users != 1 or obj.library or obj.data.library or
                obj.modifiers or obj.data.shape_keys or obj.animation_data or obj.constraints or
                FIELD in obj.data.attributes):
            raise ValueError("Select visible local static single-user meshes without prior gains: " + name)
        if not obj.material_slots:
            raise ValueError("Mesh needs a Principled material: " + name)
        for slot in obj.material_slots:
            mat = slot.material
            if not mat or not mat.use_nodes or slot.link != "DATA" or mat.library:
                raise ValueError("Use local node-based data materials: " + name)
            nodes = mat.node_tree.nodes
            if (sum(n.type == "BSDF_PRINCIPLED" for n in nodes) != 1 or mat.animation_data or
                    mat.node_tree.animation_data):
                raise ValueError("Use one static Principled BSDF per selected material: " + mat.name)
        objects.append(obj)
    return objects


def _points(mesh, matrix):
    p = np.empty((len(mesh.vertices), 3), np.float32)
    mesh.vertices.foreach_get("co", p.ravel())
    m = np.asarray(matrix, float)
    return p @ m[:3, :3].T + m[:3, 3]


def capture(cam, view, mask, objects, output):
    """Intersect native pixel centres against the front surface, including unselected blockers."""
    graph = bpy.context.evaluated_depsgraph_get()
    if any(inst.is_instance for inst in graph.object_instances):
        raise ValueError("Realize scene instances before a material fit")
    first = np.cumsum([0] + [len(o.data.vertices) for o in objects], dtype=np.int64)
    starts = {obj.name: first[i] for i, obj in enumerate(objects)}
    positions, triangles, ids = [], [], []
    offset = 0
    visible = renderable()
    for obj in bpy.context.view_layer.objects:
        if obj.name not in visible or obj.type not in {'MESH', 'CURVE', 'FONT', 'SURFACE'}:
            continue
        if any(m.show_viewport != m.show_render for m in obj.modifiers):
            raise ValueError("Align viewport and render modifier visibility before a material fit")
        ev = obj.evaluated_get(graph)
        mesh = ev.to_mesh()
        try:
            if not mesh or not mesh.polygons:
                continue
            mesh.calc_loop_triangles()
            p = _points(mesh, ev.matrix_world)
            f = np.empty((len(mesh.loop_triangles), 3), np.int32)
            mesh.loop_triangles.foreach_get("vertices", f.ravel())
            triangles.append(f + offset)
            positions.append(p)
            ids.append(f + starts[obj.name] if obj.name in starts else np.full_like(f, -1))
            offset += len(p)
        finally:
            ev.to_mesh_clear()
    if not triangles:
        raise ValueError("No visible triangle surfaces")
    v, t, vertex_ids = map(np.concatenate, (positions, triangles, ids))
    tree = BVHTree.FromPolygons(v.tolist(), t.tolist(), all_triangles=True)
    left, top, width, height = view["window"]
    if mask.shape != (height, width) or mask.dtype != np.bool_:
        raise ValueError("Invalid material region mask")
    # Bound work at large resolutions. Every pixel is still included in the MAE.
    stride = max(1, int(np.ceil(np.sqrt(mask.sum() / 400000.))))
    rows, cols = np.nonzero(mask[::stride, ::stride])
    mat = cam.matrix_world
    right, up, back = (mat.col[i].xyz.normalized() for i in range(3))
    cx, cy = view["centre"]
    origin = mat.translation + (right*(left+.5-cx) - up*(top+.5-cy)) / view["pixels_per_m"]
    origin -= back * cam.data.clip_start
    along = right * (stride / view["pixels_per_m"])
    down = -up * (stride / view["pixels_per_m"])
    ray, depth = -back, cam.data.clip_end - cam.data.clip_start
    pix, face, hits, weights = [], [], [], []
    for row, col in zip(rows.tolist(), cols.tolist()):
        loc, n, index, _ = tree.ray_cast(origin + along*col + down*row, ray, depth)
        if index is None or vertex_ids[index, 0] < 0 or n.dot(back) < .12:
            continue
        pix.append((row*stride, col*stride))
        face.append(index)
        hits.append(tuple(loc))
        weights.append(n.dot(back))
    if not face:
        raise ValueError("No front-facing samples on the selected meshes in this region")
    a, b, c = v[t[face]].transpose(1, 0, 2)
    edges, other, delta = b-a, c-a, np.asarray(hits)-a
    normal = np.cross(edges, other)
    area = np.sum(normal**2, axis=1)
    normal /= np.maximum(area, 1.e-30)[:, None]
    u = np.sum(np.cross(delta, other)*normal, axis=1)
    w = np.sum(np.cross(edges, delta)*normal, axis=1)
    bary = np.clip(np.c_[1-u-w, u, w], 0., 1.)
    coefficient = bary * (np.asarray(weights)[:, None] / np.maximum(bary.sum(1, keepdims=True), 1.e-9))
    np.savez(output, ids=vertex_ids[face], pixels=np.asarray(pix), weights=coefficient,
             offsets=first, stride=stride)


def install(objects, gains, limit):
    count = sum(len(o.data.vertices) for o in objects)
    if (gains.shape != (count, 3) or not np.isfinite(gains).all() or
            gains.max() > limit + 1.e-5 or gains.min() < 1./limit - 1.e-5):
        raise ValueError("Invalid or out-of-bounds diffuse correction")
    offset = 0
    for obj in objects:
        mesh = obj.data
        end = offset + len(mesh.vertices)
        if np.all(gains[offset:end] == 1):
            offset = end
            continue
        attr = mesh.attributes.new(FIELD, "FLOAT_VECTOR", "POINT")
        attr.data.foreach_set("vector", np.ascontiguousarray(gains[offset:end], np.float32).ravel())
        mesh.update()
        offset = end
        for index, original in enumerate(list(mesh.materials)):
            mat = original.copy()
            mesh.materials[index] = mat
            nodes = mat.node_tree.nodes
            link = mat.node_tree.links.new
            bs = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
            port = bs.inputs["Base Color"]
            color = tuple(port.default_value)
            previous = port.links[0].from_socket if port.is_linked else None
            field = nodes.new("ShaderNodeAttribute")
            field.attribute_name = FIELD
            field.location = bs.location + Vector((-660, -460))
            multiply = nodes.new("ShaderNodeMixRGB")
            multiply.location = bs.location + Vector((-330, -390))
            multiply.label = FIELD
            multiply.blend_type = "MULTIPLY"
            multiply.use_clamp = True
            multiply.inputs[0].default_value = 1.
            if previous is None:
                multiply.inputs[1].default_value = color
            else:
                link(previous, multiply.inputs[1])
            link(field.outputs["Vector"], multiply.inputs[2])
            link(multiply.outputs[0], port)
    bpy.context.view_layer.update()
