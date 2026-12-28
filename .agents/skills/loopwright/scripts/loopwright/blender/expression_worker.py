# SPDX-License-Identifier: MIT
"""Copy only selected coordinates into the neutral scene, then verify the saved file."""
import hashlib
import json
from pathlib import Path
import sys

import bpy
import numpy as np
from mathutils.bvhtree import BVHTree

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from portable import pack_images, verify_images
from surface_worker import examine


def _open(path, ui):
    bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=ui, use_scripts=False)
    if Path(bpy.data.filepath).resolve() != Path(path):
        raise ValueError("Cannot open the requested BLEND")
    bpy.context.view_layer.update()


def _array(items, key, dims, dtype=np.int32):
    result = np.empty((len(items), dims), dtype=dtype)
    if len(result):
        items.foreach_get(key, result.ravel())
    return result


def _coordinates(mesh):
    points = _array(mesh.vertices, "co", 3, np.float32)
    if not np.isfinite(points).all():
        raise ValueError("Non-finite vertices on " + mesh.name)
    return points


def _topology(mesh):
    h = hashlib.sha256()
    h.update(np.array([len(mesh.vertices), len(mesh.edges), len(mesh.polygons)], dtype=np.int64).tobytes())
    h.update(_array(mesh.polygons, "loop_total", 1).tobytes())
    h.update(_array(mesh.loops, "vertex_index", 1).tobytes())
    # Include loose edges without relying on internal edge enumeration.
    edges = np.sort(_array(mesh.edges, "vertices", 2), axis=1)
    h.update(edges[np.lexsort((edges[:, 1], edges[:, 0]))].tobytes())
    return h.hexdigest()


def _inventory():
    """Check the neutral mesh data, including unselected objects, after serialization."""
    result = {}
    for obj in bpy.context.scene.objects:
        if obj.type != "MESH":
            continue
        mesh = obj.data
        h = hashlib.sha256(_coordinates(mesh).tobytes())
        h.update(_array(mesh.polygons, "material_index", 1).tobytes())
        h.update(str([slot.name for slot in obj.material_slots]).encode())
        for layer in mesh.uv_layers:
            h.update(layer.name.encode())
            h.update(_array(layer.data, "uv", 2, np.float32).tobytes())
        result[obj.name] = (_topology(mesh), h.hexdigest())
    return result


def _snapshot(names):
    result = {}
    for name in names:
        obj = bpy.context.view_layer.objects.get(name)
        if not obj or obj.type != "MESH" or not obj.data.polygons:
            raise ValueError("Select an existing polygon mesh in the active view layer: " + name)
        mesh = obj.data
        if (obj.library or mesh.library or obj.override_library or mesh.override_library
                or mesh.users != 1 or obj.modifiers or mesh.shape_keys or mesh.animation_data
                or obj.mode != "OBJECT"):
            raise ValueError("Require a local single-user static mesh without shape keys or modifiers: " + name)
        node = obj
        while node:
            if node.animation_data or node.constraints or node.parent_type != "OBJECT":
                raise ValueError("Use static object transforms without constraints or animation: " + name)
            node = node.parent
        matrix = np.array(obj.matrix_world, dtype=float)
        if not np.isfinite(matrix).all() or np.linalg.matrix_rank(matrix[:3, :3]) < 3:
            raise ValueError("Singular or non-finite transform: " + name)
        result[name] = dict(points=_coordinates(mesh), matrix=matrix, topology=_topology(mesh))
    return result


def _check_motion(obj, source, pose, unit):
    if source["topology"] != pose["topology"]:
        raise ValueError("Vertex count, edges or indexed polygons differ on " + obj.name)
    if not np.array_equal(source["matrix"], pose["matrix"]):
        raise ValueError("World transforms differ on " + obj.name)
    linear = source["matrix"][:3, :3] * unit
    start = source["points"].astype(float) @ linear.T
    shift = (pose["points"].astype(float) - source["points"]) @ linear.T
    distances = np.linalg.norm(shift, axis=1)
    if not np.any(distances > 0):
        raise ValueError("No change in the posed mesh: " + obj.name)

    # The signed projected area of a linearly interpolated triangle is quadratic.
    # Check its minimum on [0,1] to catch folds even between the readback samples.
    mesh = obj.data
    mesh.calc_loop_triangles()
    tri = _array(mesh.loop_triangles, "vertices", 3)
    i, j, k = tri.T
    u, v = start[j] - start[i], start[k] - start[i]
    du, dv = shift[j] - shift[i], shift[k] - shift[i]
    normal = np.cross(u, v)

    def project(x):
        return np.einsum("ij,ij->i", x, normal)

    a = project(np.cross(du, dv))
    b = project(np.cross(du, v) + np.cross(u, dv))
    c = project(normal)
    t = np.clip(np.divide(-b, 2*a, out=np.ones_like(a), where=a > 0), 0, 1)
    minimum = np.minimum(c, (a*t + b)*t + c)
    if not len(c) or not np.isfinite(minimum).all() or np.any(minimum <= 1e-9*c):
        raise ValueError("Expression collapses or reverses a triangle on " + obj.name)
    return dict(vertices=len(start), moved=int(np.count_nonzero(distances)),
                peak_mm=float(distances.max()*1000), topology_sha256=source["topology"])


def _install(names, key, pose):
    master = None
    for name in names:
        obj = bpy.context.view_layer.objects[name]
        obj.shape_key_add(name="Basis", from_mix=False)
        block = obj.shape_key_add(name=key, from_mix=False)
        if block.name != key:
            raise ValueError("Shape key name changed while saving")
        block.data.foreach_set("co", pose[name]["points"].ravel())
        block.value = 0.
        obj.show_only_shape_key = False
        obj.active_shape_key_index = 1
        obj.data.update()
        if master is None:
            master = block
        else:
            driver = block.driver_add("value").driver
            driver.type = "AVERAGE"
            variable = driver.variables.new()
            variable.type = "SINGLE_PROP"
            target = variable.targets[0]
            target.id_type = "KEY"
            target.id = master.id_data
            target.data_path = master.path_from_id("value")
    bpy.context.view_layer.update()


def _readback(names, key, base, pose, unit):
    objects = [bpy.context.view_layer.objects[n] for n in names]
    blocks = [o.data.shape_keys.key_blocks[key] for o in objects]
    if any(k.value != 0. for k in blocks):
        raise ValueError("Saved expression must start in the neutral state")
    amounts = [0., .5, 1., 0.]
    checks = {}
    origin = base[names[0]]["matrix"][:3, 3]
    for value in amounts:
        blocks[0].value = value
        bpy.context.view_layer.update()
        if any(k.value != value for k in blocks):
            raise ValueError("A linked shape failed to follow the manual control")
        graph = bpy.context.evaluated_depsgraph_get()
        master_tree = None
        for obj in objects:
            view = obj.evaluated_get(graph)
            mesh, name = view.data, obj.name
            start = base[name]
            if (start["topology"] != _topology(mesh)
                    or not np.array_equal(start["matrix"], np.array(view.matrix_world))):
                raise ValueError("Changed topology or transform on " + name)
            coords = _coordinates(mesh)
            other = pose[name]["points"]
            expected = (1.-value)*start["points"].astype(float) + value*other.astype(float)
            if value == 0. and not np.array_equal(coords, start["points"]):
                raise ValueError("Failed to restore neutral coordinates on " + name)
            if not np.allclose(coords, expected, rtol=5e-7, atol=1e-8):
                raise ValueError("Unexpected evaluated shape on " + name)
            if name in checks.get(str(value), {}):
                continue
            surface = examine(obj, mesh, view.matrix_world, unit)
            if any(surface[k] for k in ("intersections", "zero_area_triangles",
                                        "near_zero_triangles", "folded_quads")):
                raise ValueError(f"Surface failed at {value} on {name}")
            if len(objects) > 1:
                # One tree per selected mesh at this value. Compare each follower
                # only with its control, in a shared frame near the geometry.
                matrix = start["matrix"]
                points = coords @ matrix[:3, :3].T + (matrix[:3, 3] - origin)
                tris = _array(mesh.loop_triangles, "vertices", 3)
                tree = BVHTree.FromPolygons(points.tolist(), tris.tolist(), all_triangles=True)
                if master_tree is None:
                    master_tree = tree
                else:
                    surface["control_contact_candidates"] = len(master_tree.overlap(tree))
            error = (coords - expected) @ start["matrix"][:3, :3].T
            surface["max_error_mm"] = float(np.linalg.norm(error, axis=1).max()*unit*1000)
            checks.setdefault(str(value), {})[name] = surface
    return amounts, checks


def main(job, path):
    names, key = job["include"], job["name"]
    # Opening neutral after taking plain arrays avoids appending any pose objects,
    # materials, drivers, constraints, cameras or screens.
    _open(job["pose"], False)
    pose = _snapshot(names)
    unit = bpy.context.scene.unit_settings.scale_length
    _open(job["neutral"], True)
    if not np.isfinite(unit) or unit <= 0. or unit != bpy.context.scene.unit_settings.scale_length:
        raise ValueError("Scene unit scales must match")
    base = _snapshot(names)
    original = _inventory()
    motion = {n: _check_motion(bpy.context.view_layer.objects[n], base[n], pose[n], unit) for n in names}
    _install(names, key, pose)
    manifest = pack_images()
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(path), compress=True, check_existing=False, relative_remap=False)
    _open(path, True)
    verify_images(manifest)
    if _inventory() != original:
        raise ValueError("Neutral mesh, UV or material assignments changed")
    amounts, checks = _readback(names, key, base, pose, unit)
    return dict(objects=names, control=names[0], shape_key=key, default_value=0., unit_scale=unit,
                amounts=amounts, motion=motion, checks=checks, packed=manifest,
                neutral_meshes=len(original), blender=bpy.app.version_string)


if __name__ == "__main__":
    path = Path(sys.argv[sys.argv.index("--")+1])
    try:
        result = main(json.loads(path.read_text(encoding="utf-8")), path.parent/"bundle"/"model.blend")
        (path.parent/"checks.json").write_text(json.dumps(result, allow_nan=False), encoding="utf-8")
    except (ValueError, RuntimeError) as exc:
        (path.parent/"error.txt").write_text(str(exc), encoding="utf-8")
        raise
