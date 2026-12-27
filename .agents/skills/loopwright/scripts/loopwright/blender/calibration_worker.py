# SPDX-License-Identifier: MIT
"""Create named Blender orthographic cameras. Never render or modify geometry."""
import json
from pathlib import Path
import sys

import bpy
from mathutils import Matrix
import numpy as np


def add_cameras(job):
    scene = bpy.context.scene
    if not bpy.data.filepath or not .999999 <= scene.unit_settings.scale_length <= 1.000001:
        raise ValueError("Open a BLEND with one world unit per metre")
    for key in job["objects"]:
        mesh = scene.objects.get(key)
        if not mesh or mesh.type != 'MESH':
            raise ValueError("Missing mesh " + key)
    if any(name in bpy.data.objects for name in job["views"]):
        raise ValueError("Camera name already in use. Choose a new name to keep existing objects.")
    span = job["span_m"]
    for name, camera in job["views"].items():
        data = bpy.data.cameras.new(name)
        data.type = 'ORTHO'
        data.ortho_scale = span
        data.clip_start = .001
        data.clip_end = max(100., span * 20.,
                            4 * np.linalg.norm(np.subtract(camera["location"], camera["target_m"])))
        obj = bpy.data.objects.new(name, data)
        scene.collection.objects.link(obj)
        obj.rotation_mode = 'QUATERNION'
        obj.matrix_world = Matrix.Translation(camera["location"]) @ Matrix(camera["rotation"]).to_4x4()
        obj["Source SHA256"] = camera["source_sha256"]
        obj["Role"] = camera["role"]
        if obj.name != name:
            raise ValueError("Blender normalized the camera name: " + name)
    bpy.context.view_layer.update()
    for name, camera in job["views"].items():
        obj = scene.objects[name]
        matrix = np.asarray(obj.matrix_world, dtype=float)
        rotation = matrix[:3, :3]
        if (not np.isfinite(matrix).all() or np.linalg.det(rotation) <= 0
                or not np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-6)
                or not np.isclose(obj.data.ortho_scale, span, rtol=1e-6, atol=0)):
            raise ValueError("Invalid camera matrix or span: " + name)
        xyz = np.array([a["xyz"] for a in camera["anchors"]])
        xy = np.array([a["xy"] for a in camera["anchors"]])
        local = (xyz - matrix[:3, 3]) @ rotation
        # Independent check after Blender's float conversion. Its optical axis is -Z.
        projected = local[:, :2] * [1., -1.] * camera["pixels_per_m"] + camera["centre"]
        error = np.linalg.norm(projected - xy, axis=1)
        if not np.allclose(error, camera["residual_px"], atol=.02, rtol=1e-6):
            raise ValueError("Reprojection changed inside Blender: " + name)
        depth = np.delete(-local[:, 2], camera["excluded"])
        if np.any(depth <= obj.data.clip_start) or np.any(depth >= obj.data.clip_end):
            raise ValueError("Camera clips calibration anchors: " + name)
    output = Path(job["output"])
    if output.exists() or output == Path(bpy.data.filepath):
        raise ValueError("Refusing to overwrite BLEND")
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(output), copy=True, check_existing=False,
                                compress=True, relative_remap=True)


if __name__ == '__main__':
    request = Path(sys.argv[sys.argv.index('--') + 1])
    add_cameras(json.loads(request.read_text(encoding='utf-8')))
