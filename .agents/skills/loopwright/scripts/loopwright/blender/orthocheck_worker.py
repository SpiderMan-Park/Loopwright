# SPDX-License-Identifier: MIT
"""Offline orthographic proof. All views render one frozen, evaluated mesh set."""
from pathlib import Path
import json
import math
import os
import sys

import bpy
import numpy as np
from mathutils import Matrix, Vector


def device(scene):
    choice = os.environ.get("LOOPWRIGHT_DEVICE", "AUTO").upper()
    if choice not in {"AUTO", "CPU"}:
        raise ValueError("LOOPWRIGHT_DEVICE must be AUTO or CPU")
    if os.environ.get("LOOPWRIGHT_THREADS"):
        threads = int(os.environ["LOOPWRIGHT_THREADS"])
        if not 1 <= threads <= 1024:
            raise ValueError("Invalid LOOPWRIGHT_THREADS")
        scene.render.threads_mode = "FIXED"
        scene.render.threads = threads
    scene.cycles.device = "CPU"
    scene.cycles.denoiser = "OPENIMAGEDENOISE"
    if choice == "AUTO":
        try:
            pref = bpy.context.preferences.addons["cycles"].preferences
            pref.compute_device_type = "OPTIX"
            pref.get_devices()
            if any(d.type == "OPTIX" for d in pref.devices):
                for d in pref.devices:
                    d.use = d.type == "OPTIX"
                scene.cycles.device = "GPU"
        except (RuntimeError, TypeError, ValueError, KeyError):
            scene.cycles.device = "CPU"


def snapshot(source, scene, include):
    # Isolate geometry and retain the source materials without changing the saved file.
    deps = bpy.context.evaluated_depsgraph_get()
    visible = {o.name:o for o in bpy.context.view_layer.objects if o.type == "MESH"}
    renderable = [key for key, obj in visible.items() if not obj.hide_render]
    names = include or renderable
    if not names or set(names) - visible.keys():
        raise ValueError("Require mesh names in the active view layer: " + ", ".join(sorted(set(names)-visible.keys())))
    points = []
    for key in names:
        obj = visible[key].evaluated_get(deps)
        data = bpy.data.meshes.new_from_object(obj, preserve_all_data_layers=True, depsgraph=deps)
        if not data.polygons:
            raise ValueError("No renderable polygons in " + key)
        copy = bpy.data.objects.new(key, data)
        scene.collection.objects.link(copy)
        copy.matrix_world = obj.matrix_world
        copy.color = obj.color
        # Evaluated materials belong to the source depsgraph and must never be linked into a new scene.
        for original, slot in zip(visible[key].material_slots, copy.material_slots):
            if original.link == "OBJECT":
                slot.material = original.material
        buf = np.empty(3*len(data.vertices), np.float32)
        data.vertices.foreach_get("co", buf)
        matrix = np.asarray(obj.matrix_world, float)
        points.append(buf.reshape(-1,3) @ matrix[:3,:3].T + matrix[:3,3])
    lights = 0
    for obj in bpy.context.view_layer.objects:
        if obj.type != "LIGHT" or obj.hide_render:
            continue
        light = obj.evaluated_get(deps)
        copy = bpy.data.objects.new(obj.name, obj.data)
        scene.collection.objects.link(copy)
        copy.matrix_world = light.matrix_world
        lights += 1
    scene.world = source.world
    scene.view_settings.view_transform = source.view_settings.view_transform
    for prop in ("look", "exposure", "gamma"):
        setattr(scene.view_settings, prop, getattr(source.view_settings, prop))
    return names, np.concatenate(points), lights, renderable


def studio(scene, center, width):
    for i, direction in enumerate(((-1.1,-1.8,1.5), (1.3,-.4,.9), (.25,1.6,1.2))):
        data = bpy.data.lights.new("Inspection area", "AREA")
        data.energy = (260, 120, 210)[i] * width**2
        data.shape, data.size = "DISK", 1.5 * width
        obj = bpy.data.objects.new(data.name, data)
        scene.collection.objects.link(obj)
        obj.location = Vector(center) + Vector(direction) * width
        obj.rotation_euler = (Vector(center) - obj.location).to_track_quat("-Z", "Y").to_euler()


def measure(cam, points, center, size, unit):
    # Project actual evaluated vertices with Blender's own camera matrix, including depth clipping.
    deps = bpy.context.evaluated_depsgraph_get()
    obj = cam.evaluated_get(deps)
    world = np.asarray(obj.matrix_world, float)
    proj = np.asarray(obj.calc_matrix_camera(deps, x=size, y=size), float) @ np.linalg.inv(world)
    ndc = points @ proj[:3,:3].T + proj[:3,3]
    lo, hi = ndc.min(axis=0), ndc.max(axis=0)
    half = size / 2.
    rect = [half*(1+lo[0]), half*(1-hi[1]), half*(1+hi[0]), half*(1-lo[1])]
    clipped = bool(np.max(np.abs(ndc)) >= 1 or min(rect[0], rect[1], size-rect[2], size-rect[3]) < 1.)
    if clipped:
        raise ValueError("Frame clips the model or has less than one pixel of margin. Increase --span-m or adjust --center-m.")
    span = float(obj.data.ortho_scale) * unit
    return dict(projection=obj.data.type, location_m=(world[:3,3]*unit).tolist(),
                camera_axis=world[:3,2].tolist(), look_axis=(-world[:3,2]).tolist(),
                right_axis=world[:3,0].tolist(), up_axis=world[:3,1].tolist(),
                span_m=span, pixels_per_m=float(half*np.linalg.norm(proj[0,:3])/unit),
                horizon_y_px=float(half*(1-proj[1] @ [*center, 1.])),
                ground_y_px=float(half*(1-proj[1] @ [center[0], center[1], 0., 1.])),
                projected_bounds_px=[float(v) for v in rect], clipped=clipped)


def main(job, folder):
    source = bpy.context.scene
    unit = float(source.unit_settings.scale_length)
    scene = bpy.data.scenes.new("Orthographic inspection")
    scene.frame_set(source.frame_current)
    names, points, lights, renderable = snapshot(source, scene, job["include"])
    if not np.isfinite(points).all() or not math.isfinite(unit) or unit <= 0:
        raise ValueError("Invalid coordinates or scene units")
    lo, hi = points.min(axis=0), points.max(axis=0)
    center = (lo+hi)/2 if job["center_m"] is None else np.asarray(job["center_m"])/unit
    extent = float(np.max(np.maximum(hi-center, center-lo)))
    span = 2*extent/.90 if job["span_m"] is None else job["span_m"]/unit
    size = job["size"]
    if not math.isfinite(span) or span <= 0 or extent > span*(.5 - 1./size):
        raise ValueError("Frame too small. Increase --span-m or adjust --center-m.")
    if not lights:
        studio(scene, (lo+hi)/2, float(np.max(hi-lo)))
    bpy.context.window.scene = scene
    settings = scene.render
    settings.engine = "CYCLES"
    settings.resolution_x = settings.resolution_y = size
    settings.resolution_percentage = 100
    settings.pixel_aspect_x = settings.pixel_aspect_y = 1
    settings.film_transparent = True
    settings.image_settings.file_format = "PNG"
    settings.image_settings.color_mode = "RGBA"
    settings.use_stamp_filename = False  # Blender otherwise embeds the absolute .blend path in PNG metadata.
    settings.use_compositing = settings.use_sequencer = False
    scene.cycles.samples = job["samples"]
    scene.cycles.use_denoising = True
    device(scene)
    side = -1 if job["side_view"] == "left" else 1
    directions = dict(front=(0,-1,0), side=(side,0,0), back=(0,1,0))
    cameras, views = {}, {}
    for name, axis in directions.items():
        camera = bpy.data.cameras.new("Ortho_" + name)
        camera.type, camera.ortho_scale = "ORTHO", span
        camera.clip_start, camera.clip_end = .01*span, 8*span
        cam = bpy.data.objects.new(camera.name, camera)
        scene.collection.objects.link(cam)
        up, back = Vector((0,0,1)), Vector(axis)
        cam.rotation_mode = "QUATERNION"
        cam.rotation_quaternion = Matrix((up.cross(back), up, back)).transposed().to_quaternion()
        cam.location = Vector(center) + back*(3*span)
        cameras[name] = cam
    bpy.context.view_layer.update()
    for name, cam in cameras.items():
        views[name] = measure(cam, points, center, size, unit)
    for name, cam in cameras.items():
        scene.camera = cam
        settings.filepath = str(folder / (name + ".png"))
        try:
            bpy.ops.render.render(write_still=True)
        except RuntimeError:
            if scene.cycles.device != "GPU":
                raise
            scene.cycles.device = "CPU"
            bpy.ops.render.render(write_still=True)
        views[name]["device"] = "OPTIX" if scene.cycles.device == "GPU" else "CPU"
    return dict(views=views, objects=names, renderable_meshes=renderable,
                center_m=(center*unit).tolist(), unit_scale=unit,
                bounds_m=[(lo*unit).tolist(), (hi*unit).tolist()], frame=source.frame_current,
                lighting="source" if lights else "studio", blender=bpy.app.version_string)


request = Path(sys.argv[sys.argv.index("--")+1])
try:
    result = main(json.loads(request.read_text(encoding="utf-8")), request.parent)
    (request.parent/"geometry.json").write_text(json.dumps(result, allow_nan=False), encoding="utf-8")
except ValueError as exc:
    (request.parent/"error.txt").write_text(str(exc), encoding="utf-8")
    raise
