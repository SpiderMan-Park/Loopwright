# SPDX-License-Identifier: MIT
"""Run in a clean Blender with --background --factory-startup --python-exit-code 1 --python tests/test_garment.py."""

import json
import math
from pathlib import Path
import sys
import unittest

try:
    import bpy
except ModuleNotFoundError:
    bpy = None

if bpy is not None:
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents" / "skills" / "loopwright" / "scripts"
                           / "loopwright" / "blender"))
    from loom_geometry.garment import run


def obj(name, vertices, faces):
    me = bpy.data.meshes.new(name)
    me.from_pydata(vertices, [], faces)
    me.update()
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    bpy.context.view_layer.update()
    return ob


def square(x0, x1, z, half=.55):
    return [(x0,-half,z),(x1,-half,z),(x1,half,z),(x0,half,z)]


def panel(name, x0=-.6, x1=.6, z=.97):
    return obj(name,square(x0,x1,z),[(0,1,2,3)])


def body():
    return obj("Reference", square(-1,1,-1,1)+square(-1,1,1,1),
               [(3,2,1,0),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7)])


def rigged(reference, weights=True):
    arm = bpy.data.armatures.new("Skeleton")
    rig = bpy.data.objects.new("Rig", arm)
    bpy.context.scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    rig.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    lower = arm.edit_bones.new("Lower")
    lower.head, lower.tail = (0,-1,0),(0,0,0)
    upper = arm.edit_bones.new("Upper")
    upper.head, upper.tail, upper.parent = (0,0,0),(0,1,0), lower
    bpy.ops.object.mode_set(mode="OBJECT")
    reference.modifiers.new("Skin","ARMATURE").object = rig
    if weights:
        reference.vertex_groups.new(name="Upper").add([4,5,6,7],1,"REPLACE")
        reference.vertex_groups.new(name="Lower").add([0,1,2,3],1,"REPLACE")
    bpy.context.view_layer.update()
    return rig


def widths(ob):
    xyz = positions(ob)
    return [math.dist(xyz[e.vertices[0]],xyz[e.vertices[1]]) for e in ob.data.edges]


def positions(ob):
    return [tuple(ob.matrix_world @ v.co) for v in ob.data.vertices]


@unittest.skipUnless(bpy, "Requires Blender")
class GarmentTests(unittest.TestCase):
    def fit(self, source, reference, **options):
        result = run(dict(attempt=1,options=dict(clearance=.04,thickness=.02,**options)),source,[reference])
        json.dumps(result, allow_nan=False)
        self.assertTrue(0 <= result["score"] <= 1)
        return result

    def test_seams_binding_poses_and_restoration(self):
        ref = body()
        rig = rigged(ref)
        rig.pose.bones["Upper"].rotation_mode = "XYZ"
        rig.pose.bones["Upper"].rotation_euler.x = .12
        bpy.context.view_layer.update()
        left, right = panel("Left",-.7,-.00025), panel("Right",.00025,.7)
        old = positions(ref)
        result = self.fit([left,right],ref, require_rig=True,pose_bones=["Upper"])
        self.assertFalse(result["failures"],result)
        m = result["metrics"]
        self.assertGreater(m["before"]["penetrating_samples"],0)
        self.assertEqual(m["after"]["penetrating_samples"],0)
        self.assertEqual(m["seam_pairs"],2)
        self.assertLess(m["seam_after"],1e-6)
        self.assertEqual(m["verified_poses"],2)
        self.assertEqual(m["pose_status"],"passed")
        for part in [left,right]:
            self.assertEqual(part.find_armature(),rig)
            self.assertEqual(len(part.data.vertices),4)
            for v in part.data.vertices:
                self.assertAlmostEqual(part.vertex_groups["Upper"].weight(v.index),1)
        self.assertEqual(old,positions(ref))
        self.assertAlmostEqual(rig.pose.bones["Upper"].rotation_euler.x,.12,places=5)
        self.assertEqual(rig.data.pose_position,"POSE")

    def test_rigid_nonuniform_world_transform(self):
        ref = body()
        rig = rigged(ref)
        plate = panel("Plate")
        plate.scale = (-.8, .75, 1.1)
        plate.location.z = -.10
        plate.data.vertices[0].co.z -= .08
        bpy.context.view_layer.update()
        old = widths(plate)
        result = self.fit([plate],ref,rigid_parts=[plate.name])
        self.assertFalse(result["failures"],result)
        self.assertEqual(result["metrics"]["rigid_bindings"],{plate.name:"Upper"})
        self.assertEqual(plate.find_armature(),rig)
        for a,b in zip(old,widths(plate)):
            self.assertAlmostEqual(a,b,places=5)

    def test_shell_without_rig(self):
        ref = body()
        cloth = obj("Double",square(-.5,.5,.97)+square(-.5,.5,.99),[(0,3,2,1),(4,5,6,7)])
        result = self.fit([cloth],ref, shell_radius=.04)
        self.assertFalse(result["failures"],result)
        m = result["metrics"]
        self.assertEqual(m["shell_pairs"],4)
        self.assertLess(m["shell_drift"],1e-6)
        self.assertEqual(m["pose_status"],"untested")
        self.assertFalse(m["bound"])
        self.assertTrue(result["notes"])
        self.assertAlmostEqual(positions(cloth)[4][2]-positions(cloth)[0][2],.02,places=5)
        self.assertTrue(self.fit([cloth],ref,require_rig=True)["failures"])

    def test_intersection_with_all_vertices_outside(self):
        ref = body()
        cloth = panel("Crossing",-1.25,1.25,.95)
        result = self.fit([cloth],ref,fit_distance=1,max_shift=0)
        self.assertTrue(result["failures"])
        self.assertGreater(result["metrics"]["after"]["triangle_hits"],0)

    def test_missing_weights_and_motion_are_not_passes(self):
        ref = body()
        rigged(ref,False)
        result = self.fit([panel("Unweighted")], ref)
        self.assertTrue(result["failures"])
        self.assertEqual(result["metrics"]["unweighted_vertices"],4)
        ref = body()
        rigged(ref)
        ref.modifiers[0].show_viewport = False
        result = self.fit([panel("NoMotion")], ref)
        self.assertTrue(result["failures"])
        self.assertEqual(result["metrics"]["pose_status"],"failed")

    def test_interpolated_weights_and_articulated_collision(self):
        ref = body()
        rigged(ref)
        ref.vertex_groups["Upper"].remove([5,6])
        ref.vertex_groups["Lower"].add([5,6],1,"REPLACE")
        soft = panel("Soft",-.9,.35)
        result = self.fit([soft],ref)
        self.assertTrue(result["metrics"]["bound"])
        for i,point in enumerate(positions(soft)):
            upper = soft.vertex_groups["Upper"].weight(i)
            lower = soft.vertex_groups["Lower"].weight(i)
            self.assertAlmostEqual(upper+lower,1,places=5)
            self.assertAlmostEqual(upper,(1-point[0])*.5,places=5)
        hard = panel("Armor",-.9,.35)
        result = self.fit([hard],ref,rigid_parts=[hard.name],pose_bones=["Upper"],pose_degrees=30)
        m = result["metrics"]
        self.assertEqual(m["after"]["triangle_hits"],0)
        self.assertEqual(m["pose_status"],"failed")
        self.assertTrue(any(p["triangle_hits"] or p["penetrating_samples"] for p in m["poses"]), m)
        self.assertTrue(result["failures"])

    def test_bad_inputs_preserve_objects(self):
        ref, far = body(), panel("Far",z=7)
        old = positions(far)
        self.assertTrue(self.fit([far],ref)["failures"])
        self.assertEqual(old,positions(far))
        self.assertTrue(self.fit([ref],ref)["failures"])
        self.assertTrue(self.fit([panel("Invalid")],ref,iterations=-1)["failures"])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(GarmentTests)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Garment regression failed")
