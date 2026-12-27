# SPDX-License-Identifier: MIT
"""Regression checks for surface queries. Run inside Blender with --factory-startup."""
import json
import math
import sys
import unittest
from pathlib import Path

try:
    import bpy
except ModuleNotFoundError:
    bpy = None

if bpy:
    import numpy as np

    sys.dont_write_bytecode = True
    scripts = Path(__file__).resolve().parents[1] / ".agents" / "skills" / "loopwright" / "scripts"
    sys.path.insert(0, str(scripts / "loopwright" / "blender"))
    from loom_geometry import evaluation, projection


QUAD = (0, 1, 2, 3)


def panel(x=0, z=0):
    return [(x + dx, dy, z) for dx, dy in [(-.5, -.5), (.5, -.5), (.5, .5), (-.5, .5)]]


@unittest.skipUnless(bpy, "Run inside Blender")
class SurfaceTests(unittest.TestCase):
    def mesh(self, vertices, faces=(QUAD,)):
        data = bpy.data.meshes.new("Probe")
        data.from_pydata(vertices, [], faces)
        data.update()
        obj = bpy.data.objects.new("Probe", data)
        bpy.context.scene.collection.objects.link(obj)
        bpy.context.view_layer.update()
        self.addCleanup(bpy.data.meshes.remove, data, do_unlink=True)
        self.addCleanup(bpy.data.objects.remove, obj, do_unlink=True)
        self.addCleanup(projection.geometry_cache.pop, obj.name, None)
        return obj.name

    def test_area_strata_preserve_winding_and_skip_zero_area(self):
        triangles = [[(0, 0, 0), (1, 0, 0), (0, 1, 0)],
                     [(0, 0, 1), (0, 3, 1), (3, 0, 1)],
                     [(0, 0, 0)] * 3]
        points, normals = projection.sample_triangles(triangles, 1000, np.random.default_rng(8))
        self.assertEqual(np.count_nonzero(normals[:, 2] > 0), 100)
        self.assertEqual(np.count_nonzero(normals[:, 2] < 0), 900)
        self.assertTrue(np.all(points[:, :2] >= 0))
        self.assertTrue(np.all(points[:, :2].sum(axis=1) <= 1 + 2 * points[:, 2]))
        np.testing.assert_array_equal(
            points, projection.sample_triangles(triangles, 1000, np.random.default_rng(8))[0])

    def test_ray_priority_and_distance_limit(self):
        wall = [(.1, -.5, -.5), (.1, .5, -.5), (.1, .5, .5), (.1, -.5, .5)]
        source = self.mesh(panel(z=1) + panel(z=-2) + wall, [QUAD, (4, 5, 6, 7), (8, 9, 10, 11)])
        surface = projection.projector(source)
        point = (0, 0, 0)
        self.assertAlmostEqual(surface.nearest(point)[2], .1)
        self.assertAlmostEqual(surface.along(point, (0, 0, -3), 5)[0].z, 1)
        self.assertAlmostEqual(surface.along(point, (0, 0, 1), .5)[2], .1)

    def test_corner_normal_counts_each_polygon_once(self):
        vertices = panel(z=-.5) + panel(z=.5)
        name = self.mesh(vertices, [(4, 5, 6, 7), (1, 2, 6, 5), (2, 3, 7, 6)])
        normal = projection.projector(name).normal((.5, .5, .5), .1)
        np.testing.assert_allclose(normal[:], np.full(3, 1 / math.sqrt(3)), atol=1e-6)

    def test_transform_changes_invalidate_the_projection(self):
        name = self.mesh(panel())
        before = projection.projector(name)
        obj = bpy.data.objects[name]
        obj.location.x = 7
        obj.scale = (2, 3, 1)
        bpy.context.view_layer.update()
        after = projection.projector(name)
        self.assertIsNot(after, before)
        self.assertIs(after, projection.projector(name))
        self.assertAlmostEqual(after.diag, math.sqrt(13))
        mirror = projection.symmetry_plane(name, "x")
        self.assertAlmostEqual(mirror["plane"], 7)
        self.assertLess(mirror["median_error_rel"], 1e-6)

    def test_separate_panels_expose_missing_area_and_half(self):
        source = self.mesh(panel(-3) + panel(3), [QUAD, (4, 5, 6, 7)])
        low = self.mesh(panel(3))
        stats = evaluation.mesh_stats(low, source, half="+X", samples=512)
        json.dumps(stats, allow_nan=False)
        self.assertEqual(stats["coverage"], .5)
        self.assertEqual(stats["coverage_area"], .5)
        self.assertEqual(stats["coverage_half"], 1)
        gap, = stats["uncovered_regions"]
        self.assertEqual(gap["share"], .5)
        self.assertLess(gap["bbox_max"][0], 0)
        self.assertLessEqual(len(stats["shape_local"]), 6)
        self.assertEqual(stats["shape_local"][0]["worse"], "missed")
        other = evaluation.mesh_stats(low, source, half="-X", samples=512, patches=0)
        self.assertEqual(other["coverage_half"], 0)
        self.assertEqual(other["shape_local"], [])
        local = evaluation.shape_check(low, source, center=(-3, 0, 0), radius=.3, samples=512)
        self.assertGreater(local["high_samples"], 0)
        self.assertEqual(local["retopo_samples"], 0)
        self.assertIsNone(local["reversed_ratio"])
        self.assertGreater(local["max_rel"], .5)

    def test_tiny_region_and_empty_space(self):
        target = self.mesh(panel())
        for z, count in [(0, 1), (3, 0)]:
            local = evaluation.shape_check(target, target, center=(.25, .125, z), radius=1e-6, samples=8)
            json.dumps(local, allow_nan=False)
            self.assertEqual(local["high_samples"], count)
            self.assertEqual(local["retopo_samples"], count)
            self.assertEqual(local["normal_consistency"], 1 if count else None)

    def test_scale_invariant_distances(self):
        for scale in (.01, 5):
            a, b = self.mesh(panel()), self.mesh(panel(z=.01))
            for name in (a, b):
                bpy.data.objects[name].scale = (scale,) * 3
            bpy.context.view_layer.update()
            stats = evaluation.mesh_stats(b, a, samples=128, patches=4)
            for key in ("shape_chamfer_rel", "shape_hausdorff95_rel", "surface_dev_mean_rel"):
                self.assertAlmostEqual(stats[key], .01 / math.sqrt(2), places=6)
            worst = stats["shape_local"][0]
            local = evaluation.shape_check(b, a, view=worst["view"], xy=worst["xy"], samples=128)
            self.assertAlmostEqual(local["hausdorff95_rel"], .01 / math.sqrt(2), places=6)
            self.assertLessEqual(len(local["worst"]), 5)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(SurfaceTests)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Surface measurements failed")
