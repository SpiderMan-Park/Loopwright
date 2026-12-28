# SPDX-License-Identifier: MIT
"""Loopwright's CLI. The session state, plan and mesh live under --run."""
from __future__ import annotations
import argparse
import os
from pathlib import Path
import shlex
import shutil
import sys

from .config import Config, SKILL
from .engine import Engine, initialize
from .planning import pretty
from .instructions import INSTRUCTIONS
from .store import RunStore, locked
from .blender.command_catalog import REGISTRY
from .workflow import parse_object
from . import automation, ortho, refine, comparison, calibration, retention, occlusion, orthocheck, portrait_review, surface_review, photo, expression


def _q(p):
    return "'" + str(p).replace("'", "''") + "'" if os.name=="nt" else shlex.quote(str(p))


def positive(v):
    n = int(v)
    if n < 1:
        raise argparse.ArgumentTypeError("positive integer required")
    return n


def parser(prog):
    root = argparse.ArgumentParser(prog=prog,description="Loopwright · character creation, reference modeling and editing in Blender")
    subs = root.add_subparsers(required=True,dest="cmd")
    automation.commands(subs)
    ortho.commands(subs)
    refine.commands(subs)
    retention.commands(subs)
    occlusion.commands(subs)
    orthocheck.commands(subs)
    portrait_review.commands(subs)
    surface_review.commands(subs)
    photo.commands(subs)
    expression.commands(subs)
    comparison.commands(subs)
    calibration.commands(subs)
    subs.add_parser("doctor",help="Check local dependencies").add_argument("--json",action="store_true")
    detail=subs.add_parser("detail",help="Interactive region-by-region quad modeling")
    operations=detail.add_subparsers(dest="operation",required=True)
    def add(cmd, doc):
        p = operations.add_parser(cmd,help=doc,description=doc)
        if cmd!="tools":
            p.add_argument("--run",required=True)
        return p
    for name in ("tools","status"):
        add(name, {"tools":"List modeling tools",
                   "status":"Inspect the saved workflow and Blender connection"}[name]).add_argument("--json",action="store_true")
    p = add("start","Start a clean Blender process and load the input")
    p.add_argument("mesh")
    p.add_argument("--faces",type=positive,required=True,help="target number of quads")
    p.add_argument("--face-limit",type=positive,help="hard limit on all faces")
    p.add_argument("--face-tolerance",type=float,help="allowed percentage from quad target")
    p.add_argument("--strict-quads",action="store_true",help="reject any non-quads")
    p.add_argument("--steps",type=int,default=0,help="per round, 0 uses the safety limit")
    p.add_argument("--rounds",type=positive,default=25)
    p.add_argument("--views",default="front,left,three_quarter")
    p.add_argument("--focus")
    p.add_argument("--resume")
    p.add_argument("--port",type=positive)
    p.add_argument("--ui",action="store_true")
    p.add_argument("--idle-timeout",type=float,default=7200)
    p = add("plan-render","Prepare images and a planning brief for Codex")
    p = add("plan-overlay","Register or remove a reference for one view")
    p.add_argument("--view",required=True)
    p.add_argument("image",nargs="?")
    p.add_argument("--remove",action="store_true")
    add("plan-set","Validate and commit a plan").add_argument("file")
    add("plan-reuse","Use a matching earlier plan manifest").add_argument("dir")
    add("brief","Print the current region and constraints").add_argument("--task-only",action="store_true")
    p = add("tool","Use one tool. Use - for standard input")
    p.add_argument("name")
    p.add_argument("args",nargs="?",default="{}")
    p.add_argument("--note",default="")
    p.add_argument("--json",action="store_true")
    p = add("verdict","Review the exact saved round and advance")
    p.add_argument("file",nargs="?")
    p.add_argument("--source",choices=["codex","self"],default="codex")
    p.add_argument("--unavailable")
    add("export","Export a verified revision or a marked draft").add_argument("--keep-blender",action="store_true")
    add("revive","Restore the most recent verified snapshot").add_argument("--ui",action="store_true")
    add("stop","Stop this session's Blender process")
    return root


def doctor():
    cfg = Config()
    location=cfg.bridge_script.parent
    modes={mode:(location/"loom_geometry"/(name+".py")).is_file() for mode,name in
            (("quads","autoretopo"),("mesh","mesh_policy"),("native","nativefit"),("garment","garment"))}
    modes["audit"]=(location/"asset_checks.py").is_file()
    from importlib.util import find_spec
    from . import __version__
    from .config import resource
    libs,task=resource("LOOPWRIGHT_FACE_LIBS"),resource("LOOPWRIGHT_FACE_TASK")
    mp=find_spec("mediapipe") is not None or bool(libs and (libs/"mediapipe"/"__init__.py").is_file())
    modes["create"]=(location/"character.py").is_file()
    modes["reference"]=modes["create"] and (location.parent/"turnaround.py").is_file() and find_spec("PIL") is not None
    return dict(version=__version__,python=sys.version.split()[0], blender=Path(cfg.blender_bin).name if shutil.which(cfg.blender_bin) else None,
                refinement=dict(numpy=find_spec("numpy") is not None, mediapipe=mp, detector=bool(task and task.is_file()),
                                worker=(location/"refine_worker.py").is_file()),
                modes=modes, automatic=all(modes.values()) and (location/"worker.py").is_file(),
                bridge=cfg.bridge_script.is_file(), tools=len(REGISTRY), templates=len(INSTRUCTIONS),
                skill=(SKILL/"SKILL.md").is_file(), cwd_writable=os.access(Path.cwd(),os.W_OK))


def from_file(name):
    if not name:
        raise ValueError("a JSON file or - is required")
    return parse_object(sys.stdin.read() if name=="-" else Path(name).read_text(encoding="utf-8-sig"))


def dispatch(a, prog, run):
    store = RunStore(run)
    def cmd(sub):
        return f"{prog} {sub}" if sub=="tools" else f"{prog} {sub} --run {_q(a.run)}"
    if a.cmd == "start":
        if any(p.name != ".session.lock" for p in run.iterdir()):
            raise ValueError("Use a new empty --run directory")
        if a.steps < 0:
            raise ValueError("steps must be nonnegative")
        return Engine(run,initialize(a),cmd).launch(a.ui)
    s = store.load()
    e = Engine(run,s,cmd)
    if a.cmd == "revive":
        return e.launch(a.ui,True)
    if a.cmd == "brief":
        return e.plan.brief(a.task_only)
    if a.cmd == "status":
        alive = bool(e.connect(False))
        next_cmd = ("revive" if s["pending"] or (not alive and s["phase"] in {"plan","build"}) else
                    dict(plan="plan-set" if s["plan_sources"] else "plan-render",build="brief",
                         review="verdict",done="export")[s["phase"]])
        if a.json:
            return pretty(dict(s,alive=alive,next=cmd(next_cmd)))
        last = s.get("last_export", {})
        return (f"phase: {s['phase']} / round {s['round']} / revision {s['revision']} / "
                f"region {s.get('region','-')} / review accepted {s['accepted']} / Blender alive {alive}"
                f"\nlast export: {last.get('status','none')} / revision {last.get('exported_revision','-')}"
                f" {last.get('error') or ''}"
                f"\ncheckpoints: {list(s['checkpoints'])}\nnext: {cmd(next_cmd)}")
    if a.cmd.startswith("plan-"):
        if a.cmd == "plan-render":
            out = e.plan.render(e.connect())
        elif a.cmd == "plan-overlay":
            out = e.plan.overlay(a.view,a.image,a.remove)
        else:
            if a.cmd == "plan-reuse":
                e.plan.reuse(a.dir)
            else:
                e.plan.accept(from_file(a.file))
            out = e.plan.brief()
        e.save(a.cmd)
        return out
    if a.cmd == "tool":
        args = parse_object(sys.stdin.read() if a.args=="-" else a.args)
        res = e.step(a.name,args,a.note)
        if a.json:
            return pretty(res)
        return pretty(res["result"]) if res["ok"] else "ERROR "+res["error"]
    if a.cmd == "verdict":
        if a.unavailable:
            return e.verdict(dict(passed=False,score=0,summary=a.unavailable),"unavailable")
        return e.verdict(from_file(a.file),a.source)
    if a.cmd == "export":
        result = store.publish(s)
        print(pretty(result))
        if not result["exported"]:
            raise RuntimeError(result["error"])
        if a.keep_blender or s["pending"] or result["error"]:
            return None
    bl = e.connect(False)
    if bl:
        bl.stop_detached(s["pid"])
    if a.cmd == "stop":
        return "Blender stopped" if bl else "Blender is offline"


def main(argv=None, prog="rt"):
    a = parser(prog).parse_args(argv)
    try:
        if a.cmd=="detail":
            a.cmd=a.operation
            prog+=" detail"
        if a.cmd=="calibrate":
            sys.exit(calibration.execute(a))
        if a.cmd=="compare":
            sys.exit(comparison.execute(a))
        if a.cmd=="photo":
            sys.exit(photo.execute(a))
        if a.cmd=="expression":
            sys.exit(expression.execute(a))
        if a.cmd=="inspect-surfaces":
            sys.exit(surface_review.execute(a))
        if a.cmd=="portrait":
            sys.exit(portrait_review.execute(a))
        if a.cmd=="inspect-ortho":
            sys.exit(orthocheck.execute(a))
        if a.cmd=="occlusion":
            sys.exit(occlusion.execute(a))
        if a.cmd=="retain":
            sys.exit(retention.execute(a))
        if a.cmd=="refine":
            sys.exit(refine.execute(a))
        if a.cmd=="ortho":
            sys.exit(ortho.execute(a))
        if a.cmd in ("create","reference","edit","batch","judge","progress"):
            sys.exit(automation.execute(a))
        if a.cmd == "tools":
            if a.json:
                print(pretty([op.spec() for op in REGISTRY.values()]))
            else:
                for op in REGISTRY.values():
                    args = ", ".join(k if k in op.required else k+"?" for k in op.params)
                    print(f"{op.name}({args})  {op.description}")
            return
        if a.cmd == "doctor":
            checks = doctor()
            print(pretty(checks) if a.json else "\n".join(f"{k}: {v}" for k,v in checks.items()))
            if not all(checks.values()):
                sys.exit(1)
            return
        run = Path(a.run).expanduser().resolve()
        if a.cmd != "start" and not run.is_dir():
            raise ValueError("run directory does not exist")
        with locked(run):
            text = dispatch(a,prog,run)
            if text:
                print(text)
    except (ValueError,KeyError,TypeError,OverflowError) as exc:
        print(f"ERROR: {exc}",file=sys.stderr)
        sys.exit(2)
    except (RuntimeError,OSError) as exc:
        print(f"ERROR: {exc}",file=sys.stderr)
        sys.exit(1)


if __name__=="__main__":
    main()
