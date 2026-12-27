# SPDX-License-Identifier: MIT
"""Synthetic orthographic references with known dimensions. No Blender needed."""
import sys
import tempfile
from pathlib import Path
import unittest

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents" / "skills" / "loopwright" / "scripts"))
from loopwright.turnaround import analyze, compare


def person(path, view, margin=24, scale=1, waist=28, alpha=True):
    """400-unit height, front torso width 56 at the waist, side depth 48."""
    side = view == "side"
    mode, bg = ("RGBA", (0, 0, 0, 0)) if alpha else ("RGB", "#fafafa")
    img = Image.new(mode, (220*scale+margin*2, 400*scale+margin*2), bg)
    draw = ImageDraw.Draw(img)

    def shape(points, ellipse=False):
        pts = [((x+110)*scale+margin, y*scale+margin) for x, y in points]
        (draw.ellipse if ellipse else draw.polygon)(pts, fill="#33465e")

    shape([(-20, 0), (20, 50)], True)
    shape([(-10, 38), (10, 38), (10, 75), (-10, 75)])
    if side:
        shape([(-24, 65), (24, 65), (24, 202), (-24, 202)])
        shape([(-15, 199), (14, 199), (12, 383), (33, 392), (33, 399), (-13, 399)])
    else:
        shoulder = 56 if view == "front" else 55
        half = [(shoulder, 66), (shoulder, 91), (waist, 130), (waist, 157), (42, 173), (42, 202)]
        shape(half + [(-x, y) for x, y in reversed(half)])
        for sign in (1, -1):
            shape([(sign*x, y) for x, y in ((45, 68), (60, 74), (88, 184), (76, 187), (51, 90))])
            shape([(sign*x, y) for x, y in ((6, 198), (42, 198), (37, 399), (16, 399))])
    img.save(path)
    return str(path)


class TurnaroundTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()
        self.views = {name: person(self.folder / f"{name}.png", name, alpha=name != "back")
                      for name in ("front", "side", "back")}

    def test_known_measurements_and_separated_arms(self):
        report = analyze(self.views, self.folder)
        expected = {"shoulder": .28, "waist": .14, "hip": .21, "head": .10, "depth": .12}
        for key, value in expected.items():
            self.assertAlmostEqual(report["profile"][key], value, delta=.016)
        self.assertEqual(report["confidence"], "high")
        self.assertEqual(report["views"]["back"]["mode"], "flat_background")
        self.assertEqual(report["views"]["front"]["mode"], "alpha")
        row = report["samples"]["front"][34]
        self.assertEqual(row["runs"], 3)
        self.assertGreater(row["span"], row["center"] * 2)
        self.assertTrue(Path(report["images"][0]).is_file())

    def test_compare_normalizes_scale_and_measures_change(self):
        exact = compare(self.views, self.views, self.folder)
        self.assertEqual((exact["mean_iou"], exact["mean_error"]), (1, 0))
        self.assertEqual(exact["mean_outline_error"], 0)
        moved = {name: person(self.folder / f"large_{name}.png", name, margin=75, scale=2)
                 for name in self.views}
        scaled = compare(self.views, moved, self.folder)
        self.assertGreater(scaled["mean_iou"], .96)
        moved["front"] = person(self.folder / "wider.png", "front", waist=50)
        changed = compare(self.views, moved, self.folder)
        self.assertGreater(changed["views"]["front"]["error"], .05)
        self.assertGreater(changed["mean_outline_error"], 0)
        self.assertLess(changed["mean_iou"], scaled["mean_iou"])
        self.assertIn("身份", changed["metric"])
        for image in changed["images"]:
            self.assertEqual(Path(image).parent, self.folder)
            self.assertNotIn(image, exact["images"])
            with Image.open(image) as png:
                png.verify()

    def test_conflicts_reduce_confidence(self):
        self.views["back"] = person(self.folder / "wide.png", "back", waist=50)
        report = analyze(self.views, self.folder)
        self.assertEqual(report["confidence"], "low")
        self.assertTrue(report["warnings"])
        self.assertNotIn("waist", report["profile"])
        report = analyze(dict(self.views, side=self.views["front"]), self.folder)
        self.assertNotIn("depth", report["profile"])

    def test_reject_unusable_evidence_before_writing(self):
        blank = self.folder / "blank.png"
        Image.new("RGB", (300, 500), "white").save(blank)
        sheet = self.folder / "sheet.png"
        with Image.open(self.views["front"]) as person_image:
            canvas = Image.new("RGBA", (2*person_image.width, person_image.height))
            for x in (0, person_image.width):
                canvas.paste(person_image, (x, 0))
            canvas.save(sheet)
        block = self.folder / "rectangle.png"
        image = Image.new("L", (200, 500), 255)
        ImageDraw.Draw(image).rectangle((60, 50, 140, 449), fill=0)
        image.save(block)
        invalid = [{"front": self.views["front"]}, dict(self.views, side=str(blank)),
                   dict(self.views, front=str(sheet)), dict(self.views, side=str(block)),
                   dict.fromkeys(self.views, self.views["front"]), dict(self.views, back="missing.png")]
        for views in invalid:
            with self.subTest(views=views), self.assertRaises(ValueError):
                analyze(views, self.folder)
        with self.assertRaises(ValueError):
            compare(self.views, invalid[1], self.folder)
        self.assertFalse(list(self.folder.glob("overlay*")))
        self.assertFalse(list(self.folder.glob("turnaround*")))


if __name__ == "__main__":
    unittest.main()
