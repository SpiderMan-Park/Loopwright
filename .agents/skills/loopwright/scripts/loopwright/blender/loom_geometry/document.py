# SPDX-License-Identifier: MIT
"""World-space mesh transactions for a dedicated Blender worker."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Matrix

geometry_cache: dict[str, object] = {}
_snapshots: dict[tuple[str, str], bpy.types.Mesh] = {}


def object_mesh(name: str) -> bpy.types.Object:
    item = bpy.data.objects.get(name)
    if item is None or item.type != "MESH":
        raise ValueError(f"Expected a mesh named {name!r}")
    return item


def _release(data):
    if data.users == 0:
        bpy.data.meshes.remove(data)


def _replace(item, data):
    previous = item.data
    item.data = data
    geometry_cache.pop(item.name, None)
    _release(previous)


def _link(data, requested):
    item = bpy.data.objects.new(requested, data)
    bpy.context.scene.collection.objects.link(item)
    geometry_cache.pop(item.name, None)
    return item


def ensure_retopo(name="Retopo"):
    if bpy.data.objects.get(name) is None:
        return _link(bpy.data.meshes.new(name), name).name
    return object_mesh(name).name


@contextmanager
def read_mesh(obj: str):
    """Read an isolated world-space BMesh, including parent transforms."""
    item = object_mesh(obj)
    if item.mode != "OBJECT":
        raise ValueError("Switch to Object Mode to inspect or change this mesh")
    bpy.context.view_layer.update()
    mesh = bmesh.new(use_operators=True)
    try:
        mesh.from_mesh(item.data)
        mesh.transform(item.matrix_world)
        mesh.normal_update()
        for group in (mesh.verts, mesh.edges, mesh.faces):
            group.ensure_lookup_table()
        yield mesh
    finally:
        mesh.free()


@contextmanager
def edit_mesh(obj: str):
    """Publish a complete revision only after the caller and Blender both succeed."""
    owner = object_mesh(ensure_retopo(obj))
    if owner.data.shape_keys is not None:
        raise ValueError("Topology edits require a mesh without shape keys")
    with read_mesh(obj) as draft:
        back = owner.matrix_world.inverted()
        old_data = owner.data
        yield draft
        if owner.data != old_data:
            raise RuntimeError("Mesh changed during the transaction")
        draft.transform(back)
        draft.normal_update()
        candidate = old_data.copy()
        try:
            draft.to_mesh(candidate)
            candidate.update()
            if candidate.vertices:
                xyz = np.empty(len(candidate.vertices) * 3, dtype=np.float32)
                candidate.vertices.foreach_get("co", xyz)
                if not np.isfinite(xyz).all():
                    raise ValueError("Non-finite coordinates in mesh edit")
            _replace(owner, candidate)
        except BaseException:
            _release(candidate)
            raise


def geometry_state(obj):
    """Identify the live mesh, independent of OBJ reserialization and filesystem metadata."""
    owner = object_mesh(obj)
    bpy.context.view_layer.update()
    data = owner.data
    revision = hashlib.sha256(np.asarray(owner.matrix_world, dtype=np.float64).tobytes())
    channels = ((data.vertices, "co", np.float32, 3),
                (data.edges, "vertices", np.int32, 2),
                (data.polygons, "loop_total", np.int32, 1),
                (data.loops, "vertex_index", np.int32, 1))
    for elements, prop, dtype, width in channels:
        revision.update(len(elements).to_bytes(8, "little"))
        if elements:
            values = np.empty(len(elements) * width, dtype=dtype)
            elements.foreach_get(prop, values)
            revision.update(values)
    return dict(verts=len(data.vertices), faces=len(data.polygons), geometry=revision.hexdigest())


def bounds(obj: str) -> dict:
    owner = object_mesh(obj)
    bpy.context.view_layer.update()
    coords = np.empty(3 * len(owner.data.vertices), dtype=np.float32)
    if not coords.size:
        raise ValueError(f"Cannot frame empty object {obj!r}")
    owner.data.vertices.foreach_get("co", coords)
    transform = np.asarray(owner.matrix_world)
    world = coords.reshape((-1, 3)) @ transform[:3, :3].T + transform[:3, 3]
    low, high = world.min(axis=0), world.max(axis=0)
    return dict(min=low.tolist(), max=high.tolist(), center=((low + high) * .5).tolist(),
                diag=float(np.linalg.norm(high - low)))


def surface_area(obj: str) -> float:
    with read_mesh(obj) as world:
        return sum(map(bmesh.types.BMFace.calc_area, world.faces))


def list_objects():
    rows = []
    for item in bpy.context.scene.objects:
        counts = (None, None)
        if item.type == "MESH":
            counts = len(item.data.vertices), len(item.data.polygons)
        rows.append(dict(type=item.type, name=item.name, faces=counts[1], verts=counts[0]))
    return rows


def checkpoint(obj, tag):
    key = (obj, tag)
    copy = object_mesh(obj).data.copy()
    copy.use_fake_user = False
    previous = _snapshots.get(key)
    _snapshots[key] = copy
    if previous is not None:
        _release(previous)
    return ":".join(key)


def rollback(obj, tag):
    key = (obj, tag)
    if key not in _snapshots:
        raise KeyError(f"Unknown checkpoint {tag!r} for {obj!r}")
    _replace(object_mesh(obj), _snapshots[key].copy())
    return ":".join(key)


def list_checkpoints():
    return [":".join(parts) for parts in _snapshots]


def reset_scene():
    """Clear the worker without restarting Blender's event loop."""
    geometry_cache.clear()
    _snapshots.clear()
    bpy.data.batch_remove(ids=tuple(bpy.context.scene.objects))
    bpy.data.orphans_purge(do_local_ids=True, do_linked_ids=False, do_recursive=True)
    return "ok"


@contextmanager
def _selection():
    layer = bpy.context.view_layer
    layer.update()
    chosen = [item.name for item in bpy.context.selected_objects]
    active = layer.objects.active
    original = active.name if active else None
    try:
        for item in bpy.context.selected_objects:
            item.select_set(False)
        yield layer
    finally:
        layer.update()
        for item in bpy.context.selected_objects:
            item.select_set(False)
        for key in chosen:
            if key in layer.objects:
                layer.objects[key].select_set(True)
        layer.objects.active = layer.objects.get(original) if original else None


def _load_data(path):
    """Flatten the imported meshes into one temporary world-space data block."""
    source = Path(path).resolve()
    loaders = {
        ".fbx": bpy.ops.import_scene.fbx, ".gltf": bpy.ops.import_scene.gltf,
        ".glb": bpy.ops.import_scene.gltf, ".obj": bpy.ops.wm.obj_import,
        ".ply": bpy.ops.wm.ply_import, ".stl": bpy.ops.wm.stl_import,
    }
    load = loaders.get(source.suffix.lower())
    if load is None or not source.is_file():
        raise ValueError(f"Missing or unsupported mesh file {source.name!r}")
    before = {o.as_pointer() for o in bpy.data.objects}
    allocated = {data.as_pointer() for data in bpy.data.meshes}
    with _selection() as layer:
        try:
            if "FINISHED" not in load(filepath=str(source)):
                raise ValueError(f"Cannot import {source.name}")
            layer.update()
            shapes = [o for o in bpy.data.objects if o.as_pointer() not in before and o.type == "MESH"]
            if not shapes:
                raise ValueError("The file contains no mesh objects")
            # Bake parent transforms before discarding imported scene helpers.
            for item in shapes:
                transform = item.matrix_world.copy()
                item.parent = None
                item.matrix_world = Matrix.Identity(4)
                if item.data.users > 1:
                    item.data = item.data.copy()
                item.data.transform(transform, shape_keys=True)
                if transform.is_negative:
                    item.data.flip_normals()
                item.select_set(True)
            first = shapes[0]
            if len(shapes) > 1:
                layer.objects.active = first
                with bpy.context.temp_override(active_object=first, selected_editable_objects=shapes,
                                               selected_objects=shapes):
                    if "FINISHED" not in bpy.ops.object.join():
                        raise ValueError("Imported objects could not be combined")
            if not first.data.vertices:
                raise ValueError("The imported mesh has no vertices")
            assembled = first.data.copy()
            allocated.add(assembled.as_pointer())
            return assembled
        finally:
            discarded = [o for o in bpy.data.objects if o.as_pointer() not in before]
            # Joining objects can detach additional meshes before cleanup.
            if discarded:
                bpy.data.batch_remove(ids=discarded)
            for mesh in tuple(bpy.data.meshes):
                if mesh.as_pointer() not in allocated:
                    _release(mesh)


def import_mesh(path, name="HighPoly"):
    return _link(_load_data(path), name).name


def import_retopo(path, name="Retopo"):
    existing = object_mesh(name) if name in bpy.data.objects else None
    data = _load_data(path)
    if existing is None:
        existing = _link(data, name)
    else:
        existing.parent = None
        existing.matrix_world = Matrix.Identity(4)
        _replace(existing, data)
    return dict(object=existing.name, faces=len(data.polygons), verts=len(data.vertices))


def export_mesh(obj, path):
    """Write one object, restoring selection even if a format operator fails."""
    target = Path(path).resolve()
    writers = {
        ".obj": (bpy.ops.wm.obj_export, dict(export_selected_objects=True, export_materials=False)),
        ".glb": (bpy.ops.export_scene.gltf, dict(use_selection=True, export_format="GLB")),
        ".gltf": (bpy.ops.export_scene.gltf, dict(use_selection=True, export_format="GLTF_SEPARATE")),
        ".fbx": (bpy.ops.export_scene.fbx, dict(use_selection=True)),
    }
    if target.suffix.lower() not in writers:
        raise ValueError(f"Unknown export format {target.suffix}")
    write, options = writers[target.suffix.lower()]
    item = object_mesh(obj)
    with _selection() as layer:
        item.select_set(True)
        layer.objects.active = item
        if "FINISHED" not in write(filepath=str(target), **options):
            raise RuntimeError(f"Could not export {target.name}")
    return str(path)
