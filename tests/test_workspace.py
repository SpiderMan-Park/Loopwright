# SPDX-License-Identifier: MIT
"""Exercise the worker contracts against a disposable Blender scene."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

try:
    import bpy
except ModuleNotFoundError:
    bpy = None

ROOT = Path(__file__).resolve().parents[1]
if bpy is not None:
    sys.path.insert(0, str(ROOT / ".agents/skills/loopwright/scripts/loopwright/blender"))
    from mesh_workspace import Workspace
    from loom_geometry import document, subdivision
    from command_catalog import REGISTRY


@unittest.skipUnless(bpy, "Run inside Blender")
class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve()
        (self.folder / "snapshots").mkdir()
        self.session = Workspace()
        self.routes = self.session.routes()
        self.empty = self.session.initialize(self.folder, ROOT / "examples/sphere_high.obj", None, 96)

    def ring(self):
        params = dict(n=12, radius=.15, view="front", xy=[.5, .5])
        return self.session.modify("add_ring", params, self.empty["geometry"])

    def test_workspace_limits_and_stale_edit(self):
        self.assertEqual(len(self.routes), 8)
        self.assertEqual(set(self.session.edits), {n for n, op in REGISTRY.items() if op.kind == "edit"})
        self.assertEqual(self.ring()["verts"], 12)
        live = self.session.state()
        with self.assertRaises(RuntimeError):
            self.ring()
        with self.assertRaises(ValueError):
            self.session.modify("relax", dict(obj=self.session.source), live["geometry"])
        with self.assertRaises(ValueError):
            self.session.inspect("add_quad", {})
        with self.assertRaises(ValueError):
            self.session.snapshot("arbitrary.obj")
        self.assertEqual(self.session.state(), live)
        self.assertEqual(self.session.reference()["topology"]["faces"], 5120)
        json.dumps(self.session.inspect("get_stats", {}), allow_nan=False)

    def test_rejected_edit_after_round_trip(self):
        self.ring()
        filename = ".pending-round-trip.obj"
        snapshot = Path(self.session.snapshot(filename))
        self.session.restore(snapshot.relative_to(self.folder))
        before = self.session.state()
        with self.assertRaises(ValueError):
            self.session.modify("fill_chain", dict(chain=999), before["geometry"])
        self.assertEqual(self.session.state(), before)
        with self.assertRaises(FileExistsError):
            self.session.snapshot(filename)
        self.assertTrue(snapshot.is_file())

    def test_transaction_keeps_shared_data_until_success(self):
        self.ring()
        obj = document.object_mesh(self.session.draft)
        other = obj.copy()
        bpy.context.scene.collection.objects.link(other)
        data = obj.data
        obj.location.x = 5
        obj.scale = (2, 3, 1)
        before = self.session.state()
        with self.assertRaises(ValueError):
            with document.edit_mesh(obj.name) as bm:
                bm.verts[0].co.x = float("nan")
        self.assertEqual(self.session.state(), before)
        self.assertEqual(obj.data, data)
        with document.edit_mesh(obj.name) as bm:
            bm.verts[0].co.x += 1
        self.assertNotEqual(obj.data, other.data)
        self.assertAlmostEqual(obj.data.vertices[0].co.x - other.data.vertices[0].co.x, .5, places=5)
        self.assertNotEqual(self.session.state()["geometry"], before["geometry"])

    def test_join_preserves_world_and_releases_transient_meshes(self):
        document.reset_scene()
        bpy.ops.mesh.primitive_plane_add(size=2, location=(-2, 0, 0))
        left = bpy.context.object
        right = left.copy()
        bpy.context.scene.collection.objects.link(right)
        right.location.x = 2
        right.select_set(True)
        path = self.folder / "two.glb"
        bpy.ops.export_scene.gltf(filepath=str(path), export_format="GLB", use_selection=True)
        document.reset_scene()
        for _ in range(5):
            result = document.import_retopo(str(path))
            info = document.bounds(result["object"])
            self.assertEqual(result["faces"], 4)
            self.assertAlmostEqual(info["min"][0], -3, places=4)
            self.assertAlmostEqual(info["max"][0], 3, places=4)
            self.assertEqual([m.name for m in bpy.data.meshes if not m.users], [])

    def test_irregular_topology_is_left_for_a_different_solver(self):
        with document.read_mesh(self.session.source) as sphere:
            original = len(sphere.faces)
            self.assertIsNone(subdivision.collapse_level(sphere))
            self.assertEqual(len(sphere.faces), original)


if __name__ == "__main__":
    cases = unittest.defaultTestLoader.loadTestsFromTestCase(WorkspaceTests)
    if not unittest.TextTestRunner(verbosity=2).run(cases).wasSuccessful():
        raise AssertionError("Workspace tests failed")
