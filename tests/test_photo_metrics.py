# SPDX-License-Identifier: MIT
"""Offline numeric grids for native RGB samples and orthographic silhouettes."""
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zlib

import numpy as np
from PIL import Image

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/loopwright/scripts"))
from loopwright.photo_metrics import measure, region_masks, source_pixels, validate_contours


class Regions(unittest.TestCase):
    def test_absolute_centers_and_half_open_edges(self):
        box = [1.5, 2.5, 3.5, 4.5]
        polygon = [[1.5, 2.5], [3.5, 2.5], [3.5, 4.5], [1.5, 4.5]]
        masks = region_masks([1, 2, 4, 3], dict(box=box, polygon=polygon, reversed=polygon[::-1]))
        for m in masks.values():
            self.assertEqual(m.dtype, np.bool_)
            np.testing.assert_array_equal(m, [[1, 1, 0, 0], [1, 1, 0, 0], [0, 0, 0, 0]])

    def test_concave_and_diagonal_edges(self):
        regions = {"凹": [[0, 0], [4, 0], [4, 1], [1, 1], [1, 3], [4, 3], [4, 4], [0, 4]],
                   "斜": [[0, 0], [4, 0], [0, 4]]}
        masks = region_masks([0, 0, 4, 4], regions)
        np.testing.assert_array_equal(masks["凹"].sum(axis=1), [4, 1, 1, 4])
        np.testing.assert_array_equal(masks["斜"].sum(axis=1), [3, 2, 1, 0])

    def test_invalid_windows_and_allocation_bounds(self):
        for win in ([], [True, 0, 1, 2], [0, 0, 1., 2], [-1, 0, 2, 2], [0, 1, 3, 0],
                    [0, 0, 4097, 1], [0, 0, 1, 4097]):
            with self.subTest(window=win), self.assertRaises(ValueError):
                region_masks(win, {"a": [0, 0, 1, 1]})
        with self.assertRaises(ValueError):
            region_masks([0, 0, 4096, 4096], {str(i): [0, 0, 1, 1] for i in range(9)})

    def test_invalid_names_masks_and_polygons(self):
        valid = [1, 1, 3, 3]
        for v in (None, [], {}, {" ": valid}, {1: valid}, {"a": valid, "A": valid}):
            with self.subTest(groups=v), self.assertRaises(ValueError):
                region_masks([1, 1, 4, 4], v)
        bad = [
            "abcd", [], [1, 2, 3], [1, 1, 1, 1], [3, 3, 2, 2], [1, 1, 1.4, 1.4],
            [0, 1, 2, 3], [1, 1, 5.01, 3], [1, 1, float("nan"), 3], [1, 1, 3, float("inf")],
            [True, 1, 3, 3], [[1, 1], [2, 2]], [[1, 1], [2, 2], [3, 3]],
            [[1, 1], [4, 1], [3, 1], [1, 4]],                    # Backtracking edge
            [[1, 1], [4, 4], [1, 4], [5, 1]],                    # Crossing
            [[1, 1], [5, 1], [5, 5], [3, 1], [1, 5]],            # Vertex touches edge
            [[1, 1], [2, 4], [3, 2], [2, 4]],                    # Repeated vertex
            [[1, 1], [2, 2], [3, 4], [1, 5], [1, 6]],            # Outside
        ]
        for shape in bad:
            with self.subTest(shape=shape), self.assertRaises(ValueError):
                region_masks([1, 1, 4, 4], {"a": shape})


def png16(path, size, channels):
    """Pillow exposes true-color 16-bit PNG files as RGB or RGBA."""
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    w, h = size
    header = struct.pack(">IIBBBBB", w, h, 16, 2 if channels == 3 else 6, 0, 0, 0)
    rows = (b"\0" + b"\xff\xff" * (w * channels)) * h
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) +
                     chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


class PhotoMetrics(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.photo, self.frame, self.matte = (root / name for name in ("source.png", "view.png", "alpha.png"))
        self.window = [1, 2, 6, 5]
        self.regions = {"all": [1, 2, 7, 7]}
        Image.new("RGB", (10, 8)).save(self.photo)
        Image.new("RGB", (6, 5)).save(self.frame)
        rgba = np.zeros((5, 6, 4), np.uint8)
        rgba[1, 1:5, 3] = [127, 128, 0, 255]
        rgba[2, 0, 3] = rgba[3, -1, 3] = 255
        rgba[0, 3, 3] = rgba[-1, 4, 3] = 255
        Image.fromarray(rgba).save(self.matte)

    def score(self, **kwargs):
        return measure(self.photo, self.frame, self.window, self.regions, **kwargs)

    def test_native_pixels_no_unsigned_overflow(self):
        photo = Image.new("RGB", (10, 8))
        photo.putpixel((1, 2), (255, 0, 0))
        frame = Image.new("RGBA", (6, 5), (0, 0, 0, 255))
        frame.putpixel((1, 0), (0, 5, 5, 255))
        frame.putpixel((2, 0), (6, 0, 0, 255))
        photo.save(self.photo)
        frame.save(self.frame)
        self.regions["first"] = [1, 2, 5, 3]
        sample = source_pixels(self.photo, self.window)
        self.assertEqual(sample.shape, (5, 6, 3))
        self.assertEqual(sample.dtype, np.uint8)
        np.testing.assert_array_equal(sample[0, 0], [255, 0, 0])
        first = self.score()
        self.assertFalse(first["contours"])
        data = first["regions"]["first"]
        self.assertEqual(data["pixels"], 4)
        self.assertEqual(data["rgb_mae"], round(271 / 12, 7))
        self.assertEqual(data["normalized_rgb_percent"], round(100 * (1 - 271 / (12 * 255)), 6))
        self.assertAlmostEqual(data["p95_channel_error"], 118.05)
        self.assertEqual(data["all_rgb_equal_percent"], 25.)
        self.assertEqual(data["all_rgb_within_5_percent"], 50.)
        self.assertEqual(first["regions"]["all"]["pixels"], 30)
        json.dumps(first, allow_nan=False)

    def test_reference_is_read_in_file_space(self):
        for fmt in ("JPEG", "TIFF", "PNG"):
            with self.subTest(fmt=fmt):
                Image.new("RGB", (10, 8)).save(self.photo, fmt)
                self.assertEqual(self.score()["regions"]["all"]["normalized_rgb_percent"], 100)
        image = Image.new("RGBA", (10, 8), (0, 0, 0, 255))
        image.putpixel((0, 0), (0, 0, 0, 0))
        image.save(self.photo)
        self.assertEqual(self.score()["regions"]["all"]["all_rgb_equal_percent"], 100)
        image.putpixel((1, 2), (0, 0, 0, 254))
        image.save(self.photo)
        with self.assertRaises(ValueError):
            self.score()

    def test_missing_opaque_pixels_and_wrong_dimensions(self):
        for mode, size, fmt in (("RGBA", (6, 5), "PNG"), ("RGB", (5, 6), "PNG"),
                                ("RGB", (6, 5), "JPEG"), ("P", (6, 5), "PNG")):
            with self.subTest(mode=mode, size=size, fmt=fmt), self.assertRaises(ValueError):
                Image.new(mode, size).save(self.frame, fmt)
                self.score()
        Image.new("RGB", (6, 5)).save(self.frame, transparency=(0, 0, 0))
        with self.assertRaises(ValueError):
            self.score()
        with self.assertRaises(ValueError):
            measure(self.photo, self.photo, [0, 0, 10, 8], self.regions)
        Image.new("RGB", (6, 5)).save(self.frame)
        Image.new("RGB", (6, 6)).save(self.photo)
        with self.assertRaises(ValueError):
            self.score()

    def test_png_bit_depth_is_not_inferred_from_pillow_mode(self):
        for path, size, channels in ((self.frame, (6, 5), 3), (self.frame, (6, 5), 4),
                                     (self.photo, (10, 8), 3), (self.matte, (6, 5), 4)):
            with self.subTest(path=path, size=size, channels=channels):
                original = path.read_bytes()
                png16(path, size, channels)
                with self.assertRaisesRegex(ValueError, "8-bit"):
                    self.score(contours={"sample": {"side": "left", "points": [[1, 2]]}}, matte_path=self.matte)
                path.write_bytes(original)

    def test_all_four_edges_half_open_boundaries_and_scale(self):
        labels = {
            "a": {"side": "left", "points": [[2.25, 3.9], [3.25, 3.5]]},
            "b": {"side": "right", "points": [[6.5, 3]]},
            "c": {"side": "top", "points": [[3.8, 2.5]]},
            "d": {"side": "bottom", "points": [[3.1, 5]]},
        }
        r = self.score(contours=labels, matte_path=self.matte, pixels_per_m=2000)["contours"]
        self.assertTrue(all(data["complete"] and data["diagnostic_only"] for data in r.values()))
        self.assertEqual(r["a"]["points"][0]["observed_px"], 3)
        self.assertEqual(r["a"]["signed_mean_px"], .25)
        self.assertEqual(r["a"]["mae_px"], .5)
        self.assertEqual(r["a"]["signed_mean_mm"], .125)
        self.assertEqual(r["a"]["mae_mm"], .25)
        self.assertEqual(r["b"]["points"][0]["observed_px"], 6)
        self.assertEqual(r["b"]["signed_mean_px"], -.5)
        self.assertEqual(r["c"]["points"][0]["delta_mm"], .25)
        self.assertEqual(r["d"]["points"][0]["delta_mm"], -.5)

    def test_missing_and_clipped_do_not_count_as_zero(self):
        labels = {"a": {"side": "left", "points": [[2, 3], [2, 4], [2, 5.2]]},
                  "b": {"side": "right", "points": [[2, 4]]},
                  "c": {"side": "top", "points": [[4, 3]]},
                  "d": {"side": "bottom", "points": [[5, 2]]}}
        Image.new("RGBA", (6, 5)).save(self.matte)
        missing = self.score(contours=labels, matte_path=self.matte)["contours"]["a"]
        self.assertEqual(missing["missing"], 3)
        self.assertIsNone(missing["mae_px"])
        rgba = np.zeros((5, 6, 4), np.uint8)
        rgba[1, 2, 3] = rgba[2, 0, 3] = rgba[2, -1, 3] = 255
        rgba[0, 3, 3] = rgba[-1, 4, 3] = 255
        Image.fromarray(rgba).save(self.matte)
        result = self.score(contours=labels, matte_path=self.matte)["contours"]
        a = result["a"]
        self.assertFalse(a["complete"])
        self.assertEqual((a["count"], a["measured"], a["missing"], a["clipped"]), (3, 1, 1, 1))
        self.assertEqual([row["status"] for row in a["points"]], ["measured", "clipped", "missing"])
        self.assertEqual(a["mae_px"], 1)
        self.assertIsNone(a["mae_mm"])
        for name in ("b", "c", "d"):
            self.assertEqual(result[name]["clipped"], 1)
            self.assertIsNone(result[name]["signed_mean_px"])
        json.dumps(result, allow_nan=False)

    def test_contour_input_contract(self):
        ok = {"side": "left", "points": [[1, 2]]}
        for spec in ([], {"side": "diagonal", "points": [[1, 2]]}, {"side": "top", "points": []},
                     dict(ok, points=[[1, 2], [1, 2]]), dict(ok, points=[[1, 7]]),
                     dict(ok, points=[[7, 3]]), dict(ok, points=[[3, float("nan")]]),
                     dict(ok, unknown=True)):
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                validate_contours(self.window, {"a": spec})
        for args in ({"matte_path": self.matte}, {"contours": {"a": ok}},
                     {"contours": {"a": ok}, "matte_path": self.frame},
                     {"pixels_per_m": 0}, {"pixels_per_m": float("inf")}, {"pixels_per_m": True}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.score(**args)


if __name__ == "__main__":
    unittest.main()
