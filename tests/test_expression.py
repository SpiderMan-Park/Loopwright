# SPDX-License-Identifier: MIT
"""Offline transfer, safety and readback checks on small, non-character mesh fixtures."""
import argparse
import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / ".agents" / "skills" / "loopwright" / "scripts"
sys.dont_write_bytecode = True
sys.path.insert(0, str(SCRIPTS))
from loopwright import expression
from loopwright.config import find_blender
from loopwright.store import digest, read


CREATE = """
import bpy, sys
from pathlib import Path
root = Path(sys.argv[-2])
sys.path.insert(0, sys.argv[-1])
sys.dont_write_bytecode = True
from portable import pack_images, verify_images

def quad(name):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(0,0,0),(1,0,0),(1,1,0),(0,1,0)], [], [(0,1,2,3)])
    mesh.uv_layers.new()
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj

def save(key):
    bpy.ops.wm.save_as_mainfile(filepath=str(root/(key+".blend")), relative_remap=False)

bpy.ops.wm.read_factory_settings(use_empty=True)
a, b, c = [quad(k) for k in ("Main", "Trim", "Other")]
b.location.z = .04
c.location.x = 3
a.data.materials.append(bpy.data.materials.new("Neutral material"))
bpy.context.scene.render.filepath = str(root / "unwanted-output")
for i in (1, 2):
    folder = root / str(i)
    folder.mkdir()
    image = bpy.data.images.new("Texture", width=4, height=4)
    image.generated_color = (i*.25, 0., .5, 1.)
    image.filepath_raw = str(folder / "sample.png")
    image.file_format = "PNG"
    image.save()
    path = image.filepath_raw
    bpy.data.images.remove(image)
    bpy.data.images.load(path).use_fake_user = True
save("neutral")
a.data.vertices[2].co.z = .125
b.data.vertices[2].co.z = .0625
a.data.materials[0].name = "Unused pose material"
quad("Only in pose")
save("posed")
a.location.y = .001
save("offset")
a.location.y = 0.
a.data.polygons[0].flip()
save("index")
a.data.polygons[0].flip()
mod = a.modifiers.new("Subdivide", "SUBSURF")
save("modifier")
a.modifiers.remove(mod)
a.shape_key_add(name="Basis")
save("keys")
a.shape_key_clear()
shared = a.copy()
bpy.context.scene.collection.objects.link(shared)
save("shared")
bpy.data.objects.remove(shared, do_unlink=True)
# Winding agrees at 0, 0.5 and 1 but reverses between 0.2 and 0.25.
for vertex in a.data.vertices:
    x,y,z = vertex.co
    vertex.co = (-4*x, -3*y, 0)
save("turn")
bpy.ops.wm.open_mainfile(filepath=str(root/"neutral.blend"), load_ui=True, use_scripts=False)
texture = next(im for im in bpy.data.images if im.source == "FILE")
texture.filepath_raw = str(root / "missing.png")
save("missing")
bpy.ops.wm.read_factory_settings(use_empty=True)
image = bpy.data.images.new("Float", width=3, height=2, float_buffer=True)
image.use_fake_user = True
image.pixels[0] = .4375
image.update()
manifest = pack_images()
assert manifest["count"] == 1
save("packed")
bpy.ops.wm.open_mainfile(filepath=str(root/"packed.blend"), load_ui=True, use_scripts=False)
verify_images(manifest)
assert abs(bpy.data.images["Float"].pixels[0] - .4375) < 1e-6
"""

REVIEW = """
import bpy, sys
from pathlib import Path
root = Path(sys.argv[-1])
a, b = (bpy.data.objects[n] for n in ("Main", "Trim"))
assert "Only in pose" not in bpy.data.objects
assert a.data.materials[0].name == "Neutral material"
assert not bpy.data.objects["Other"].data.shape_keys
assert not bpy.context.scene.render.use_stamp_filename
assert bpy.context.scene.render.filepath.startswith("//")
master = a.data.shape_keys.key_blocks[1]
assert master.value == 0 and master.name == 'Move "x"'
driver = b.data.shape_keys.animation_data.drivers[0].driver
assert driver.type == "AVERAGE"
assert driver.variables[0].type == "SINGLE_PROP"
for value in (.25, .75, 1., 0.):
    master.value = value
    bpy.context.view_layer.update()
    deps = bpy.context.evaluated_depsgraph_get()
    for obj, height in ((a, .125), (b, .0625)):
        assert obj.evaluated_get(deps).data.vertices[2].co.z == height * value
"""


class ExpressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.blender = shutil.which(find_blender())
        if not cls.blender:
            raise unittest.SkipTest("Requires Blender")
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name).resolve()
        cls.invoke("create", CREATE)
        parser = argparse.ArgumentParser()
        expression.commands(parser.add_subparsers())
        cls.parser = parser

    @classmethod
    def invoke(cls, name, code, asset=None):
        path = cls.root / (name + ".py")
        path.write_text(code, encoding="utf-8")
        cmd = [cls.blender, "-b", "--factory-startup", "--disable-autoexec", "--offline-mode"]
        if asset:
            cmd.append(str(asset))
        cmd.extend(["--python-exit-code", "13", "--python", str(path), "--", str(cls.root)])
        if not asset:
            cmd.append(str(SCRIPTS/"loopwright"/"blender"))
        cp = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if cp.returncode:
            raise AssertionError(cp.stdout.decode("utf-8", "replace")[-1800:])

    def args(self, out="run", pose="posed", objects=("Main", "Trim")):
        return self.parser.parse_args(["expression", str(self.root/"neutral.blend"), "--pose",
                                       str(self.root/(pose+".blend")), "--include", *objects,
                                       "--output", str(self.root/out)])

    def test_linked_expression_matches_static_sculpts(self):
        a = self.args()
        a.name = 'Move "x"'
        out = Path(a.output)
        original = digest(Path(a.asset)), digest(Path(a.pose))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(expression.execute(a), 0)
        report = read(out/"report.json")
        self.assertNotIn(str(self.root), json.dumps(report))
        self.assertEqual(report["sha256"], digest(out/"model.blend"))
        self.assertEqual(original, (digest(Path(a.asset)), digest(Path(a.pose))))
        self.assertEqual(original, (report["neutral_sha256"], report["pose_sha256"]))
        self.assertTrue(report["geometry_verified"])
        self.assertFalse(report["accepted"])
        self.assertEqual(report["amounts"], [0., .5, 1., 0.])
        self.assertEqual(report["motion"]["Main"]["peak_mm"], 125.)
        self.assertEqual(report["motion"]["Trim"]["moved"], 1)
        # The two surfaces meet at full strength. It is reported separately
        # from self-intersections, and is not a reason to discard the result.
        self.assertEqual(report["checks"]["0.0"]["Trim"]["control_contact_candidates"], 0)
        self.assertEqual(report["checks"]["0.5"]["Trim"]["control_contact_candidates"], 0)
        self.assertGreater(report["checks"]["1.0"]["Trim"]["control_contact_candidates"], 0)
        for checks in report["checks"].values():
            self.assertEqual(set(checks), {"Main", "Trim"})
            for obj in checks.values():
                self.assertEqual(obj["max_error_mm"], 0.)
                self.assertEqual(obj["intersections"], 0)
        images = list(report["packed"]["images"].values())
        self.assertEqual(len(images), 2)
        self.assertNotEqual(images[0]["path"], images[1]["path"])
        self.assertTrue(all(row["path"].startswith("//textures/") for row in images))
        self.invoke("review", REVIEW, out/"model.blend")
        with self.assertRaisesRegex(ValueError, "new output"):
            expression.run(a)

    def test_single_control_needs_no_followers(self):
        report = expression.run(self.args("single", objects=("Main",)))
        self.assertEqual(report["objects"], ["Main"])
        self.assertEqual(report["control"], "Main")
        self.assertEqual(report["shape_key"], "Expression")
        self.assertNotIn("control_contact_candidates", report["checks"]["1.0"]["Main"])

    def test_bad_input_never_publishes(self):
        cases = [("index", "indexed polygons"), ("offset", "World transforms"),
                 ("modifier", "static mesh"), ("keys", "static mesh"),
                 ("shared", "static mesh"), ("turn", "collapses or reverses")]
        for pose, issue in cases:
            with self.subTest(pose=pose):
                a = self.args("rejected", pose)
                with self.assertRaisesRegex(ValueError, issue):
                    expression.run(a)
                self.assertFalse(Path(a.output).exists())
        a = self.args("rejected")
        a.asset = self.root / "missing.blend"
        with self.assertRaisesRegex(ValueError, "Missing texture"):
            expression.run(a)
        self.assertFalse(Path(a.output).exists())

    def test_reject_ambiguous_or_unchanged_inputs(self):
        for name in ("Basis", "  ", "x"*64, "表"*22):
            a = self.args("invalid")
            a.name = name
            with self.assertRaisesRegex(ValueError, "shape key name"):
                expression.run(a)
        for pose, names, issue in [("neutral", ("Main",), "separate"),
                                  ("posed", ("Main","Main"), "unique"),
                                  ("posed", ("Other",), "No change"),
                                  ("posed", ("Absent",), "existing polygon")]:
            with self.subTest(pose=pose, names=names):
                with self.assertRaisesRegex(ValueError, issue):
                    expression.run(self.args("invalid", pose, names))


if __name__ == "__main__":
    unittest.main(verbosity=2)
