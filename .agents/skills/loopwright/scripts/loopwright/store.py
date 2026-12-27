# SPDX-License-Identifier: MIT
"""Crash-consistent files. session.json is the only commit marker for a run."""
from __future__ import annotations
import contextlib
import hashlib
import json
import math
import os
from pathlib import Path
import time
import uuid


def digest(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def write(path: Path, data: bytes | str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{uuid.uuid4().hex[:16]}.tmp")
    with tmp.open("xb") as f:
        f.write(data.encode("utf-8") if isinstance(data, str) else data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def dump(path: Path, obj) -> None:
    write(path, json.dumps(obj, ensure_ascii=False, allow_nan=False, indent=2) + "\n")


def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


@contextlib.contextmanager
def locked(run: Path):
    """Exclude overlapping commands across all phases, including Blender mutations."""
    run.mkdir(parents=True, exist_ok=True)
    with (run / ".session.lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("Run is busy or cannot be locked. Retry after the current command.") from exc
        yield  # The OS releases the lock on close, including on process exit.


def obj_counts(path: Path) -> tuple[int, int]:
    """Validate the subset exported by Blender, including wire-only checkpoints."""
    verts = faces = 0
    with path.open(encoding="utf-8-sig") as f:
        for raw in f:
            fields = raw.split()
            if not fields:
                continue
            if fields[0] == "v":
                if len(fields) < 4 or not all(math.isfinite(float(x)) for x in fields[1:4]):
                    raise ValueError("invalid vertex in OBJ")
                verts += 1
            if fields[0] in ("f", "l"):
                face = fields[0] == "f"
                indices = [int(x.split("/")[0]) for x in fields[1:]]
                if len(set(indices)) < (3 if face else 2) or min(indices) < 1 or max(indices) > verts:
                    raise ValueError("invalid vertex reference in OBJ")
                faces += int(face)
    return verts, faces


class RunStore:
    def __init__(self, directory: Path):
        self.root = directory
        self.state = directory / "session.json"

    def load(self):
        if not self.state.is_file():
            raise ValueError("No session in this directory. Run detail start first.")
        state = read(self.state)
        if state.get("version") != 3:
            raise ValueError("Unsupported session version. Use detail start in a new directory.")
        return state

    def commit(self, s, event, **extra):
        dump(self.state, s)
        record = dict(t=time.time(), event=event, round=s["round"], step=s["step"],
                      revision=s["revision"], phase=s["phase"], **extra)
        try:
            with (self.root / "trace.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        except OSError as exc:
            import sys
            print(f"Warning: state saved, trace unavailable: {exc}", file=sys.stderr)

    def capture(self, bl, rev: int, size: dict, violations: list) -> dict:
        """A validated immutable snapshot before advancing the state pointer."""
        folder = self.root / "snapshots"
        folder.mkdir(exist_ok=True)
        tmp = folder / f".pending-{uuid.uuid4().hex}.obj"
        if size["verts"]:
            bl.snapshot(tmp.name)
        else:
            write(tmp, "# Empty Loopwright checkpoint\n")
        if obj_counts(tmp) != (size["verts"], size["faces"]):
            raise RuntimeError("Blender snapshot count mismatch")
        signature = digest(tmp)
        path = folder / f"{rev:06d}-{signature[:16]}.obj"
        os.replace(tmp, path)
        return dict(revision=rev, sha256=signature, path=str(path.relative_to(self.root).as_posix()),
                    verts=size["verts"], faces=size["faces"], violations=list(violations))

    def resolve(self, record: dict, *alternatives: Path) -> Path | None:
        for p in (self.root / record["path"], *alternatives, self.root / "autosave.obj"):
            try:
                if p.is_file() and digest(p) == record["sha256"]:
                    return p
            except OSError:
                continue
        return None

    def locate(self, state, record):
        copies = [self.root / f"round{int(tag[5:]):02d}" / "retopo.obj"
                  for tag, rev in state["checkpoints"].items() if tag.startswith("round")
                  and tag[5:].isdigit() and rev == record["revision"]]
        return self.resolve(record, *copies, self.root / "retopo.obj")

    def latest(self, state):
        for record in reversed(state["snapshots"]):
            if record["revision"] > state["revision"]:
                continue
            path = self.locate(state, record)
            if path is not None:
                return record, path
        raise RuntimeError("No intact snapshot. Start a new run with --resume and a verified OBJ.")

    def publish(self, state: dict) -> dict:
        """Copy the approved bytes. Never re-export an unreviewed live scene as accepted."""
        reviewed = state.get("review") or {}
        final = dict(output=None, exported=False, accepted=False, rounds=state["round"],
                     reviewed_revision=reviewed.get("revision"), score=None, stats=None,
                     source=None, error=None, status="failed", review_source=None)
        try:
            rec, src = self.latest(state)
            if not rec["verts"]:
                raise RuntimeError("No nonempty saved mesh to export")
            data = src.read_bytes()
            if hashlib.sha256(data).hexdigest() != rec["sha256"]:
                raise RuntimeError("Snapshot changed while preparing export")
            out = self.root / "retopo.obj"
            current = rec["revision"] == state["revision"] and not state.get("pending")
            if not current and out.exists():
                out = self.root / "retopo.draft.obj"
            if src != out:
                write(out, data)
            final.update(output=str(out), exported=True, exported_revision=rec["revision"],
                         sha256=rec["sha256"], source=src.relative_to(self.root).as_posix(), status="draft")
            matched = (current and reviewed.get("revision") == rec["revision"]
                       and reviewed.get("sha256") == rec["sha256"]
                       and reviewed.get("plan_id") == state.get("plan_id"))
            if matched:
                final.update(stats=reviewed["stats"], score=reviewed.get("score"),
                             review_source=reviewed.get("source"), budget=reviewed["budget"],
                             gate_failures=reviewed["gate"])
                if state["accepted"] and reviewed.get("passed") and not reviewed["gate"]:
                    final.update(accepted=True, status="accepted")
            elif not current or state["accepted"]:
                final["error"] = "Unverified revision. Exported a draft of the latest intact checkpoint."
        except (OSError, RuntimeError, ValueError) as exc:
            final["error"] = str(exc)
        dump(self.root / "result.json", final)
        state["exported"] = final["exported"]
        state["last_export"] = {key: final.get(key) for key in
                                ("status", "exported_revision", "output", "error")}
        self.commit(state, "export", status=final["status"], error=final["error"])
        return final
