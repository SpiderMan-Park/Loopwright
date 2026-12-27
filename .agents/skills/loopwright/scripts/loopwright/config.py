# SPDX-License-Identifier: MIT
"""Local configuration. Only explicit project settings are read, without executing a shell."""
from __future__ import annotations
from dataclasses import dataclass, field
import os
from pathlib import Path
import shutil
import sys

PKG = Path(__file__).resolve().parent
SKILL = PKG.parent.parent
STEP_SAFETY_CAP = 500


def setting(name: str) -> str | None:
    override = os.environ.get(name)
    env = SKILL / ".env"
    if not override and env.is_file():
        for line in env.read_text(encoding="utf-8-sig").splitlines():
            key, _, val = line.removeprefix("export ").partition("=")
            if key.strip() == name:
                override = val.split(" #", 1)[0].strip().strip("\"'")
                # A private settings file travels with its tools and model assets.
                if override and name == "BLENDER_BIN" and ("/" in override or "\\" in override):
                    return str((env.parent / Path(override).expanduser()).resolve())
                break
    return os.path.expanduser(override) if override else None


def resource(name: str) -> Path | None:
    value = setting(name)
    return (SKILL / value).resolve() if value else None


def find_blender() -> str:
    override = setting("BLENDER_BIN")
    if override:
        return override
    found = shutil.which("blender")
    if found:
        return found
    if os.name == "nt":
        for key in ("ProgramFiles", "ProgramW6432"):
            location = os.environ.get(key)
            if not location:
                continue
            base = Path(location) / "Blender Foundation"
            for exe in sorted(base.glob("Blender */blender.exe"), reverse=True):
                if exe.is_file():
                    return str(exe)
    if sys.platform == "darwin":
        for prefix in (Path.home(), Path(sys.executable).resolve().parents[-1]):
            app = prefix / "Applications" / "Blender.app" / "Contents" / "MacOS" / "Blender"
            if app.is_file():
                return str(app)
    return "blender"


@dataclass
class Config:
    blender_bin: str = field(default_factory=find_blender)
    blender_host: str = "127.0.0.1"
    blender_port: int = 8765
    bridge_script: Path = PKG / "blender" / "bridge_server.py"
    target_faces: int | None = None
    face_limit: int | None = None
    face_tolerance: float | None = None
    strict_quads: bool = False
    max_rounds: int = 25
    max_react_steps: int = 0
    views: tuple[str, ...] = ("front", "left", "three_quarter")
    render_resolution: int = 768
