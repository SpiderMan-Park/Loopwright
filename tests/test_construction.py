# SPDX-License-Identifier: MIT
"""Blender regression tests for ordered boundaries, patch construction and repairs."""

import sys
import unittest
from pathlib import Path

try:
    import bpy
except ModuleNotFoundError:
    bpy = None

if bpy is not None:
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents" / "skills" / "loopwright"
                           / "scripts" / "loopwright" / "blender"))
    from loom_geometry import boundary, construction, repairs


def mesh(points=(), faces=(), edges=()):
    data = bpy.data.meshes.new("Construction")
    data.from_pydata(points, edges, faces)
    data.update()
    obj = bpy.data.objects.new("Construction", data)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.update()
    return obj.name


def rectangle(x0, x1, y0=-1, y1=1):
    return [(x0, y0, 0), (x1, y0, 0), (x1, y1, 0), (x0, y1, 0)]


FACE = (0, 1, 2, 3)


@unittest.skipUnless(bpy, "Run in Blender")
class ConstructionTests(unittest.TestCase):
    def setUp(self):
        self.target = mesh(rectangle(-4, 4, -4, 4), [FACE])
        self.low = mesh()

    def test_branches_are_individually_addressable(self):
        low = mesh(rectangle(-1, 1) + [(2, 1, 0), (2, 2, 0), (3, 1, 0)], [FACE],
                   [(2, 4), (4, 5), (4, 6)])
        outlines = boundary.chains(low)
        self.assertEqual([p["kind"] for p in outlines], ["boundary", "wire", "wire", "wire"])
        self.assertEqual(boundary.chains(low, limit=2), outlines[:2])
        for path in outlines:
            self.assertEqual(boundary.chain_points(low, path["id"]),
                             boundary.chain_points(low, path["ref"]))

    def test_plane_cut_can_be_open(self):
        result = construction.add_contour(self.low, self.target, (0, 0, 0), (1, 0, 0), 5)
        self.assertFalse(result["contour_closed"])
        self.assertAlmostEqual(result["contour_length"], 8)
        self.assertEqual(result["added_verts"], 5)
        with self.assertRaises(ValueError):
            construction.add_contour(self.low, self.target, (5, 0, 0), (1, 0, 0), 5)
        self.assertEqual(len(boundary.chains(self.low)), 1)
        self.assertEqual(len(bpy.data.objects[self.target].data.vertices), 4)

    def test_ellipse_axis_and_rectangular_fill(self):
        construction.add_ring(self.low, self.target, 10, 2, center=(0, 0, 1),
                              radius2=1, axis=(0, 1, 0))
        outline = boundary.chain_points(self.low, 0)
        self.assertAlmostEqual(outline["points"][0][1], 2)
        result = construction.fill_chain(self.low, self.target, 0, span=2, offset=-1)
        self.assertEqual((result["patch"], result["added_faces"], result["verts"]), ("2x3", 6, 12))

    def test_bridge_reversed_open_rows(self):
        for x in (-1, 1):
            construction.add_loop(self.low, self.target, 4, closed=False,
                                  points=[(x, x, 0), (x, -x, 0)])
        result = construction.bridge_chains(self.low, self.target, 0, 1, cuts=1)
        self.assertEqual((result["added_faces"], result["verts"]), (6, 12))
        self.assertEqual(result["open_chains"][0]["n_verts"], 10)
        self.assertTrue(all(f.normal.z > 0.99 for f in bpy.data.objects[self.low].data.polygons))

    def test_shared_endpoint_does_not_make_a_triangle(self):
        low = mesh([(-1, 1, 0), (-1, 0, 0), (0, 0, 0), (1, 0, 0), (1, 1, 0)],
                   edges=[(0, 1), (1, 2), (2, 3), (3, 4)])
        result = construction.bridge_chains(low, self.target, 0, 0, [0, 2], [2, 4])
        self.assertEqual(result["skipped_degenerate"], 1)
        self.assertEqual((result["faces"], result["non_quads"]), (1, 0))

    def test_wraparound_extrusion_and_open_range_validation(self):
        construction.add_loop(self.low, self.target, 4, points=rectangle(-1, 1))
        result = construction.extrude_chain(self.low, self.target, 0, steps=2, distance=0.2,
                                            vrange=[3, 1])
        self.assertEqual((result["added_faces"], result["verts"]), (4, 10))
        wire = next(path for path in result["open_chains"] if path["kind"] == "wire")
        with self.assertRaises(ValueError):
            construction.extrude_chain(self.low, self.target, wire["ref"], vrange=[2, 0])
        self.assertEqual(boundary.chains(self.low), result["open_chains"])

    def test_strip_width_and_local_deletion(self):
        result = construction.add_strip(self.low, self.target, 3, 0.5, points=[(-1.5, 0, 0), (1.5, 0, 0)])
        self.assertEqual((result["added_faces"], result["verts"]), (3, 8))
        for x, y, z in boundary.chain_points(self.low, 0)["points"]:
            self.assertAlmostEqual(abs(y), 0.25)
        removed = repairs.delete_region(self.low, (0, 0, 0), 0.1)
        self.assertEqual((removed["deleted_faces"], len(removed["open_chains"])), (1, 2))

    def test_quad_snap_and_world_space_move(self):
        bpy.data.objects[self.low].location.x = 0.25
        bpy.context.view_layer.update()
        construction.add_quad(self.low, self.target, rectangle(0, 1))
        result = construction.add_quad(self.low, self.target, rectangle(1.01, 2), snap_dist=0.02)
        self.assertEqual((result["reused_verts"], result["verts"]), (2, 6))
        result = repairs.move_vertex(self.low, self.target, (2.05, 1, 0), (2, 1.5, 2))
        self.assertAlmostEqual(result["moved_from_dist"], 0.05, places=5)
        points = boundary.chain_points(self.low, 0)["points"]
        self.assertTrue(any(abs(y - 1.5) < 1e-5 and abs(z) < 1e-5 for x, y, z in points))

    def test_wire_merge_uses_mean_edge_length(self):
        low = mesh([(0, 0, 0), (1, 0, 0), (0, 0.01, 0), (1, 0.01, 0)], edges=[(0, 1), (2, 3)])
        result = repairs.merge_by_distance(low)
        self.assertAlmostEqual(result["dist"], 0.3)
        self.assertEqual(result["merged_verts"], 2)
        self.assertEqual(repairs.delete_region(low, (0, 0, 0), 0.1)["deleted_loose_verts"], 1)

    def test_relax_keeps_the_rim_fixed(self):
        low = mesh([(x, y, 0) if x or y else (0.2, 0.1, 0)
                    for y in (-1, 0, 1) for x in (-1, 0, 1)],
                   [(i, i + 1, i + 4, i + 3) for i in (0, 1, 3, 4)])
        rim = boundary.chain_points(low, 0)
        result = repairs.relax(low, self.target, iterations=1, center=(0, 0, 0), radius=0.5)
        self.assertEqual(result["relaxed_verts"], 1)
        self.assertEqual(boundary.chain_points(low, 0), rim)
        self.assertAlmostEqual(bpy.data.objects[low].data.vertices[4].co.x, 0.1, places=5)

    def test_symmetry_reuses_the_seam_and_reports_straddling_faces(self):
        points = rectangle(0.01, 1) + rectangle(-2, -1) + rectangle(-1, 1, 2, 3)
        low = mesh(points, [tuple(i + j for j in FACE) for i in (0, 4, 8)])
        result = repairs.symmetrize(low, self.target, threshold=0.02, plane=0)
        self.assertEqual((result["faces"], result["verts"]), (2, 6))
        self.assertEqual(result["replaced_faces_on_mirrored_side"], 1)
        self.assertEqual(result["lost_faces_straddling_plane"], 1)
        self.assertTrue(all(f.normal.z > 0.99 for f in bpy.data.objects[low].data.polygons))


@unittest.skipUnless(bpy, "Run in Blender")
class PatchSafetyTests(unittest.TestCase):
    def setUp(self):
        self.target = mesh(rectangle(-10, 10, -10, 10), [FACE])
        self.low = mesh()

    def snapshot(self):
        data = bpy.data.objects[self.low].data
        return ([tuple(v.co) for v in data.vertices], [tuple(e.vertices) for e in data.edges],
                [tuple(f.vertices) for f in data.polygons])

    def test_fill_cannot_close_a_strip_by_covering_its_front(self):
        construction.add_strip(self.low, self.target, 3, 1, points=[(0, 0, 0), (3, 0, 0)])
        before = self.snapshot()
        with self.assertRaises(ValueError):
            construction.fill_chain(self.low, self.target, 0)
        self.assertEqual(self.snapshot(), before)

    def test_quad_cannot_double_back_over_an_edge(self):
        before = self.snapshot()
        with self.assertRaises(ValueError):
            construction.add_quad(self.low, self.target,
                                  [(0, 0, 0), (1, 0, 0), (0.5, 0, 0), (0, 1, 0)])
        self.assertEqual(self.snapshot(), before)

    def test_move_cannot_touch_the_opposite_edge(self):
        construction.add_quad(self.low, self.target, rectangle(0, 1, 0, 1))
        before = self.snapshot()
        with self.assertRaises(ValueError):
            repairs.move_vertex(self.low, self.target, (1, 1, 0), (0.5, 0, 0))
        self.assertEqual(self.snapshot(), before)

    def test_automatic_seam_preserves_a_thin_strip(self):
        construction.add_quad(self.low, self.target, rectangle(0.005, 0.03, 0, 1))
        result = repairs.symmetrize(self.low, self.target, plane=0)
        self.assertEqual((result["faces"], result["verts"]), (2, 6))
        self.assertTrue(all(f.area > 0 for f in bpy.data.objects[self.low].data.polygons))

    def test_slightly_tilted_rim_welds_at_both_ends(self):
        construction.add_quad(self.low, self.target,
                              [(0.004, 0, 0), (0.03, 0, 0), (0.03, 1, 0), (0.006, 1, 0)])
        result = repairs.symmetrize(self.low, self.target, plane=0)
        self.assertEqual((result["faces"], result["verts"]), (2, 6))
        self.assertEqual(len(result["open_chains"]), 1)

    def test_overwide_seam_cannot_erase_the_kept_face(self):
        construction.add_quad(self.low, self.target, rectangle(0.005, 0.03, 0, 1))
        before = self.snapshot()
        with self.assertRaises(ValueError):
            repairs.symmetrize(self.low, self.target, plane=0, threshold=0.05)
        self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Construction regression")
