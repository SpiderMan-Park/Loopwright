# SPDX-License-Identifier: MIT
"""Run all offline suites with isolated Python and Blender subprocesses."""
from pathlib import Path
import os
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".agents" / "skills" / "loopwright" / "scripts"))
from loopwright.config import find_blender


def main():
    blender = shutil.which(find_blender())
    if not blender:
        sys.exit("Set BLENDER_BIN to an installed Blender executable.")
    env = dict(os.environ, BLENDER_BIN=blender, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    python = [sys.executable, "-B", "-X", "utf8"]
    background = [blender, "-b", "--factory-startup", "--disable-autoexec", "--offline-mode",
                  "--python-exit-code", "1", "--python"]
    checked = 0
    failures = []
    for command, suites in (
        (python, ("project", "ortho", "turnaround", "workflow", "bridge", "automation", "mesh_prompt", "convergence", "refine", "face_fit", "retention", "occlusion", "orthocheck", "portrait_review", "portrait_metrics", "photo_metrics", "photo", "expression", "surface_review", "consistency", "comparison", "calibration")),
        (background, ("geometry", "construction", "feature_pins", "evaluation", "viewport", "workspace", "autoretopo", "nativefit", "garment")),
        (python, ("session", "pipeline", "mesh_policy", "character_flow")),
    ):
        for suite in suites:
            checked += 1
            print(f"--- {suite} ---", flush=True)
            result = subprocess.run([*command, f"tests/test_{suite}.py"], cwd=ROOT, env=env)
            if result.returncode:
                failures.append(suite)
    if failures:
        sys.exit(f"Failed suites: {', '.join(failures)}")
    print(f"All {checked} suites passed.")


if __name__ == "__main__":
    main()
