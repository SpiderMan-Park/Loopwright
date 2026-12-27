# SPDX-License-Identifier: MIT
"""Offline geometry and framing regressions. The synthetic mesh is not likeness evidence."""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".agents" / "skills" / "loopwright" / "scripts"))
from loopwright import orthocheck
from loopwright.config import find_blender
from loopwright.store import digest, read


CREATE = """
import bpy, sys
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.unit_settings.system = "METRIC"
scene.unit_settings.scale_length = .01
scene.render.resolution_x = 1440
scene.render.resolution_y = 800
scene.render.use_border = True
scene.render.pixel_aspect_y = 2
def cube(name, xyz, size, color):
    bpy.ops.mesh.primitive_cube_add(size=1, location=xyz)
    obj = bpy.context.object
    obj.name = name
    obj.scale = size
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes['Principled BSDF']
    bsdf.inputs['Base Color'].default_value = color
    bsdf.inputs['Emission Color'].default_value = color
    bsdf.inputs['Emission Strength'].default_value = .75
    obj.data.materials.append(mat)
cube("Torso", (35,-40,75), (70,46,150), (1,.005,.005,1))
cube("Head", (35,-40,175), (34,40,50), (.005,.005,1,1))
cube("Hair", (35,-35,201), (40,46,6), (.005,1,.005,1))
cube("Hidden", (35,-40,400), (50,50,50), (1,1,1,1))
bpy.context.object.hide_render = True
bpy.ops.wm.save_as_mainfile(filepath=sys.argv[-1], check_existing=False)
"""


class OrthoInspection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="ortho-inspect-")
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name).resolve()
        cls.asset = cls.root / "测试.blend"
        script = cls.root / "build.py"
        script.write_text(CREATE, encoding="utf-8")
        env = patch.dict(os.environ, LOOPWRIGHT_DEVICE="CPU", LOOPWRIGHT_THREADS="2")
        env.start()
        cls.addClassCleanup(env.stop)
        blender = shutil.which(find_blender())
        if not blender:
            raise RuntimeError("Set BLENDER_BIN to run the offline orthographic regression")
        cp = subprocess.run([blender, "-b", "--factory-startup", "--disable-autoexec", "--offline-mode",
                             "--python-exit-code", "19", "--python", str(script), "--", str(cls.asset)],
                            capture_output=True, encoding="utf-8", errors="replace", timeout=120)
        if cp.returncode:
            raise RuntimeError(cp.stdout[-2000:] + cp.stderr[-1000:])
        cls.before = digest(cls.asset)
        cls.cli = argparse.ArgumentParser()
        orthocheck.commands(cls.cli.add_subparsers(required=True))

    def args(self, dest, *extra):
        return self.cli.parse_args(["inspect-ortho", str(self.asset), "--output", str(self.root / dest),
                                    "--size", "128", "--samples", "1", *map(str, extra)])

    def tearDown(self):
        self.assertEqual(digest(self.asset), self.before)

    def test_full_body_common_scale_and_axes(self):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(orthocheck.execute(self.args("body")), 0)
        report = json.loads(stdout.getvalue())
        self.assertEqual(report, read(self.root / "body" / "report.json"))
        self.assertFalse(report["accepted"])
        self.assertTrue(report["geometry_verified"])
        self.assertTrue(all(report["checks"].values()))
        self.assertEqual(set(report["objects"]), {"Torso", "Head", "Hair"})
        self.assertEqual(report["side_view"], "left")
        self.assertEqual(report["character_side"], "right")
        self.assertAlmostEqual(report["span_m"], 2.04/.9, places=5)
        self.assertAlmostEqual(report["center_m"][2], 1.02, places=5)
        axes = {"front": (0,-1,0), "side": (-1,0,0), "back": (0,1,0)}
        for name, view in report["views"].items():
            self.assertEqual(view["device"], "CPU")
            self.assertEqual(view["projection"], "ORTHO")
            self.assertEqual(tuple(map(round, view["camera_axis"])), axes[name])
            self.assertAlmostEqual(view["pixels_per_m"], 128 / (2.04/.9), places=4)
            self.assertAlmostEqual(view["ground_y_px"], 121.6, places=3)
            self.assertAlmostEqual(view["horizon_y_px"], 64., places=3)
            self.assertFalse(view["clipped"])
            measured = view["projected_bounds_px"]
            self.assertAlmostEqual(measured[1], 6.4, places=3)
            self.assertAlmostEqual(measured[3], 121.6, places=3)
            image = self.root / "body" / (name + ".png")
            self.assertEqual(digest(image), view["sha256"])
            with Image.open(image) as im:
                self.assertNotIn("File", im.text.keys())
                self.assertEqual((im.size, im.mode), ((128,128), "RGBA"))
                self.assertEqual(list(im.getchannel("A").getbbox()), view["alpha_bounds_px"])
                red, _, blue, _ = im.getpixel((64,80))
                self.assertGreater(red, blue)
        with self.assertRaisesRegex(ValueError, "new output"):
            orthocheck.run(self.args("body"))

    def test_head_only_locked_frame_and_other_side(self):
        job = self.args("head", "--include", "Head", "Hair", "--side-view", "right",
                        "--center-m", .35, -.40, 1.75, "--span-m", .8, "--portable")
        result = orthocheck.run(job)
        self.assertEqual(result["asset"], self.asset.name)
        self.assertEqual(result["report"], "report.json")
        self.assertEqual(result["path_base"], "report_directory")
        self.assertEqual(result, read(self.root / "head" / result["report"]))
        self.assertEqual(result["objects"], ["Head", "Hair"])
        self.assertEqual(result["character_side"], "left")
        self.assertTrue(result["geometry_verified"])
        self.assertEqual(result["center_m"], [.35, -.4, 1.75])
        self.assertAlmostEqual(result["pixels_per_m"], 160.)
        self.assertAlmostEqual(result["views"]["side"]["camera_axis"][0], 1.)
        for name, view in result["views"].items():
            self.assertEqual(view["render"], name + ".png")
            self.assertAlmostEqual(view["projected_bounds_px"][1], 17.6, places=3)
            self.assertAlmostEqual(view["projected_bounds_px"][3], 104., places=3)
            with Image.open(self.root / "head" / view["render"]) as im:
                self.assertNotIn("File", im.text.keys())
                red, _, blue, _ = im.getpixel((64,64))
                self.assertGreater(blue, red)
                self.assertEqual(im.getpixel((64,114))[3], 0)

    def test_reject_bad_frames_and_mesh_selection(self):
        for flags in (("--span-m", .5), ("--span-m", "nan"), ("--center-m", 0,0,6, "--span-m", 2.5),
                      ("--include", "NotPresent"), ("--include", "Head", "Head")):
            with self.subTest(args=flags):
                with self.assertRaises(ValueError):
                    orthocheck.run(self.args("invalid", *flags))
                self.assertFalse((self.root / "invalid").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
