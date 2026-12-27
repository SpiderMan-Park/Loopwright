# SPDX-License-Identifier: MIT
"""Reference-only consistency diagnostics, independent of any model."""
import unittest
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents/skills/loopwright/scripts"))
from loopwright.correspondence import source_consistency


class FrameConsistency(unittest.TestCase):
    def setUp(self):
        self.views=[dict(camera=name,role=role,pixels_per_m=1000,centre=[100,200],
                        pins=[{"group":"lapel"},{"group":"lapel"},{"group":"pin"}])
                    for name,role in (("A","fit"),("B","fit"),("C","check"))]
        self.obs={"A":dict(axes=[[1,0,0],[0,0,-1]],location=[0,-1,0]),
                  "B":dict(axes=[[0,-1,0],[0,0,-1]],location=[-1,0,.020]),
                  "C":dict(axes=[[0,1,0],[0,0,-1]],location=[1,0,1])}
        self.refs={"A":[[88,180],[112,171],[100,185]],"B":[[65,200],[68,191],[65,205]]}

    def diagnose(self,limit=3):
        return source_consistency(self.views,self.obs,self.refs,limit)

    def test_common_height_agrees_and_holdout_is_not_read(self):
        r=self.diagnose()
        self.assertEqual(r["conflicts"],[])
        self.assertEqual(r["regions"]["lapel"]["pair_bound_mm"],0)

    def test_mean_bound_and_equal_gate(self):
        self.refs["B"][0][1]+=12
        self.refs["B"][1][1]-=4
        r=self.diagnose()
        self.assertEqual(r["regions"]["lapel"]["pair_bound_mm"],4)
        self.assertEqual(r["conflicts"],["lapel"])
        self.assertEqual(self.diagnose(4)["conflicts"],[])

    def test_reverse_pair_same_gap(self):
        self.refs["B"][2][1]+=8
        first=self.diagnose()
        self.views.reverse()
        self.assertEqual(first["regions"]["pin"]["pair_bound_mm"],self.diagnose()["regions"]["pin"]["pair_bound_mm"])

    def test_parallel_pair_can_still_disagree(self):
        self.obs["B"]["axes"]=[[1,0,0],[0,0,-1]]
        self.assertIn("pin",self.diagnose()["conflicts"])


if __name__=="__main__":
    unittest.main()
