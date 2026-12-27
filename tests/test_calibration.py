# SPDX-License-Identifier: MIT
"""Offline numerical calibration checks. No reference images are made from a BLEND."""
import argparse
from copy import deepcopy
import io
from contextlib import nullcontext, redirect_stdout
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".agents" / "skills" / "loopwright" / "scripts"))
from loopwright import calibration, correspondence, refine
from loopwright.config import find_blender
from loopwright.store import digest, dump, read


# Independent numerical control points. The PNGs are distinct placeholders
# to exercise file identity and pixel bounds, never measurements of resemblance.
XYZ = np.array([[-.12, -.11, 1.12], [.12, -.07, 1.13], [.09, .05, .91],
                [-.04, .09, 1.07], [.05, .08, 1.12], [-.11, .064, .93],
                [-.02, -.01, .98], [.076, -.10, .89], [.086, -.03, 1.08]])


def measurements(angle, xyz=XYZ):
    axes = np.array([[np.cos(angle), np.sin(angle), 0.], [0., 0., -1.]])
    uv = (xyz - [0., 0., 1.]) @ axes.T * 830 + [158.5, 133.1]
    return [dict(xyz=p.tolist(), xy=q.tolist()) for p, q in zip(xyz, uv)]


def fixture(root):
    views = []
    for i, angle in enumerate((0., .65, -.63)):
        image = root / f"photo-{i}.png"
        Image.new("RGB", (320, 280), (90 * i, 42, 139)).save(image)
        views.append(dict(camera=f"Camera-{i}", source=image.name, role="fit" if i < 2 else "check",
                          anchors=measurements(angle), exposure=1.1))
    return dict(mode="face", span_m=.46, objects=["Cube"], views=views,
                size=512, samples=9, mean_mm=1.2, region_mm=2.4)


class NumericFit(unittest.TestCase):
    def test_six_world_controls_and_pixel_handedness(self):
        marks = measurements(.79)[:6]
        result = calibration.solve(marks, .4)
        r = np.array(result["rotation"])
        np.testing.assert_allclose(r.T @ r, np.eye(3), atol=1e-10)
        self.assertAlmostEqual(np.linalg.det(r), 1.)
        self.assertAlmostEqual(result["pixels_per_m"], 830)
        world = XYZ[:6] - result["location"]
        projected = (world @ r[:, :2]) * [830, -830] + result["centre"]
        np.testing.assert_allclose(projected, [m["xy"] for m in marks], atol=1e-7)
        self.assertTrue((world @ r[:, 2] < 0).all())
        self.assertEqual(result["excluded"], [])

    def test_robust_to_mislabeled_control_and_noise(self):
        marks = measurements(.33)
        for i, item in enumerate(marks):
            item["xy"][1] += float(.36 * np.sin(i))
        marks[1]["xy"] = [14., 205.]
        result = calibration.solve(marks, .4)
        self.assertIn(1, result["excluded"])
        self.assertLess(result["inlier_rms_px"], .45)
        self.assertGreater(result["rms_px"], 35.)
        self.assertAlmostEqual(result["pixels_per_m"], 830, delta=2.)
        self.assertEqual(result, calibration.solve(marks, .4))

    def test_rejects_degeneracy_and_bad_data(self):
        marks = measurements(.5)
        bad = [marks[:5], marks[:-1] + [marks[0]]]
        for axis, value in (("xyz", [1., 1., float("nan")]), ("xy", [True, 13.]),
                            ("xy", [4., float("inf")]), ("xyz", [1., 2.])):
            bad.append([dict(marks[0], **{axis: value})] + marks[1:])
        bad.append([dict(m, xyz=m["xyz"][:2] + [0.]) for m in marks])
        bad.append([dict(m, xy=[i, i]) for i, m in enumerate(marks)])
        bad.append([dict(m, xy=[80 + (i * 73) % 95, 30 + (i * 33) % 79]) for i, m in enumerate(marks)])
        for points in bad:
            with self.subTest(first=points[0]), self.assertRaises(ValueError):
                calibration.solve(points, .4)
        for span in (0., -1., float("inf"), None):
            with self.assertRaises(ValueError):
                calibration.solve(marks, span)


class Manifest(unittest.TestCase):
    def test_pass_through_and_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            doc = fixture(root)
            for view in doc["views"]:
                view["pins"] = [dict(group="test", vertex=1, object="Cube", xy=[173, 101])]
            doc["mode"] = "pins"
            original = deepcopy(doc)
            spec, report = calibration.prepare(doc, root)
            self.assertEqual(original, doc)
            self.assertEqual(spec, refine.validate(spec, root))
            self.assertNotIn("span_m", spec)
            self.assertEqual(spec["samples"], doc["samples"])
            for raw, view in zip(doc["views"], spec["views"]):
                self.assertNotIn("anchors", view)
                self.assertEqual(raw["pins"], view["pins"])
                self.assertEqual(raw["role"], view["role"])
                self.assertEqual(raw["exposure"], view["exposure"])
                source = root / raw["source"]
                self.assertEqual(view["sha256"], digest(source))
                self.assertEqual(report["views"][view["camera"]]["source_sha256"], digest(source))

    def test_bad_views(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = fixture(root)
            for change in ({"centre": [0, 0]}, {"sha256": "00"}, {"anchors": measurements(.65)},
                           {"anchors": measurements(.644)}, {"camera": "Camera-2"}):
                doc = deepcopy(raw)
                doc["views"][0].update(change)
                with self.subTest(change=change), self.assertRaises(ValueError):
                    calibration.prepare(doc, root)
            doc = deepcopy(raw)
            for point in doc["views"][0]["anchors"]:
                point["xy"][0] += 320
            with self.assertRaisesRegex(ValueError, "anchor x"):
                calibration.prepare(doc, root)


def detected(angle):
    # Analytic detector output, independent of Blender. Camera x runs right,
    # y down and z away. Z is measured in the same pixel units as x.
    rng = np.random.default_rng(25)
    points = rng.uniform([-.071, -.035, -.121], [.071, .061, .055], (468, 3))
    points[[33, 133, 362, 263]] = [[x, 0., 0.] for x in (-.046, -.0186, .0186, .046)]
    points[[9, 152, 1]] = [[0, 0, .016], [0, 0, -.118], [0, -.043, -.037]]
    c, s = np.cos(angle), np.sin(angle)
    return points @ np.array([[c, 0., -s], [s, 0., c], [0., -1., 0.]]) * 720 + [155, 128, 0]


class AutomaticFace(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)
        self.task = self.root / "local.task"
        self.task.write_bytes(b"test-only detector sentinel")
        self.doc = fixture(self.root)
        self.doc["face_frame"] = dict(eye_midpoint_m=[.005, -.0843, 1.744], eye_distance_mm=64.6)
        self.frames = {}
        for v, yaw in zip(self.doc["views"], (0., 1.05, -.8)):
            del v["anchors"]
            self.frames[v["source"]] = detected(yaw)
        self.doc["views"][0]["crop"] = [5, 10, 305, 260]

    def infer(self, detector=None):
        def observe(engine, path, crop, exposure, *, with_depth=False):
            self.assertTrue(with_depth)
            self.assertEqual(exposure, 1.1)
            if path.name == "photo-0.png":
                self.assertEqual(crop, [5, 10, 305, 260])
            return self.frames[path.name]
        with patch("loopwright.config.resource", return_value=self.task), \
                patch.object(correspondence, "face_detector", return_value=nullcontext(object())), \
                patch.object(correspondence, "landmarks", side_effect=observe):
            return calibration.prepare(self.doc, self.root, detector)

    def test_frame_distance_and_inference_provenance(self):
        original = deepcopy(self.doc)
        spec, report = self.infer()
        self.assertEqual(self.doc, original)
        self.assertEqual(spec, refine.validate(spec, self.root))
        self.assertNotIn("face_frame", spec)
        guide = report["guide"]
        self.assertTrue(guide["inferred"])
        self.assertNotIn("primary_view", guide)
        self.assertNotIn("expression", guide)
        self.assertEqual(guide["detector_sha256"], digest(self.task))
        self.assertEqual(guide["fit_cameras"], ["Camera-0", "Camera-1"])
        self.assertEqual(set(guide["anchor_indices"]), set(guide["fit_cameras"]))
        points = np.asarray(guide["xyz_m"])
        self.assertEqual(points.shape, (468, 3))
        eyes = points[[33, 133, 362, 263]].reshape(2, 2, 3).mean(axis=1)
        np.testing.assert_allclose(eyes.mean(axis=0), [.005, -.0843, 1.744], atol=1e-9)
        self.assertAlmostEqual(np.linalg.norm(eyes[1] - eyes[0]), .0646)
        self.assertLess(points[1, 1], eyes[0, 1])
        self.assertGreater(points[9, 2], points[152, 2])
        # A 60 degree oblique image must not double the inferred width.
        self.assertLess(np.ptp(points[:, 0]), .143)
        for view in report["views"].values():
            self.assertAlmostEqual(view["pixels_per_m"], 720)
            self.assertLess(view["rms_px"], 1e-7)
            self.assertEqual(len(view["anchors"]), 54)

    def test_check_cannot_change_fit_even_if_first(self):
        _, initial = self.infer()
        self.doc["views"].insert(0, self.doc["views"].pop())
        self.frames["photo-2.png"][:, 2] *= -70.
        self.frames["photo-2.png"][:, 0] += 12.
        _, other = self.infer(self.task)
        self.assertEqual(initial["guide"], other["guide"])
        for key in ("Camera-0", "Camera-1"):
            self.assertEqual(initial["views"][key], other["views"][key])
        self.assertAlmostEqual(other["views"]["Camera-2"]["centre"][0] -
                               initial["views"]["Camera-2"]["centre"][0], 12.)

    def test_median_resists_one_distorted_fit(self):
        self.doc["views"][2]["role"] = "fit"
        _, baseline = self.infer()
        self.frames["photo-2.png"][234] += [200, -80, 100]
        _, changed = self.infer()
        np.testing.assert_allclose(changed["guide"]["xyz_m"], baseline["guide"]["xyz_m"], atol=1e-9)

    def test_primary_preserves_asymmetric_contours_without_moving_cameras(self):
        for index, distance in ((0, 48.), (1, 74.)):
            with self.subTest(primary=index):
                name = f"Camera-{index}"
                self.doc["primary_view"] = name
                self.doc["face_frame"]["eye_distance_mm"] = distance
                self.frames["photo-0.png"] = detected(0.)
                self.frames["photo-1.png"] = detected(1.05)
                target = self.frames[f"photo-{index}.png"]
                other = self.frames[f"photo-{1-index}.png"]
                _, baseline = self.infer()
                # Opposing lid and lip openings, a raised brow, uneven smile
                # and a moving jaw. Only the other photo's chin axis changes.
                target[[159, 55, 61, 291], :2] += [[1, 2], [0, -3], [-2, -3], [1, 0]]
                other[[159, 145, 13, 14, 158, 385], 1] += [8, -8, -6, 6, 4, -3]
                other[152, 2] += 20
                spec, result = self.infer()
                self.assertEqual(spec["primary_view"], name)
                self.assertEqual(result["guide"]["primary_view"], name)
                for key, cam in result["views"].items():
                    before = baseline["views"][key]
                    np.testing.assert_allclose(cam["rotation"], before["rotation"], atol=1e-10)
                    np.testing.assert_allclose(cam["centre"], before["centre"], atol=1e-8)
                    self.assertAlmostEqual(cam["pixels_per_m"], before["pixels_per_m"])
                cam = result["views"][name]
                xyz = np.array(result["guide"]["xyz_m"])
                rotation = np.array(cam["rotation"])
                pixels = xyz @ rotation[:, :2] * [cam["pixels_per_m"], -cam["pixels_per_m"]]
                for a, b in ((159, 145), (386, 374), (55, 133), (61, 291), (13, 14), (61, 13)):
                    np.testing.assert_allclose(pixels[a] - pixels[b], target[a, :2] - target[b, :2],
                                               atol=1e-8)
                eyes = xyz[[33, 133, 362, 263]].reshape(2, 2, 3).mean(axis=1)
                self.assertAlmostEqual(np.linalg.norm(eyes[1] - eyes[0]), distance * .001)
                self.assertAlmostEqual(result["guide"]["expression"]["limit_mm"], distance * .25)

    def test_oblique_primary_does_not_supply_feature_depth(self):
        self.doc["primary_view"] = "Camera-1"
        # Two fits can only average depth. A third agreeing fit rejects one outlier.
        for role, noise, expected_depth in (("check", 8., -4.), ("fit", 120., 0.)):
            with self.subTest(third_view=role):
                self.doc["views"][2]["role"] = role
                self.frames["photo-1.png"] = detected(1.05)
                _, before = self.infer()
                self.frames["photo-1.png"][13] += [3., 4., noise]
                _, result = self.infer()
                cam = result["views"]["Camera-1"]
                change = np.subtract(result["guide"]["xyz_m"][13], before["guide"]["xyz_m"][13])
                local = change @ cam["rotation"] * cam["pixels_per_m"]
                np.testing.assert_allclose(local, [3., -4., expected_depth], atol=1e-8)

    def test_primary_bad_corners_and_clipped_or_outlying_points_keep_consensus(self):
        self.doc["views"][2]["role"] = "fit"
        self.doc["primary_view"] = "Camera-0"
        _, before = self.infer()
        main = self.frames["photo-0.png"]
        main[61, 0] += 45
        main[13, 1] += 2
        main[159, 0] = 2  # Inside the source image, outside its crop.
        main[386, 1] += 30
        _, result = self.infer()
        np.testing.assert_allclose(result["guide"]["xyz_m"], before["guide"]["xyz_m"], atol=1e-9)
        regions = result["guide"]["expression"]["regions"]
        self.assertEqual(regions["mouth"]["used_indices"], [])
        self.assertEqual(regions["mouth"]["unusable_origin_indices"], [61])
        self.assertIn(159, regions["right_eye"]["skipped_indices"])
        self.assertIn(386, regions["left_eye"]["skipped_indices"])

    def test_primary_ignores_check_even_when_clipped_and_first(self):
        self.doc["primary_view"] = "Camera-1"
        _, baseline = self.infer()
        self.doc["views"].insert(0, self.doc["views"].pop())
        check = self.frames["photo-2.png"]
        check[:, 2] *= -200.
        check[[159, 13, 14], 1] += [20, 30, -20]
        check[10, 0] = -5
        _, changed = self.infer()
        self.assertEqual(baseline["guide"], changed["guide"])
        for key in ("Camera-0", "Camera-1"):
            self.assertEqual(baseline["views"][key], changed["views"][key])
        self.doc["primary_view"] = "Camera-2"
        with self.assertRaisesRegex(ValueError, "primary_view"):
            self.infer()

    def test_invalid_depth_or_frame(self):
        with self.assertRaisesRegex(ValueError, "detector"):
            self.infer(self.root / "not-a-task")
        for frame in (detected(.25)[:, :2], detected(.1) * [1, 1, -1], np.full((468, 3), np.nan),
                      np.zeros((468, 3)), detected(1.05), detected(1.03)):
            with self.subTest(shape=frame.shape), self.assertRaises(ValueError):
                self.frames["photo-0.png"] = frame
                self.infer()
        self.frames["photo-0.png"] = detected(0)
        self.doc["views"][0]["anchors"] = measurements(.2)
        with self.assertRaisesRegex(ValueError, "mix"):
            self.infer()
        del self.doc["views"][0]["anchors"]
        for bad in (None, {}, dict(eye_midpoint_m=[0, 1], eye_distance_mm=62),
                    dict(eye_midpoint_m=[0, 0, 1], eye_distance_mm=-1)):
            self.doc["face_frame"] = bad
            with self.assertRaises(ValueError):
                self.infer()


@unittest.skipUnless(shutil.which(find_blender()), "Requires Blender")
class BlenderWorker(unittest.TestCase):
    def test_cameras_only_and_refine_round_trip(self):
        # Keep Blender's existing factory asset solely as a geometry sentinel.
        # Never render it or use its vertices as camera controls.
        with tempfile.TemporaryDirectory(prefix="lw-cal-") as tmp:
            root = Path(tmp)
            asset = root / "input.blend"
            doc = fixture(root)
            dump(root / "measurements.json", doc)
            cli = [shutil.which(find_blender()), "-b", "--factory-startup", "--disable-autoexec",
                   "--offline-mode", "--python-exit-code", "17"]
            init = ("import bpy; bpy.data.objects.remove(bpy.data.objects['Camera'],do_unlink=True);"
                    f"bpy.ops.wm.save_as_mainfile(filepath={str(asset)!r})")
            subprocess.run(cli + ["--python-expr", init], check=True, stdout=subprocess.PIPE, timeout=90)
            before = digest(asset)
            parser = argparse.ArgumentParser()
            calibration.commands(parser.add_subparsers())
            out = root / "new"
            args = parser.parse_args(["calibrate", str(asset), "--spec", str(root / "measurements.json"),
                                      "--output", str(out)])
            with redirect_stdout(io.StringIO()):
                self.assertEqual(calibration.execute(args), 0)
            self.assertEqual(before, digest(asset))
            model = out / "calibrated.blend"
            report = read(out / "report.json")
            self.assertEqual(report["sha256"], digest(model))
            spec = refine.validate(read(out / "spec.json"), out)
            self.assertEqual(spec["views"][2]["role"], "check")
            self.assertEqual(len(report["views"]), 3)
            with self.assertRaises(ValueError):
                calibration.run(args)
            # The actual refine worker reads the saved camera transforms and
            # mesh coordinates in pins mode. It doesn't render or deform here.
            probe = root / "readback"
            probe.mkdir()
            for view in spec["views"]:
                view["pins"] = [dict(object="Cube", group="corners", vertex=i, xy=[100, 100])
                                for i in range(8)]
            request = dict(spec, mode="pins", fields=[], max_total_m=.002, save=False, seen_geometry={})
            result = refine.launch(model, request, probe, 90)
            self.assertEqual(result["counts"]["quads"], 6)
            self.assertEqual(result["peak_mm"], 0)
            for key, cam in result["views"].items():
                self.assertAlmostEqual(cam["span"], .46)
                expected = np.asarray(report["views"][key]["rotation"])[:, :2].T * [[1], [-1]]
                np.testing.assert_allclose(cam["axes"], expected, atol=2e-6)
                seen = (np.asarray(cam["points"]) / cam["size"] - .5) * cam["span"]
                world = seen + np.asarray(cam["axes"]) @ cam["location"]
                np.testing.assert_allclose(np.abs(world[:, 1]), np.ones(8), atol=1e-6)
            args.asset = str(model)
            args.output = str(root / "occupied")
            with self.assertRaisesRegex(RuntimeError, "already in use"):
                calibration.run(args)
            self.assertEqual(report["sha256"], digest(model))


if __name__ == "__main__":
    unittest.main()
