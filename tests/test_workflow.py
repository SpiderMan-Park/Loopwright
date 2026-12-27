# SPDX-License-Identifier: MIT
"""Offline regression suite for the CLI, validation, persistence and policy."""
import json
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/".agents"/"skills"/"loopwright"/"scripts"))
from loopwright.config import Config
from loopwright.engine import Engine, initialize
from loopwright.planning import Planning, references
from loopwright.quality import assess, budget, violation
from loopwright.session import parser
from loopwright.store import RunStore, digest, locked, obj_counts, read, write
from loopwright.blender.command_catalog import REGISTRY
from loopwright.workflow import advance, validate_plan, validate_verdict


def metrics():
    return dict(faces=144, quads=144, coverage=1, coverage_area=1, pole_ratio=.0548,
                quad_ratio=1, non_manifold_edges=0, open_chains=0, loose_verts=0,
                shape_normal_consistency=.9911, winding_conflicts=0, wire_edges=0,
                degenerate_faces=0, reversed_ratio=0, surface_dev_max_rel=.009,
                shape_chamfer_rel=.00477, shape_hausdorff95_rel=.00812)


class QualityTests(unittest.TestCase):
    def test_normal_direction_and_geometry(self):
        self.assertEqual(assess(metrics(), Config(), 0), [])
        for k in ("reversed_ratio", "winding_conflicts", "loose_verts", "degenerate_faces", "wire_edges"):
            with self.subTest(metric=k):
                self.assertTrue(assess(dict(metrics(), **{k:1}), Config(), 0))
        self.assertTrue(assess(dict(metrics(), coverage_area=.82), Config(), 0))

    def test_incomplete_metrics_never_pass(self):
        for key in metrics():
            record = metrics()
            record.pop(key)
            with self.subTest(missing=key):
                self.assertTrue(assess(record, Config(), 0))
                self.assertTrue(assess(dict(record, **{key:float("nan")}), Config(), 0))

    def test_soft_and_hard_targets(self):
        cfg = Config(target_faces=600)
        self.assertEqual(budget(metrics(), cfg)["deviation_percent"], -76)
        self.assertFalse(assess(metrics(), cfg, 0))
        cfg.face_tolerance = 10
        self.assertTrue(assess(metrics(), cfg, 0))
        self.assertFalse(assess(metrics(), Config(target_faces=144,face_tolerance=0), 0))
        self.assertTrue(assess(metrics(), Config(face_limit=143), 0))
        self.assertTrue(assess(dict(metrics(),quads=143), Config(strict_quads=True), 0))

    def test_argument_types_before_dispatch(self):
        for op, args in [("relax",dict(center=[0,0,1])), ("relax",dict(factor=3)),
                         ("add_ring",dict(n=True,radius=1,center=[0,0,0])),
                         ("add_quad",dict(points=[[1,2,3]]*3)),
                         ("add_loop",dict(n=8,points=[[1,0,0],[1,0,1]],obj="HighPoly")),
                         ("pick_points",dict(view="front",xy=[[0,1.2]]))]:
            with self.subTest(op=op), self.assertRaises(ValueError):
                REGISTRY[op].validate(args)

    def test_projections_and_argument_limits(self):
        ring = REGISTRY["add_ring"]
        ring.validate(dict(n=8, radius=.1, view="top", xy=[.5, .5]))
        with self.assertRaises(ValueError):
            ring.validate(dict(n=8, radius=.1, view="top", xy=[[.5, .5]]))
        with self.assertRaises(ValueError):
            REGISTRY["relax"].validate(dict(factor=0))
        path = dict(points=[[0, 0, 0], [1, 0, 0]], n=4)
        with self.assertRaises(ValueError):
            REGISTRY["add_loop"].validate(path)
        REGISTRY["add_loop"].validate(dict(path, closed=False))

    def test_verdict_shape(self):
        for v in [dict(passed=True), dict(passed="yes",score=9,summary="ok"),
                  dict(passed=True,score=7,summary="ok",issues=[{"severity":"high"}])]:
            with self.assertRaises(ValueError):
                validate_verdict(v)

    def test_example_plans(self):
        for p in ("sleeve", "sphere"):
            validate_plan(read(ROOT/"examples"/f"{p}.plan.json"))
        for bad in ({},{"symmetry":"x","build_steps":[]},
                    {"symmetry":"none","build_steps":[dict(step=1,region="x",move="symmetrize")]}):
            with self.assertRaises(ValueError):
                validate_plan(bad)

    def test_plans_require_registered_tool_names(self):
        for name in ("bridge_chains", "fill_chain", "extrude_chain"):
            step = dict(step=1, region="band", move=name)
            validate_plan(dict(symmetry="none", build_steps=[step]))
            with self.subTest(name=name), self.assertRaises(ValueError):
                validate_plan(dict(symmetry="none", build_steps=[dict(step, move=name.split("_")[0])]))


class StateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = RunStore(self.root)
        args = parser("rt").parse_args(["detail", "start", str(ROOT/"examples"/"sphere_high.obj"), "--run",tmp.name,
                                        "--faces","144","--focus","优先眼周","--port","17212"])
        self.s = initialize(args)
        self.plan = Planning(self.root,self.s,lambda x:x)

    def seed_review(self):
        s = self.s
        for n in (1,2):
            p = self.root / f"{n}.obj"
            write(p, f"# v{n}\nv 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nf 1 2 3 4\n")
            s["snapshots"].append(dict(path=p.name,revision=n,sha256=digest(p),verts=4,faces=1,violations=[]))
        s.update(phase="review",round=1,plan_id="demo",revision=2,summary="done",region="base",serial=2)
        s["review"] = dict(review_id="this-run",revision=2,sha256=s["snapshots"][-1]["sha256"],plan_id="demo",
                           stats=metrics(),gate=[],budget={})
        self.verdict = dict(passed=True, score=8, summary="fixture", revision=2,
                            review_id="this-run", sha256=s["review"]["sha256"])

    def test_recover_reviewed_copy_before_falling_back(self):
        self.seed_review()
        self.s["checkpoints"]["round1"] = 2
        path = self.root/"round01"/"retopo.obj"
        write(path, (self.root/"2.obj").read_bytes())
        write(self.root/"2.obj", "damaged")
        advance(self.s, self.verdict, "codex")
        recovered = self.store.publish(self.s)
        self.assertEqual(recovered["source"], "round01/retopo.obj")
        self.assertTrue(recovered["accepted"])
        write(path, "damaged")
        last = self.store.publish(self.s)
        self.assertEqual(last["source"], "retopo.obj")
        self.assertTrue(last["accepted"])
        self.assertEqual(digest(self.root/"retopo.obj"), self.verdict["sha256"])

    def test_export_never_relabels_an_old_snapshot(self):
        self.seed_review()
        advance(self.s, self.verdict, "codex")
        self.assertTrue(self.store.publish(self.s)["accepted"])
        write(self.root/"2.obj", "truncated")
        write(self.root/"retopo.obj", "user edits")
        result = self.store.publish(self.s)
        self.assertEqual(Path(result["output"]).name,"retopo.draft.obj")
        self.assertEqual((self.root/"retopo.obj").read_text(),"user edits")
        self.assertEqual(self.store.load()["last_export"]["status"],"draft")
        self.assertFalse(result["accepted"])
        self.assertEqual(result["status"],"draft")
        self.assertEqual(result["exported_revision"],1)
        self.assertIsNone(result["score"])
        self.assertIsNone(result["stats"])
        write(self.root/"1.obj", "also missing")
        self.assertFalse(self.store.publish(self.s)["exported"])
        self.assertFalse(self.store.load()["exported"])

    def test_unresolved_violation_crosses_rounds(self):
        self.seed_review()
        s = self.s
        cfg = Config(**s["config"])
        s["violations"] = [violation("bridge_chains",144,3,cfg)]
        s["review"]["gate"] = assess(metrics(),cfg,0,s["violations"])
        advance(s,dict(self.verdict,passed=False,score=5,summary="retry"),"codex")
        self.assertEqual(s["round"],2)
        self.assertTrue(assess(metrics(),cfg,0,s["violations"]))
        self.assertEqual(s["violations"][0]["restore"],"before-3")
        blocked = Engine(self.root,s,lambda x:x).step("relax",{})
        self.assertFalse(blocked["ok"])
        self.assertIn("before-3",blocked["error"])

    def test_stale_verdict(self):
        self.seed_review()
        with self.assertRaises(ValueError):
            advance(self.s,dict(self.verdict,revision=1),"codex")
        with self.assertRaisesRegex(ValueError, "review_id"):
            advance(self.s,dict(self.verdict,review_id="other-run"),"codex")
        with self.assertRaises(ValueError):
            advance(self.s,dict(passed=True,score=8,summary="old"),"codex")

    def test_lock_has_one_writer(self):
        with locked(self.root):
            with self.assertRaises(RuntimeError):
                with locked(self.root):
                    self.fail("second lock entered")

    def test_damaged_obj_is_rejected(self):
        write(self.root/"bad.obj","v 0 0 0\nf 1 2 3 4\n")
        with self.assertRaises(ValueError):
            obj_counts(self.root/"bad.obj")

    def test_failed_save_blocks_edits(self):
        self.seed_review()
        s = self.s
        s.update(phase="build")
        engine = Engine(self.root,s,lambda x:x)

        class Bridge:
            def state(self):
                return dict(faces=1, verts=4, geometry="live")

            def modify(self, name, parameters, expected):
                return {}

            def snapshot(self, filename):
                raise OSError("simulated I/O failure")

        with patch.object(engine,"connect",return_value=Bridge()):
            with self.assertRaisesRegex(RuntimeError, "revive"):
                engine.step("relax",{})
        state = self.store.load()
        self.assertEqual(state["revision"],2)
        self.assertIsNotNone(state["pending"])
        with self.assertRaises(RuntimeError):
            Engine(self.root,state,lambda x:x).step("relax",{})

    def test_overlay_manifest_and_focus(self):
        src = []
        for name in self.s["config"]["views"]:
            p = self.root/"plan"/f"high_{name}.png"
            write(p,b"\x89PNG\r\n\x1a\n"+name.encode())
            src.append(str(p))
        self.s.update(plan_sources=src,target_edge=0.1,center=[0,0,0])
        self.plan.overlay("front",src[0],False)
        self.assertEqual(len(references(self.s)),3)
        self.assertTrue(references(self.s)[0].endswith("plan_front.png"))
        self.plan.overlay("front",None,True)
        other = self.s.copy()
        self.plan.accept(read(ROOT/"examples"/"sphere.plan.json"))
        self.assertIn("优先眼周",self.plan.brief())
        self.assertIn("优先眼周",(self.root/"plan"/"planner_prompt.md").read_text(encoding="utf-8"))
        Planning(self.root/"next",other,lambda x:x).reuse(self.root/"plan")
        self.assertEqual(other["plan_images"],[])
        self.assertEqual(len(references(other)),3)
        with self.assertRaises(ValueError):
            self.plan.accept(read(ROOT/"examples"/"sleeve.plan.json"))
        m = read(self.root/"plan"/"manifest.json")
        m["files"].pop("high_front.png")
        write(self.root/"plan"/"manifest.json",json.dumps(m))
        with self.assertRaisesRegex(ValueError,"plan images"):
            Planning(self.root/"next",dict(other,phase="plan"),lambda x:x).reuse(self.root/"plan")


if __name__ == "__main__":
    unittest.main()
