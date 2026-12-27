# SPDX-License-Identifier: MIT
"""Offline refine regressions. Requires NumPy, Pillow and Blender.

The calibrated panels, pin coordinates and solid-color images below are numerical
fixtures only. They supply no evidence about a character's visual resemblance.
"""
from copy import deepcopy
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image
from PIL.PngImagePlugin import PngInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".agents" / "skills" / "loopwright" / "scripts"))
from loopwright import correspondence as corr, refine
from loopwright.face_features import CONTROLS
from loopwright.config import find_blender
from loopwright.session import parser
from loopwright.store import digest, dump, read


def fixture(root, shift=.82, check=4.):
    # Vertex 0 in world space is (-20, 10, 0) mm. Images use one pixel per mm.
    views = []
    for name, xy in (("Front", [80 + shift, 100]), ("Side", [110, 100]), ("Top", [80 + check, 90])):
        src = name + ".png"
        if not (root / src).exists():
            Image.new("RGB", (200, 200), (40 * len(views), 30, 80)).save(root / src)
        views.append(dict(camera=name, source=src, centre=[100, 100], pixels_per_m=1000,
                          role="check" if name == "Top" else "fit",
                          pins=[dict(object="Panel", vertex=0, group="corner", xy=xy)]))
    return dict(objects=["Panel"], views=views, topology="quads", faces=2, radius_mm=10.,
                mean_mm=.35, region_mm=.7, step_mm=1., max_total_mm=1.)


class Calibration(unittest.TestCase):
    def test_invalid_or_duplicate_references(self):
        with tempfile.TemporaryDirectory(prefix="lwr-") as tmp:
            root = Path(tmp)
            spec = fixture(root)
            refine.validate(spec, root)
            with self.assertRaises(ValueError):
                refine.validate(dict(spec, objects=["Panel", "Panel"]), root)
            changed = deepcopy(spec)
            changed["views"][-1]["pins"][0]["vertex"] = 1
            with self.assertRaises(ValueError):
                refine.validate(changed, root)
            with self.assertRaises(ValueError):
                refine.validate(dict(spec, views=spec["views"][1:]), root)
            meta = PngInfo()
            meta.add_text("camera", "different filename and metadata")
            with Image.open(root / "Front.png") as im:
                im.save(root / "Top.png", pnginfo=meta)
            self.assertNotEqual(digest(root / "Top.png"), digest(root / "Front.png"))
            with self.assertRaises(ValueError):
                refine.validate(spec, root)

    def test_projection_scale_origin_sign_and_holdout_isolation(self):
        point = np.array([.025, -.036, .019])
        delta = np.array([.002, -.001, .003])
        samples = []
        for i, axes in enumerate([[[1, 0, 0], [0, 0, -1]],
                                  [[0, 1, 0], [0, 0, -1]],
                                  [[1, 0, 0], [0, -1, 0]]]):
            origin = np.array([.012, -.025, .010]) * (1 + i)
            cam = dict(axes=axes, location=origin.tolist(), span=.24, size=640)
            view = dict(centre=[133, 107], pixels_per_m=2500, pins=[dict(group="corner")])
            observed = np.array(axes) @ (point - origin)
            target = np.array(axes) @ (point + delta - origin)
            _, residual, seen = corr.observe(view, cam, [target * 2500 + view["centre"]],
                                             [observed * (640 / .24) + 320])
            np.testing.assert_allclose(seen[0], observed, atol=1e-12)
            np.testing.assert_allclose(residual[0], np.array(axes) @ delta, atol=1e-12)
            samples.append(dict(view, role="check" if i == 2 else "fit", camera=cam,
                                residual=residual, observed=seen))
        for method in refine.STRATEGIES:
            expected = corr.proposal(samples[:2], method, .001, .01, False)
            samples[2].update(weights={"corner": 10}, residual=np.full((1, 2), 1000.))
            self.assertEqual(expected, corr.proposal(samples, method, .001, .01, False))
            np.testing.assert_allclose(expected["points"][0], point, atol=1e-12)
            offset = np.asarray(expected["offsets"][0])
            self.assertLessEqual(np.linalg.norm(offset), .00100000001)
            np.testing.assert_equal(np.sign(offset), np.sign(delta))
        with self.assertRaises(ValueError):
            corr.proposal([samples[0], samples[0]], "broad", .001, .01, False)

    def test_local_search_orders_fit_regions_and_excludes_holdout(self):
        samples = []
        for i, axes in enumerate([[[1, 0, 0], [0, 0, -1]], [[0, 1, 0], [0, 0, -1]],
                                  [[1, 0, 0], [0, -1, 0]]]):
            residual = np.zeros((468, 2))
            for j, name in enumerate(corr.GROUPS):
                ids = CONTROLS[name]
                residual[ids, 0] = (.001 * j if i != 2 else 1000. * (6 - j))
            samples.append(dict(role="fit" if i < 2 else "check", residual=residual,
                                camera=dict(axes=axes, location=[0, 0, 0]),
                                observed=np.zeros_like(residual), weights={"jaw": 2.}))
        self.assertEqual(corr.local_regions(samples), ["jaw", "mouth", "cheeks", "nose", "eyes"])
        methods = refine.strategies_for(samples)
        self.assertEqual(methods, ("broad", "contour", "shape") + refine.STRATEGIES[1:] +
                         ("contour:jaw", "contour:mouth", "contour:cheeks", "contour:nose", "contour:eyes",
                          "opening:mouth", "opening:eyes", "local:mouth", "local:cheeks", "local:nose", "local:eyes"))
        for name in ("jaw", "mouth", "cheeks", "nose", "eyes"):
            method = "local" if name == "jaw" else "local:" + name
            proposal = corr.proposal(samples, method, .001, .01, True)
            self.assertEqual(proposal, corr.proposal(samples[:2], method, .001, .01, True))
            self.assertEqual(len(proposal["points"]), 2 * len(CONTROLS[name]))
            self.assertLessEqual(np.linalg.norm(proposal["offsets"], axis=1).max(), .0010000001)
        samples[0]["residual"][CONTROLS["jaw"]] = 0.
        samples[1]["residual"][CONTROLS["jaw"]] = 0.
        self.assertEqual(corr.local_regions(samples)[0], "mouth")
        self.assertNotIn("local:mouth", refine.strategies_for(samples))

    def test_first_passing_fit_outranks_lower_loss(self):
        limits = dict(mean_mm=1.5, region_mm=3.)
        fail = dict(mean_mm=1., max_region_mm=3.001)
        passed = dict(mean_mm=1.2, max_region_mm=2.8)
        self.assertLess(corr.ranking(fail), corr.ranking(passed))
        self.assertTrue(refine.improve(passed, fail, limits))
        self.assertFalse(refine.improve(fail, passed, limits))
        self.assertFalse(refine.improve(fail, fail, limits))
        self.assertFalse(corr.within(None, 1.5, 3.))
        self.assertEqual(refine.gain_floor(dict(mode="face",mean_mm=1.5)), .002)

    def test_missing_holdout_face_cannot_select_a_different_sculpt(self):
        with tempfile.TemporaryDirectory(prefix="lwr-") as tmp:
            root = Path(tmp)
            views, cameras, refs = [], {}, {}
            pts = np.full((468, 2), 100.)
            for i, axes in enumerate([[[1, 0, 0], [0, 0, -1]], [[0, 1, 0], [0, 0, -1]],
                                      [[1, 0, 0], [0, -1, 0]]]):
                name = str(i)
                views.append(dict(camera=name, role="check" if i == 2 else "fit", sha256="source",
                                  centre=[100, 100], pixels_per_m=1000.))
                render = f"view-{i}.png"
                (root / render).write_bytes(b"mock detector input")
                cameras[name] = dict(axes=axes, location=[0, 0, 0], size=200, span=.2, render=render)
                refs[name] = pts.tolist()
            args = (dict(mode="face", views=views), None, root, refs, dict(views=cameras, counts={}, peak_mm=0))
            with patch.object(corr, "landmarks", side_effect=[pts, pts, ValueError("No detection")]):
                result, samples = refine.evaluate(*args)
            self.assertEqual(result["fit"]["mean_mm"], 0.)
            self.assertIsNone(result["check"])
            self.assertEqual(refine.check_reason(result, {}), "check_failed")
            self.assertEqual([s["role"] for s in samples], ["fit", "fit"])
            self.assertEqual(refine.evaluate(*args, stored=read(root / "pins.json"))[0], result)
            with patch.object(corr, "landmarks", side_effect=ValueError("No detection")):
                with self.assertRaises(refine.UnmeasurableRender):
                    refine.evaluate(*args)


# These snippets run in a fresh, offline Blender subprocess with an isolated fixture path.
CREATE = """
import bpy
from math import pi
from pathlib import Path
import sys
root = Path(sys.argv[-1])
bpy.ops.wm.read_factory_settings(use_empty=True)
for name in ("Panel", "Other"):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(-.02,0,-.02),(.02,0,-.02),(.02,0,.02),(-.02,0,.02)],[],[(0,1,2,3)])
    mesh.update()
    ob = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(ob)
    ob.location = (.02,.01,.03)
    ob.scale = (2.,1.,1.5)
mat = bpy.data.materials.new("Material")
mat.use_nodes = True
tex = mat.node_tree.nodes.new("ShaderNodeTexImage")
tex.image = bpy.data.images.load(str(root/'external.png'))
mat.node_tree.links.new(tex.outputs[0], mat.node_tree.nodes['Principled BSDF'].inputs['Base Color'])
ob.data.materials.append(mat)
for name, location, angles in [
    ('Front',(0,-1,0),(pi/2,0,0)), ('Side',(1,0,0),(pi/2,0,pi/2)), ('Top',(0,0,1),(0,0,0)),
    ('Mirror',(0,-1,0),(pi/2,0,0)), ('Copy',(0,-1,0),(pi/2,0,0))]:
    cam = bpy.data.cameras.new(name)
    cam.type = 'ORTHO'
    cam.ortho_scale = 1
    ob = bpy.data.objects.new(name,cam)
    bpy.context.scene.collection.objects.link(ob)
    ob.location = location
    ob.rotation_euler = angles
    if name=='Mirror': ob.scale.x = -1
bpy.ops.wm.save_as_mainfile(filepath=str(root/'source.blend'),relative_remap=True)
"""

READ_BACK = """
import bpy, json, sys
from pathlib import Path
def first(name):
    ob = bpy.data.objects[name]
    return list(ob.matrix_world @ ob.data.vertices[0].co)
path = bpy.path.abspath(bpy.data.images['external.png'].filepath)
Path(sys.argv[-1],'readback.json').write_text(json.dumps(
    dict(other=first('Other'), panel=first('Panel'), image=str(Path(path).resolve()))))
"""


class BlenderPins(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.blender = shutil.which(find_blender())
        if not cls.blender:
            raise RuntimeError("Set BLENDER_BIN to run the offline pin regression")
        tmp = tempfile.TemporaryDirectory(prefix="pins-")
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name).resolve()
        cls.asset = cls.root / "source.blend"
        cls.image = cls.root / "external.png"
        Image.new("RGB", (32, 32), "#905523").save(cls.image)
        cls.blend(CREATE)
        cls.original = digest(cls.asset)

    @classmethod
    def blend(cls, source, *args):
        script = cls.root / "fixture.py"
        script.write_text(source, encoding="utf-8")
        cp = subprocess.run([cls.blender, "-b", "--factory-startup", "--offline-mode",
                             "--disable-autoexec", *args, "--python-exit-code", "19",
                             "--python", str(script), "--", str(cls.root)],
                            capture_output=True, encoding="utf-8", errors="replace", timeout=120)
        if cp.returncode:
            raise RuntimeError(cp.stdout[-2000:] + cp.stderr[-1000:])

    def setUp(self):
        self.spec = fixture(self.root)
        self.out = self.root / self._testMethodName.removeprefix("test_")
        self.path = self.out.with_suffix(".json")
        self.cli = parser("rt")

    def invoke(self, *flags):
        argv = ["refine", str(self.asset), "--spec", str(self.path), "--output", str(self.out), *flags]
        return refine.run(self.cli.parse_args(argv))

    def test_portable_source_folder_needs_matching_hashes(self):
        argv=["refine",str(self.asset),"--spec",str(self.path),"--output",str(self.out),
              "--sources",str(self.root),"--plan"]
        def probe(spec):
            dump(self.path,spec)
            return refine.run(self.cli.parse_args(argv))
        with self.assertRaises(ValueError):probe(self.spec)
        for row in self.spec["views"]:row["sha256"]=digest(self.root / row["source"])
        self.assertIn("id",probe(self.spec))
        altered=deepcopy(self.spec)
        altered["views"][1]["sha256"]="0"*64
        with self.assertRaises(ValueError):probe(altered)
        altered=deepcopy(self.spec)
        altered["views"][1]["source"]=str((self.root/"Side.png").resolve())
        with self.assertRaises(ValueError):probe(altered)
        self.assertFalse(self.out.exists())

    def test_protected_profile_is_measured_but_cannot_move(self):
        zone=dict(centre_m=[-.02,.01,0],radii_mm=[3,3,5],feather=.5)
        self.spec["protect"]=[zone]
        for invalid in (dict(zone,feather=0),dict(zone,radii_mm=[3,0,5]),dict(zone,centre_m=[0,0])):
            with self.assertRaises(ValueError):
                refine.validate(dict(self.spec,protect=[invalid]),self.root)
        dump(self.path,self.spec)
        r=self.invoke()
        self.assertEqual(r["reason"],"stalled")
        entries=read(self.out / "state.json")["history"]
        self.assertGreater(len(entries),1)
        self.assertTrue(all(e["fit"]==entries[0]["fit"] for e in entries))
        self.assertFalse(r["fit_within_tolerance"])
        self.assertEqual(r["model"],self.invoke("--status")["model"])

    def test_resume(self):
        dump(self.path, self.spec)
        self.invoke("--plan")
        self.assertFalse(self.out.exists())
        first = self.invoke("--rounds", "1")
        self.assertEqual((first["reason"], first["rounds"]), ("batch_budget", 1))
        self.assertFalse(first["fit_within_tolerance"])
        second = self.invoke("--rounds", "1")
        self.assertEqual((second["reason"], second["rounds"]), ("check_failed", 2))
        self.assertTrue(second["fit_within_tolerance"])
        self.assertFalse(second["check_within_tolerance"])
        self.assertFalse(second["accepted"])
        with patch.object(refine, "launch", side_effect=AssertionError("Unexpected replay")):
            self.assertEqual(self.invoke("--status"), second)
            self.assertEqual(self.invoke("--rounds", "2"), second)
        self.assertEqual(digest(self.asset), self.original)
        self.assertEqual(digest(Path(second["model"])), second["sha256"])
        self.assertEqual(second["best"]["counts"]["quads"], 2)
        self.blend(READ_BACK, second["model"])
        actual = read(self.root / "readback.json")
        np.testing.assert_allclose(actual["other"], [-.02, .01, 0], atol=1e-7)
        moved_mm = 1000 * (actual["panel"][0] + .02)
        self.assertGreater(moved_mm, .1)
        self.assertAlmostEqual(moved_mm, second["best"]["peak_mm"], places=4)
        self.assertEqual(Path(actual["image"]), self.image)
        data = self.image.read_bytes()
        try:
            self.image.write_bytes(data + b"changed")
            with self.assertRaises(ValueError):
                self.invoke("--status")
        finally:
            self.image.write_bytes(data)
        state_path = self.out / "state.json"
        original = read(state_path)
        for change in ("score", "reason", "best", "hash"):
            with self.subTest(change=change):
                altered = deepcopy(original)
                if change == "score":
                    altered["history"][-1]["check"]["mean_mm"] = 0
                if change == "reason":
                    altered["reason"] = "needs_review"
                if change == "best":
                    altered["best"] = 0
                if change == "hash":
                    del altered["history"][-1]["hashes"]["pins.json"]
                dump(state_path, altered)
                with self.assertRaises(ValueError):
                    self.invoke("--status")
        dump(state_path, original)
        pins = Path(second["model"]).parent / "pins.json"
        pins.write_bytes(b"{}")
        with self.assertRaises(ValueError):
            self.invoke("--status")

    def test_cap(self):
        dump(self.path, fixture(self.root, shift=10.))
        result = self.invoke("--rounds", "4")
        self.assertFalse(result["accepted"])
        self.assertFalse(result["fit_within_tolerance"])
        self.assertAlmostEqual(result["best"]["peak_mm"], 1., places=4)
        history = read(self.out / "state.json")["history"]
        self.assertEqual(history[3]["repeated"], 2)
        self.assertEqual(history[3]["mesh_id"], history[2]["mesh_id"])
        self.assertEqual(history[3]["fit"], history[2]["fit"])
        self.assertEqual(self.invoke("--status"), result)
        self.blend(READ_BACK, result["model"])
        point = read(self.root / "readback.json")["panel"]
        self.assertAlmostEqual(1000 * (point[0] + .02), 1., places=4)

    def test_rejected_warp_resumes_from_best_and_counts_toward_budget(self):
        # Width .294 mm. A broad step reverses the normal, a damped one does not.
        self.asset = self.root / "narrow.blend"
        source = CREATE.replace("source.blend", self.asset.name)
        source = source.replace("(.02,0,-.02),(.02,0,.02)", "(-.019853,0,-.02),(-.019853,0,.02)")
        self.blend(source)
        spec = fixture(self.root, shift=1.8, check=1.8)
        dump(self.path, dict(spec, radius_mm=.03, max_total_mm=2.))
        first = self.invoke("--rounds", "2")
        self.assertEqual((first["reason"], first["rounds"], first["rejected"]), ("batch_budget", 2, 1))
        self.assertEqual(first["best"]["method"], "initial")
        self.assertEqual(first["last_rejection"]["code"], "normal_flip")
        self.assertEqual(self.invoke("--status"), first)
        second = self.invoke("--rounds", "1")
        self.assertEqual((second["rounds"], second["best"]["method"], second["best"]["base"]), (3, "damped", 0))
        self.assertEqual(self.invoke("--status"), second)
        self.assertLess(second["best"]["fit"]["mean_mm"], first["best"]["fit"]["mean_mm"])
        # On a still narrower panel all proposed changes are unsafe.
        self.asset = self.root / "fragile.blend"
        self.blend(source.replace("narrow.blend", self.asset.name).replace("-.019853", "-.019975"))
        self.out = self.root / "rejected_all"
        dump(self.path, dict(spec, radius_mm=.01, max_total_mm=2.))
        final = self.invoke("--rounds", "6")
        self.assertEqual(final["reason"], "stalled")
        self.assertEqual(final["best"]["method"], "initial")
        self.assertEqual(self.invoke("--status"), final)
        state = read(self.out / "state.json")
        failed = state["rejections"][-len(refine.STRATEGIES):]
        self.assertEqual([item["method"] for item in failed], list(refine.STRATEGIES))
        self.assertTrue(all(item["base"] == state["best"] for item in failed))
        self.assertEqual(final["rounds"], len(state["history"]) + len(state["rejections"]))
        self.assertEqual(digest(Path(final["model"])), final["sha256"])
        marker = self.out / failed[0]["folder"] / "rejection.json"
        marker.write_bytes(b"{}")
        with self.assertRaises(ValueError):
            self.invoke("--status")

    def test_regressing_joint_steps_do_not_block_an_independent_region(self):
        # Opposite targets for vertex 0 make its weighted step increase the worst
        # error. Vertex 3 still has a small, consistent correction in both views.
        spec = fixture(self.root, shift=0., check=0.)
        for view, y, weight, target in zip(spec["views"], [96, 104, 90], [8., .2, 1.],
                                            [[80, 39.95], [110, 39.95], [80, 90]]):
            view["pins"][0]["xy"][1] = y
            view["weights"] = {"corner": weight}
            view["pins"].append(dict(object="Panel", vertex=3, group="upper", xy=target))
        dump(self.path, spec)
        result = self.invoke("--rounds", "6")
        history = read(self.out / "state.json")["history"]
        self.assertEqual(len(history), 6)
        for trial in history[1:5]:
            self.assertFalse(trial["retained"])
            self.assertGreater(corr.ranking(trial["fit"]), corr.ranking(history[0]["fit"]))
        self.assertEqual((result["best"]["method"], result["best"]["base"]), ("local:upper", 0))
        self.assertLess(result["best"]["fit"]["mean_mm"], history[0]["fit"]["mean_mm"])
        self.assertFalse(result["fit_within_tolerance"])
        self.assertEqual(self.invoke("--status"), result)

    def test_stalled_record_continues_after_rejected_and_protected_regions(self):
        self.asset = self.root / "local.blend"
        source = CREATE.replace("source.blend", self.asset.name)
        source = source.replace("(.02,0,-.02),(.02,0,.02)", "(-.019975,0,-.02),(-.019975,0,.02)")
        self.blend(source)
        spec = fixture(self.root, shift=1.8, check=0.)
        spec.update(radius_mm=.01, max_total_mm=2., protect=[
            dict(centre_m=[-.01995, .01, 0], radii_mm=[.008] * 3, feather=.3)])
        for view, locked, movable in zip(spec["views"], [[81.25, 100], [110, 100], [80.05, 90]],
                                         [[80, 39.7], [110, 39.7], [180, 190]]):
            view["pins"].extend([dict(object="Panel", vertex=1, group="protected", xy=locked),
                                 dict(object="Panel", vertex=3, group="upper", xy=movable)])
        dump(self.path, spec)
        first = self.invoke("--rounds", "5")
        self.assertEqual((first["reason"], first["rejected"]), ("batch_budget", 4))
        path = self.out / "state.json"
        state = read(path)
        # A verified historical stop must resume once, without replaying its four trials.
        del state["region_search"]
        state["reason"] = "stalled"
        dump(path, state)
        self.assertEqual(self.invoke("--status")["pending_methods"], ["local:protected", "local:upper"])
        with patch.object(refine, "collect", side_effect=AssertionError("Reference points changed")):
            protected = self.invoke("--rounds", "1")
            self.assertEqual(protected["best"]["folder"], first["best"]["folder"])
            self.assertEqual(protected["reason"], "batch_budget")
            improved = self.invoke("--rounds", "1")
        self.assertEqual(improved["rounds"], 7)
        self.assertEqual(improved["best"]["method"], "local:upper")
        self.assertEqual(improved["best"]["base"], 0)
        self.assertLess(improved["best"]["fit"]["mean_mm"], first["best"]["fit"]["mean_mm"])
        self.assertEqual(self.invoke("--status"), improved)
        state = read(path)
        self.assertEqual(state["method"], 0)
        self.assertEqual(state["history"][1]["method"], "local:protected")
        self.assertFalse(state["history"][1]["retained"])
        state["history"][2]["method"] = "local:protected"
        dump(path, state)
        with self.assertRaisesRegex(ValueError, "revision history"):
            self.invoke("--status")

    def test_high_precision_and_older_gain_records(self):
        spec = fixture(self.root, shift=.008, check=.0074)
        dump(self.path, dict(spec, mean_mm=.001, region_mm=.002))
        # Simulate an existing history produced with the historical fixed floor.
        with patch.object(refine, "gain_floor", return_value=.002):
            previous = self.invoke("--rounds", "2")
        self.assertEqual(previous["best"]["method"], "initial")
        path = self.out / "state.json"
        state = read(path)
        for entry in state["history"]:
            del entry["gain_floor_mm"]
        del state["rejections"]
        dump(path, state)
        self.assertEqual(self.invoke("--status")["best"], state["history"][0])
        self.out = self.root / "precision"
        current = self.invoke("--rounds", "8")
        self.assertTrue(current["fit_within_tolerance"])
        self.assertTrue(current["check_within_tolerance"])
        self.assertFalse(current["accepted"])
        self.assertEqual(self.invoke("--status"), current)

    def test_tiny_quad_cap_precision_and_hard_rejections(self):
        # Unit-step coordinates create a nonzero cap that rounds onto the
        # quad's real diagonal. Its polygon area by itself is still positive.
        self.blend("""
import bpy, sys
from pathlib import Path
bpy.ops.wm.read_factory_settings(use_empty=True)
r = 2.**-12
y = .1875
mesh = bpy.data.meshes.new("Rim")
mesh.from_pydata([(.125,y,1.),(.125+r,y-2*r,1.),(.125+2*r,y,1.),
                  (.125+r,y+2.**-26,1.)], [], [(0,1,2,3)])
mesh.update()
obj = bpy.data.objects.new("Rim", mesh)
bpy.context.scene.collection.objects.link(obj)
bpy.ops.wm.save_as_mainfile(filepath=str(Path(sys.argv[-1])/"cap.blend"))
""")
        asset = self.root / "cap.blend"
        before = digest(asset)
        r = 2.**-12
        y = .1875
        p = [[.125,y,1.], [.125+r,y-2*r,1.], [.125+2*r,y,1.], [.125+r,y+2.**-26,1.]]
        for mode in ("roundoff", "excessive", "protected"):
            folder = self.out / mode
            folder.mkdir(parents=True)
            motion = [[r,0.,0.] for _ in p]
            motion[3][1] = -2.**-26
            if mode == "excessive":
                motion[3][0] += 2.**-16
            zones = []
            if mode == "protected":
                zones.append(dict(centre_m=p[0], radii_mm=[.01]*3, feather=.5))
            field = dict(points=p, offsets=motion, radius=r*.1, kernel="wendland", limit_m=.001)
            job = dict(mode="pins", objects=["Rim"], topology="quads", faces=1, save=True,
                       views=[], fields=[field], protect=zones, step_mm=1., max_total_m=.001)
            raw = refine.launch(asset, job, folder, 120)
            if mode == "roundoff":
                self.assertEqual(raw["precision_repairs"], {"Rim": 1})
                self.assertEqual(raw["counts"]["quads"], 1)
                self.blend("""
import bpy
mesh = bpy.data.objects["Rim"].data
mesh.calc_loop_triangles()
assert all(t.area > 0. for t in mesh.loop_triangles)
assert mesh.vertices[3].co.y == .1875 + 2.**-26
assert mesh.vertices[3].co.x == .125 + 2.*2.**-12
""", str(folder/"model.blend"))
            else:
                self.assertEqual(raw["rejection"]["code"], "degenerate")
                self.assertFalse((folder/"model.blend").exists())
        self.assertEqual(digest(asset), before)

    def test_replay_clamps_after_each_field(self):
        spec = refine.validate(self.spec, self.root)
        self.out.mkdir()
        fields = [dict(points=[[-.02, .01, 0]], offsets=[[dx, 0, 0]], radius=.01)
                  for dx in (.001, .001, -.001)]
        job = dict(spec, fields=fields, max_total_m=.001, save=False)
        raw = refine.launch(self.asset, job, self.out, 120)
        # Two positive fields saturate at 1 mm. The reverse starts from that cap.
        weight = np.exp(-.01) - np.exp(-9.)
        self.assertAlmostEqual(raw["peak_mm"], 1. - weight / (weight + .64), places=4)

    def test_no_automatic_acceptance(self):
        spec = fixture(self.root, shift=0., check=0.)
        for reason, count in (("no_check", 2), ("needs_review", 3)):
            with self.subTest(reason=reason):
                self.out = self.root / reason
                dump(self.path, dict(spec, views=spec["views"][:count]))
                result = self.invoke("--rounds", "1")
                self.assertEqual(result["reason"], reason)
                self.assertTrue(result["fit_within_tolerance"])
                self.assertFalse(result["accepted"])

    def test_cameras(self):
        for name in ("Copy", "Mirror"):
            with self.subTest(camera=name):
                self.spec["views"][-1]["camera"] = name
                self.out = self.root / name
                dump(self.path, self.spec)
                if name == "Copy":
                    with self.assertRaisesRegex(ValueError, "camera"):
                        self.invoke("--rounds", "1")
                else:
                    with self.assertRaises(RuntimeError):
                        self.invoke("--rounds", "1")
                    log, = self.out.glob("step-*/blender.log")
                    self.assertIn("camera transform", log.read_text(encoding="utf-8", errors="replace"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
