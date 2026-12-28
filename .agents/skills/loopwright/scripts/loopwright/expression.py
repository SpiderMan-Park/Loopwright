# SPDX-License-Identifier: MIT
"""Install one manual, reversible expression from two static, matching sculpts."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from . import __version__
from .config import PKG, find_blender
from .store import digest, dump, read


def commands(subs):
    p = subs.add_parser("expression", allow_abbrev=False,
                        help="Transfer a matching static pose to a linked shape key in a new BLEND")
    p.add_argument("asset", metavar="NEUTRAL", help="Neutral BLEND to preserve")
    p.add_argument("--pose", required=True, help="BLEND with the same meshes sculpted into a new pose")
    p.add_argument("--include", required=True, nargs="+",
                   help="Exact mesh names in both scenes. The first mesh controls the others")
    p.add_argument("--name", default="Expression", help="New shape key name (default: Expression)")
    p.add_argument("--output", required=True, help="New directory for model.blend and report.json")


def run(a):
    asset = Path(a.asset).expanduser().resolve()
    pose = Path(a.pose).expanduser().resolve()
    dest = Path(a.output).expanduser()
    if dest.is_symlink() or dest.exists():
        raise ValueError("Select a new output directory")
    dest = dest.resolve()
    if any(not p.is_file() or p.suffix.lower() != ".blend" for p in (asset, pose)) or asset.samefile(pose):
        raise ValueError("Select separate neutral and posed BLEND files")
    if (not isinstance(a.include, list) or not a.include
            or not all(isinstance(n, str) and n.strip() for n in a.include)
            or len(set(a.include)) != len(a.include)):
        raise ValueError("Use unique, nonempty mesh names in --include")
    name = getattr(a, "name", "Expression")
    if (not isinstance(name, str) or not name.strip() or name != name.strip()
            or not name.isprintable() or name.casefold() == "basis" or len(name.encode("utf-8")) > 63):
        raise ValueError("Choose a printable shape key name other than Basis, up to 63 UTF-8 bytes")
    blender = shutil.which(find_blender())
    if not blender:
        raise ValueError("Set BLENDER_BIN to an installed Blender")
    source = digest(asset), digest(pose)
    if source[0] == source[1]:
        raise ValueError("Provide a distinct posed sculpt")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".expression-", dir=dest.parent) as temp:
        folder = Path(temp)
        request = folder / "request.json"
        bundle = folder / "bundle"
        bundle.mkdir()
        dump(request, dict(neutral=str(asset), pose=str(pose), include=a.include, name=name))
        cmd = [blender, "-b", "--factory-startup", "--disable-autoexec", "--offline-mode",
               "--python-exit-code", "19", "--python", str(PKG/"blender"/"expression_worker.py"),
               "--", str(request)]
        cp = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if (folder/"error.txt").is_file():
            raise ValueError((folder/"error.txt").read_text(encoding="utf-8"))
        model = bundle / "model.blend"
        if cp.returncode or not model.is_file() or not (folder/"checks.json").is_file():
            raise RuntimeError("Expression transfer failed: " + cp.stdout.decode("utf-8", "replace")[-1500:])
        if (digest(asset), digest(pose)) != source:
            raise ValueError("An input BLEND changed during expression transfer")
        report = read(folder/"checks.json")
        if (report["objects"] != a.include or report["shape_key"] != name
                or report["control"] != a.include[0] or report["amounts"] != [0, .5, 1, 0]):
            raise ValueError("Missing linked shape key or incomplete readback")
        report.update(version=__version__, neutral_sha256=source[0], pose_sha256=source[1],
                      model=model.name, sha256=digest(model), report="report.json",
                      geometry_verified=True, accepted=False,
                      scope="One manual shape key on selected meshes. The saved value is zero. "
                            "World-space distances use the scene unit scale.",
                      contact_scope="Follower counts are triangle overlap candidates with the control "
                                    "at each sampled value. Intentional attachment is possible. "
                                    "These counts do not decide acceptance.",
                      limitations=["Vertex correspondence must be authored consistently in both files.",
                                   "Surface tests cover selected meshes at the listed values only. "
                                   "Check contacts between shells and objects separately.",
                                   "Appearance, likeness, rigging and export require independent review."])
        dump(bundle/"report.json", report)
        if dest.exists() or dest.is_symlink():
            raise ValueError("Output directory appeared during expression transfer")
        bundle.rename(dest)
    return report


def execute(a):
    report = run(a)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0
