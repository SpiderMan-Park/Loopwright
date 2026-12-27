# SPDX-License-Identifier: MIT
"""Run with blender -b --factory-startup --python-exit-code 1 --python tests/test_viewport.py."""

import sys
import tempfile
import unittest
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
from unittest.mock import patch

try:
    import bpy
except ModuleNotFoundError:
    bpy = None

if bpy is not None:
    import bmesh
    import numpy as np
    from mathutils import Vector

    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents" / "skills"
                           / "loopwright" / "scripts" / "loopwright" / "blender"))
    from loom_geometry import viewport


def pixels(path):
    source = bpy.data.images.load(str(path), check_existing=False)
    try:
        source.colorspace_settings.name = "Non-Color"
        w, h = source.size
        data = np.empty((h, w, 4), dtype=np.float32)
        source.pixels.foreach_get(data.ravel())
        return np.rint(255 * data[::-1]).astype(np.uint8)
    finally:
        bpy.data.images.remove(source)


def scene_state():
    groups = ("scenes", "objects", "meshes", "curves", "materials", "worlds", "cameras")
    scene = bpy.context.scene
    return (scene, scene.camera, scene.world, scene.render.engine, scene.render.filepath,
            bpy.context.active_object, tuple(bpy.context.selected_objects),
            {image.name for image in bpy.data.images if image.type != "RENDER_RESULT"},
            *(set(getattr(bpy.data, group).keys()) for group in groups))


@unittest.skipUnless(bpy, "Run this suite inside Blender")
class ViewportTests(unittest.TestCase):
    def setUp(self):
        self.folder = self.enterContext(tempfile.TemporaryDirectory())
        self.frame = self.cube(2, (1, -3, 5))
        self.marker = self.cube(0.4, (1.5, -2.6, 5.2))
        bpy.context.view_layer.update()

    def cube(self, size, location):
        data = bpy.data.meshes.new("Cube")
        self.addCleanup(bpy.data.meshes.remove, data)
        mesh = bmesh.new()
        try:
            bmesh.ops.create_cube(mesh, size=size)
            mesh.to_mesh(data)
        finally:
            mesh.free()
        obj = bpy.data.objects.new("Marker", data)
        self.addCleanup(bpy.data.objects.remove, obj, do_unlink=True)
        bpy.context.scene.collection.objects.link(obj)
        obj.location = location
        return obj

    def test_off_center_marker_matches_picking_in_each_render(self):
        # Axial offsets in screen-right and screen-up coordinates, in world units.
        directions = {
            "front": ((0, -1, 0), (0.5, 0.2)), "back": ((0, 1, 0), (-0.5, 0.2)),
            "left": ((-1, 0, 0), (-0.4, 0.2)), "right": ((1, 0, 0), (0.4, 0.2)),
            "top": ((0, 0, 1), (0.5, 0.4)), "bottom": ((0, 0, -1), (0.5, -0.4)),
            "three_quarter": ((0.7, -0.7, 0.35), None),
        }
        before = scene_state()
        preview = viewport.Preview(frame=self.frame.name, show=(self.marker.name,),
                                   resolution=160, grid=False, transparent=True)
        paths = preview.write(self.folder, views=list(directions))
        self.assertEqual(before, scene_state())
        self.assertEqual(len(paths), len(directions))
        for (view, (axis, delta)), filename in zip(directions.items(), paths):
            with self.subTest(view=view):
                self.assertEqual(Path(filename).name, f"view_{view}.png")
                self.assertNotIn(b"File\0", Path(filename).read_bytes())
                name, uv = viewport.locate_point(self.frame.name, self.marker.location, axis)
                self.assertEqual(name, view)
                if delta:
                    span = 1.1 * 12 ** 0.5
                    np.testing.assert_allclose(uv, [0.5 + delta[0] / span, 0.5 - delta[1] / span],
                                               atol=1e-6)
                alpha = pixels(filename)[:, :, 3]
                rows, cols = np.where(alpha > 127)
                np.testing.assert_allclose([cols.mean() + 0.5, rows.mean() + 0.5],
                                           np.array(uv) * 160, atol=0.75)
                hit, miss = viewport.pick_points(view, [uv, [0, 0]], self.frame.name, self.marker.name)
                self.assertIsNone(miss)
                ray = Vector(axis) * (0.2 / max(map(abs, axis)))
                self.assertLess((Vector(hit) - self.marker.location - ray).length, 1e-5)

    def test_grid_and_failure_leave_scene_unchanged(self):
        before = scene_state()
        preview = viewport.Preview(frame=self.frame.name, retopo=self.marker.name,
                                   material=True, resolution=200, display="raw")
        path, = preview.write(self.folder, views=["front"])
        self.assertEqual(Path(path).name, "view_raw_front.jpg")
        self.assertTrue(Path(path).read_bytes().startswith(b"\xff\xd8\xff"))
        row = pixels(path)[7].astype(int)
        red = row[:, 0] - row[:, 1] > 40
        self.assertTrue(all(red[i] for i in range(20, 200, 20)))
        self.assertGreater(red[95:105].sum(), red[15:25].sum())
        with patch.object(viewport, "grid_overlay", side_effect=OSError("image write failed")):
            with self.assertRaises(OSError):
                replace(preview, display="overlay").write(self.folder, views=["front"])
        self.assertEqual(before, scene_state())

    def test_immutable_settings_and_default_selection(self):
        names = [self.marker.name]
        preview = viewport.Preview(frame=self.frame.name, show=names, resolution=128,
                                   grid=False, transparent=True)
        names.clear()
        self.assertEqual(preview.show, (self.marker.name,))
        with self.assertRaises(FrozenInstanceError):
            preview.frame = "Another"
        with self.assertRaisesRegex(ValueError, "retopo"):
            replace(preview, display="raw")
        self.assertEqual(list(Path(self.folder).iterdir()), [])
        paths = replace(preview, show=None).write(Path(self.folder), prefix="scan")
        self.assertEqual([Path(path).name for path in paths],
                         ["scan_front.png", "scan_left.png", "scan_three_quarter.png"])
        self.assertEqual(pixels(paths[0])[64, 64, 3], 255)

    def test_overlay_is_visible_from_both_sides_of_an_open_surface(self):
        for obj, size in ((self.frame, 1), (self.marker, 0.45)):
            obj.data.clear_geometry()
            obj.data.from_pydata([(-size, -size, 0), (size, -size, 0),
                                  (size, size, 0), (-size, size, 0)], [], [(0, 1, 2, 3)])
            obj.data.update()
        self.marker.location = self.frame.location + Vector((0, 0, 0.1))
        bpy.context.view_layer.update()
        before = [v.co.copy() for v in self.marker.data.vertices]
        preview = viewport.Preview(frame=self.frame.name, retopo=self.marker.name,
                                   resolution=192, grid=False)
        paths = preview.write(self.folder, views=["top", "bottom"])
        for path in paths:
            row = pixels(path)[96].astype(int)
            self.assertGreater(row[96, 2], row[96, 0] + 35)
            self.assertTrue(np.any(row[:, 0] > row[:, 2] + 60))
            self.assertLess(abs(row[50, 2] - row[50, 0]), 10)
        self.assertEqual(before, [v.co.copy() for v in self.marker.data.vertices])


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
