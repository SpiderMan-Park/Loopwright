# SPDX-License-Identifier: MIT
"""Run with blender -b --factory-startup --python-exit-code 1 --python tests/test_autoretopo.py."""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    import bpy
except ModuleNotFoundError:
    bpy = None

ROOT = Path(__file__).resolve().parents[1]
if bpy:
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ROOT/".agents"/"skills"/"loopwright"/"scripts"/"loopwright"/"blender"))
    import bmesh
    from loom_geometry import autoretopo as auto, mesh_policy


def source(name):
    bpy.ops.wm.obj_import(filepath=str(ROOT / "examples" / (name+"_high.obj")))
    return bpy.context.object


def job(faces, backend="auto", **kwargs):
    return dict(faces=faces, options={"auto_backend":backend}, topology="quads",
                reduce=True, attempt=1, **kwargs)


@unittest.skipUnless(bpy, "Requires Blender")
class AutoRetopoTests(unittest.TestCase):
    def solve(self, options, parts):
        result = mesh_policy.run(options, parts, [])
        json.dumps(result, allow_nan=False)
        self.assertGreaterEqual(result["score"],0)
        self.assertLessEqual(result["score"],1)
        self.assertFalse(result["failures"], result)
        stats = result["metrics"]
        self.assertEqual(stats["quads"],stats["faces"])
        self.assertEqual(stats["faces"],sum(len(p.data.polygons) for p in parts))
        for part in stats["parts"]:
            self.assertEqual(part["winding_conflicts"],0)
            self.assertEqual(part["degenerate_faces"],0)
            self.assertLess(part["triangles"],part["source_triangles"])
        return stats

    def test_sleeve_boundaries_and_displacement(self):
        part = source("sleeve")
        stats = self.solve(job(192, face_tolerance=0, face_limit=192),[part])
        self.assertEqual(stats["quads"],192)
        self.assertEqual(stats["parts"][0]["open_chains"],2)
        self.assertLess(stats["parts"][0]["boundary_error_rel"],.01)
        self.assertEqual(stats["parts"][0]["backend"],"sleeve")
        world = [part.matrix_world @ v.co for v in part.data.vertices]
        self.assertGreater(min(v.x for v in world if v.z>.98)-min(v.x for v in world if v.z<-.98),.45)

    def test_sphere_strict_and_independent_limits(self):
        stats = self.solve(job(144, face_tolerance=0), [source("sphere")])
        self.assertEqual(stats["parts"][0]["backend"],"ellipsoid")
        self.assertEqual(stats["faces"],144)
        self.assertEqual(stats["parts"][0]["open_chains"],0)
        self.assertLess(stats["parts"][0]["shape_hausdorff95_rel"],.02)
        result = mesh_policy.run(job(400,face_limit=144,face_tolerance=1), [source("sphere")], [])
        self.assertTrue(result["failures"])
        self.assertLessEqual(result["metrics"]["faces"],144)

    def test_subdivision_loop_reduction_and_refinement(self):
        for count in (1500,3000):
            with self.subTest(count=count):
                stats = self.solve(job(count,face_tolerance=2),[source("primate_head")])
                self.assertEqual(stats["parts"][0]["backend"],"strip-flow")
                self.assertEqual(stats["parts"][0]["open_chains"],4)
                self.assertEqual(stats["parts"][0]["components"],3)
                self.assertLess(stats["parts"][0]["pole_ratio"],.1)

    def test_multiple_parts_keep_identity_and_local_transforms(self):
        bpy.ops.mesh.primitive_cube_add(location=(2,-3,7))
        a = bpy.context.object
        a.scale = (2,1,1)
        bpy.ops.mesh.primitive_plane_add(location=(3,4,1))
        b = bpy.context.object
        b.name = "panel_focus"
        bpy.context.view_layer.update()
        matrix = a.matrix_world.copy()
        original = [a.data,b.data]
        parts = [a,b]
        # Only ask for reduction. Each input must first be denser than the requested chart.
        for obj in parts:
            bm = bmesh.new()
            try:
                bm.from_mesh(obj.data)
                bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=9, use_grid_fill=True)
                bm.to_mesh(obj.data)
                obj.data.update()
            finally:
                bm.free()
        stats = self.solve(job(175,focus="panel_focus",face_tolerance=10),parts)
        first,second = stats["parts"]
        self.assertEqual(first["target"]+second["target"],175)
        self.assertGreater(first["target"],second["target"])
        self.assertEqual(first["category"],"hard-surface")
        self.assertTrue(second["focus"])
        self.assertEqual((first["backend"],second["backend"]), ("box","sheet"))
        self.assertEqual(parts,[a,b])
        self.assertEqual(a.matrix_world,matrix)
        self.assertEqual([len(m.polygons) for m in original],[600,100])
        self.assertNotEqual(a.data,b.data)
        self.assertEqual(second["open_chains"],1)

    def test_protection_is_atomic_for_each_kind_of_asset(self):
        for reason in ("weights", "shape", "modifier", "linked"):
            with self.subTest(reason=reason):
                a,b = source("sphere"),source("sleeve")
                if reason == "weights":
                    b.vertex_groups.new(name="test-weights")
                elif reason == "shape":
                    b.shape_key_add(name="Basis")
                elif reason == "modifier":
                    b.modifiers.new("Surface","SUBSURF")
                else:
                    bpy.context.scene.collection.objects.link(b.copy())
                before = [a.data,b.data]
                result = mesh_policy.run(job(384),[a,b],[])
                self.assertTrue(result["metrics"]["blocked"])
                self.assertEqual(result["metrics"]["protected_parts"],[b.name])
                self.assertEqual([a.data,b.data],before)

    def test_budget_does_not_add_detail_or_discard_layers_on_a_noop(self):
        a = source("sphere")
        original = a.data
        result = mesh_policy.run(dict(topology="triangles",reduce=True,face_limit=8000),[a],[])
        self.assertFalse(result["failures"],result)
        self.assertIs(a.data,original)
        self.assertFalse(result["metrics"]["reduced"])
        self.assertEqual(result["metrics"]["parts"][0]["backend"],"keep")

    def test_two_closed_parts_share_the_triangle_budget(self):
        parts = [source("sphere"),source("sphere")]
        result = mesh_policy.run(dict(topology="triangles",reduce=True,faces=2002),parts,[])
        self.assertFalse(result["failures"],result)
        self.assertEqual([p["faces"] for p in result["metrics"]["parts"]],[1000,1002])
        self.assertEqual(result["metrics"]["tris"],2002)
        for p in result["metrics"]["parts"]:
            self.assertEqual(p["open_chains"],0)
            self.assertEqual(p["backend"],"decimate")
            self.assertLess(p["shape_hausdorff95_rel"],.02)

    def test_native_quadriflow_returns_valid_closed_quads(self):
        result = self.solve(job(600,"quadriflow",face_tolerance=20),[source("sphere")])
        self.assertEqual(result["parts"][0]["backend"],"quadriflow")
        self.assertEqual(result["parts"][0]["open_chains"],0)

    def test_native_failure_isolated_and_recovered(self):
        part = source("sphere")
        with patch.object(auto.rebuild,"native",side_effect=RuntimeError("test unavailable")):
            result = self.solve(job(600,"quadriflow",face_tolerance=10),[part])
        self.assertEqual(result["parts"][0]["backend"],"fallback")
        self.assertIn("error",result["parts"][0]["trials"][0])

    def test_previous_counts_correct_first_request_and_failed_budget_is_visible(self):
        part = source("sphere")
        cfg = job(600,"quadriflow",face_tolerance=0)
        cfg["previous"] = {"metrics":{"parts":[dict(name=part.name, backend="quadriflow",
                                                   request=500, quads=400)]}}
        cfg["attempt"] = 2
        requests = []
        def under_budget(s, wanted, seed):
            requests.append(wanted)
            return auto.charts.chart(s,384,False)
        with patch.object(auto.rebuild,"native",side_effect=under_budget):
            result = mesh_policy.run(cfg,[part],[])
        self.assertEqual(requests[0],750)
        self.assertGreater(requests[1],requests[0])
        self.assertEqual(result["metrics"]["parts"][0]["trials"][0]["quads"],384)

    def test_invalid_part_keeps_every_source_mesh(self):
        part = source("sphere")
        old = part.data
        empty = bpy.data.objects.new("NoFaces",bpy.data.meshes.new("EmptyData"))
        with self.assertRaises(ValueError):
            auto.Source(empty,{})
        # Fail on an actual selected mesh after the first candidate was staged.
        broken = source("sleeve")
        broken.scale.x = 0
        before = broken.data
        result = mesh_policy.run(job(600),[part,broken],[])
        self.assertTrue(result["metrics"]["blocked"])
        self.assertEqual(len(result["metrics"]["parts"]),1)
        self.assertEqual(part.data,old)
        self.assertEqual(broken.data,before)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(AutoRetopoTests)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise AssertionError("Automated retopology tests failed")
