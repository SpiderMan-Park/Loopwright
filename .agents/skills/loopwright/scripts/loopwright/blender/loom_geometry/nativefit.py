# SPDX-License-Identifier: MIT
"""Add one reversible identity shape to a selected source mesh in Blender."""
from __future__ import annotations

import hashlib
import math
import re

import numpy as np
from mathutils.kdtree import KDTree

from .native_alignment import align, require
from .native_field import solve

KEY = "Loopwright_NativeFit"
_HEAD = re.compile(r"(?:^|[^a-z])(head|face|facial)(?:[^a-z]|$)|头部|头模|脸部|面部", re.I)
_AUX = re.compile(r"eyes?|iris|pupil|lash|brow|teeth|tooth|tongue|oral|mouthbag|gums?|hair|beard|"
                  r"helmet|headgear|眼球|眼睛|睫毛|牙|舌|口腔|头发|胡须", re.I)
_GUARD = re.compile(r"earrig|earjaw|neck|throat|teeth|eyelid|mouthbag|tongue|耳根|颈|齿|眼睑", re.I)


def _choose(objects, name, role, prefer_head):
    meshes = [o for o in objects if o.type == "MESH" and len(o.data.polygons)]
    if name:
        meshes = [o for o in meshes if o.name == name or (
            role == "target" and o.get("_lw_reference_name") == name)]
    else:
        meshes = [o for o in meshes if not _AUX.search(o.name)]
        heads = [o for o in meshes if _HEAD.search(o.name)]
        if prefer_head and len(heads) == 1:
            meshes = heads
    require(len(meshes) == 1, f"Choose exactly one mesh with options.{role}.")
    o = meshes[0]
    require(role != "source" or not _AUX.search(o.name), "Accessory meshes are protected.")
    return o


def _array(items, attr, size, dtype=np.float32):
    x = np.empty((len(items), size), dtype=dtype)
    items.foreach_get(attr, x.ravel())
    return x


def _triangles(mesh):
    mesh.calc_loop_triangles()
    return _array(mesh.loop_triangles, "vertices", 3, np.int32)


def _xyz(items):
    return _array(items, "co", 3).astype(np.float64)


def _world(o, points):
    m = np.asarray(o.matrix_world, dtype=float)
    require(abs(np.linalg.det(m[:3, :3])) > 1e-18, "Mesh transform is singular.")
    result = points @ m[:3, :3].T + m[:3, 3]
    require(np.isfinite(result).all(), "Mesh contains non-finite coordinates.")
    return result


def _weight_values(obj, name):
    group = obj.vertex_groups.get(name)
    require(group is not None, f"Unknown vertex group: {name}")
    return np.asarray([next((g.weight for g in v.groups if g.group == group.index), 0.0)
                       for v in obj.data.vertices])


def _positions(obj, *, editing=False):
    """Fit the relative shape mix in rest space, before armature and other modifiers."""
    keys = obj.data.shape_keys
    if keys is None:
        basis = _xyz(obj.data.vertices)
        return basis, basis
    require(keys.use_relative and not obj.show_only_shape_key,
            "Use relative shape keys with Show Only Shape Key disabled.")
    if editing:
        require(KEY not in keys.key_blocks, f"{KEY} already exists. Restart from the original source.")
    basis = _xyz(keys.reference_key.data)
    current = basis.copy()
    for key in keys.key_blocks:
        if key == keys.reference_key or key.mute or not key.value:
            continue
        delta = _xyz(key.data) - _xyz(key.relative_key.data)
        if key.vertex_group:
            delta *= _weight_values(obj, key.vertex_group)[:, None]
        current += key.value * delta
    return basis, current


def _fingerprint(obj, key_count):
    """Fingerprint original vertex order, connectivity, UVs, weights, keys and rig links."""
    m = obj.data
    h = hashlib.sha256()
    h.update(_array(m.vertices, "co", 3))
    h.update(_array(m.edges, "vertices", 2, np.int32))
    h.update(_array(m.loops, "vertex_index", 1, np.int32))
    h.update(_array(m.polygons, "loop_start", 1, np.int32))
    for layer in m.uv_layers:
        h.update(layer.name.encode())
        h.update(_array(layer.data, "uv", 2))
    h.update(repr([(g.index, g.name) for g in obj.vertex_groups]).encode())
    for v in m.vertices:
        h.update(repr([(g.group, g.weight) for g in v.groups]).encode())
    for mod in obj.modifiers:
        h.update(repr((mod.name, mod.type, getattr(mod, "object", None))).encode())
    if key_count:
        for k in list(m.shape_keys.key_blocks)[:key_count]:
            h.update(repr((k.name, k.value, k.mute, k.relative_key.name, k.vertex_group)).encode())
            h.update(_array(k.data, "co", 3))
    return h.hexdigest()


def _locks(obj, parts, points, group, width, face, opts):
    locked = np.zeros(len(points), dtype=bool)
    indices = opts.get("lock_vertices", [])
    require(isinstance(indices, list) and all(type(i) is int and 0 <= i < len(group) for i in indices),
            "lock_vertices must be an array of valid source vertex indices.")
    locked[group[indices]] = True
    groups = opts.get("lock_groups", [])
    require(isinstance(groups, list) and all(isinstance(name, str) for name in groups),
            "lock_groups must be an array of group names.")
    for name in groups:
        locked[group[_weight_values(obj, name) > 0]] = True
    if face:
        guarded = {g.index for g in obj.vertex_groups if _GUARD.search(g.name)}
        for v in obj.data.vertices:
            if any(g.group in guarded and g.weight > 0.15 for g in v.groups):
                locked[group[v.index]] = True
        # Separate eye and oral parts also protect close skin contacts.
        for other in parts:
            if other == obj or other.type != "MESH" or not _AUX.search(other.name):
                continue
            coords = _world(other, _xyz(other.data.vertices))
            if not len(coords):
                continue
            kd = KDTree(len(coords))
            for i, p in enumerate(coords):
                kd.insert(p, i)
            kd.balance()
            locked |= np.fromiter((kd.find(p)[2] < width * 0.018 for p in points), bool)
    return locked


def _options(job):
    opts = dict(job.get("options") or {})
    unknown = set(opts) - {"source", "target", "region", "alignment", "landmarks", "strength",
                           "iterations", "max_shift", "passes", "lock_groups", "lock_vertices"}
    require(not unknown, "Unknown native options: " + ", ".join(sorted(unknown)))
    for key in ("source", "target"):
        if key in opts:
            require(isinstance(opts[key], str) and opts[key].strip(), f"{key} must name a mesh.")
    if "landmarks" in opts:
        require(isinstance(opts["landmarks"], list) and opts["landmarks"], "Expected landmark pairs.")
    attempt = job.get("attempt", 1)
    require(type(attempt) is int and attempt >= 1, "attempt must be a positive integer.")
    strength, iterations, passes = ((0.85, 12, 1), (1.0, 8, 2), (0.9, 18, 4))[(attempt - 1) % 3]
    opts.setdefault("strength", strength)
    opts.setdefault("iterations", iterations)
    opts.setdefault("max_shift", 0.04)
    opts.setdefault("region", "auto")
    opts.setdefault("passes", passes)
    require(type(opts["passes"]) is int and 1 <= opts["passes"] <= 6,
            "passes must be an integer in [1,6].")
    require(opts["region"] in ("auto", "surface", "face"), "region must be auto, surface or face.")
    for name, upper in (("strength", 1.0), ("max_shift", 0.08)):
        val = opts[name]
        require(type(val) in (float, int) and math.isfinite(val) and 0 < val <= upper,
                f"{name} must be positive and at most {upper}.")
    require(type(opts["iterations"]) is int and 1 <= opts["iterations"] <= 80,
            "iterations must be an integer in [1,80].")
    return opts


def _commit(obj, basis, delta, group, metrics):
    mesh = obj.data
    count = len(mesh.shape_keys.key_blocks) if mesh.shape_keys else 0
    before = _fingerprint(obj, count)
    active = obj.active_shape_key_index
    created = []
    try:
        if not count:
            created.append(obj.shape_key_add(name="Basis", from_mix=False))
        key = obj.shape_key_add(name=KEY, from_mix=False)
        created.append(key)
        key.relative_key = mesh.shape_keys.reference_key
        local = delta @ np.linalg.inv(np.asarray(obj.matrix_world)[:3, :3]).T
        output = (basis + local[group]).astype(np.float32)
        require(np.isfinite(output).all(), "Non-finite shape key.")
        key.data.foreach_set("co", output.ravel())
        key.value = 1.0
        mesh.update()
        actual = _array(key.data, "co", 3)
        require(np.array_equal(actual, output), "Blender shape-key readback mismatch.")
        require(_fingerprint(obj, count) == before, "Original mesh, rig or shape data changed.")
        metrics.update(shape_key=key.name, preserved=True, source_fingerprint=before, existing_keys=count,
                       uv_layers=len(mesh.uv_layers), vertex_groups=len(obj.vertex_groups))
    except Exception:
        for key in reversed(created):
            obj.shape_key_remove(key)
        raise
    finally:
        obj.active_shape_key_index = active


def run(job, parts, targets):
    """Fit exactly one source. The caller owns loading, saving and review."""
    metrics, notes = {}, []
    try:
        opts = _options(job)
        parts, targets = list(parts), list(targets)
        selected = job.get("objects")
        sources = [p for p in parts if not selected or p.name in selected]
        src = _choose(sources, opts.get("source"), "source", opts["region"] != "surface")
        face = opts["region"] == "face" or (opts["region"] == "auto" and bool(_HEAD.search(src.name)))
        ref = _choose(targets, opts.get("target"), "target", face)
        require(src.mode == "OBJECT" and src.data.users == 1 and not src.data.library and not src.library,
                "Fit a single-user, editable source mesh in Object mode.")
        require(not any(t.type == "MESH" and src.data == t.data for t in targets),
                "Source and reference must be independent mesh data.")
        metrics.update(source=src.name, target=ref.name, vertices=len(src.data.vertices),
                       polygons=len(src.data.polygons), region="face" if face else "surface",
                       iterations=opts["iterations"], attribute_space="rest")
        basis, current = _positions(src, editing=True)
        # Map duplicate coordinates only in the solver. Never weld Blender vertices.
        _, first, group = np.unique(basis, axis=0, return_index=True, return_inverse=True)
        group = group.ravel()
        xyz = _world(src, current)
        points = xyz[first]
        require(np.allclose(xyz, points[group], atol=1e-8, rtol=1e-7),
                "Current shape mix separates originally coincident vertices.")
        metrics.update(unique_positions=len(points), split_vertices=len(group) - len(points))
        tri = group[_triangles(src.data)]
        reference = _world(ref, _positions(ref)[1])
        ref_tri = _triangles(ref.data)
        reference, unit, anchors, frame = align(points, reference, face, opts, metrics)
        locked = _locks(src, parts, points, group, unit, face, opts)
        splits = np.bincount(group, minlength=len(points)) > 1
        delta, score = solve(points, tri, reference, ref_tri, unit, frame, anchors, locked, opts, metrics, splits)
        notes.append("仅拟合静置表面。请另行检查动作、接触穿插及局部身份特征。")
        if job.get("focus"):
            notes.append("用户重点需结合复核图确认。精确保护区由锁定组和顶点索引指定。")
        if not metrics["moved_positions"]:
            require(metrics["residual_before"] <= 1e-6, "No meaningful displacement.")
            metrics.update(shape_key=None, preserved=True)
            notes.append("表面已对齐，未创建空形态键。")
        else:
            _commit(src, basis, delta, group, metrics)
        return dict(metrics=metrics, failures=[], score=score, notes=notes)
    except (ValueError, RuntimeError, TypeError, KeyError, IndexError, OverflowError, np.linalg.LinAlgError) as exc:
        return dict(metrics=metrics, failures=[str(exc)], score=0.0, notes=notes)
