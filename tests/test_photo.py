# SPDX-License-Identifier: MIT
"""Independent colour targets and tiny geometric fixtures for the photo CLI."""
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image, PngImagePlugin

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / ".agents/skills/loopwright/scripts"
sys.dont_write_bytecode = True
sys.path.insert(0, str(SCRIPTS))
from loopwright import photo, photo_input, photo_fit
from loopwright.config import find_blender
from loopwright.session import parser
from loopwright.store import digest, dump


FIXTURE = """
import sys
from pathlib import Path
import bpy

root = Path(sys.argv[-1])
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.view_settings.view_transform = 'Standard'
scene.view_settings.look = 'None'
scene.render.engine = 'CYCLES'
scene.cycles.time_limit = .00001
scene.view_layers[0].samples = 2
scene.render.use_stamp_filename = True
scene.render.image_settings.color_mode = "RGB"
scene.world = bpy.data.worlds.new("White light")
scene.world.use_nodes = True
bg = scene.world.node_tree.nodes.get("Background")
bg.inputs[0].default_value = (1., 1., 1., 1.)
bg.inputs[1].default_value = .8
mat = bpy.data.materials.new("Diffuse")
mat.use_nodes = True
mat.node_tree.nodes.get("Principled BSDF").inputs["Base Color"].default_value = (.085, .07, .1, 1.)
mesh = bpy.data.meshes.new("Plane")
mesh.from_pydata([(-.6, -.5, 0), (.6, -.5, 0), (.6, .5, 0), (-.6, .5, 0)], [], [(0, 1, 2, 3)])
obj = bpy.data.objects.new("Panel", mesh)
scene.collection.objects.link(obj)
mesh.materials.append(mat)
hidden = bpy.data.collections.new("Disabled")
hidden.hide_render = True
scene.collection.children.link(hidden)
sub = bpy.data.collections.new("Nested")
hidden.children.link(sub)
cover = bpy.data.objects.new("Occluder", mesh.copy())
sub.objects.link(cover)
cover.location.z = .2
other = bpy.data.objects.new("Shared", mesh.copy())
other.location.x = 4
sub.objects.link(other)
scene.collection.objects.link(other)
for key in ("A", "B"):
    data = bpy.data.cameras.new(key)
    data.type = "ORTHO"
    cam = bpy.data.objects.new(key, data)
    scene.collection.objects.link(cam)
    cam.location = (0., 0., 4.)
    if key == "A":
        scene.camera = cam
bpy.ops.wm.save_as_mainfile(filepath=str(root / "input.blend"))
"""


def arguments(*items):
    return parser("rt").parse_args(["photo"] + [str(arg) for arg in items])


def view(camera="A", role="fit"):
    return dict(camera=camera, role=role, source=camera+".png", centre=[30., 28.],
                window=[6, 8, 44, 36], pixels_per_m=16, regions={"inset": [25, 22, 36, 33]})


class PhotoInputs(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.asset = self.root / "input.blend"
        self.asset.write_bytes(b"test")
        self.path = self.root / "views.json"
        self.out = self.root / "check"
        self.inputs = ["--asset", self.asset, "--spec", self.path]
        self.a = arguments(*self.inputs, "--output", self.out)
        self.first = view()
        Image.new("RGB", (64, 64), (176, 159, 144)).save(self.root / "A.png")
        Image.new("RGB", (64, 64), (31, 86, 27)).save(self.root / "B.png")
        dump(self.path, {"views": [self.first]})

    def test_malformed_and_duplicate_fields(self):
        for raw in ('{"views":[]}', '{"views":[],"views":[]}', '{"views":[{"a":1,"a":2}]}'):
            self.path.write_text(raw, encoding="utf8")
            with self.assertRaises(ValueError):
                photo_input.prepare(self.a)
        for change in (dict(centre=[0, float("nan")]), dict(pixels_per_m=0), dict(window=[0, 0, 90, 80]),
                       dict(centre=[1]), dict(role="train"), dict(unknown=True), dict(sha256="0"*64),
                       dict(regions={"outside":[1, 1, 4, 4]}), dict(matte_objects=["Panel"])):
            self.path.write_text(json.dumps({"views":[dict(self.first, **change)]}), encoding="utf8")
            with self.assertRaises(ValueError):
                photo_input.prepare(self.a)
        self.assertFalse(self.out.exists())

    def test_same_picture_reencoded_and_cycles_rejected(self):
        meta = PngImagePlugin.PngInfo()
        meta.add_text("Comment", "Different metadata")
        with Image.open(self.root / "A.png") as pic:
            pic.save(self.root / "B.png", pnginfo=meta)
        dump(self.path, {"views":[view(), view("B", "check")]})
        with self.assertRaisesRegex(ValueError, "Duplicate reference"):
            photo_input.prepare(self.a)
        meta.add_text("cycles.Layer.samples", "1")
        Image.new("RGB", (64, 64), "white").save(self.root / "B.png", pnginfo=meta)
        with self.assertRaisesRegex(ValueError, "original reference"):
            photo_input.prepare(self.a)

    def test_render_metadata_conflicts(self):
        image = self.root / "frame.png"
        meta = PngImagePlugin.PngInfo()
        meta.add_text("cycles.ViewLayer.samples", "8")
        Image.new("RGB", (8, 8)).save(image, pnginfo=meta)
        photo._check_frame(image, 8)
        with self.assertRaisesRegex(ValueError, "sample count"):
            photo._check_frame(image, 32)
        meta.add_text("File", "source.blend")
        Image.new("RGB", (8, 8)).save(image, pnginfo=meta)
        with self.assertRaisesRegex(ValueError, "source path"):
            photo._check_frame(image, 8)

    def test_check_views_and_camera_lock(self):
        dump(self.path, {"views":[view(), view("B", "check")]})
        with self.assertRaisesRegex(ValueError, "locked camera"):
            photo_input._spec(self.path, True)
        _, _, info = photo_input.prepare(self.a)
        for name in ("B", "unknown"):
            with self.assertRaisesRegex(ValueError, "role fit"):
                photo_input.fitting(info["views"], None, ["Panel"], name, None, 2, 1.5)
        with self.assertRaisesRegex(ValueError, "fit photograph"):
            photo_fit.optimize(dict(camera="B"), info["views"][1], None, None, None, None)
        saved = {"device":"CPU", "blender":"4", "scene":{}, "dependencies":[], "cameras":{"A":{}}}
        altered = copy.deepcopy(saved)
        altered["cameras"]["A"]["scale"] = 2.
        with self.assertRaisesRegex(ValueError, "capture changed"):
            photo._aligned(saved, altered, ["A"])

    def test_no_gain_winner_when_every_trial_is_worse(self):
        idx = self.root / "rays.npz"
        np.savez(idx, ids=[[0, 1, 2]], pixels=[[18, 22]], weights=[[.5, .4, .1]], offsets=[0, 3], stride=1)
        base, bad = self.root / "base.png", self.root / "test.png"
        Image.new("RGB", (44, 36), (175, 160, 146)).save(base)
        Image.new("RGB", (44, 36), "black").save(bad)
        opts = photo_input.fitting([self.first], None, ["Panel"], None, None, 8, 1.5)
        summary, gain = photo_fit.optimize(opts, self.first, self.root / "A.png", base, idx, lambda i, g:bad)
        self.assertEqual(len(summary["history"]), 3)
        self.assertEqual(summary["selected_step"], 0)
        self.assertIsNone(gain)

    def test_appearance_falloff_does_not_trim_the_scored_boundary(self):
        mask = np.zeros((50, 52), bool)
        mask[3:47, 4:48] = True
        original = mask.copy()
        weights = photo_fit._feather(mask, np.array([3, 5, 24]), np.array([22, 22, 22]))
        self.assertLess(weights[0], .05)
        self.assertLess(weights[0], weights[1])
        self.assertLess(weights[1], weights[2])
        self.assertEqual(weights[2], 1.)
        np.testing.assert_array_equal(mask, original)

    def test_invalid_output_and_failure_are_atomic(self):
        self.out.mkdir()
        with self.assertRaisesRegex(ValueError, "new photo"):
            photo.run(self.a)
        self.out.rmdir()
        with patch.object(photo, "_launch", side_effect=RuntimeError("no capture")):
            with self.assertRaisesRegex(RuntimeError, "no capture"):
                photo.run(self.a)
        self.assertFalse(self.out.exists())
        self.assertFalse(list(self.root.glob(".photo-*")))

    def test_defaults_use_only_source(self):
        data = np.tile([[29., 24.], [50., 45.]], (234, 1))
        window, areas = photo_input._defaults(data, 80, 64)
        self.assertEqual(areas["face_box"], [28, 23, 51, 46])
        self.assertEqual(len(areas), 6)
        self.assertEqual(window, [23, 18, 33, 33])
        with self.assertRaises(ValueError):
            photo_input._defaults(data[:30], 80, 64)


class BlenderPhoto(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        blender = shutil.which(find_blender())
        if not blender:
            raise unittest.SkipTest("Blender unavailable")
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = root = Path(temp.name).resolve()
        fixture = root / "fixture.py"
        fixture.write_text(FIXTURE, encoding="utf8")
        env = patch.dict(os.environ, LOOPWRIGHT_DEVICE="CPU", LOOPWRIGHT_THREADS="2")
        env.start()
        cls.addClassCleanup(env.stop)
        subprocess.run([blender, "-b", "--factory-startup", "--disable-autoexec", "--offline-mode",
                        "--python-exit-code", "19", "--python", str(fixture), "--", str(root)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
        a = view()
        a["contours"] = {"side": {"side":"right", "points":[[40, 28], [40, 35]]}}
        a["matte_objects"] = ["Panel", "Shared"]
        b = dict(view("B", "check"), window=[10, 6, 35, 48])
        cls.spec = root / "views.json"
        dump(cls.spec, {"views": [a, b]})
        # These are prescribed colour patches, never frames rendered from the fixture.
        Image.new("RGB", (64, 64), (176, 159, 144)).save(root / "A.png")
        Image.new("RGB", (64, 64), (31, 86, 27)).save(root / "B.png")
        cls.asset = root / "input.blend"
        cls.options = ("--asset", cls.asset, "--spec", cls.spec)
        cls.out = root / "study"
        cls.old = digest(cls.asset)
        cls.report = photo.run(arguments(*cls.options, "--samples", 9, "--repeat-samples", 5,
                                         "--target-rgb", 99, "--panels", "--fit-material", "Panel", "--steps", 2,
                                         "--output", cls.out))

    def test_fixed_pixels_visibility_and_sampling(self):
        data = self.report
        self.assertTrue(data["diagnostic_only"])
        self.assertFalse(data["accepted"])
        self.assertFalse(data["missing_check"])
        self.assertEqual(data["neutral"]["B"]["role"], "check")
        self.assertEqual(data["neutral"]["A"]["contours"]["side"]["measured"], 2)
        self.assertLessEqual(data["neutral"]["A"]["contours"]["side"]["mae_px"], 1.)
        self.assertFalse(data["neutral"]["A"]["regions"]["inset"]["meets_rgb_target"])
        self.assertIn("inset", data["below_rgb_target"]["A"]["neutral"])
        self.assertIn("inset", data["regressions_rgb_mae"]["check"]["B"])
        self.assertEqual(data["panels"]["A"]["columns"], ["source", "neutral", "look"])
        with Image.open(self.out / "Panels/view-00.png") as plate:
            self.assertEqual(plate.size, (132, 36))
            self.assertEqual(plate.getpixel((20, 15)), (176, 159, 144))
            with Image.open(self.out / "Look/view-00.png") as frame:
                self.assertEqual(plate.crop((88, 0, 132, 36)).tobytes(), frame.tobytes())
        for i, size in enumerate(((44, 36), (35, 48))):
            for key, samples in (("view", 9), ("repeat", 5)):
                with Image.open(self.out / "Neutral" / f"{key}-{i:02}.png") as image:
                    self.assertEqual(image.size, size)
                    self.assertNotIn("File", image.info)
                    stamps = [v for k, v in image.info.items() if k.startswith("cycles.") and k.endswith(".samples")]
                    self.assertEqual(stamps, [str(samples)])
        self.assertGreater(data["optimization"]["ray_hits"], 0)
        self.assertEqual(data["optimization"]["status"], "retained")
        self.assertTrue(data["geometry_unchanged"])
        self.assertEqual(self.old, digest(self.asset))
        self.assertLess(data["delta_rgb_mae"]["A"]["inset"], 0)
        self.assertGreater(data["delta_rgb_mae"]["B"]["inset"], 0)
        self.assertTrue((self.out / "look.blend").is_file())
        for name in ("report.json", "protocol.json", "files.json"):
            text = (self.out / name).read_text(encoding="utf8")
            self.assertNotIn(self.root.name, text)

    def test_verification_and_tampering(self):
        opts = arguments(*self.options, "--verify", self.out)
        self.assertEqual(photo.run(opts), self.report)
        with self.assertRaises(ValueError):
            photo.run(arguments(*self.options, "--verify", self.out, "--seed", 7))
        for path in (self.out / "Neutral/view-00.png", self.out / "protocol.json",
                     self.out / "Panels/view-01.png", self.out / "look.blend", self.out / "files.json",
                     self.root / "B.png", self.out / "report.json"):
            old = path.read_bytes()
            try:
                path.write_bytes(old + b"extra")
                with self.assertRaises(ValueError, msg=path.name):
                    photo.run(opts)
            finally:
                path.write_bytes(old)
        self.assertEqual(photo.run(opts), self.report)


if __name__ == "__main__":
    unittest.main()
