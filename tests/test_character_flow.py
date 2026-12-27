# SPDX-License-Identifier: MIT
"""Round-trip regression only. Generated fixtures do not establish reference fidelity."""
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
SCRIPTS=ROOT/".agents"/"skills"/"loopwright"/"scripts"
sys.path.insert(0,str(SCRIPTS))
from loopwright.face_pins import solve
from loopwright.store import digest, read, dump
from loopwright.automation import progress

PINS={"front":{"crown":[250,0],"chin":[250,400],"eye_l":[189,237],"eye_r":[311,237],"lip_l":[214,326],"lip_r":[286,326],"nose":[250,288]},"side":{"crown":[200,0],"chin":[180,400],"eye":[205,239],"bridge":[225,251],"nose":[253,288],"lip":[232,328]}}


class Characters(unittest.TestCase):
    def cmd(self,*args,code=0):
        cp=subprocess.run([sys.executable,"-B","-X","utf8",str(SCRIPTS/"rt.py"),*map(str,args)],
                          cwd=ROOT,encoding="utf-8",capture_output=True,timeout=150)
        self.assertEqual(cp.returncode,code,cp.stderr+cp.stdout[-1800:])
        return json.loads(cp.stdout) if cp.stdout.strip() else None

    def test_constraints(self):
        self.cmd("edit",ROOT/"examples"/"sphere_high.obj","--color","#FF0000","--plan",code=2)
        self.cmd("create","--brief","traveller","--segments","7","--plan",code=2)
        self.cmd("create","--brief","traveller","--prompt","四边面，不减面","--reduce","--plan",code=2)
        self.cmd("reference","--front",__file__,"--side",__file__,"--back",__file__,"--plan",code=2)
        plan=self.cmd("create","--brief","不要长发，蓝色外套，白围巾","--faces",12000,"--plan")
        spec=plan["job"]["workflow"]["spec"]
        self.assertEqual((spec["hair"],spec["primary"],spec["accent"]),("short","#335C9B","#EDEBE6"))
        self.assertFalse(plan["job"]["reduce"])
        self.assertEqual(len(plan["steps"]),5)
        with self.assertRaises(ValueError):
            solve(dict(PINS,side=dict(PINS["side"],nose=[253,194])))
        self.assertTrue(solve(dict(PINS,side=dict(PINS["side"],nose=[325,288])))["clipped"])

    def test_create_from_a_face_design(self):
        with tempfile.TemporaryDirectory(prefix="lw-") as temp:
            folder=Path(temp)
            template=ROOT/"examples"/"face-pins.json"
            data=read(template)
            self.assertFalse(solve(data)["clipped"])
            args=["create","--brief","short hair","--face-pins",template,"--output",folder/"main"]
            plan=self.cmd(*args,"--plan")
            self.assertFalse((folder/"main").exists())
            self.assertEqual(plan["job"]["workflow"]["spec"]["face"],solve(data)["applied"])
            self.cmd(*args)
            result=progress(folder/"main")
            self.assertEqual(result["status"],"verified")
            self.assertFalse(result["accepted"])
            self.assertTrue(result["readback"])
            self.assertEqual(result["workflow"]["face_fit"],solve(data))
            self.assertEqual(result["after"]["totals"]["quads"],result["after"]["totals"]["faces"])
            self.assertTrue((Path(result["output"]).parent/"face_front.png").is_file())
            # Clipping on a design must be visible without a body-reference phase.
            data["front"]["eye_lower_l"][1]=data["front"]["eye_l"][1]+1
            path=folder/"pins.json"
            dump(path,data)
            self.cmd("create","--brief","short hair","--face-pins",path,"--output",folder/"limited")
            clipped=progress(folder/"limited")
            self.assertIn("eye_lower_l",clipped["workflow"]["face_fit"]["clipped"])
            self.assertTrue(any("eye_lower_l" in note for note in clipped["notes"]))

    def test_rebuild_then_recolor(self):
        with tempfile.TemporaryDirectory(prefix="lw-") as temp:
            work=Path(temp)
            obj=ROOT/"examples"/"sphere_high.obj"
            self.cmd("edit",obj,"--mode","audit","--output",work/"check")
            name=progress(work/"check")["after"]["objects"][0]["name"]
            self.cmd("edit",obj,"--object",name,"--color","#108F52","--prompt","四边面，减到 144 面",
                     "--output",work/"paint")
            result=progress(work/"paint")
            self.assertTrue(result["readback"])
            self.assertEqual(result["after"]["totals"]["quads"],144)
            self.assertEqual(result["after"]["objects"][0]["material_slots"],1)

    def test_routes(self):
        with tempfile.TemporaryDirectory(prefix="lw-") as temp:
            work=Path(temp)
            self.cmd("create","--brief","蓝色外套，红围巾，短发","--require-uv","--formats","glb",
                     "--prompt","全四边面，不减面","--output",work/"c")
            original=progress(work/"c")
            self.assertEqual(original["status"],"verified")
            self.assertFalse(original["accepted"])
            self.assertTrue(original["readback"])
            self.assertEqual(len(original["after"]["objects"]),14)
            self.assertEqual(original["after"]["totals"]["quads"],original["after"]["totals"]["faces"])
            self.assertTrue(Path(original["artifacts"][1]).stat().st_size>1000)
            master=Path(original["output"])
            src=master.parent
            self.assertEqual(digest(master),original["sha256"])
            self.assertTrue((src/"face_front.png").is_file())
            pins=work/"pins.json"
            dump(pins,PINS)
            args=["reference","--front",src/"output_front.png","--side",src/"output_left.png",
                  "--back",src/"output_back.png","--face-pins",pins,"--prompt","三角面，不减面",
                  "--output",work/"r"]
            self.cmd(*args,code=3)
            report=progress(work/"r")
            self.assertTrue(report["convergence"]["technical_passed"])
            self.assertFalse(report["convergence"]["silhouette_met"])
            self.assertEqual(report["status"],"draft")
            self.assertFalse(report["accepted"])
            self.assertEqual(report["workflow"]["face_fit"]["applied"]["eye_gap"],.305)
            self.assertFalse(report["mesh_policy"]["reduced"])
            self.assertEqual(report["after"]["totals"]["tri_faces"],original["after"]["totals"]["triangles"])
            self.assertGreater(report["workflow"]["mean_iou"],.90)
            state=read(work/"r"/"state.json")
            trials=state["candidates"]
            self.assertGreater(len(trials),1)
            self.assertEqual(report["convergence"]["rounds"],len(trials))
            self.assertIn(report["convergence"]["reason"],("silhouette_matched","stalled","insufficient_evidence"))
            self.assertEqual([r["attempt"] for r in state["history"]],list(range(1,len(trials)+1)))
            self.assertEqual(len(trials),len({tuple(sorted(t["profile"].items())) for t in trials}))
            best=max(trials,key=lambda c:(not c["failures"],c["fit"]["target_met"],-c["fit"]["loss"],
                                          c["silhouette"],c["score"]))
            self.assertEqual(report["convergence"]["best_folder"],best["folder"])
            self.assertEqual(report["workflow"]["mean_iou"],best["silhouette"])
            self.assertFalse(report["accepted"])
            ref=read(Path(report["output"]).parent/"reference.json")
            self.assertIn("head",ref["comparison"]["views"]["front"]["region_iou"])
            self.assertTrue(all(Path(v).is_file() for v in report["views"]))
            self.cmd("edit",master,"--object","LW_Coat","--color","#336644","--scale",1,1,1.1,
                     "--offset",0,0,.01,"--output",work/"e")
            edit=progress(work/"e")
            self.assertTrue(edit["readback"])
            before,after=[edit[stage]["objects"][0] for stage in ("before","after")]
            self.assertEqual((after["name"],after["material_slots"]),("LW_Coat",1))
            self.assertAlmostEqual(after["local_center"][2],before["local_center"][2]+.01,5)
            self.assertAlmostEqual(after["local_dimensions"][2],before["local_dimensions"][2]*1.1,5)
            self.assertEqual(digest(master),original["sha256"])
            self.cmd("edit",master,"--object","LW_Coat","--faces",1,"--output",work/"d",code=3)
            self.assertFalse(progress(work/"d")["mesh_policy"]["reduced"])
            Path(edit["evidence"][0]).write_text("{}",encoding="utf-8")
            self.assertEqual(progress(work/"e")["status"],"failed")
            dump(pins,dict(PINS,side=dict(PINS["side"],eye=[206,237])))
            self.assertEqual(progress(work/"r")["status"],"failed")
            self.cmd(*args,code=2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
