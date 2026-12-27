# SPDX-License-Identifier: MIT
"""Controller-only tests for preparing a three-view sheet before modeling."""
import argparse
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
sys.path.insert(0,str(HERE.parent/".agents"/"skills"/"loopwright"/"scripts"))
from test_turnaround import person
from loopwright import ortho
from loopwright.store import digest, read
from loopwright.turnaround import analyze


class Ortho(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.sources = self.home/"原始资料"
        self.sources.mkdir()
        self.output = self.home/"aligned"
        self.cli = argparse.ArgumentParser()
        ortho.commands(self.cli.add_subparsers(required=True))
        self.inputs = {k:person(self.sources/f"{k}.png",k,alpha=k!="back") for k in ortho.VIEWS}
        self.sheet = self.home/"sheet.png"
        board = Image.new("RGB",(900,500),"white")
        for key,x in zip(ortho.VIEWS,(20,308,618)):
            with Image.open(self.inputs[key]) as src:
                panel = src.convert("RGBA")
            board.paste(panel,(x,25),panel)
        board.save(self.sheet)

    def args(self,*flags):
        return self.cli.parse_args(["ortho","--sources",str(self.sources),"--output",str(self.output),
                                    "--height","512",*map(str,flags)])

    def test_sheet_split_scale_and_provenance(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = ortho.execute(self.args("--sheet",self.sheet,"--side-view","right"))
        self.assertEqual(code,0)
        self.assertEqual(json.loads(out.getvalue())["status"],"needs_visual_review")
        report = read(self.output/"ortho.json")
        self.assertEqual(report["side_view"],"right")
        self.assertTrue(report["requires_visual_review"])
        self.assertNotEqual(report["cuts"],[300,600])
        self.assertEqual(report["inputs"],{str(self.sheet):digest(self.sheet)})
        self.assertEqual(report["source_dir"],str(self.sources))
        self.assertEqual(report["sources"],{Path(p).name:digest(Path(p)) for p in self.inputs.values()})
        self.assertEqual(report["alignment_sha256"],digest(self.output/"alignment.png"))
        files = {v:self.output/f"{v}.png" for v in ortho.VIEWS}
        for name,path in files.items():
            self.assertEqual(report["outputs"][name],digest(path))
            props = report["views"][name]
            x,y,r,b = props["source_bbox"]
            x1,y1,r1,b1 = props["normalized_bbox"]
            self.assertEqual((y1,b1),(21,533))
            self.assertAlmostEqual((r-x)*512/(b-y),r1-x1,delta=.5)
            with Image.open(path) as aligned:
                self.assertEqual(list(aligned.size),report["canvas"])
                aligned.verify()
        result = analyze(files,self.home)
        self.assertAlmostEqual(result["profile"]["waist"],.14,delta=.01)
        self.assertAlmostEqual(result["profile"]["depth"],.12,delta=.01)

    def test_portable_can_move_and_does_not_follow_escape(self):
        import shutil
        from loopwright.character_flow import verify_ortho
        record=ortho.prepare(self.args("--sheet",self.sheet,"--portable"))
        self.assertEqual(record["source_dir"],self.sources.name)
        self.assertEqual(set(record["inputs"]),{self.sheet.name})
        new=self.home/"relocated"
        new.mkdir()
        shutil.copytree(self.output,new/"views")
        shutil.copytree(self.sources,new/self.sources.name)
        shutil.copyfile(self.sheet,new/self.sheet.name)
        moved=verify_ortho(new/"views")
        self.assertEqual(moved["source_dir"],str(new/self.sources.name))
        record["source_dir"]="../"+self.sources.name
        (new/"views"/"ortho.json").write_text(json.dumps(record),encoding="utf8")
        with self.assertRaisesRegex(ValueError,"escapes"):
            verify_ortho(new/"views")

    def test_distinct_sources_and_heights(self):
        bigger = person(self.home/"large.png","side",scale=2)
        report = ortho.prepare(self.args("--front",self.inputs["front"],"--side",bigger,
                                         "--back",self.inputs["back"]))
        self.assertIsNone(report["cuts"])
        self.assertTrue(any("5%" in w for w in report["warnings"]))
        # The inclusive last raster row makes the two source heights 400 and 799.
        self.assertAlmostEqual(report["views"]["front"]["scale"],report["views"]["side"]["scale"]*2,delta=.002)
        with Image.open(self.output/"side.png") as side:
            self.assertEqual(side.getpixel((0,0))[3],0)

    def test_manual_cut_boundaries_and_immutable_outputs(self):
        for cuts in ((10,450),(500,400),(300,901)):
            with self.assertRaises(ValueError):
                ortho.prepare(self.args("--sheet",self.sheet,"--cuts",*cuts))
        self.assertFalse(self.output.exists())
        args = self.args("--sheet",self.sheet,"--cuts",284,600)
        self.assertEqual(ortho.prepare(args)["cuts"],[284,600])
        before = digest(self.output/"ortho.json")
        with self.assertRaisesRegex(ValueError,"new"):
            ortho.prepare(args)
        self.assertEqual(digest(self.output/"ortho.json"),before)

    def test_reject_invalid_inputs_before_writing(self):
        for flags in [("--sheet",self.sheet,"--side",self.inputs["side"]),
                      ("--front",self.inputs["front"]),
                      ("--front",self.inputs["front"],"--side",self.inputs["side"],"--back",self.inputs["side"]),
                      ("--sheet",self.inputs["front"]),
                      ("--sheet",self.sheet,"--height","20000")]:
            with self.assertRaises(ValueError):
                ortho.prepare(self.args(*flags))
        invalid = Image.new("RGB",(900,500),"white")
        draw = ImageDraw.Draw(invalid)
        draw.rectangle((20,20,880,480),fill="#14202a")
        invalid.save(self.sheet)
        with self.assertRaises(ValueError):
            ortho.prepare(self.args("--sheet",self.sheet))
        self.assertFalse(self.output.exists())

    def test_reference_handoff_and_stale_evidence(self):
        from loopwright.character_flow import request
        from loopwright.session import parser
        ortho.prepare(self.args("--sheet",self.sheet,"--side-view","right"))
        command = parser("rt")
        def args(*flags):
            return command.parse_args(["reference","--ortho",str(self.output),"--plan",*flags])
        flow = request(args())
        self.assertEqual(flow["side_view"],"right")
        self.assertEqual(flow["images"]["front"],str(self.output/"front.png"))
        with self.assertRaises(ValueError):
            request(args("--side-view","left"))
        with self.assertRaises(ValueError):
            request(args("--front",self.inputs["front"]))
        for path in (self.sheet, Path(self.inputs["back"]), self.output/"side.png", self.output/"alignment.png"):
            with self.subTest(name=path.name):
                old = path.read_bytes()
                path.write_bytes(old+b"changed")
                with self.assertRaisesRegex(ValueError,"changed"):
                    request(args())
                path.write_bytes(old)


if __name__=="__main__":
    unittest.main()
