# SPDX-License-Identifier: MIT
"""Offline counterexamples using real evaluated Blender geometry."""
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
sys.path.insert(0, str(ROOT / ".agents" / "skills" / "loopwright" / "scripts"))
from loopwright import surface_review as review
from loopwright.config import find_blender
from loopwright.store import digest, read


CREATE = """
import bpy, sys
bpy.ops.wm.read_factory_settings(use_empty=True)
def make(name, vertices, faces):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj

# Polygons 0 and 1 cross along a unit segment. The two bridge triangles
# join their shells by edges and are vertex neighbours of both.
base = [(-2,-2,0),(2,-2,0),(0,2,0)]
cross = [(0,-.5,-1),(0,-.5,1),(0,.5,0)]
away = [(x,y,z+2) for x,y,z in cross]
pair = [(0,1,2),(3,4,5)]
joined = pair+[(1,0,3),(1,3,4)]
make("Clear", base+away, joined)
make("Crossing", base+cross, joined)
make("SeparateShells", base+cross, pair)
make("QuadCross", [(-2,-2,0),(2,-2,0),(2,2,0),(-2,2,0),
                   (0,-1,-1),(0,-1,1),(0,1,1),(0,1,-1)],
     [(0,1,2,3),(4,5,6,7),(1,0,4),(1,4,5)])
make("Touch", base+[(0,0,0),(0,-.5,1),(0,.5,1)], joined)
make("Coplanar", base+[(-.2,-.2,0),(.2,-.2,0),(0,.2,0)], joined)
make("ZeroArea", [(0,0,0),(1,0,0),(2,0,0)], [(0,1,2)])
make("Narrow", [(0,0,0),(1,0,0),(2,1.e-10,0)], [(0,1,2)])
make("Fold", [(-1,-1,0),(1,1,0),(-1,1,0),(1,-1,0)], [(0,1,2,3)])
pose = make("Posed", base+away, joined)
pose.shape_key_add(name="Basis")
key = pose.shape_key_add(name="Deform")
for i, point in enumerate(cross):key.data[i+3].co = point
key.value = 1.
pose.scale = (-1,2,1)
pose.location = (5000,-3000,10)
sheet = make("Subdivided", [(-1,-1,0),(1,-1,0),(1,1,0),(-1,1,0)], [(0,1,2,3)])
sub = sheet.modifiers.new("Real topology", "SUBSURF")
sub.subdivision_type = "SIMPLE"
sub.levels = 1
bpy.context.view_layer.update()
bpy.ops.wm.save_as_mainfile(filepath=sys.argv[-1],check_existing=False)
"""


class Surfaces(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="lw-surface-test-")
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name).resolve()
        cls.asset = cls.root / "示例.blend"
        script = cls.root / "create.py"
        script.write_text(CREATE, encoding="utf-8")
        blender = shutil.which(find_blender())
        if not blender:
            raise RuntimeError("Set BLENDER_BIN to run the offline surface regression")
        cp = subprocess.run([blender, "-b", "--factory-startup", "--disable-autoexec", "--offline-mode",
                             "--python-exit-code", "19", "--python", str(script), "--", str(cls.asset)],
                            capture_output=True, encoding="utf-8", errors="replace", timeout=120)
        if cp.returncode:
            raise RuntimeError(cp.stdout[-1600:] + cp.stderr[-1000:])
        cls.original = digest(cls.asset)
        cls.parser = argparse.ArgumentParser()
        review.commands(cls.parser.add_subparsers(required=True))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cls.code = review.execute(cls.args("all"))
        cls.report = json.loads(buf.getvalue())
        cls.rows = {r["name"]:r for r in cls.report["objects"]}

    @classmethod
    def args(cls, out, *names):
        flags = ["--include", *names] if names else []
        return cls.parser.parse_args(["inspect-surfaces", str(cls.asset), "--output", str(cls.root/out), *flags])

    def tearDown(self):
        self.assertEqual(digest(self.asset), self.original)

    def test_distinguish_same_shell_from_two_intersecting_sheets(self):
        row = self.rows["Crossing"]
        self.assertEqual((row["shells"],row["intersections"],row["triangle_intersections"]), (1,1,1))
        sample, = row["samples"]["intersections"]
        self.assertEqual(sample["faces"], [0,1])
        self.assertEqual(sample["triangles"], [0,1])
        self.assertAlmostEqual(sample["segment_m"], 1.)
        self.assertEqual(self.rows["SeparateShells"]["shells"], 2)
        self.assertEqual(self.rows["SeparateShells"]["status"], "no_findings")
        self.assertEqual(self.rows["Clear"]["status"], "no_findings")
        self.assertEqual(self.rows["Clear"]["shells"], 1)

    def test_multiple_crossing_triangles_count_one_original_face_pair(self):
        row = self.rows["QuadCross"]
        self.assertEqual(row["triangle_intersections"], 2)
        self.assertEqual(row["intersections"], 1)
        self.assertEqual(row["contacts"], 0)
        pair, = row["samples"]["intersections"]
        self.assertEqual(pair["faces"], [0,1])

    def test_shape_key_world_transform_and_modifier(self):
        posed = self.rows["Posed"]
        self.assertEqual(posed["intersections"], 1)
        self.assertAlmostEqual(posed["samples"]["intersections"][0]["segment_m"], 2.)
        sub = self.rows["Subdivided"]
        self.assertEqual((sub["source_faces"],sub["faces"],sub["triangles"],sub["shells"]), (1,4,8,1))
        self.assertEqual(sub["status"], "no_findings")

    def test_uncertainty_and_degeneracy_are_separate(self):
        for name, key in [("Touch","contacts"), ("Coplanar","coplanar_overlaps"),
                          ("Fold","folded_quads"), ("Narrow","near_zero_triangles")]:
            with self.subTest(mesh=name):
                row = self.rows[name]
                self.assertEqual(row[key], 1)
                self.assertEqual(row["status"], "needs_review")
                self.assertEqual(row["intersections"], 0)
                self.assertEqual(row["zero_area_triangles"], 0)
        zero = self.rows["ZeroArea"]
        self.assertEqual(zero["zero_area_triangles"], 1)
        self.assertEqual(zero["status"], "issues_found")

    def test_portable_report_and_selection(self):
        self.assertEqual(self.report, read(self.root / "all" / "report.json"))
        self.assertEqual(self.code, 3)
        self.assertEqual(self.report["status"], "issues_found")
        self.assertEqual(self.report["sha256"], self.original)
        self.assertEqual(self.report["asset"], self.asset.name)
        self.assertFalse(self.report["accepted"])
        self.assertNotIn(str(self.root), json.dumps(self.report))
        self.assertEqual(self.report["totals"]["intersections"], 3)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(review.execute(self.args("clean", "Clear", "SeparateShells")), 0)
        clean = read(self.root / "clean" / "report.json")
        self.assertEqual(clean["status"], "no_findings")
        self.assertEqual({r["name"] for r in clean["objects"]}, {"Clear", "SeparateShells"})
        self.assertFalse(clean["accepted"])

    def test_reject_missing_selection_and_existing_output(self):
        report = self.root / "all" / "report.json"
        before = digest(report)
        with self.assertRaisesRegex(ValueError, "new output"):
            review.run(self.args("all"))
        self.assertEqual(digest(report), before)
        for names in (("Clear","Clear"), ("Absent",)):
            with self.assertRaises(ValueError):
                review.run(self.args("bad", *names))
            self.assertFalse((self.root / "bad").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
