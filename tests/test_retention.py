# SPDX-License-Identifier: MIT
"""Offline tests for retention across builds. These are numerical fixtures, not visual validation."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from test_refine import BlenderPins as _Harness, fixture, CREATE
from loopwright import retention, refine
from loopwright.session import parser
from loopwright.store import dump, read, digest


class AcrossBuilds(unittest.TestCase):
    setUpClass = classmethod(_Harness.setUpClass.__func__)
    blend = classmethod(_Harness.blend.__func__)

    def revision(self, name, asset=None, rounds=1, **changes):
        spec = self.root / (name + ".json")
        directory = self.root / name
        dump(spec, dict(fixture(self.root), **changes))
        cli = parser("rt")
        args = cli.parse_args(["refine", str(asset or self.asset), "--spec", str(spec),
                               "--output", str(directory), "--rounds", str(rounds)])
        result = refine.run(args)
        return directory, Path(result["model"])

    def test_real_resculpt_replay_and_stale_input(self):
        a, _ = self.revision("incumbent")
        b, asset = self.revision("next", rounds=2)
        c, _ = self.revision("reimported", asset)
        result = retention.select([a, c])
        self.assertEqual(result["selected_index"], 1)
        self.assertFalse(result["accepted"])
        self.assertFalse(result["candidates"][1]["check_within_tolerance"])
        self.assertEqual(retention.select([c, a])["selected_index"], 0)
        self.assertEqual(retention.select([b, c])["selected_index"], 0)
        self.assertEqual(retention.select([c, b])["selected_index"], 0)
        Path(result["model"]).write_bytes(b"changed")
        with self.assertRaises(ValueError):
            retention.select([a, c])

    def test_changed_configuration_and_camera(self):
        a, _ = self.revision("first")
        b, _ = self.revision("changed", mean_mm=.32)
        with self.assertRaisesRegex(ValueError, "scoring settings"):
            retention.select([a, b])
        self.blend(CREATE.replace("cam.ortho_scale = 1","cam.ortho_scale = 1.2")
                   .replace("'source.blend'","'lens.blend'"))
        c, _ = self.revision("reframed", self.root / "lens.blend")
        with self.assertRaisesRegex(ValueError, "cameras"):
            retention.select([a, c])
        with self.assertRaises(ValueError):
            retention.select([c, c])

    def test_holdout_does_not_vote(self):
        paths = [self.root / "z.blend", self.root / "y.blend"]
        for p in paths:
            p.write_bytes(p.stem.encode())
        def row(i):
            return (dict(mode="pins", mean_mm=.1, region_mm=.2), "same",
                    dict(model=str(paths[i]), sha256=digest(paths[i]),
                         fit={"mean_mm":1., "max_region_mm":1.2},
                         check={"mean_mm":2.-i, "max_region_mm":3.-i}))
        with patch.object(retention,"_load",side_effect=[row(0),row(1)]):
            self.assertEqual(retention.select(["old","new"])["selected_index"],0)


del _Harness
if __name__ == "__main__":
    unittest.main(verbosity=2)
