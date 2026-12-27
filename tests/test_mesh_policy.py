# SPDX-License-Identifier: MIT
"""Exercise mesh policies through the real CLI and inspect the exported OBJ files."""
from collections import Counter
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
RT = ROOT / ".agents" / "skills" / "loopwright" / "scripts" / "rt.py"


def geometry(path):
    points, faces = [], []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("v "):
            points.append(tuple(map(float, line.split()[1:4])))
        elif line.startswith("f "):
            faces.append(tuple(int(v.split("/")[0]) for v in line.split()[1:]))
    return points, faces


def check_rims(faces):
    edges = Counter((a, b) for face in faces for a, b in zip(face, face[1:] + face[:1]))
    border = [(a, b) for a, b in edges if (b, a) not in edges]
    links = dict(border)
    assert len(links) == len(border) and set(links) == set(links.values()), "Broken rim"
    rings = 0
    while links:
        vertex = next(iter(links))
        while vertex in links:
            vertex = links.pop(vertex)
        rings += 1
    assert rings == 2, f"Expected two open sleeve rims, found {rings}"


def exercise(folder):
    env = dict(os.environ, TEMP=str(folder), TMP=str(folder), TMPDIR=str(folder),
               PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    for key in ("CONFIG", "SCRIPTS", "DATAFILES", "EXTENSIONS"):
        env["BLENDER_USER_" + key] = str(folder / key)

    def run(name, source, count, width, *options, draft=False):
        before = hashlib.sha256(source.read_bytes()).digest()
        cmd = [sys.executable, "-B", "-X", "utf8", RT, "edit", source,
               "--formats", "obj", "--views", "front", "--output", name, "--attempts", "1", *options]
        proc = subprocess.run(cmd, cwd=folder, env=env, capture_output=True, timeout=300,
                              encoding="utf-8", errors="replace")
        assert hashlib.sha256(source.read_bytes()).digest() == before, f"Source changed: {source}"
        if proc.returncode != (3 if draft else 0):
            raise AssertionError(f"{name}: {proc.returncode}\n{proc.stdout[-1500:]}\n{proc.stderr[-1500:]}")
        report = json.loads((folder / name / "result.json").read_text(encoding="utf-8"))
        assert report["status"] == ("draft" if draft else "verified"), report.get("failures")
        obj, = [Path(p) for p in report["artifacts"] if p.endswith(".obj")]
        points, faces = geometry(obj)
        totals = report["after"]["totals"]
        assert totals["faces"] == len(faces) == count and totals["vertices"] == len(points), totals
        assert totals["quads"] == (count if width == 4 else 0) and all(len(f) == width for f in faces)
        print(name, report["status"], count, "triangles" if width == 3 else "quads", flush=True)
        return obj, points, faces

    sphere = ROOT / "examples" / "sphere_high.obj"
    sleeve = ROOT / "examples" / "sleeve_high.obj"
    run("a", sphere, 2000, 3, "--prompt", "三角面，减到 2000 面")
    obj, points, faces = run("b", sleeve, 192, 4, "--topology", "quads", "--reduce", "--faces", "192")
    check_rims(faces)
    _, converted, triangles = run("c", obj, 384, 3, "--prompt", "转三角面，不减面")
    assert len(converted) == len(points) and all(math.dist(a, b) < 1e-5 for a, b in zip(converted, points))
    check_rims(triangles)
    run("d", sphere, 5120, 3, "--topology", "triangles", "--faces", "2000", draft=True)
    _, kept, unchanged = run("e", obj, 192, 4)
    assert unchanged == faces and all(math.dist(a, b) < 1e-5 for a, b in zip(kept, points, strict=True))
    _, joined, rings = run("f", sleeve, 4608, 4, "--prompt", "全四边面，不减面")
    assert len(joined) == 4704
    check_rims(rings)
    run("g", sphere, 5120, 3, "--prompt", "不超过8万三角面，允许减面")
    bad = folder / "inconsistent.obj"
    bad.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nv 1 1 0\nf 1 2 3\nf 2 3 4\n", encoding="utf-8")
    run("h", bad, 2, 3, "--topology", "keep", draft=True)
    failures=json.loads((folder/"h"/"result.json").read_text(encoding="utf-8"))["failures"]
    assert any("winding_conflicts" in msg for msg in failures), failures


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="m") as tmp:
        exercise(Path(tmp).resolve())
