# SPDX-License-Identifier: MIT
"""Real CPU Blender renders with simulated landmarks. No photos or detector download."""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from test_refine import BlenderPins as _Harness, CREATE, fixture
from loopwright import correspondence, occlusion, refine
from loopwright.session import parser
from loopwright.store import digest, dump, read


def marks(engine, path, *args):
    if not path.name.startswith("view-"):
        return np.full((468, 2), 100.)
    points = np.full((468, 2), 64.)
    i = int(path.stem[-2:])
    shift_mm = ([4., 1., 2.] if path.parent.name.startswith("step-") else [1., 3., 2.])[i]
    points[correspondence.GROUPS["jaw"], 0] += shift_mm * .128
    points[33, 1] += shift_mm * .128
    return points


class Visibility(unittest.TestCase):
    blend = classmethod(_Harness.blend.__func__)
    setup_fixture = classmethod(_Harness.setUpClass.__func__)

    @classmethod
    def setUpClass(cls):
        cls.setup_fixture()
        # The second panel glows in front of the first, so hiding it must change the image.
        cls.blend(CREATE.replace("ob.data.materials.append(mat)", """
bsdf = mat.node_tree.nodes['Principled BSDF']
bsdf.inputs['Emission Color'].default_value = (1, 0, 0, 1)
bsdf.inputs['Emission Strength'].default_value = 2
ob.location.y -= .05
ob.data.materials.append(mat)
"""))
        for mock in (patch.object(correspondence, "face_detector", side_effect=lambda _: contextlib.nullcontext()),
                     patch.object(correspondence, "landmarks", side_effect=marks),
                     patch.dict(os.environ, LOOPWRIGHT_DEVICE="CPU", LOOPWRIGHT_THREADS="2")):
            mock.start()
            cls.addClassCleanup(mock.stop)
        cls.run_dir = cls.root / "face"
        cls.detector = cls.root / "offline.task"
        cls.detector.write_bytes(b"simulated detector")
        spec = dict(fixture(cls.root), mode="face", samples=1, size=128)
        for view in spec["views"]:
            del view["pins"]
        path = cls.root / "spec.json"
        dump(path, spec)
        cls.baseline = refine.run(parser("rt").parse_args(
            ["refine", str(cls.asset), "--spec", str(path), "--detector", str(cls.detector),
             "--output", str(cls.run_dir), "--rounds", "1"]))
        cls.cli = argparse.ArgumentParser()
        occlusion.commands(cls.cli.add_subparsers(required=True))

    def args(self, name="diagnostic", hide=("Other",), *flags):
        return self.cli.parse_args(["occlusion", "--run", str(self.run_dir), "--hide", *hide,
                                    "--output", str(self.root / name), *map(str, flags)])

    def test_real_visibility_and_signed_differences_without_saving(self):
        files = [self.asset, *[p for p in self.run_dir.rglob("*") if p.is_file()]]
        before = {str(p): digest(p) for p in files}
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(occlusion.execute(self.args()), 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result, read(Path(result["report"])))
        self.assertTrue(result["diagnostic_only"])
        self.assertFalse(result["accepted"])
        self.assertEqual(result["sha256"], self.baseline["sha256"])
        self.assertEqual((result["size"], result["samples"]), (128, 1))
        front = result["views"]["Front"]
        self.assertEqual(front["groups"]["jaw"], {"full_mm": 4., "hidden_mm": 1., "delta_mm": -3.})
        self.assertEqual(front["features"]["vectors_mm"]["right_eye_width"]["delta_mm"], -3.)
        self.assertEqual(front["features"]["regions_mm"]["right_eye_corners"]["delta_mm"], -1.5)
        self.assertLess(front["features"]["groups_mm"]["eyes"]["delta_mm"], 0.)
        self.assertEqual(result["views"]["Side"]["groups"]["jaw"]["delta_mm"], 2.)
        self.assertEqual(result["views"]["Top"]["role"], "check")
        with Image.open(front["full_render"]) as full, Image.open(front["hidden_render"]) as hidden:
            self.assertEqual(full.size, hidden.size)
            self.assertNotEqual(full.convert("RGB").tobytes(), hidden.convert("RGB").tobytes())
        self.assertFalse(list((self.root / "diagnostic").glob("*.blend")))
        self.assertEqual({str(p): digest(p) for p in files}, before)
        with self.assertRaisesRegex(ValueError, "new output"):
            occlusion.run(self.args())

    def test_missing_detection_is_not_zero_error(self):
        def missing(engine, path):
            if path.name == "view-00.png":
                raise ValueError("No visible face")
            return marks(engine, path)
        with patch.object(correspondence, "landmarks", side_effect=missing), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(occlusion.execute(self.args("missing", ("Other",), "--detector", self.detector)), 3)
        result = read(self.root / "missing" / "report.json")
        self.assertFalse(result["complete"])
        self.assertIsNone(result["views"]["Front"]["groups"]["jaw"]["delta_mm"])
        self.assertIsNone(result["views"]["Front"]["features"]["vectors_mm"]["right_eye_width"]["delta_mm"])
        self.assertEqual(result["views"]["Side"]["groups"]["jaw"]["delta_mm"], 2.)

    def test_reject_protected_objects_wrong_detector_and_stale_targets(self):
        other = self.root / "other.task"
        other.write_bytes(b"different")
        with patch.object(refine, "launch", side_effect=AssertionError("Unexpected rendering")):
            for args in (self.args("invalid", ("Panel",)), self.args("invalid", ("Other", "Other")),
                         self.args("invalid", ("Other",), "--detector", other), self.args("face/sub")):
                with self.assertRaises(ValueError):
                    occlusion.run(args)
            path = Path(self.baseline["model"]).parent / "pins.json"
            original = path.read_bytes()
            try:
                path.write_bytes(b"{}")
                with self.assertRaises(ValueError):
                    occlusion.run(self.args("invalid"))
            finally:
                path.write_bytes(original)

    def test_worker_rejects_nonmesh_and_missing_names(self):
        for name in ("Front", "NoSuchMesh"):
            with self.assertRaises(RuntimeError):
                occlusion.run(self.args("bad-" + name, (name,)))
            out = self.root / ("bad-" + name)
            self.assertIn("renderable mesh", (out / "blender.log").read_text(encoding="utf-8", errors="replace"))
            self.assertFalse((out / "report.json").exists())

    def test_pins_run_is_refused_before_rendering(self):
        spec = self.root / "anchors.json"
        dump(spec, fixture(self.root))
        pins = self.root / "pins"
        refine.run(parser("rt").parse_args(["refine", str(self.asset), "--spec", str(spec),
                                           "--rounds", "1", "--output", str(pins)]))
        args = self.args("not-a-face")
        args.run = str(pins)
        with patch.object(refine, "launch", side_effect=AssertionError("Unexpected rendering")):
            with self.assertRaisesRegex(ValueError, "face refinement"):
                occlusion.run(args)

    def test_worker_never_saves_hidden_geometry(self):
        asset = Path(self.baseline["model"])
        job = read(asset.parent / "request.json")
        job.update(occlusion_hide=["Other"], save=True)
        out = self.root / "forbidden"
        out.mkdir()
        with self.assertRaises(RuntimeError):
            refine.launch(asset, job, out, 120)
        self.assertIn("render-only", (out / "blender.log").read_text(encoding="utf-8", errors="replace"))
        self.assertFalse((out / "model.blend").exists())

    def test_camera_drift_is_rejected(self):
        original = read(Path(self.baseline["model"]).parent / "observations.json")
        raw = json.loads(json.dumps(original))
        raw["views"]["Front"]["span"] *= 2
        with self.assertRaisesRegex(ValueError, "Camera changed"):
            occlusion._measure(dict(views=[dict(camera="Front")]), {}, original, raw, {}, None, None, None)


del _Harness
if __name__ == "__main__":
    unittest.main(verbosity=2)
