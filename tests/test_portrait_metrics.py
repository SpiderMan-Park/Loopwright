# SPDX-License-Identifier: MIT
"""Projection diagnostics with known source and camera scales, independent of Blender."""
import json
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/loopwright/scripts"))
from loopwright import portrait_review as review


class PortraitMetrics(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(mean_mm=1., region_mm=3., primary_view="A")
        self.view = dict(camera="A", role="fit", source="original.png", sha256="a" * 64,
                         centre=[400, 321], pixels_per_m=2000)
        self.cam = dict(span=1., size=500)
        self.source = np.tile([400., 321.], (468, 1))
        # The outer eye span is 160 source pixels, or 80 mm. Its horizontal part is only 96 px.
        self.source[33] -= [48, 64]
        self.source[263] += [48, 64]
        self.render = 250. + (self.source - [400, 321]) * .25

    def project(self):
        marks = dict(target_px=self.source.tolist(),
                     measured_px=self.render.tolist() if self.render is not None else None)
        return review._view(self.view, self.cam, marks, self.cfg, "b" * 64)

    def test_source_pixels_and_tilted_normalization_with_inclusive_counts(self):
        # One render pixel is two millimetres, or four original pixels.
        self.render[:, 0] += .4
        self.render[:6, 0] += .1
        self.render[6, 0] += .1000001
        self.render[55] += [1.1, 2.]
        mean = (460 * .8 + 6 + 1.0000002 + 5) / 468
        row = self.project()
        s = row["all_landmarks"]
        self.assertEqual(s["count"], 468)
        self.assertAlmostEqual(s["mean_mm"], mean, places=6)
        self.assertAlmostEqual(s["mean_source_px"], mean * 2, places=6)
        self.assertEqual((s["median_mm"], s["p90_mm"], s["max_mm"], s["max_point"]), (.8, .8, 5., 55))
        self.assertEqual(s["within_one_mm"], 466)
        self.assertEqual(s["outer_eye_span_mm"], 80.)
        self.assertTrue(s["nme_measured"])
        self.assertAlmostEqual(s["normalized_mean_error_percent"], 100 * mean / 80, places=6)
        self.assertEqual(s["within_one_percent_of_outer_eye_span"], 460)
        self.assertFalse(row["over_all_landmarks"])

    def test_denominator_uses_source_even_when_render_eyes_move(self):
        self.render[263] += [1.5, 2.]
        s = self.project()["all_landmarks"]
        self.assertEqual(s["outer_eye_span_mm"], 80.)
        self.assertEqual(s["max_point"], 263)
        self.assertAlmostEqual(s["normalized_mean_error_percent"], 100 * 5 / (468 * 80), places=6)
        self.assertEqual(s["within_one_mm"], 467)

    def test_degenerate_outer_eyes_leave_projected_measures_intact(self):
        for gap_px in (0., .99, 1.):
            with self.subTest(gap=gap_px):
                self.source[263] = self.source[33] + [gap_px, 0]
                self.render = 250. + (self.source - [400, 321]) * .25
                row = self.project()
                s = row["all_landmarks"]
                self.assertTrue(row["measured"])
                self.assertEqual(s["within_one_mm"], 468)
                self.assertEqual(s["mean_source_px"], 0.)
                if gap_px < 1.:
                    self.assertFalse(s["nme_measured"])
                    self.assertIsNone(s["normalized_mean_error_percent"])
                    self.assertIsNone(s["within_one_percent_of_outer_eye_span"])
                    self.assertIn("pixel", s["nme_issue"])
                else:
                    self.assertTrue(s["nme_measured"])
                    self.assertEqual(s["normalized_mean_error_percent"], 0.)
                    self.assertEqual(s["within_one_percent_of_outer_eye_span"], 468)
                json.dumps(row, allow_nan=False)

    def test_roles_do_not_mix_or_treat_missing_views_as_perfect(self):
        views = {"A": self.project()}
        self.render[:, 1] += 1.
        self.view.update(camera="B")
        views["B"] = self.project()
        before = review._landmarks_by_role(views)
        self.assertEqual(before["fit"]["mean_mm"], 1.)
        self.assertEqual(before["fit"]["normalized_mean_error_percent"], 1.25)
        self.assertIsNone(before["check"]["mean_mm"])
        self.view.update(camera="C", role="check")
        self.source[263] = self.source[33]
        self.render[263] = self.render[33]
        views["C"] = self.project()
        self.view.update(camera="D")
        self.render = None
        views["D"] = self.project()
        self.assertNotIn("all_landmarks", views["D"])
        roles = review._landmarks_by_role(views)
        self.assertEqual(roles["fit"], before["fit"])
        check = roles["check"]
        self.assertEqual(check["mean_mm"], 2.)
        self.assertEqual((check["views"], check["measured_views"], check["normalized_views"]), (2, 1, 0))
        self.assertEqual(check["unmeasured_views"], ["D"])
        self.assertEqual(check["nme_unmeasured_views"], ["C"])
        self.assertIsNone(check["normalized_mean_error_percent"])

    def test_invalid_points_or_scales_cannot_produce_a_score(self):
        for values, key in ((self.view, "pixels_per_m"), (self.cam, "span"), (self.cam, "size")):
            original = values[key]
            for bad in (0, -1, False, float("inf")):
                with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                    values[key] = bad
                    self.project()
            values[key] = original
        self.render[20, 1] = np.nan
        with self.assertRaisesRegex(ValueError, "measured landmarks"):
            self.project()
        self.source[45, 0] = np.inf
        with self.assertRaisesRegex(ValueError, "source landmarks"):
            self.project()


if __name__ == "__main__":
    unittest.main(verbosity=2)
