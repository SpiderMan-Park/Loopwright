# SPDX-License-Identifier: MIT
"""Standalone, offline contract tests for the controlled mesh prompt grammar."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents" / "skills" / "loopwright" / "scripts"))
from loopwright.mesh_prompt import parse_prompt


class MeshPromptTests(unittest.TestCase):
    def test_chinese_and_english(self):
        examples = [
            ("三角面，减到 2000 面", "Triangles, reduce to 2000 faces",
             dict(topology="triangles", reduce=True, faces=2000)),
            ("转三角面，不减面", "Triangulate without reducing",
             dict(topology="triangles", reduce=False)),
            ("全四边面，允许减面，目标192面", "All quads, allow decimation, target 192 faces",
             dict(topology="quads", reduce=True, faces=192)),
            ("四边面，最多 3 万面，不减面", "Quads, at most 30k faces, no reduction",
             dict(topology="quads", face_limit=30000, reduce=False)),
            ("保留原拓扑，不减面", "Keep original topology and do not decimate",
             dict(topology="keep", reduce=False)),
            ("不超过8万三角面，允许减面", "Up to 80K triangles, allow reduction",
             dict(topology="triangles", face_limit=80000, reduce=True)),
            ("三角面，目标 5,000 面，误差 5%", "Tris, target 5,000 faces, tolerance 5%",
             dict(topology="triangles", faces=5000, face_tolerance=5)),
            ("减到 1.5 万三角面", "Decimate to 15k triangles",
             dict(topology="triangles", reduce=True, faces=15000)),
            ("3万四边面，最多6万三角面，允许减面", "Max 60k triangles, 30k quads, allow decimation",
             dict(topology="quads", faces=30000, max_triangles=60000, reduce=True)),
        ]
        for zh, en, expected in examples:
            for text in (zh, en):
                with self.subTest(text=text):
                    self.assertEqual(parse_prompt(text), expected)

    def test_no_implicit_topology_or_reduction(self):
        for text, expected in [
            ("保留原网格", dict(topology="keep")),
            ("三角化", dict(topology="triangles")),
            ("2万个三角面", dict(topology="triangles", faces=20000)),
            ("不要减面", dict(reduce=False)),
            ("允许减面", dict(reduce=True)),
            ("目标 2000 面", dict(faces=2000)),
            ("约１．５万面", dict(faces=15000, face_tolerance=5)),
            ("目标约２Ｋ面，误差２.５％", dict(faces=2000, face_tolerance=2.5)),
            ("exactly 1,000 faces", dict(faces=1000, face_tolerance=0)),
            ("精确 2万个三角面", dict(topology="triangles", faces=20000, face_tolerance=0)),
            ("三角面，减面到2000", dict(topology="triangles", reduce=True, faces=2000)),
            ("四边面，面数 3万", dict(topology="quads", faces=30000)),
            ("三角面数不超过8万", dict(topology="triangles", face_limit=80000)),
            ("3k quads max 6k triangles", dict(topology="quads", faces=3000, max_triangles=6000)),
            ("减至 1.2k 面以内", dict(face_limit=1200, reduce=True)),
            ("10k faces, ±5%, max 9500 faces", dict(faces=10000, face_tolerance=5, face_limit=9500)),
            ("四边形面，300面以内，最多580三角面", dict(topology="quads", face_limit=300, max_triangles=580)),
        ]:
            with self.subTest(text=text):
                self.assertEqual(parse_prompt(text), expected)

    def test_reject_ambiguous_or_partial_matches(self):
        for text in (
            None, "", "    ", "5000", "3万", "减面" * 150, "身高 180cm", "目标 2 个材质",
            "三角面，最多3种材质", "四边面，身高180，允许减面", "四边面，允许减面，如果不损坏UV",
            "除非超过1000面才减面", "不要转三角面", "不允许三角面", "不要减到2000面",
            "only if over 30k triangles, reduce to 10k", "do not reduce to 2000 faces",
            "5000 faces or 3k faces", "3-5k triangles", "2k or fewer materials", "三角面或四边面",
            "允许减面，不减面", "保留原网格，减到500面", "保留原拓扑，转三角面",
            "三角面，四边面", "三角面，目标30面，目标50面", "目标1100面，最多1000面",
            "300四边面，最多599三角面", "误差5%", "目标精确500面，误差5%", "最多约500面",
            "目标2000面，容差101%", "目标-500面", "目标0面", "1.5面", "1.00001万面",
            "目标 1,50 面", "目标1,000,00 面", "目标2e4面", "目标100000001面", "最多1000000001面",
            "2个三角网格", "triangles and", "四边面，允许减面并且",
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_prompt(text)


if __name__ == "__main__":
    unittest.main()
