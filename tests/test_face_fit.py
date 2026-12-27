# SPDX-License-Identifier: MIT
"""Numerical contracts for multi-view fitting. These tests do not assert visual likeness."""
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/loopwright/scripts"))
from loopwright import correspondence as corr, face_features as ff, face_fit, refine
from loopwright.blender.deformation import contour_field, displacement


def frames():
    # Spatial controls with arbitrary nuisance points. Two views separate depth.
    xyz = np.zeros((468, 3))
    xyz[:, 0] = .3
    xyz[[33, 133, 362, 263], 0] = [-.046, -.019, .019, .046]
    xyz[[159, 145]] = [[-.031, -.001, .004], [-.031, -.001, -.004]]
    xyz[[386, 374]] = [[.031, -.001, .004], [.031, -.001, -.004]]
    xyz[[13, 14]] = [[0., -.011, -.039], [0., -.011, -.041]]
    move = np.zeros_like(xyz)
    move[[159, 145], 2] = [.001, -.001]
    move[[13, 14], 2] = [.0005, -.0005]
    samples = []
    for i, theta in enumerate((0., .57, -.44, .95)):
        axes = np.array([[np.cos(theta), np.sin(theta), 0.], [0., 0., -1.]])
        origin = np.array([.01, -.65, .055])
        samples.append(dict(role="fit" if i < 3 else "check", primary=i == 0,
                            camera=dict(location=origin, axes=axes), observed=(xyz-origin) @ axes.T,
                            residual=move @ axes.T))
    return xyz, samples


def score(delta, primary=False):
    v = dict(centre=[0., 0.], pixels_per_m=1000.)
    camera = dict(size=512, span=.512)
    row, _, _ = corr.observe(v, camera, delta, np.full((468, 2), 256.))
    return corr.score({"A": dict(row, role="fit", primary=primary)}, "fit")


class Features(unittest.TestCase):
    def test_contours_cover_inspection_points(self):
        points = sum(ff.CONTROLS.values(), [])
        self.assertEqual(len(points), len(set(points)))
        self.assertEqual(set(points), set(sum(ff.REGIONS.values(), [])))
        self.assertTrue(set(sum(ff.LENGTHS.values(), [])) <= set(points))
        self.assertTrue(set(sum(corr.GROUPS.values(), [])) < set(points))
        self.assertEqual({name for names in ff.RELATIONS.values() for name in names}, set(ff.LENGTHS))
        self.assertEqual(len(points), 139)

    def test_corner_error_is_no_longer_invisible(self):
        e = np.zeros((468, 2))
        e[[33, 133], 0] = [-2., 2.]
        result = score(e)
        self.assertEqual(result["mean_mm"], 0.)
        self.assertEqual(result["features"]["max_vector_mm"], 4.)
        self.assertFalse(corr.within(result, 1.5, 3.))
        self.assertTrue(corr.within(result, 1.5, 4.))
        self.assertGreater(corr.ranking(result), 0.)
        moved = np.tile([.005, 0.], (468, 1))
        self.assertEqual(max(ff.measure(moved)["vectors_mm"].values()), 0.)
        # A rotated segment is still wrong even at exactly the desired length.
        e[:] = 0
        e[33] = [3., -3.]
        self.assertAlmostEqual(ff.measure(e / 1000.)["vectors_mm"]["right_eye_width"], np.sqrt(18), places=6)

    def test_primary_must_be_a_fit_photo(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            rows = []
            for i, name in enumerate(("A", "B", "C")):
                src = name + ".png"
                Image.new("RGB", (48, 48), (i, 10, 10)).save(root / src)
                rows.append(dict(camera=name, source=src, role="check" if i == 2 else "fit",
                                 centre=[24, 24], pixels_per_m=1000.))
            cfg = dict(mode="face", objects=["Head"], views=rows)
            self.assertEqual(refine.validate(dict(cfg, primary_view="B"), root)["primary_view"], "B")
            for bad in ("C", "missing", [], None, False):
                with self.assertRaisesRegex(ValueError, "primary_view"):
                    refine.validate(dict(cfg, primary_view=bad), root)
            for row in rows:
                row["pins"] = [dict(group="eye", object="Head", vertex=0, xy=[5, 5])]
            with self.assertRaisesRegex(ValueError, "primary_view"):
                refine.validate(dict(cfg, mode="pins", primary_view="A"), root)

    def test_conflicting_opening_and_holdout(self):
        _, samples = frames()
        observations, views, refs = {}, [], {}
        for i, s in enumerate(samples):
            key = str(i)
            views.append(dict(camera=key, role=s["role"], centre=[0., 0.], pixels_per_m=1000.))
            observations[key] = s["camera"]
            refs[key] = s["observed"] * 1000.
        refs["1"][14, 1] += 10.
        refs["3"][14, 1] += 1000.
        report = corr.source_consistency(views, observations, refs, 3.)
        self.assertNotIn("mouth", report["conflicts"])
        self.assertIn("lip_gap", report["vector_conflicts"])
        self.assertEqual(report["vectors"]["lip_gap"]["pair_bound_mm"], 5.)
        self.assertEqual(report, corr.source_consistency(views[:3], observations, refs, 3.))

    def test_primary_is_protected_when_an_outlier_drives_the_loss(self):
        e = np.zeros((468, 2))
        e[13, 1] = 5.
        current = score(e, True)
        limits = dict(mode="face", mean_mm=.01, region_mm=.1)
        for metric in ("mean_mm", "features_mm"):
            trial = deepcopy(current)
            trial["features"]["primary"][metric] += .01
            trial["max_region_mm"] = 0.
            self.assertLess(corr.ranking(trial), corr.ranking(current))
            self.assertFalse(refine.improve(trial, current, limits))
        self.assertFalse(refine.improve(current, current, limits))
        self.assertTrue(refine.improve(score(e*.5, True), current, limits))

    def test_primary_cannot_be_averaged_out_or_traded_for_a_passing_score(self):
        def combined(main, side):
            rows = {}
            for key, delta in (("A", main), ("B", side)):
                row, _, _ = corr.observe(dict(centre=[0., 0.], pixels_per_m=1000.),
                                         dict(size=512, span=.512), delta, np.full((468, 2), 256.))
                rows[key] = dict(row, role="fit", primary=key == "A")
            return corr.score(rows, "fit")

        zero = np.zeros((468, 2))
        isolated = combined(zero + [2., 0.], zero)
        self.assertEqual(isolated["mean_mm"], 1.)
        self.assertFalse(corr.within(isolated, 1.5, 3.))
        gap = zero.copy()
        gap[14, 1] = 4.
        first = combined(zero, gap)
        next_fit = combined(-gap * .25, gap * .75)
        self.assertFalse(corr.within(first, 1.5, 3.))
        self.assertTrue(corr.within(next_fit, 1.5, 3.))
        self.assertFalse(refine.improve(next_fit, first, dict(mode="face", mean_mm=1.5, region_mm=3.)))

        # The other three feature families cannot hide a damaged mouth.
        other = zero.copy()
        for key in ("eyes", "nose", "brows"):
            other[ff.CONTROLS[key], 0] = 1.
        current = combined(other, gap)
        damaged = combined(-gap * .25, gap * .75)
        self.assertLess(corr.ranking(damaged), corr.ranking(current))
        self.assertGreater(damaged["features"]["primary"]["groups_mm"]["mouth"], 0.)
        self.assertFalse(refine.improve(damaged, current, dict(mode="face", mean_mm=1.5, region_mm=3.)))

    def test_expression_outliers_do_not_drag_the_other_eye(self):
        _, samples = frames()
        seen = np.stack([s["observed"] for s in samples[:3]])
        target = seen.copy()
        target[1, 14, 1] += .011
        target[1, 159] = target[1, 145]
        for primary in (None, 0):
            weights = face_fit.expression_weights(target, seen, primary, .0015)
            self.assertLess(weights[1, 14], .05)
            self.assertLess(weights[1, 159], .05)
            self.assertGreater(weights[1, 152], weights[1, 14])
            np.testing.assert_array_equal(weights[1, [33, 133, 386, 374, 4]], 1.)
        weights = face_fit.expression_weights(target, seen, 1, .0015)
        self.assertEqual(weights[1, 14], 1.)
        self.assertLess(weights[0, 14], .05)

    def test_robust_backprojection_preserves_consensus(self):
        xyz, samples = frames()
        angles = [.3, -.5, .49, -.39, .42, -.51, .1]
        axes = np.array([[[np.cos(t), np.sin(t), 0.], [0., 0., -1.]] for t in angles])
        values = np.broadcast_to([.003, 0., .005], (2, 3)) @ axes.transpose(0, 2, 1)
        values[-1, 0, 1] = .055
        estimate, confidence = face_fit._robust(axes, values, np.ones(values.shape[:2]), .001, .0)
        self.assertLess(abs(estimate[0, 2] - .005), .0004)
        self.assertLess(confidence[-1, 0], .05)
        np.testing.assert_allclose(estimate[1], [.003, 0., .005], atol=1e-12)

    def test_opposed_lids_and_closed_lips(self):
        xyz, samples = frames()
        points = xyz[[159, 145, 13, 14]]
        field = corr.proposal(samples, "contour", .001, .017, False)
        change = displacement(points, field)[:, 2]
        self.assertGreater(change[0] - change[1], .001)
        self.assertGreater(change[2] - change[3], .0002)
        # New controls coincide when the lips are closed. No singular solve.
        samples[0]["observed"][13] = samples[0]["observed"][14]
        samples[1]["observed"][13] = samples[1]["observed"][14]
        samples[2]["observed"][13] = samples[2]["observed"][14]
        field = corr.proposal(samples, "contour:mouth", .0002, .017, True)
        moves = displacement(points, field)
        self.assertTrue(np.isfinite(moves).all())
        self.assertLessEqual(np.linalg.norm(moves, axis=1).max(), .000200001)
        np.testing.assert_array_equal(moves[:2], 0.)

    def test_small_lip_gap_without_corner_drift(self):
        xyz, samples = frames()
        for s in samples:
            s["observed"][[13, 14], 1] += [.00075, -.00075]
        xyz[[13, 14], 2] -= [.00075, -.00075]
        field = corr.proposal(samples, "opening:mouth", .002, .017, False)
        general = corr.proposal(samples, "contour:mouth", .002, .017, False)
        delta = displacement(xyz, field)[:, 2]
        full = displacement(xyz, general)[:, 2]
        self.assertGreater(delta[13] - delta[14], 3. * (full[13] - full[14]))
        self.assertGreater(delta[13] - delta[14], .00008)
        self.assertAlmostEqual(delta[13] + delta[14], 0.)
        self.assertEqual(delta[61], 0.)
        self.assertEqual(delta[291], 0.)
        self.assertLess(field["radius"], .007)
        with self.assertRaises(ValueError):
            corr.proposal(samples, "opening:nose", .002, .017, False)
        shift = np.zeros_like(xyz)
        shift[13, 2] = -.005
        correction = face_fit._opening(xyz, shift, "mouth")
        self.assertLessEqual(abs(correction[13, 2] - correction[14, 2]), .00025000001)
        xyz[13] = xyz[14]
        np.testing.assert_array_equal(face_fit._opening(xyz, shift, "mouth"), 0.)

    def test_compact_support_symmetry_step_and_other_side(self):
        xyz, samples = frames()
        for symmetric in (False, True):
            field = corr.proposal(samples, "contour:eyes", .002, .017, symmetric)
            delta = displacement(xyz[[159, 386, 13]], field)
            self.assertGreater(delta[0, 2], .0002)
            if symmetric:
                np.testing.assert_allclose(delta[0] * [-1, 1, 1], delta[1], atol=1.e-11)
            else:
                np.testing.assert_array_equal(delta[1], 0.)
            np.testing.assert_array_equal(delta[-1], 0.)
        model = contour_field(np.zeros((1, 3)), np.array([[0., 1., 0.]]), .01, .0005)
        out = displacement(np.array([[0, 0, 0], [.01, 0, 0], [.02, 0, 0]]), model)
        self.assertAlmostEqual(out[0, 1], .0005)
        np.testing.assert_array_equal(out[1:], 0.)

    def test_all_strategies_ignore_holdout_and_preserve_step_order(self):
        _, samples = frames()
        train = samples[:3]
        check = samples[3]
        check.update(residual=np.full((468, 2), np.nan), weights={"eyes": 10.}, primary=True)
        methods = refine.strategies_for(samples)
        self.assertIn("contour:eyes", methods)
        self.assertIn("contour:mouth", methods)
        self.assertEqual(methods, refine.strategies_for(train))
        for method in methods:
            a = corr.proposal([check, *train], method, .001, .017, False)
            b = corr.proposal(train, method, .001, .017, False)
            self.assertEqual(a, b)
        with self.assertRaises(ValueError):
            corr.proposal(samples, "contour:unknown", .001, .017, False)


if __name__ == "__main__":
    unittest.main()
