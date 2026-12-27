# SPDX-License-Identifier: MIT
"""Read the named instruction sections used by a detail session."""
from __future__ import annotations

from pathlib import Path
import re
from types import MappingProxyType

_SECTIONS = {
    "common": ("images",),
    "planner": ("guide.draw", "guide.adjust", "plan.rules", "plan.inputs", "plan.submit"),
    "executor": ("model.start", "model.rules", "model.round", "task.begin", "task.resume",
                 "task.focus", "task.next"),
    "critic": ("review.rules", "review.inputs", "review.output"),
}
_BLOCK = re.compile(
    r"^<!-- loopwright ([a-z.]+) -->\n```text\n(.*?)\n```[ \t]*$",
    flags=re.MULTILINE | re.DOTALL,
)


def sections(folder: Path):
    collection = {}
    for role, required in _SECTIONS.items():
        path = folder / f"{role}.md"
        content = path.read_text(encoding="utf-8-sig")
        parts = _BLOCK.findall(content)
        indexed = dict(parts)
        missing = sorted(set(required).difference(indexed))
        if missing:
            raise ValueError(f"Incomplete role {role}, missing {missing}")
        if (len(parts) != len(required) or content.count("<!-- loopwright ") != len(parts)
                or any(not block.strip() or '```' in block for block in indexed.values())):
            raise ValueError(f"Malformed or repeated instructions in {path.name}")
        collection.update(indexed)
    return MappingProxyType(collection)


INSTRUCTIONS = sections(Path(__file__).resolve().parents[2] / "roles")


def compose(section, **fields):
    body = INSTRUCTIONS[section]
    if not fields:
        return body
    return body.format_map(fields)
