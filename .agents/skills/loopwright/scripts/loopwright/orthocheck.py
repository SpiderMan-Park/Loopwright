# SPDX-License-Identifier: MIT
"""Offline material renders and independent checks of a shared orthographic frame."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from . import __version__
from .config import PKG, find_blender
from .store import digest, dump, read


def commands(subs):
    p = subs.add_parser("inspect-ortho", allow_abbrev=False,
                        help="Render one BLEND front, side and back at a common orthographic scale")
    p.add_argument("asset", metavar="MODEL", help="Local BLEND, standing upright +Z and facing -Y")
    p.add_argument("--output", required=True, help="New destination directory")
    p.add_argument("--portable", action="store_true",
                   help="Record the BLEND name and PNG names without machine-specific paths")
    p.add_argument("--include", nargs="+", help="Only these mesh names (default: all render-enabled meshes)")
    p.add_argument("--side-view", choices=("left", "right"), default="left",
                   help="Blender convention. Left is from -X (character right), right from +X (character left)")
    p.add_argument("--size", type=int, default=1024, help="Square image size in pixels")
    p.add_argument("--samples", type=int, default=16, help="Cycles sample limit")
    p.add_argument("--span-m", type=float, help="Fixed edge of the square frame in metres")
    p.add_argument("--center-m", type=float, nargs=3, metavar=("X", "Y", "Z"), help="Fixed frame centre in metres")


def _verify(data, job, folder, out):
    from PIL import Image
    size = job["size"]
    side = -1 if job["side_view"] == "left" else 1
    axes = dict(front=(0,-1,0), side=(side,0,0), back=(0,1,0))
    views = data["views"]
    if set(views) != set(axes) or (job["include"] and data["objects"] != job["include"]):
        raise ValueError("Unexpected view or mesh selection")
    span = job["span_m"] or views["front"]["span_m"]
    center = job["center_m"] or data["center_m"]
    scale = size/span
    checks = dict(orthographic=True, axes=True, same_resolution=True, same_scale=True,
                  same_horizon=True, same_vertical_frame=True, unclipped=True)
    def close(a, b, eps=1.e-5):
        return len(a) == len(b) and all(abs(x-y) <= eps for x,y in zip(a,b))
    for name, (x,y,z) in axes.items():
        view = views[name]
        path = folder / (name + ".png")
        with Image.open(path) as image:
            checks["same_resolution"] &= image.size == (size, size)
            box = image.getchannel("A").getbbox()
        if not box:
            raise ValueError("Empty render in " + name + ". Check the object selection and materials.")
        view.update(render=str(out/path.name), sha256=digest(path), alpha_bounds_px=list(box))
        view["axes_ok"] = (close(view["camera_axis"], (x,y,z)) and close(view["look_axis"], (-x,-y,-z))
                           and close(view["right_axis"], (-y,x,0)) and close(view["up_axis"], (0,0,1)))
        checks["axes"] &= view["axes_ok"]
        checks["orthographic"] &= view["projection"] == "ORTHO"
        checks["same_scale"] &= (math.isclose(view["span_m"], span, rel_tol=1e-6)
                                 and math.isclose(view["pixels_per_m"], scale, rel_tol=1e-6))
        checks["same_horizon"] &= abs(view["horizon_y_px"] - size/2) <= .01
        top, bottom = [(size/2 - (b[2]-center[2])*scale) for b in reversed(data["bounds_m"])]
        rect = view["projected_bounds_px"]
        checks["same_vertical_frame"] &= close([rect[1],rect[3],view["ground_y_px"]],
                                                [top,bottom,size/2+center[2]*scale], .01)
        view["clipped"] |= (min(box[:2]) <= 0 or max(box[2:]) >= size or min(rect) <= 0 or max(rect) >= size)
        checks["unclipped"] &= not view["clipped"]
    data.update(span_m=span, pixels_per_m=scale, checks=checks, geometry_verified=all(checks.values()))


def run(a):
    asset = Path(a.asset).expanduser().resolve()
    out = Path(a.output).expanduser().resolve()
    if asset.suffix.lower() != ".blend" or not asset.is_file():
        raise ValueError("Select an existing BLEND")
    if out.exists():
        raise ValueError("Select a new output directory")
    if not 64 <= a.size <= 8192 or not 1 <= a.samples <= 4096:
        raise ValueError("Use a size from 64 to 8192 and samples from 1 to 4096")
    if a.span_m is not None and not (math.isfinite(a.span_m) and a.span_m > 0):
        raise ValueError("Require a positive finite --span-m")
    if a.center_m is not None and not all(map(math.isfinite, a.center_m)):
        raise ValueError("Require a finite --center-m")
    if a.include and (len(set(a.include)) != len(a.include) or not all(n.strip() for n in a.include)):
        raise ValueError("Use unique mesh names in --include")
    blender = shutil.which(find_blender())
    if not blender:
        raise ValueError("Set BLENDER_BIN to an installed Blender")
    job = dict(include=a.include, size=a.size, samples=a.samples, side_view=a.side_view,
               span_m=a.span_m, center_m=a.center_m)
    source = digest(asset)
    with tempfile.TemporaryDirectory(prefix="lw-ortho-") as temp:
        folder = Path(temp).resolve()
        request = folder / "request.json"
        dump(request, job)
        command = [blender, "-b", "--factory-startup", "--disable-autoexec", "--offline-mode", str(asset),
                   "--python-exit-code", "19", "--python", str(PKG / "blender" / "orthocheck_worker.py"),
                   "--", str(request)]
        cp = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if (folder / "error.txt").is_file():
            raise ValueError((folder / "error.txt").read_text(encoding="utf-8"))
        if cp.returncode or not (folder / "geometry.json").is_file():
            raise RuntimeError("Blender inspection failed: " + cp.stdout.decode("utf8","replace")[-1500:])
        data = read(folder / "geometry.json")
        _verify(data, job, folder, out)
        if digest(asset) != source:
            raise ValueError("BLEND changed during orthographic inspection")
        data.update(version=__version__, asset=str(asset), sha256=source, size=a.size, samples=a.samples,
                    selection="explicit" if a.include else "all",
                    side_view=a.side_view, character_side="right" if a.side_view == "left" else "left",
                    report=str(out / "report.json"), accepted=False,
                    scope="Orthographic geometry only. No appearance or identity score.",
                    convention="Character faces -Y, up +Z. Camera axes point from subject to camera. Pixel origin top left.")
        out.mkdir(parents=True, exist_ok=False)
        for view in data["views"].values():
            dest = Path(view["render"])
            with (folder / dest.name).open("rb") as src, dest.open("xb") as file:
                shutil.copyfileobj(src, file)
        if getattr(a, "portable", False):
            data.update(asset=asset.name, report="report.json", path_base="report_directory")
            for view in data["views"].values():
                view["render"] = Path(view["render"]).name
        dump(out / "report.json", data)
    return data


def execute(a):
    report = run(a)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["geometry_verified"] else 3
