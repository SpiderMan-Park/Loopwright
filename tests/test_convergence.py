# SPDX-License-Identifier: MIT
"""Feedback controller regressions. Simulated measurements exercise policy only."""
from pathlib import Path
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/".agents"/"skills"/"loopwright"/"scripts"))
from loopwright import automation as auto, convergence as fit, character_flow
from loopwright.session import parser
from loopwright.store import read, dump


def metrics(iou, outline=.001):
    return {"views":{k:dict(iou=iou,outline_error=outline,region_iou={"head":.7,"torso":.8,"lower":.9})
                     for k in fit.VIEWS}}


def trial(folder,job,iou=.76,observed=.25,fail=False):
    measure=dict(profile={"head":.22},explicit={},confidence="high")
    visible={} if observed is None else {"head":observed}
    report=fit.assess(measure,metrics(iou),visible,job["workflow"]["thresholds"])
    shape=job["correction"]["profile"] or measure["profile"]
    result=dict(score=.95,failures=["mesh"] if fail else [],views=["proof.png"],artifacts=["model.blend"],
                workflow=dict(profile=shape,fit=report,mean_iou=iou),terminal=True)
    for name in result["views"]+result["artifacts"]:
        (folder/name).write_bytes(b"fixture")
    dump(folder/"candidate.json",result)
    return result


class Feedback(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(prefix="lw-")
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name).resolve()
        self.root=self.base/"result"
        self.args=["reference"]
        for view in fit.VIEWS:
            path=self.base/(view+".png")
            path.write_bytes(view.encode())
            self.args.extend(["--"+view,str(path)])
        self.parser=parser("rt")

    def job(self,budget=None,*flags):
        request=self.parser.parse_args([*self.args,*flags])
        flow=character_flow.request(request)
        return auto.validate({"attempts":budget},self.base,flow=flow)

    def vote(self,r):
        return dict(review_id=r["review_id"],sha256=r["sha256"],passed=True,score=8,
                    summary="fixture",independent=True,original_evidence=[k+".png" for k in fit.VIEWS])

    def test_all_views_gated_separately(self):
        check=metrics(1)
        check["views"]["front"]["iou"]=.991
        check["views"]["side"]["outline_error"]=.0022
        result=fit.assess(dict(profile={},explicit={},confidence="low"),check,{},fit.DEFAULTS)
        self.assertFalse(result["target_met"])
        self.assertEqual(result["unmet_views"],["front","side"])
        for name,val in (("--min-iou","0"),("--min-iou","nan"),("--max-outline-error","-0.1")):
            with self.assertRaises(ValueError):
                self.job(None,name,val)
        for budget in (True,0,-1):
            with self.assertRaises(ValueError):
                self.job(budget)
        self.assertIsNone(self.parser.parse_args(self.args).attempts)
        with self.assertRaises(ValueError):
            auto.validate({"input":"test.obj","attempts":None},self.base)

    def test_rollback_switch_strategy_and_handoff(self):
        def run(folder,job):
            i=job["attempt"]
            if i>1:
                self.assertEqual(job["previous"]["workflow"]["mean_iou"],.78)
            return trial(folder,job,iou=.78 if i==1 else .65)
        first=auto.run_one(self.job(1),self.root,launcher=run)
        self.assertEqual(first["convergence"]["reason"],"batch_budget")
        self.assertFalse(first["convergence"]["silhouette_met"])
        self.assertTrue(first["convergence"]["technical_passed"])
        self.assertEqual(first["status"],"draft")
        self.assertEqual(first["convergence"]["review"],"pending")
        report=auto.run_one(self.job(),self.root,retry=True,launcher=run)
        self.assertEqual(report["review_id"],first["review_id"])
        self.assertEqual(report["convergence"]["reason"],"stalled")
        self.assertIn("front/head",report["convergence"]["next_action"])
        self.assertEqual(len(report["convergence"]["local_review"]),3)
        self.assertAlmostEqual(report["convergence"]["local_review"][0]["iou_gap"],.995-.78)
        log=read(self.root/"state.json")["history"]
        self.assertGreaterEqual(len(log),3)
        self.assertEqual([row["correction"]["strategy"] for row in log[:3]],["measure","proportional","damped"])
        self.assertTrue(all(row["rolled_back"] for row in log[1:]))
        self.assertEqual(len({tuple(row["profile"].items()) for row in log}),len(log))
        with self.assertRaisesRegex(ValueError,"targets"):
            auto.judge(self.root,self.vote(report))
        # An exhausted search is not permission to repeat the identical geometry.
        cached=auto.run_one(self.job(77),self.root,retry=True,launcher=lambda *_:self.fail("replay"))
        self.assertEqual(cached["attempts"],len(log))
        self.assertEqual(auto.progress(self.root)["convergence"]["reason"],"stalled")

    def test_batch_resume_past_48_and_grounded_review(self):
        def invoke(folder,job):
            num=job["attempt"]
            return trial(folder,job,iou=.999 if num==52 else .4+num*.01,observed=.2224)
        partial=auto.run_one(self.job(49),self.root,launcher=invoke)
        self.assertEqual(partial["convergence"]["rounds"],49)
        self.assertEqual(auto.progress(self.root)["convergence"]["reason"],"batch_budget")
        result=auto.run_one(self.job(15),self.root,retry=True,launcher=invoke)
        self.assertEqual(result["convergence"]["reason"],"silhouette_matched")
        self.assertEqual(result["convergence"]["batch_attempts"],3)
        self.assertEqual(result["attempts"],52)
        self.assertFalse(result["accepted"])
        vote=self.vote(result)
        for fields in (dict(independent=False),dict(original_evidence=["proof.png"]),
                       dict(original_evidence=["front.png"])):
            with self.assertRaises(ValueError):
                auto.judge(self.root,dict(vote,**fields))
        self.assertTrue(auto.judge(self.root,vote)["accepted"])
        self.assertEqual(auto.progress(self.root)["convergence"]["review"],"passed")
        with self.assertRaises(ValueError):
            auto.run_one(self.job(1,"--min-iou",".9"),self.root,retry=True,launcher=invoke)

    def test_technical_failure_and_missing_measurements(self):
        for name,launch in (("technical_failed",lambda p,j:trial(p,j,iou=.999,fail=True)),
                            ("insufficient_evidence",lambda p,j:trial(p,j,observed=None))):
            r=auto.run_one(self.job(),self.base/name,launcher=launch)
            self.assertEqual(r["convergence"]["reason"],name)
            self.assertEqual(r["attempts"],1)
            self.assertFalse(r["accepted"])
        def no_sections(*args):
            raise fit.EvidenceError("unusable source")
        r=auto.run_one(self.job(),self.root,launcher=no_sections)
        self.assertEqual(r["status"],"failed")
        self.assertEqual(auto.progress(self.root)["convergence"]["reason"],"insufficient_evidence")

    def test_locked_ratios_are_immutable(self):
        c=dict(profile={"head":.15,"depth":.12},fit={"residual":{"head":.01,"depth":-.01},
               "locked":["head"],"observed":{"head":.2,"depth":.14},"target_met":False,"loss":.35},
               folder="trial",failures=[],silhouette=.7,score=1.)
        reason,plan=fit.decide([c])
        self.assertEqual(reason,"running")
        self.assertEqual(plan["profile"]["head"],.15)
        self.assertLess(plan["profile"]["depth"],.12)
        c["fit"]["locked"].append("depth")
        self.assertEqual(fit.decide([c]),("stalled",None))


if __name__=="__main__":
    unittest.main(verbosity=2)
