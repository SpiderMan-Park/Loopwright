# SPDX-License-Identifier: MIT
"""Offline synthetic fixtures for comparison policy, never character similarity evidence."""
import argparse
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from PIL.PngImagePlugin import PngInfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / ".agents" / "skills" / "loopwright" / "scripts"))
from test_turnaround import person
from loopwright import automation, comparison, ortho, turnaround
from loopwright.store import digest, dump, read


class Comparison(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="lw-compare-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.sources = self.base / "独立参考"
        self.sources.mkdir()
        self.run_dir = self.base / "edit"
        self.out = self.base / "compare"
        self.ortho = self.base / "aligned"
        self.model = self.base / "fixture.obj"
        self.model.write_text("# numerical fixture", encoding="utf-8")
        self.flags = []
        for view in ortho.VIEWS:
            path = person(self.sources / (view + ".png"), view, margin=51, alpha=False)
            self.flags.extend(["--" + view, path])
        self.cli = argparse.ArgumentParser()
        commands = self.cli.add_subparsers(required=True)
        comparison.commands(commands)
        ortho.commands(commands)

    def make_run(self, mode="audit", side="left", back=True):
        names = ["front", side] + (["back"] if back else [])
        job = automation.validate(dict(input=str(self.model), mode=mode, views=names), self.base)

        def fixture(folder, task):
            files = []
            for kind in (["input"] if mode == "audit" else ["input", "output"]):
                for view in names:
                    name = f"{kind}_{view}.png"
                    person(folder / name, "side" if view == side else view, waist=48 if kind == "output" else 28)
                    files.append(name)
            artifacts = [] if mode == "audit" else ["model.blend"]
            for name in artifacts:
                (folder / name).write_bytes(b"fixture")
            result = dict(workflow=task["workflow"], score=1., failures=[], views=files, artifacts=artifacts)
            dump(folder / "candidate.json", result)
            return result
        return automation.run_one(job, self.run_dir, launcher=fixture)

    def args(self, *flags):
        return self.cli.parse_args(["compare", "--run", str(self.run_dir), "--output", str(self.out),
                                    *map(str, flags or self.flags)])

    def test_audit_pass_is_only_a_silhouette_result(self):
        audit = self.make_run()
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(comparison.execute(self.args()), 0)
        report = read(self.out / "report.json")
        self.assertEqual(report, json.loads(stdout.getvalue()))
        self.assertEqual(report["review_id"], audit["review_id"])
        self.assertEqual(report["sha256"], audit["sha256"])
        self.assertEqual(report["asset_sha256"], digest(self.model))
        self.assertTrue(report["silhouette_met"])
        self.assertFalse(report["accepted"])
        self.assertEqual(report["local_review"], [])
        self.assertEqual(Path(report["renders"]["side"]).name, "input_left.png")
        for view in ortho.VIEWS:
            self.assertTrue(Path(report["views"][view]["overlay"]).is_file())
        self.assertEqual(automation.progress(self.run_dir), audit)
        with self.assertRaisesRegex(ValueError, "new"):
            comparison.run(self.args())

    def test_mesh_uses_output_even_if_input_matches(self):
        result = self.make_run("mesh")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(comparison.execute(self.args()), 3)
        report = read(self.out / "report.json")
        self.assertFalse(report["silhouette_met"])
        self.assertFalse(report["accepted"])
        self.assertEqual(report["asset_sha256"], result["sha256"])
        self.assertEqual(Path(report["renders"]["front"]).name, "output_front.png")
        self.assertEqual(report["fit"]["unmet_views"], ["front", "back"])
        self.assertEqual({task["view"] for task in report["local_review"]}, {"front", "back"})

    def test_ortho_orientation_and_integrity(self):
        self.make_run(side="right")
        ortho.prepare(self.cli.parse_args(["ortho", "--sources", str(self.sources), "--output", str(self.ortho),
                                          "--side-view", "right", "--height", "512", *self.flags]))
        with self.assertRaisesRegex(ValueError, "orientation"):
            comparison.run(self.args("--ortho", self.ortho, "--side-view", "left"))
        report = comparison.run(self.args("--ortho", self.ortho))
        self.assertEqual(Path(report["renders"]["side"]).name, "input_right.png")
        self.assertEqual(report["source"]["ortho_id"], digest(self.ortho / "ortho.json"))
        (self.sources / "front.png").write_bytes(b"modified")
        self.out = self.base / "another"
        with self.assertRaisesRegex(ValueError, "Source changed"):
            comparison.run(self.args("--ortho", self.ortho))

    def test_do_not_use_unverified_views_or_reencoded_renders(self):
        result = self.make_run()
        front = Path(result["output"]).parent / "input_front.png"
        with self.assertRaisesRegex(ValueError, "same run"):
            comparison.run(self.args("--front", front, *self.flags[2:]))
        meta = PngInfo()
        meta.add_text("notes", "Different bytes")
        copy = self.base / "copy.png"
        with Image.open(front) as image:
            image.save(copy, pnginfo=meta)
        self.assertNotEqual(digest(copy), digest(front))
        with self.assertRaisesRegex(ValueError, "same pixels"):
            comparison.run(self.args("--front", copy, *self.flags[2:]))
        front.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "verified"):
            comparison.run(self.args())
        self.assertFalse(self.out.exists())

    def test_unlisted_back_view_cannot_complete_a_run(self):
        result = self.make_run(back=False)
        person(Path(result["output"]).parent / "input_back.png", "back")
        with self.assertRaisesRegex(ValueError, "Missing verified"):
            comparison.run(self.args())
        self.assertFalse(self.out.exists())

    def test_mutation_during_comparison_cannot_commit_a_report(self):
        self.make_run()
        compare = turnaround.compare
        def change(*args):
            result = compare(*args)
            self.model.write_text("# altered", encoding="utf-8")
            return result
        with patch.object(turnaround, "compare", side_effect=change):
            with self.assertRaisesRegex(ValueError, "changed"):
                comparison.run(self.args())
        self.assertFalse((self.out / "report.json").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
