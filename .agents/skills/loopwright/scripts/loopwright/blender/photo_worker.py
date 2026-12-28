# SPDX-License-Identifier: MIT
"""Render the original pixel grid directly through an orthographic Blender camera."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys

import bpy
from bpy_extras.object_utils import world_to_camera_view
import numpy as np

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import photo_surface


def _array(data, field, size, dtype):
    a = np.empty(len(data) * size, dtype)
    data.foreach_get(field, a)
    return a


def _scene(scene):
    """Track displayed positions, topology, normals, UVs, units and visibility across trials."""
    bpy.context.view_layer.update()
    if not .999999 <= scene.unit_settings.scale_length <= 1.000001:
        raise ValueError("Calibrate the scene in metres")
    graph = bpy.context.evaluated_depsgraph_get()
    stamp = hashlib.sha256()
    lights = {}
    count = 0
    for ob in sorted(bpy.context.view_layer.objects, key=lambda obj: obj.name):
        ev = ob.evaluated_get(graph)
        if ev.type == "LIGHT":
            light = ev.data
            lights[ob.name] = [ev.hide_render, list(map(list, ev.matrix_world)), light.type,
                               float(light.energy), list(light.color), getattr(light, "size", None)]
        if ev.type != "MESH":
            continue
        m = ev.data
        count += len(m.polygons)
        stamp.update(json.dumps([ob.name, ev.hide_render, ev.visible_camera, len(m.vertices),
                                 len(m.polygons), list(map(list, ev.matrix_world))]).encode())
        for data, field, n, dt in ((m.vertices, "co", 3, np.float32), (m.loops, "vertex_index", 1, np.int32),
                                   (m.polygons, "loop_total", 1, np.int32),
                                   (m.corner_normals, "vector", 3, np.float32)):
            a = _array(data, field, n, dt)
            if not np.isfinite(a).all():
                raise ValueError("Non-finite evaluated mesh data")
            stamp.update(a.tobytes())
        for layer in m.uv_layers:
            stamp.update(layer.name.encode())
            stamp.update(_array(layer.data, "uv", 2, np.float32).tobytes())
    if not count:
        raise ValueError("A photo study needs model geometry")
    view = scene.view_settings
    return dict(geometry_sha256=stamp.hexdigest(), faces=count, frame=scene.frame_current, lamps=lights,
                world=scene.world.name if scene.world else None, color=[view.view_transform, view.look,
                view.exposure, view.gamma], filter=[scene.cycles.pixel_filter_type, scene.cycles.filter_width])


def _externals():
    paths = set(bpy.utils.blend_paths(absolute=True, packed=False))
    fingerprints = []
    for info in paths:
        if not info:
            continue
        path = Path(info)
        if not path.is_file():
            raise ValueError("Pack missing or unsupported external dependencies first")
        h = hashlib.sha256()
        with path.open("rb") as data:
            for part in iter(lambda: data.read(1 << 20), b""):
                h.update(part)
        fingerprints.append(h.hexdigest())
    return sorted(fingerprints)


def _configure(scene):
    r = scene.render
    r.engine = "CYCLES"
    r.resolution_percentage = 100
    r.use_border = r.use_stamp = r.use_stamp_filename = False
    r.use_compositing = r.use_sequencer = r.use_multiview = False
    r.use_persistent_data = False
    r.pixel_aspect_x = r.pixel_aspect_y = 1.
    r.image_settings.file_format = 'PNG'
    r.image_settings.color_depth = '8'
    r.dither_intensity = 0
    r.use_file_extension = True
    scene.cycles.use_denoising = scene.cycles.use_adaptive_sampling = False
    scene.cycles.use_animated_seed = False
    if hasattr(scene.cycles, "time_limit"):
        scene.cycles.time_limit = 0.
    if hasattr(scene.cycles, "use_sample_subset"):
        scene.cycles.use_sample_subset = False
    enabled = [layer for layer in scene.view_layers if layer.use]
    if len(enabled) != 1 or enabled[0] != bpy.context.view_layer:
        raise ValueError("Enable exactly the active view layer to compare a calibrated scene")
    for layer in scene.view_layers:
        layer.samples = 0
        layer.cycles.use_denoising = False
    device = os.getenv("LOOPWRIGHT_DEVICE", "AUTO").upper()
    if device not in {"AUTO", "CPU"}:
        raise ValueError("LOOPWRIGHT_DEVICE must be AUTO or CPU")
    scene.cycles.device = "CPU"
    if device == "AUTO":
        pref = bpy.context.preferences.addons["cycles"].preferences
        for system in ("OPTIX", "CUDA", "HIP", "METAL", "ONEAPI"):
            try:
                pref.compute_device_type = system
                pref.get_devices()
                if any(d.type == system for d in pref.devices):
                    for d in pref.devices:
                        d.use = d.type == system
                    scene.cycles.device = "GPU"
                    break
            except (TypeError, ValueError, RuntimeError):
                continue
    if os.environ.get("LOOPWRIGHT_THREADS"):
        threads = int(os.environ["LOOPWRIGHT_THREADS"])
        if not 1 <= threads <= 1024:
            raise ValueError("Invalid LOOPWRIGHT_THREADS")
        r.threads_mode, r.threads = 'FIXED', threads


def _camera(scene, view):
    original = scene.objects.get(view["camera"])
    if original is None or original.type != "CAMERA":
        raise ValueError("Missing calibrated camera: " + view["camera"])
    source = original.evaluated_get(bpy.context.evaluated_depsgraph_get())
    if source.data.type != 'ORTHO' or abs(source.data.shift_x) + abs(source.data.shift_y) > 1.e-6:
        raise ValueError("Use an unshifted calibrated orthographic camera")
    m = source.matrix_world.copy()
    axes = np.asarray(m.to_3x3(), float)
    if not np.isfinite(axes).all() or np.linalg.det(axes) <= 1.e-12:
        raise ValueError("Invalid camera transform")
    axes /= np.linalg.norm(axes, axis=0)
    if not np.allclose(axes.T @ axes, np.eye(3), atol=1.e-6):
        raise ValueError("Invalid camera basis")
    proof = dict(location=list(m.translation), axes=(axes[:, :2].T * [[1], [-1]]).tolist(),
                 span=source.data.ortho_scale)
    if view["locked"] is not None and any(not np.allclose(view["locked"][k], value, atol=1.e-6, rtol=0.)
                                          for k, value in proof.items()):
        raise ValueError("Retained camera changed: " + original.name)
    x, y, w, h = view["window"]
    cx, cy = view["centre"]
    scale = max(w, h)
    camdata = bpy.data.cameras.new("Native crop")
    camdata.type = "ORTHO"
    camdata.clip_start = source.data.clip_start
    camdata.clip_end = source.data.clip_end
    camdata.ortho_scale = scale / view["pixels_per_m"]
    camdata.shift_x = (x + w*.5 - cx) / scale
    camdata.shift_y = (cy - y - h*.5) / scale
    cam = bpy.data.objects.new("Native crop", camdata)
    scene.collection.objects.link(cam)
    cam.matrix_world = m.normalized()
    scene.camera = cam
    scene.render.resolution_x, scene.render.resolution_y = w, h
    bpy.context.view_layer.update()
    # Check origin and both axes against Blender's actual camera projection, also for portrait windows.
    for dx, dy in ((0, 0), (w*.37, 0), (0, h*.37)):
        p = m.translation - m.col[2].xyz.normalized()
        p += (dx * m.col[0].xyz.normalized() - dy * m.col[1].xyz.normalized()) / view["pixels_per_m"]
        actual = world_to_camera_view(scene, cam, p)
        if max(abs(w*actual.x+x-cx-dx), abs(h*(1.-actual.y)+y-cy-dy)) > .015:
            raise ValueError("Native camera projection failed, verify centre and pixel scale")
    proof.update(scale=camdata.ortho_scale, shift=[camdata.shift_x, camdata.shift_y], size=[w, h])
    return cam, proof


def _shoot(scene, path, count, seed, matte=False):
    for layer in scene.view_layers:
        layer.samples = 0
    scene.cycles.samples = count
    scene.cycles.seed = seed
    scene.render.film_transparent = matte
    scene.render.image_settings.color_mode = "RGBA" if matte else "RGB"
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)
    if (scene.cycles.samples != count or scene.cycles.seed != seed or
            scene.render.use_compositing or scene.render.use_sequencer):
        raise ValueError("Render controls overridden during capture")


def _silhouette(scene, view, path, opts):
    original = {o: o.hide_render for o in scene.objects}
    try:
        if view["matte_objects"]:
            group = set(view["matte_objects"])
            visible = photo_surface.renderable().intersection(
                ob.name for ob in bpy.context.view_layer.objects if ob.type == "MESH")
            if group - visible:
                raise ValueError("Select visible scene meshes for matte_objects")
            for ob in scene.objects:
                if ob.type not in {"CAMERA", "LIGHT"} and ob.name not in group:
                    ob.hide_render = True
        _shoot(scene, path, opts["samples"], opts["seed"], True)
    finally:
        for ob, hidden in original.items():
            if ob.hide_render != hidden:
                ob.hide_render = hidden
        bpy.context.view_layer.update()


def worker(req, root):
    scene = bpy.context.scene
    deps = _externals()
    if req["mode"] == "dependencies":
        return dict(dependencies=deps)
    before = _scene(scene)
    objects = photo_surface.selected(req["objects"]) if req.get("objects") else None
    if req.get("gain"):
        gain = np.load(req["gain"], allow_pickle=False)
        photo_surface.install(objects, gain, req["max_gain"])
        if _scene(scene) != before:
            raise ValueError("Material edit affected scene geometry or lighting")
    if req["mode"] == "save":
        import portable
        images = portable.pack_images()
        bpy.context.preferences.filepaths.save_version = 0
        path = root / "look.blend"
        bpy.ops.wm.save_as_mainfile(filepath=str(path), relative_remap=False, compress=True)
        bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False)
        portable.verify_images(images)
        if _scene(bpy.context.scene) != before:
            raise ValueError("Packed appearance changed evaluated geometry or lighting on readback")
        return dict(scene=before, dependencies=deps, packed_count=images["count"])
    _configure(scene)
    original = scene.camera
    opts = req["options"]
    cameras = {}
    for view in req["views"]:
        name = view["camera"]
        i = view["index"]
        cam, proof = _camera(scene, view)
        cameras[name] = proof
        _shoot(scene, root / f"view-{i:02}.png", opts["samples"], opts["seed"])
        if req.get("capture") == i:
            mask = np.load(root / "mask.npy", allow_pickle=False)
            photo_surface.capture(cam, view, mask, objects, root / "rays.npz")
        if req["mode"] != "trial":
            if opts.get("repeat_samples"):
                _shoot(scene, root / f"repeat-{i:02}.png", opts["repeat_samples"], opts["seed"] + 1)
            if view["matte"]:
                _silhouette(scene, view, root / f"matte-{i:02}.png", opts)
        scene.camera = original
        data = cam.data
        bpy.data.objects.remove(cam, do_unlink=True)
        bpy.data.cameras.remove(data)
    if deps != _externals() or _scene(scene) != before:
        raise ValueError("Geometry, lighting or external inputs changed during capture")
    return dict(scene=before, dependencies=deps, cameras=cameras,
                blender=bpy.app.version_string, device=scene.cycles.device)


if __name__ == "__main__":
    job = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
    try:
        result = worker(json.loads(job.read_text(encoding="utf-8")), job.parent)
        (job.parent / "capture.json").write_text(json.dumps(result, allow_nan=False), encoding="utf-8")
    except (TypeError, KeyError, ValueError, OSError) as exc:
        (job.parent / "error.txt").write_text(str(exc), encoding="utf-8")
        raise
