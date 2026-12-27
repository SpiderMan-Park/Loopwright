# SPDX-License-Identifier: MIT
"""Inspect evaluated Blender surfaces, without saving or modifying the input scene."""
from __future__ import annotations
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from . import __version__
from .config import PKG, find_blender
from .store import digest, dump, read


CONFIRMED = ("intersections", "zero_area_triangles")
SUSPECTED = ("contacts", "coplanar_overlaps", "near_zero_triangles", "folded_quads")
COUNTS = ("source_faces", "faces", "triangles", "shells", "triangle_intersections", *CONFIRMED, *SUSPECTED)


def commands(subs):
    p = subs.add_parser("inspect-surfaces", allow_abbrev=False,
                        help="Inspect evaluated loop triangles for same-shell crossings, collapse and folds")
    p.add_argument("asset", metavar="MODEL", help="Local .blend file")
    p.add_argument("--output", required=True, help="New directory for a portable report.json")
    p.add_argument("--include", nargs="+", help="Only these meshes (default: all in the active view layer)")


def status(row):
    if any(row[key] for key in CONFIRMED):
        return "issues_found"
    if any(row[key] for key in SUSPECTED):
        return "needs_review"
    return "no_findings"


def run(a):
    asset = Path(a.asset).expanduser().resolve()
    out = Path(a.output).expanduser().resolve()
    if not asset.is_file() or asset.suffix.lower() != ".blend":
        raise ValueError("Select an existing BLEND")
    if out.exists():
        raise ValueError("Select a new output directory")
    if a.include is not None and (not a.include or len(set(a.include)) != len(a.include)
                                  or not all(name.strip() for name in a.include)):
        raise ValueError("Provide unique nonempty mesh names")
    blender = shutil.which(find_blender())
    if not blender:
        raise ValueError("Set BLENDER_BIN to an installed Blender")
    source = digest(asset)
    with tempfile.TemporaryDirectory(prefix="lw-surfaces-") as tmp:
        folder = Path(tmp).resolve()
        request = folder / "request.json"
        dump(request, dict(asset=str(asset), include=a.include))
        argv = [blender, "-b", "--factory-startup", "--disable-autoexec", "--offline-mode", str(asset),
                "--python-exit-code", "19", "--python", str(PKG / "blender" / "surface_worker.py"),
                "--", str(request)]
        cp = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if (folder/"error.txt").is_file():
            raise ValueError((folder/"error.txt").read_text(encoding="utf-8"))
        if cp.returncode or not (folder/"surfaces.json").is_file():
            raise RuntimeError("Blender surface review failed: " + cp.stdout.decode("utf8", "replace")[-1500:])
        report = read(folder/"surfaces.json")
    if digest(asset) != source:
        raise ValueError("The input BLEND changed during inspection")
    objects = report["objects"]
    if not objects or (a.include and [row["name"] for row in objects] != a.include):
        raise ValueError("Incomplete surface review")
    for row in objects:
        row["status"] = status(row)
    objects.sort(key=lambda row: (-row["intersections"], -row["zero_area_triangles"],
                                  -sum(row[k] for k in SUSPECTED), row["name"]))
    totals = {k:sum(row[k] for row in objects) for k in COUNTS}
    report.update(version=__version__, asset=asset.name, sha256=source, report="report.json",
                  status=status(totals), accepted=False, totals=totals,
                  confirmed=list(CONFIRMED), suspected=list(SUSPECTED),
                  scope="Current frame, active view layer, evaluated mesh loop triangles in world units. "
                        "Indices are zero-based on evaluated geometry, before export.",
                  counting="Shells connect by shared polygon edges. One result per unordered polygon pair. "
                           "Intersections require a positive interior segment across both planes. "
                           "Triangle intersections count each crossing before grouping. "
                           "Folded quads have split normals more than 90 degrees apart.",
                  limitations=[
                      "Excludes the same polygon, polygons sharing any vertex, separate shells and separate objects.",
                      "Cannot assess other frames, render-only changes, unrealized instances or export retriangulation.",
                      "Zero-area triangles are omitted from intersection tests. Near degeneracy, tangency and "
                      "coplanar overlap require visual checks. Strong folds can be intentional.",
                      "This inspection does not establish manifoldness, appearance or character likeness."])
    out.mkdir(parents=True, exist_ok=False)
    dump(out/"report.json", report)
    return report


def execute(a):
    report = run(a)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "no_findings" else 3
