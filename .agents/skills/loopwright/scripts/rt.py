# SPDX-License-Identifier: MIT
"""`rt` for the Loopwright skill: runs the skill's own session CLI (scripts/loopwright/session.py).

    python3 <skill dir>/scripts/rt.py <command> ...     (`--help` lists the commands)

Self-contained: everything it needs ships in this skill (code in scripts/loopwright/, prompts in roles/*.md).
Python >= 3.10, Blender and Pillow for image analysis.
"""

import os
import sys
sys.dont_write_bytecode=True
from pathlib import Path

if sys.version_info < (3, 10):
    sys.exit(f"loopwright: needs Python >= 3.10 (this is {sys.version.split()[0]}); run it with a newer Python")
sys.path.insert(0, str(Path(__file__).resolve().parent))

from loopwright.session import _q, main  # noqa: E402

# Keep CLI hints usable from the caller's working directory.
if __name__ == "__main__":
    launcher = "python -X utf8" if os.name == "nt" else "python3"
    try:
        script = Path(os.path.relpath(sys.argv[0])).as_posix()
    except ValueError:  # Project and shell on different Windows volumes.
        script = ".agents/skills/loopwright/scripts/rt.py"
    main(prog=f"{launcher} {_q(script)}")
