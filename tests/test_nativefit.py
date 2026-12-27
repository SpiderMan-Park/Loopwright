# SPDX-License-Identifier: MIT
"""Run with Blender in background mode. Only procedural, in-memory assets are used."""
import json
import math
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

try:
    import bpy
except ModuleNotFoundError:
    bpy = None

if bpy is not None:
    import bmesh
    import numpy as np
    from mathutils import Matrix

    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents" / "skills" / "loopwright"
                           / "scripts" / "loopwright" / "blender"))
    from loom_geometry import nativefit
    from loom_geometry.native_bending import Bending


def make(name, vertices, faces):
    me = bpy.data.meshes.new(name)
    me.from_pydata(vertices, [], faces)
    me.update()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.update()
    return obj


def panel(name, bump=0.0, split=False):
    # One open patch with a duplicated central seam, as produced by many UV exporters.
    cuts = [(0, 6), (6, 12)] if split else [(0, 12)]
    vertices, faces = [], []
    for first, last in cuts:
        offset = len(vertices)
        width = last - first + 1
        for row in range(13):
            for col in range(first, last + 1):
                x, y = (col - 6) / 6, (row - 6) / 6
                vertices.append((x, y, bump * (1 - x*x) * (1 - y*y)))
                i = offset + row * width + col - first
                if row < 12 and col < last:
                    faces.append((i, i + 1, i + 1 + width, i + width))
    return make(name, vertices, faces)


def head(name, bump=0.0):
    obj = make(name, [], [])
    bm = bmesh.new()
    try:
        bmesh.ops.create_icosphere(bm, subdivisions=4, radius=1.0)
        for v in bm.verts:
            x, y, z = v.co
            if y < 0:
                nose = 0.2 * math.exp(-30 * x*x - 12 * z*z)
                cheek = bump * math.exp(-12 * (x - 0.35)**2 - 18 * (z + 0.1)**2)
                y -= nose + cheek
            v.co = (0.80 * x, y, 1.14 * z)
        bm.to_mesh(obj.data)
    finally:
        bm.free()
    obj.data.update()
    bpy.context.view_layer.update()
    return obj


def coordinates(vertices):
    return [tuple(v.co) for v in vertices]


def fit(source, target, **options):
    result = nativefit.run({"options": options, "objects": [source.name]}, [source], [target])
    json.dumps(result, allow_nan=False)
    return result


@unittest.skipUnless(bpy, "Blender integration suite")
class NativeFitTests(unittest.TestCase):
    def test_split_seam_open_border_weights_and_shape_mix(self):
        src, ref = panel("ClothPiece", split=True), panel("Goal", bump=0.06)
        obj = src.data
        uv = obj.uv_layers.new(name="Existing")
        for loop in obj.loops:
            uv.data[loop.index].uv = (loop.vertex_index / len(obj.vertices), loop.index % 2)
        lock = src.vertex_groups.new(name="Pins")
        lock.add([4 * 7 + 4], 1.0, "REPLACE")
        rig = bpy.data.objects.new("Rig", bpy.data.armatures.new("Rig"))
        bpy.context.scene.collection.objects.link(rig)
        mod = src.modifiers.new("Skin", "ARMATURE")
        mod.object = rig
        src.shape_key_add(name="Basis")
        original = src.shape_key_add(name="Previous")
        original.data[4 * 7 + 2].co.z = 0.01
        original.value = 0.25
        src.active_shape_key_index = 1
        src_coords = coordinates(obj.vertices)
        ref_coords = coordinates(ref.data.vertices)
        key_coords, uv_before = coordinates(original.data), [tuple(x.uv) for x in uv.data]
        faces = [tuple(f.vertices) for f in obj.polygons]
        result = fit(src, ref, lock_groups=["Pins"])
        self.assertFalse(result["failures"], result)
        self.assertGreater(result["metrics"]["improvement"], 0.20)
        self.assertEqual(result["metrics"]["split_vertices"], 13)
        self.assertEqual(result["metrics"]["boundary_vertices"], 48)
        self.assertEqual(result["metrics"]["boundary_shift"], 0)
        self.assertEqual(result["metrics"]["flipped_triangles"], 0)
        self.assertEqual(coordinates(obj.vertices), src_coords)
        self.assertEqual(coordinates(ref.data.vertices), ref_coords)
        self.assertEqual([tuple(f.vertices) for f in obj.polygons], faces)
        self.assertEqual([tuple(x.uv) for x in uv.data], uv_before)
        self.assertEqual(lock.weight(4 * 7 + 4), 1.0)
        self.assertEqual(mod.object, rig)
        self.assertEqual(original.value, 0.25)
        self.assertEqual(coordinates(original.data), key_coords)
        self.assertEqual(src.active_shape_key_index, 1)
        new = coordinates(obj.shape_keys.key_blocks[nativefit.KEY].data)
        self.assertEqual(new[4 * 7 + 4], src_coords[4 * 7 + 4])
        for i, (x, y, z) in enumerate(src_coords):
            if abs(x) == 1 or abs(y) == 1:
                self.assertEqual(new[i], src_coords[i])
        for row in range(13):
            self.assertEqual(new[7 * row + 6], new[91 + 7 * row])
        self.assertGreater(new[7 * 6 + 6][2], 0.02)
        self.assertTrue(fit(src, ref)["failures"], "A second run must not stack another identity key.")

    def test_landmarks_handle_world_scale_rotation_and_translation(self):
        src, ref = panel("Surface"), panel("Target", 0.04)
        src.matrix_world = Matrix.Translation((5, 3, 2)) @ Matrix.Rotation(0.24, 4, "X")
        ref.matrix_world = Matrix.Translation((-3, 1, 2)) @ Matrix.Rotation(0.85, 4, "Y") @ Matrix.Scale(8, 4)
        bpy.context.view_layer.update()
        before = ref.matrix_world.copy()
        pairs = [{"source": list(src.matrix_world @ src.data.vertices[i].co),
                  "target": list(ref.matrix_world @ ref.data.vertices[i].co)} for i in (0, 12, 156, 168)]
        result = fit(src, ref, landmarks=pairs, region="surface")
        self.assertFalse(result["failures"], result)
        self.assertLess(result["metrics"]["landmark_median_rel"], 1e-5)
        self.assertGreater(result["metrics"]["improvement"], 0.15)
        self.assertEqual(ref.matrix_world, before)

    def test_face_selection_keeps_accessories_separate(self):
        src, ref = head("Head"), head("Reference", 0.04)
        eyes, oral = panel("Eyes"), panel("Oral")
        eyes.location.z, oral.location.z = 10, -10
        bpy.context.view_layer.update()
        before = [coordinates(o.data.vertices) for o in (eyes, oral, ref)]
        result = nativefit.run({"attempt": 3}, [eyes, src, oral], [ref])
        self.assertFalse(result["failures"], result)
        self.assertEqual(result["metrics"]["region"], "face")
        self.assertGreaterEqual(result["metrics"]["passes"], 1)
        self.assertEqual(result["metrics"]["flipped_triangles"], 0)
        self.assertLessEqual(result["metrics"]["normal_jump_p95"], 0.08)
        self.assertLessEqual(result["metrics"]["normal_jump_max"], 0.24)
        self.assertEqual([coordinates(o.data.vertices) for o in (eyes, oral, ref)], before)
        self.assertTrue(all(o.data.shape_keys is None for o in (eyes, oral, ref)))

    def test_displacement_crosses_a_uv_cut_without_a_hinge(self):
        obj = panel("Patch")
        points = np.array(coordinates(obj.data.vertices))
        triangles = nativefit._triangles(obj.data)
        x, y = points[:, 0], points[:, 1]
        # Production locks every open boundary, including the two ends of the cut.
        free = (x < 0) & (x > -1) & (np.abs(y) < 1)
        seam = x == 0
        solver = Bending(points, triangles, free, 0.16, seam)
        raw = np.zeros_like(points)
        raw[:, 2] = np.maximum(-x, 0) * 0.15 * (1 - x*x) * (1 - y*y)
        result = solver.smooth(raw)
        np.testing.assert_array_equal(result[~free], 0)
        near = (x > -0.2) & free
        self.assertLess(np.max(np.abs(result[near, 2])), np.max(raw[near, 2]) * 0.02)
        middle = (x == -0.5) & free
        self.assertGreater(np.mean(result[middle, 2]), np.mean(raw[middle, 2]) * 0.60)

    def test_affine_surface_displacement_has_no_bending_cost(self):
        obj = panel("Patch")
        pts = np.asarray(coordinates(obj.data.vertices))
        free = np.ones(len(pts), dtype=bool)
        solver = Bending(pts, nativefit._triangles(obj.data), free, 0.04, pts[:, 0] == 0)
        affine = pts * 0.025 + (0.0, 0.0, 0.03)
        np.testing.assert_allclose(solver.apply(affine), affine, atol=1e-8)

    def test_unrelated_reference_and_invalid_landmarks_fail_without_writes(self):
        src, ref = panel("Source"), panel("Different")
        ref.location.z = 10
        bpy.context.view_layer.update()
        bad = [{"source": [i, 0, 0], "target": [i, 0, 0]} for i in range(3)]
        for opts in [{}, {"landmarks": bad}, {"lock_groups": ["Unknown"]}, {"max_shift": 1}]:
            with self.subTest(options=opts):
                self.assertTrue(fit(src, ref, **opts)["failures"])
                self.assertIsNone(src.data.shape_keys)

    def test_overlapping_sources_require_explicit_choice(self):
        a, b, ref = panel("RegionA"), panel("RegionB"), panel("Target", 0.03)
        self.assertTrue(nativefit.run({}, [a, b], [ref])["failures"])
        chosen = nativefit.run({"options": {"source": b.name, "target": ref.name}}, [a, b], [ref])
        self.assertFalse(chosen["failures"], chosen)
        self.assertIsNone(a.data.shape_keys)
        self.assertIsNotNone(b.data.shape_keys)

    def test_same_surface_does_not_add_an_empty_key(self):
        src, ref = panel("Base"), panel("Matched")
        result = fit(src, ref)
        self.assertFalse(result["failures"], result)
        self.assertEqual(result["metrics"]["moved_positions"], 0)
        self.assertIsNone(src.data.shape_keys)

    def test_active_reference_key_is_read_without_changing_target(self):
        src, ref = panel("Base"), panel("Reference")
        ref.shape_key_add(name="Basis")
        raised = ref.shape_key_add(name="Raised")
        for v in raised.data:
            v.co.z += 0.03
        raised.value = 0.7
        old = coordinates(raised.data)
        result = fit(src, ref, region="surface")
        self.assertFalse(result["failures"], result)
        self.assertGreater(result["metrics"]["moved_positions"], 0)
        self.assertEqual(coordinates(raised.data), old)
        self.assertAlmostEqual(raised.value, 0.7)

    def test_rejected_commit_restores_original_key_set(self):
        src, ref = panel("Original"), panel("Candidate", 0.02)
        with patch.object(nativefit, "_fingerprint", side_effect=["before", "changed"]):
            result = fit(src, ref)
        self.assertTrue(result["failures"])
        self.assertIsNone(src.data.shape_keys)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(NativeFitTests)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Native topology fitting regression")
