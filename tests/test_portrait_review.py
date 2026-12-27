# SPDX-License-Identifier: MIT
"""CPU Blender orthographic proofs with simulated 468-point inputs. No likeness claim."""
import argparse
import contextlib
import io
import json
from pathlib import Path
import os
import shutil
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from test_refine import BlenderPins as _Harness, CREATE as CAMERAS, fixture
from test_orthocheck import CREATE as BOXES
from loopwright import correspondence, orthocheck, portrait_review as review, refine
from loopwright.config import find_blender
from loopwright.store import read, dump, digest


def marks(detector, path, *args):
    p = np.full((468, 2), 100.)
    p[[33,133,362,263], 0] = [68,84,116,132]
    p[[61,291], 0] = [80,120]
    p[[13,14], 1] = [99,101]
    if not path.name.startswith("view-"):
        return p
    if path.stem == "view-02":
        raise ValueError("Simulated missing observation")
    p[33,0] += 3.
    p[13,1] -= 1.
    return 64. + (p-100.) * .128


class Portrait(unittest.TestCase):
    blend = classmethod(_Harness.blend.__func__)

    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="lw-portrait-")
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name).resolve()
        cls.blender = shutil.which(find_blender())
        if not cls.blender:
            raise RuntimeError("Set BLENDER_BIN to run the offline portrait regression")
        env = patch.dict(os.environ, LOOPWRIGHT_DEVICE="CPU", LOOPWRIGHT_THREADS="2")
        env.start()
        cls.addClassCleanup(env.stop)
        # Retain the real camera and material render paths. Only the detector is mocked.
        boxes = BOXES.split("bpy.ops.wm.save_as_mainfile")[0].replace("scale_length = .01", "scale_length = 1.")
        boxes += 'cube("Neck", (35,-40,146), (28,28,17), (.5,.4,.2,1))\n'
        boxes += "for obj in bpy.context.scene.objects: obj.location *= .01; obj.scale *= .01\n"
        cams = CAMERAS[CAMERAS.index("for name, location, angles"):]
        cls.blend(boxes + "from math import pi\nfrom pathlib import Path\nroot = Path(sys.argv[-1])\n" + cams)
        cli = argparse.ArgumentParser()
        subs = cli.add_subparsers(required=True)
        for module in (refine, orthocheck, review):
            module.commands(subs)
        cls.cli = cli
        cls.source = cls.root / "run"
        spec = dict(fixture(cls.root), mode="face", samples=1, size=128, objects=["Head","Neck"], faces=None)
        for view in spec["views"]:
            del view["pins"]
        path = cls.root / "spec.json"
        dump(path, spec)
        detector = cls.root / "simulated.task"
        detector.write_bytes(b"offline")
        with patch.object(correspondence, "face_detector", return_value=contextlib.nullcontext()), \
             patch.object(correspondence, "landmarks", side_effect=marks):
            cls.selected = refine.run(cli.parse_args(["refine", str(cls.root / "source.blend"), "--spec", str(path),
                                "--detector", str(detector), "--rounds", "1", "--output", str(cls.source)]))
        for target, options in (("head", ["--include", "Head", "Hair"]), ("body", [])):
            folder = cls.root / ("old-" + target)
            orthocheck.run(cli.parse_args(["inspect-ortho", cls.selected["model"], "--size", "128",
                                           "--samples", "1", "--portable", "--output", str(folder), *options]))
            shutil.copytree(folder, cls.root / target)

    def setUp(self):
        self.out = self.root / self._testMethodName
        self.args = self.cli.parse_args(["portrait", "--run", str(self.source), "--head", str(self.root/"head"),
                                         "--body", str(self.root/"body"), "--output", str(self.out)])

    def test_one_command_rechecks_both_sets_from_the_kept_model(self):
        args = self.cli.parse_args(["portrait", "--run", str(self.source), "--include", "Head", "Hair",
                                    "--size", "136", "--body-size", "144", "--samples", "1",
                                    "--side-view", "right", "--output", str(self.out)])
        r = review.run(args)
        self.assertEqual(r["model_sha256"], self.selected["sha256"])
        self.assertTrue(r["unmeasured_views"])
        self.assertFalse(r["accepted"])
        for role, edge in (("Head",136),("Body",144)):
            proof = read(self.out / role / "report.json")
            self.assertEqual(proof["size"], edge)
            self.assertEqual(proof["side_view"],"right")
            self.assertEqual(r["orthographic"][role.lower()]["report_sha256"],digest(self.out/role/"report.json"))
            for key in ("front","side","back"):
                self.assertEqual(proof["views"][key]["sha256"],digest(self.out/role/(key+".png")))
        with self.assertRaises(ValueError):
            review.run(args)

    def test_no_conflicting_evidence_options(self):
        self.args.include = ["Head"]
        with self.assertRaises(ValueError):
            review.run(self.args)
        self.args.include = None
        self.args.head = None
        with self.assertRaises(ValueError):
            review.run(self.args)
        self.assertFalse(self.out.exists())

    def test_all_landmarks_alert_is_independent_and_inclusive_at_limit(self):
        grouped = set().union(*correspondence.GROUPS.values(), *review.REGIONS.values())
        outside = sorted(set(range(468)) - grouped)
        self.assertTrue(outside)
        limit = read(self.root / "spec.json")["mean_mm"]
        for error, code in ((limit, 0), (limit + .0001, 3)):
            with self.subTest(error=error):
                def shifted(detector, path, *args):
                    p = marks(detector, self.root / "Front.png")
                    if not path.name.startswith("view-"):
                        return p
                    # Only the independent check camera moves, on points outside all regions.
                    if path.stem == "view-02":
                        p[outside,0] += error * 468 / len(outside)
                    return 64. + (p-100.) * .128

                run = self.root / f"all-points-{code}"
                with patch.object(correspondence, "face_detector", return_value=contextlib.nullcontext()), \
                     patch.object(correspondence, "landmarks", side_effect=shifted):
                    kept = refine.run(self.cli.parse_args(["refine", str(self.root/"source.blend"),
                        "--spec", str(self.root/"spec.json"), "--detector", str(self.root/"simulated.task"),
                        "--rounds", "1", "--output", str(run)]))
                out = self.root / f"review-{code}"
                args = self.cli.parse_args(["portrait", "--run", str(run), "--include", "Head", "Hair",
                        "--size", "128", "--body-size", "128", "--samples", "1", "--output", str(out)])
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(review.execute(args), code)
                report = read(out / "report.json")
                top = report["views"]["Top"]
                self.assertEqual(report["original_scores"], {k:kept["best"][k] for k in ("fit","check")})
                self.assertAlmostEqual(top["all_landmarks"]["mean_mm"], error, places=6)
                self.assertIs(top["over_all_landmarks"], code == 3)
                self.assertFalse(top["over_mean"] or top["over_original_regions"] or top["over_detail_regions"])
                self.assertEqual(report["over_threshold_views"], ["Top"] if code == 3 else [])
                self.assertFalse(report["accepted"] or report["missing_check"] or report["unmeasured_views"])

    def test_selects_retained_model_and_measures_pixels_in_millimetres(self):
        for role in ("head", "body"):
            directory = self.root / role
            proof = read(directory / "report.json")
            self.assertEqual(proof["asset"], Path(self.selected["model"]).name)
            for name, view in proof["views"].items():
                self.assertEqual(view["render"], name + ".png")
                self.assertEqual(digest(directory / view["render"]), view["sha256"])
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(review.execute(self.args), 3)
        report = read(self.out / "report.json")
        self.assertEqual(json.loads(stdout.getvalue()), report)
        self.assertNotIn(str(self.root), stdout.getvalue())
        self.assertNotIn("old-head", stdout.getvalue())
        self.assertFalse(report["accepted"])
        self.assertEqual(report["model_sha256"], self.selected["sha256"])
        self.assertEqual(report["unmeasured_views"], ["Top"])
        self.assertEqual(report["views"]["Top"]["role"], "check")
        self.assertEqual(report["over_threshold_views"], ["Front", "Side"])
        front = report["views"]["Front"]
        self.assertEqual(front["all_landmarks"]["count"], 468)
        self.assertEqual(front["regions"]["right_eye_corners"],
                         dict(count=2, mean_mm=1.5, p90_mm=2.7, max_mm=3.))
        self.assertEqual(front["regions"]["left_eye"]["mean_mm"], 0.)
        self.assertEqual(front["lengths"]["right_eye_width"], dict(source_mm=16., model_mm=13., delta_mm=-3.))
        self.assertEqual(front["lengths"]["lip_gap"], dict(source_mm=2., model_mm=3., delta_mm=1.))
        self.assertEqual(front["lengths"]["mouth_width"]["source_mm"], 40.)
        self.assertEqual(front["vector_errors_mm"]["right_eye_width"], 3.)
        self.assertIn("right_eye_width", front["over_vectors"])
        self.assertIn("lip_gap", front["over_vectors"])
        self.assertFalse(front["primary"])
        self.assertEqual(front["source_sha256"], digest(self.root / "Front.png"))
        self.assertIn("back_of_head", report["manual_review"])
        with self.assertRaisesRegex(ValueError, "new review"):
            review.run(self.args)

    def test_optional_iris_separates_eye_translation_and_missing_evidence(self):
        def with_iris(detector, path, *args, **kwargs):
            self.assertTrue(kwargs["with_iris"])
            result = marks(detector, path, *args)
            is_render = path.name.startswith("view-")
            scale = .128 if is_render else 1.
            rings = []
            for a,b in ((33,133),(362,263)):
                center = (result[a] + result[b]) / 2
                # Only the subject's left iris shifts. The right eye's corners
                # already differ because marks() displaces its outer corner.
                if is_render and a == 362:
                    center[0] += 1.5 * scale
                for u,v in ((0,0),(3,0),(0,-3),(-3,0),(0,3)):
                    rings.append(center + np.array([u,v])*scale)
            return np.vstack((result, rings))

        self.args.iris = True
        with patch.object(correspondence, "face_detector", return_value=contextlib.nullcontext()), \
             patch.object(correspondence, "landmarks", side_effect=with_iris):
            report = review.run(self.args)
        self.assertEqual(report["original_scores"]["fit"], self.selected["best"]["fit"])
        self.assertEqual(report["iris"]["unmeasured_views"], ["Top"])
        self.assertEqual(report["iris"]["over_threshold_views"], ["Front", "Side"])
        eyes = report["iris"]["views"]["Front"]["eyes"]
        self.assertEqual(eyes["right"]["center_delta_mm"], [1.5, 0.])
        self.assertEqual(eyes["right"]["relative_error_mm"], 0.)
        self.assertEqual(eyes["left"]["relative_delta_mm"], [1.5, 0.])
        self.assertEqual(eyes["left"]["apparent_diameter_delta_mm"], 0.)
        self.assertNotIn(str(self.root), json.dumps(report))

    def test_iris_incomplete_or_different_landmarks(self):
        from loopwright.iris_review import compare
        src = marks(None, self.root/"Front.png")
        measured = dict(target_px=src, measured_px=src)
        with self.assertRaisesRegex(ValueError, "rings"):
            compare({}, {}, src, src, measured, 1.)
        full = np.vstack((src, np.zeros((10, 2))))
        changed = full.copy()
        changed[33, 0] += .5
        with self.assertRaisesRegex(ValueError, "no longer match"):
            compare({}, {}, full, changed, measured, 1.)
        missing = compare(dict(centre=[100,100], pixels_per_m=1000.),
                          dict(size=200, span=.2), full, full, measured, 1.)
        self.assertFalse(missing["left"]["measured"] or missing["right"]["measured"])

    def test_reject_tampered_orthographic_proofs_and_missing_face(self):
        for role, change in (("body", "asset"), ("head", "axis"), ("head", "selection"),
                             ("body", "omission"), ("head", "face"), ("body", "png"),
                             ("body", "vertical"), ("head", "checks")):
            with self.subTest(change=change):
                original = self.root / role / "report.json"
                data = read(original)
                if change == "asset":
                    data["sha256"] = "0"*64
                if change == "axis":
                    data["views"]["front"]["look_axis"] = [0,-1,0]
                if change == "selection":
                    data["selection"] = "all"
                if change == "omission":
                    data["objects"].remove("Torso")
                if change == "face":
                    data["objects"].remove("Head")
                if change == "png":
                    data["views"]["side"]["sha256"] = "f"*64
                if change == "vertical":
                    data["views"]["back"]["horizon_y_px"] += 10
                if change == "checks":
                    data["checks"]["unclipped"] = False
                saved = original.read_bytes()
                try:
                    dump(original, data)
                    with self.assertRaises(ValueError):
                        review.run(self.args)
                    self.assertFalse(self.out.exists())
                finally:
                    original.write_bytes(saved)

    def test_reject_duplicate_pixels_even_if_hash_updated(self):
        path = self.root / "body" / "front.png"
        report = self.root / "body" / "report.json"
        saved = path.read_bytes(), report.read_bytes()
        try:
            data = read(report)
            meta = PngInfo()
            meta.add_text("camera", "reencoded")
            with Image.open(self.root / "head" / "front.png") as im:
                data["views"]["front"]["alpha_bounds_px"] = list(im.getchannel("A").getbbox())
                im.save(path, pnginfo=meta)
            data["views"]["front"]["sha256"] = digest(path)
            dump(report, data)
            with self.assertRaisesRegex(ValueError, "Duplicate pixels"):
                review.run(self.args)
        finally:
            path.write_bytes(saved[0])
            report.write_bytes(saved[1])

    def test_reject_stale_retained_pins(self):
        pins = Path(self.selected["model"]).parent / "pins.json"
        saved = pins.read_bytes()
        try:
            pins.write_bytes(b"{}")
            with self.assertRaises(ValueError):
                review.run(self.args)
        finally:
            pins.write_bytes(saved)


del _Harness
if __name__ == "__main__":
    unittest.main(verbosity=2)
