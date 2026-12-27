# SPDX-License-Identifier: MIT
"""Measured pin and mesh contracts. These hand-written points do not test likeness."""
import copy
from pathlib import Path
import sys
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/".agents"/"skills"/"loopwright"/"scripts"))
from loopwright.face_pins import solve

try:
    import bpy
except ModuleNotFoundError:
    bpy = None
else:
    import bmesh
    from loopwright.blender import character


BASE = {
    "front": {"crown":[250,0],"chin":[250,400],"eye_l":[189,237],"eye_r":[311,237],
              "lip_l":[214,326],"lip_r":[286,326],"nose":[250,288]},
    "side": {"crown":[200,0],"chin":[180,400],"eye":[205,239],"bridge":[225,251],
             "nose":[253,288],"lip":[232,328]},
}
PINS = {
    "front": dict(BASE["front"], eye_inner_l=[214,239], eye_outer_l=[162,234],
                  eye_upper_l=[189,227], eye_lower_l=[189,245], eye_inner_r=[286,238],
                  eye_outer_r=[339,240], eye_upper_r=[311,228], eye_lower_r=[311,244],
                  brow_inner_l=[217,207], brow_arch_l=[181,197], brow_outer_l=[150,213],
                  brow_inner_r=[283,209], brow_arch_r=[321,200], brow_outer_r=[350,212],
                  ala_l=[221,295], ala_r=[279,295], lip_upper=[250,320],
                  lip_center=[250,328], lip_lower=[250,339], jaw_l=[145,314], jaw_r=[355,314],
                  temple_l=[123,179], temple_r=[377,179], cheek_l=[116,264], cheek_r=[384,264]),
    "side": dict(BASE["side"], subnasale=[226,303], chin_front=[214,370],
                 ear_top=[63,199], ear_bottom=[74,301]),
}


def gaze(dx):
    """Two 50-pixel openings, with their centers at x=189 and x=311."""
    pins = copy.deepcopy(PINS)
    f = pins["front"]
    f["eye_outer_l"][0],f["eye_outer_r"][0] = 164,336
    for side in "lr":
        f["eye_"+side][0] += dx
    return pins


class Measurements(unittest.TestCase):
    def test_legacy_contract_and_independent_groups(self):
        self.assertEqual(solve(BASE)["applied"], dict(eye_gap=.305,lip_width=.18,
                         projection=.07,eye=.405,nose=.28,lip=.1825))
        for group,view,keys in (
            ("eye_upper_l","front",("eye_inner_l","eye_outer_l","eye_upper_l","eye_lower_l")),
            ("brow_arch_x_r","front",("brow_inner_r","brow_arch_r","brow_outer_r")),
            ("ala_width","front",("ala_l","ala_r")), ("jaw_width","front",("jaw_l","jaw_r")),
            ("lip_upper","front",("lip_upper","lip_center","lip_lower")),
            ("chin_depth","side",("subnasale","chin_front")),
            ("temple_width","front",("temple_l","temple_r")),
            ("cheek_width","front",("cheek_l","cheek_r")),
            ("ear_height","side",("ear_top","ear_bottom")),
        ):
            with self.subTest(group=group):
                pins = copy.deepcopy(BASE)
                pins[view].update({k:PINS[view][k] for k in keys})
                applied = solve(pins)["applied"]
                self.assertIn(group,applied)
                self.assertNotIn("pupil_shift",applied)
                del pins[view][keys[0]]
                with self.assertRaisesRegex(ValueError,"Incomplete"):
                    solve(pins)

    def test_normalization_and_profile_direction(self):
        result = solve(PINS)
        self.assertFalse(result["clipped"])
        self.assertEqual(result["height_residuals"]["lip"],0.)
        applied = result["applied"]
        self.assertEqual(applied["eye_outer_rise_l"],.0075)
        self.assertEqual(applied["eye_outer_rise_r"],-.0075)
        self.assertEqual(applied["chin_depth"],-.0275)
        self.assertEqual(applied["ear_height"],.255)
        self.assertEqual(applied["ear_depth"],.39125)
        self.assertNotIn("estimated",result)
        shifted = copy.deepcopy(PINS)
        shifted["side"] = {k:[900-3*x,2+3*y] for k,(x,y) in PINS["side"].items()}
        shifted["front"] = {k:[20+2*x,15+2*y] for k,(x,y) in PINS["front"].items()}
        self.assertEqual(solve(shifted)["applied"],applied)

    def test_estimates_are_not_observations(self):
        self.assertNotIn("estimated",solve(BASE))
        no_ears = dict(PINS,side={k:v for k,v in PINS["side"].items() if not k.startswith("ear_")})
        result = solve(no_ears)
        estimated = result["estimated"]
        self.assertAlmostEqual(estimated["ear_center"]-estimated["ear_height"]/2,.2425)
        self.assertTrue(estimated.keys().isdisjoint(result["measured"]))
        self.assertEqual(estimated,{k:result["applied"][k] for k in estimated})

    def test_common_pupil_shift_requires_paired_openings_and_has_limits(self):
        for dx in (-4,4):
            result = solve(gaze(dx))
            self.assertEqual(result["applied"]["pupil_shift"],dx/400)
            self.assertFalse(result["clipped"])
        for dx in (-10,10):
            result = solve(gaze(dx))
            self.assertAlmostEqual(result["measured"]["pupil_shift"],dx/400)
            self.assertEqual(result["applied"]["pupil_shift"],(-1 if dx<0 else 1)*.015625)
            self.assertEqual(result["clipped"],["pupil_shift"])

    def test_reject_conflicts_and_report_limits(self):
        for view,key,point in (
            ("front","eye_lower_l",[189,235]), ("front","eye_inner_r",[340,237]),
            ("front","brow_arch_r",[370,214]), ("front","lip_upper",[250,330]),
            ("front","jaw_l",[360,314]), ("front","ala_l",[221,345]),
            ("front","cheek_l",[86,236]), ("front","temple_l",[360,179]),
            ("front","eye_inner_l",[189,False]), ("front","typo",[1,1]),
            ("side","subnasale",[256,301]), ("side","chin_front",[226,302]),
            ("side","ear_top",[63,280]), ("side","ear_bottom",[240,301]),
            ("side","lip",[232,354]),
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                pins = copy.deepcopy(PINS)
                pins[view][key] = point
                solve(pins)
        result = solve(dict(PINS,front=dict(PINS["front"],eye_lower_r=[311,238])))
        self.assertIn("eye_lower_r",result["clipped"])
        self.assertAlmostEqual(result["measured"]["eye_lower_r"],.0025)
        self.assertEqual(result["applied"]["eye_lower_r"],.009)


@unittest.skipUnless(bpy,"Run mesh checks in Blender")
class FeatureMesh(unittest.TestCase):
    def build(self, pins=PINS, width=.14):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        spec = dict(height=1.,build="regular",segments=16,hair="none",profile={"head":width},
                    primary="#465246",accent="#875656",skin="#BA8976",hair_color="#52382D",
                    face=solve(pins)["applied"])
        character.build(spec)
        return bpy.data.objects["LW_Head"].data,bpy.data.objects["LW_Face"].data

    def points(self, mesh, material):
        indices = {i for p in mesh.polygons if mesh.materials[p.material_index].name=="LW_"+material
                   for i in p.vertices}
        return [tuple(mesh.vertices[i].co) for i in sorted(indices)]

    def shells(self, mesh, material):
        topology = bmesh.new()
        try:
            topology.from_mesh(mesh)
            shells = []
            unseen = {v for v in topology.verts
                      if mesh.materials[v.link_faces[0].material_index].name=="LW_"+material}
            while unseen:
                shell = [unseen.pop()]
                for v in shell:
                    for edge in v.link_edges:
                        other = edge.other_vert(v)
                        if other in unseen:
                            unseen.remove(other)
                            shell.append(other)
                shells.append([tuple(v.co) for v in shell])
            return shells
        finally:
            topology.free()

    def test_pupils_move_inside_stationary_sockets_and_lids(self):
        head,face = self.build(gaze(0))
        skin = self.points(head,"Skin")
        whites,brows = self.points(face,"Sclera"),self.points(face,"Hair")
        for dx,shift in ((-4,-4),(4,4),(10,6.25)):
            head,face = self.build(gaze(dx))
            self.assertEqual(skin,self.points(head,"Skin"))
            self.assertEqual(whites,self.points(face,"Sclera"))
            self.assertEqual(brows,self.points(face,"Hair"))
            # Measure actual iris and pupil shells separately from the liner and lip seam.
            for material in ("Iris","Ink"):
                spans = [(min(x for x,y,z in shell),max(x for x,y,z in shell))
                         for shell in self.shells(face,material)]
                disks = sorted((a,b) for a,b in spans if b-a<.01)
                self.assertEqual(len(disks),2)
                for (a,b),center in zip(disks,(189,311)):
                    self.assertAlmostEqual((a+b)/2,.182*(center+shift-250)/400,places=6)
                    self.assertGreater(a,.182*(center-25-250)/400)
                    self.assertLess(b,.182*(center+25-250)/400)

    def test_projected_eye_corners_opening_and_brows(self):
        _, face = self.build()
        eyes = self.points(face,"Sclera")
        brows = self.points(face,"Hair")
        for side,sign in (("l",-1),("r",1)):
            points = [p for p in eyes if sign*p[0]>0]
            for key in ("inner","outer","upper","lower"):
                px,py = PINS["front"]["eye_"+key+"_"+side]
                # Side eye is two pixels lower. The two views each contribute half.
                x = .182*(px-250)/400
                z = .818+.182*(399-py)/400
                self.assertLess(min(abs(u-x)+abs(v-z) for u,y,v in points),1e-6)
            px,py = PINS["front"]["brow_arch_"+side]
            row = [v for u,y,v in brows if abs(u-.182*(px-250)/400)<1e-6]
            self.assertAlmostEqual((min(row)+max(row))/2,.818+.182*(399-py)/400,places=6)
        _, changed = self.build(dict(PINS,front=dict(PINS["front"],eye_upper_l=[189,219])))
        updated = self.points(changed,"Sclera")
        self.assertEqual([p for p in eyes if p[0]>0],[p for p in updated if p[0]>0])
        self.assertGreater(max(v for x,y,v in updated if x<0),max(v for x,y,v in eyes if x<0))

    def test_profile_lip_boundaries_ala_and_jaw(self):
        head,face = self.build()
        skin = [tuple(v.co) for v in head.vertices]
        def center(key):
            z = .818+.182*(400-PINS["side"][key][1])/400
            return min(y for x,y,v in skin if abs(x)<1e-6 and abs(z-v)<1e-6)
        for key in ("nose","subnasale","lip","chin_front"):
            self.assertAlmostEqual(center("bridge")-center(key),.182*(PINS["side"][key][0]-225)/400,
                                   delta=5e-5)
        lip = [v for x,y,v in self.points(face,"Lip") if abs(x)<1e-6]
        self.assertAlmostEqual(max(lip),.818+.182*80/400,delta=1e-5)
        self.assertAlmostEqual(min(lip),.818+.182*61/400,delta=1e-5)
        width = 2*max(x for x,y,z in skin if abs(z-(.818+.182*86/400))<1e-6)
        self.assertAlmostEqual(width,.182*210/400,delta=1e-4)
        wider, _ = self.build(dict(PINS,front=dict(PINS["front"],ala_l=[213,295],ala_r=[287,295])))
        changed = [tuple(v.co) for v in wider.vertices]
        self.assertGreater(max(abs(a[1]-b[1]) for a,b in zip(skin,changed)),.0005)
        self.assertEqual([p for p in skin if p[1]>0],[p for p in changed if p[1]>0])

    def test_outline_and_ear_projection(self):
        legacy_head,legacy_face = self.build(BASE)
        self.assertEqual((len(legacy_head.polygons),len(legacy_face.polygons)),(808,3544))
        head,face = self.build()
        skin = [tuple(v.co) for v in head.vertices]
        # Separate the connected skull and ear shells before measuring head width.
        skull, *ears = sorted(self.shells(head,"Skin"),key=len,reverse=True)
        self.assertEqual(len(ears),2)
        for key in ("temple","cheek","jaw"):
            x,y = PINS["front"][key+"_r"]
            z = .818+.182*(400-y)/400
            self.assertAlmostEqual(max(u for u,v,w in skull if abs(w-z)<1e-6),
                                   .182*(x-250)/400,places=6)
        bridge = min(y for x,y,z in skin if abs(x)<1e-6 and abs(z-(.818+.182*149/400))<1e-6)
        for ear in ears:
            for key,extreme in (("ear_top",max),("ear_bottom",min)):
                x,y = PINS["side"][key]
                z = extreme(v[2] for v in ear)
                depths = [v[1] for v in ear if abs(v[2]-z)<1e-6]
                self.assertAlmostEqual(z,.818+.182*(400-y)/400,places=6)
                self.assertAlmostEqual((max(depths)+min(depths))/2-bridge,.182*(225-x)/400,places=6)
        trim = self.points(face,"Trim")
        _, moved = self.build(dict(PINS,side=dict(PINS["side"],ear_top=[53,187],ear_bottom=[64,289])))
        for a,b in zip(trim,self.points(moved,"Trim")):
            self.assertAlmostEqual(b[2]-a[2],.182*12/400,places=6)
            self.assertAlmostEqual(b[1]-a[1],.182*10/400,places=6)

    def test_closed_quads_no_degeneracy_or_folds(self):
        side_only = dict(BASE,side=dict(BASE["side"],subnasale=[226,303],chin_front=[214,370]))
        ears = dict(BASE,side=dict(BASE["side"],ear_top=[63,199],ear_bottom=[74,301]))
        temple = dict(BASE,front=dict(BASE["front"],temple_l=[123,179],temple_r=[377,179]))
        cheek = dict(BASE,front=dict(BASE["front"],cheek_l=[116,264],cheek_r=[384,264]))
        jaw_only = dict(BASE,front=dict(BASE["front"],jaw_l=[142,334],jaw_r=[358,334]))
        clipped = dict(PINS,front=dict(PINS["front"],jaw_l=[175,290],jaw_r=[325,290],
                       lip_upper=[250,311],lip_lower=[250,355],ala_l=[209,286],ala_r=[291,286]),
                       side=dict(PINS["side"],chin_front=[175,360],subnasale=[208,312],nose=[267,288]))
        for pins,width in ((PINS,.055),(PINS,.14),(PINS,.22),(side_only,.14),(jaw_only,.055),
                           (ears,.055),(temple,.14),(cheek,.14),(clipped,.055),(gaze(-10),.055)):
            for mesh in self.build(pins,width):
                with self.subTest(width=width,mesh=mesh.name):
                    topology = bmesh.new()
                    try:
                        topology.from_mesh(mesh)
                        self.assertTrue(all(e.is_manifold and e.is_contiguous for e in topology.edges))
                        self.assertTrue(all(len(f.verts)==4 for f in topology.faces))
                    finally:
                        topology.free()
                    mesh.calc_loop_triangles()
                    first = {}
                    for tri in mesh.loop_triangles:
                        self.assertGreater(tri.area,0.)
                        normal = first.setdefault(tri.polygon_index,tri.normal.copy())
                        self.assertGreater(normal.dot(tri.normal),0.,tri.polygon_index)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Feature pin regression")
