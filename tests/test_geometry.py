# SPDX-License-Identifier: MIT
"""Blender integration tests using fresh in-memory meshes.

blender -b --factory-startup --disable-autoexec --offline-mode --python-exit-code 1 --python tests/test_geometry.py
"""

import json
import math
import sys
import unittest
from pathlib import Path

try:
    import bpy
except ModuleNotFoundError:
    bpy = None

if bpy is not None:
    import bmesh

    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents" / "skills" / "loopwright"
                           / "scripts" / "loopwright" / "blender"))
    from loom_geometry import boundary, construction, document, evaluation, repairs


SQUARE = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]
FACE = (0, 1, 2, 3)


def mesh(vertices=(), faces=(), edges=()):
    data = bpy.data.meshes.new("TestMesh")
    data.from_pydata(vertices, edges, faces)
    data.update()
    obj = bpy.data.objects.new("TestObject", data)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.update()
    return obj.name


@unittest.skipUnless(bpy, "Run this suite inside Blender")
class GeometryTests(unittest.TestCase):
    def setUp(self):
        self.reference = mesh(SQUARE, [FACE])
        self.low = mesh()

    def test_flipped_surface_keeps_unsigned_score(self):
        low = mesh(SQUARE, [FACE[::-1]])
        stats = evaluation.mesh_stats(low, self.reference, samples=128)
        self.assertEqual(stats["reversed_ratio"], 1)
        self.assertEqual(stats["shape_normal_consistency"], 1)
        self.assertEqual(stats["coverage_area"], 1)
        self.assertEqual(stats["winding_conflicts"], 0)
        patch = evaluation.shape_check(low, self.reference, center=(0.5, 0.5, 0), radius=1, samples=128)
        self.assertEqual(patch["reversed_ratio"], 1)
        self.assertEqual(patch["normal_consistency"], 1)

    def test_conflicts_count_shared_edges_only(self):
        verts = SQUARE + [(2, 0, 0), (2, 1, 0)]
        other = (1, 4, 5, 2)
        for face, expected in [(other, 0), (other[::-1], 1)]:
            stats = evaluation.mesh_stats(mesh(verts, [FACE, face]))
            self.assertEqual(stats["winding_conflicts"], expected)
            self.assertEqual(stats["boundary_edges"], 6)

    def test_empty_mesh_and_distant_samples_are_not_orientation_evidence(self):
        far = mesh([(x, y, z + 10) for x, y, z in SQUARE], [FACE])
        for low in (self.low, far):
            stats = evaluation.mesh_stats(low, self.reference, samples=64)
            self.assertIsNone(stats["reversed_ratio"])
            self.assertEqual(stats["coverage_area"], 0)
            json.dumps(stats, allow_nan=False)

    def test_stray_geometry_and_zero_area_import(self):
        low = mesh([(0, 0, 0)] * 4 + [(2, 2, 2), (3, 3, 3), (4, 4, 4)], [FACE], [(4, 5)])
        stats = evaluation.mesh_stats(low, self.reference)
        self.assertEqual(stats["degenerate_faces"], 1)
        self.assertEqual(stats["wire_edges"], 1)
        self.assertEqual(stats["loose_verts"], 1)
        self.assertEqual(stats["coverage_area"], 0)

    def test_failed_edits_leave_no_vertices(self):
        invalid = [
            [SQUARE[0]] * 4,
            [SQUARE[0], SQUARE[1], SQUARE[3], (0.7, 1, 0)],
            [(0, 0, 0), (0.5, 0, 0), (1, 0, 0), (1, 0, 1)],
        ]
        for corners in invalid:
            with self.subTest(corners=corners), self.assertRaises(ValueError):
                construction.add_quad(self.low, self.reference, corners)
            self.assertEqual(evaluation.mesh_stats(self.low)["verts"], 0)
        construction.add_quad(self.low, self.reference, SQUARE)
        with self.assertRaises(ValueError):
            construction.add_quad(self.low, self.reference, SQUARE)
        with self.assertRaises(ValueError):
            construction.add_quad(self.low, self.reference, [(x, y, 1) for x, y, _ in SQUARE])
        with self.assertRaises(ValueError):
            repairs.move_vertex(self.low, self.reference, near=SQUARE[0], to=SQUARE[1])
        self.assertEqual(evaluation.mesh_stats(self.low)["degenerate_faces"], 0)
        with self.assertRaises(ValueError):
            document.import_retopo("unknown.unsupported_format", self.low)
        self.assertEqual(evaluation.mesh_stats(self.low)["quads"], 1)

    def test_retracing_loop_rejected_before_commit(self):
        for points in [SQUARE[:2], [(0, 0, 0), (0.5, 0, 0), (1, 0, 0)], SQUARE[:3] + [SQUARE[1]]]:
            with self.subTest(points=points), self.assertRaises(ValueError):
                construction.add_loop(self.low, self.reference, n=8, points=points)
        self.assertEqual(evaluation.mesh_stats(self.low)["verts"], 0)
        result = construction.add_loop(self.low, self.reference, n=8, points=SQUARE + [SQUARE[0]])
        self.assertEqual(result["verts"], 8)
        self.assertTrue(result["open_chains"][0]["closed"])

    def test_relax_requires_a_complete_region(self):
        for kwargs in ({"center": SQUARE[0]}, {"radius": 1}, {"center": SQUARE[0], "radius": 0},
                       {"factor": -1}, {"iterations": 0}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                repairs.relax(self.low, self.reference, **kwargs)

    def test_long_chain_summary_uses_a_middle_segment(self):
        n = 4000
        with document.edit_mesh(self.low) as bm:
            pts = [(math.cos(i * math.tau / n), math.sin(i * math.tau / n), 0) for i in range(n)]
            boundary.add_path(bm, pts, True)
        chain, = boundary.chains(self.low)
        self.assertEqual(chain["n_verts"], n)
        self.assertAlmostEqual(chain["length"], math.tau, places=3)
        self.assertAlmostEqual(chain["ref"][0], -1, places=3)

    def test_sphere_build_review_and_undo(self):
        sphere = mesh()
        with document.edit_mesh(sphere) as bm:
            bmesh.ops.create_icosphere(bm, subdivisions=4, radius=1)
        bpy.context.view_layer.update()
        for z in (-0.7, 0.7):
            construction.add_contour(self.low, sphere, (0, 0, z), (0, 0, 1), 16)
        construction.bridge_chains(self.low, sphere, (0, 0, -0.7), (0, 0, 0.7), cuts=6)
        document.checkpoint(self.low, "band")
        for z in (-1, 1):
            construction.fill_chain(self.low, sphere, (0, 0, z))
        repairs.relax(self.low, sphere, iterations=4)
        stats = evaluation.mesh_stats(self.low, sphere)
        self.assertEqual(stats["quads"], 144)
        for key in ("open_chains", "winding_conflicts", "reversed_ratio", "degenerate_faces"):
            self.assertEqual(stats[key], 0, key)
        self.assertGreater(stats["coverage_area"], 0.99)
        document.rollback(self.low, "band")
        self.assertEqual(evaluation.mesh_stats(self.low)["open_chains"], 2)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(GeometryTests)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Geometry regression")
