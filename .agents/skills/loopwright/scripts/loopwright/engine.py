# SPDX-License-Identifier: MIT
"""Connect domain operations to a private Blender and the run store."""
from __future__ import annotations
import contextlib
import math
from pathlib import Path
import socket
import uuid

from .blender_client import BlenderClient, BlenderError, load_token, save_token
from .config import Config, STEP_SAFETY_CAP
from .planning import Planning, critic_text
from .quality import assess, budget, violation
from .store import RunStore, digest, dump, write
from .blender.command_catalog import REGISTRY, VIEWS
from .workflow import advance, require


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def initialize(args):
    mesh = Path(args.mesh).expanduser().resolve()
    resume = Path(args.resume).expanduser().resolve() if args.resume else None
    for p in (mesh, resume):
        if p and not p.is_file():
            raise ValueError(f"missing input {p}")
    views = list(dict.fromkeys(v.strip() for v in args.views.split(",") if v.strip()))
    if not views or set(views)-set(VIEWS):
        raise ValueError(f"views must be selected from {VIEWS}")
    if not math.isfinite(args.idle_timeout) or args.idle_timeout < 0:
        raise ValueError("invalid idle timeout")
    if args.face_tolerance is not None and not 0 <= args.face_tolerance <= 100:
        raise ValueError("face tolerance must be in [0, 100]")
    if (args.face_tolerance is not None and args.face_limit is not None and
            args.face_limit*100 < args.faces*(100-args.face_tolerance)):
        raise ValueError("face limit and tolerance are incompatible")
    cfg = dict(target_faces=args.faces,face_limit=args.face_limit,face_tolerance=args.face_tolerance,
               strict_quads=args.strict_quads,max_rounds=args.rounds,max_react_steps=args.steps,
               views=views,render_resolution=768)
    return dict(version=3,config=cfg,mesh=str(mesh),input_id=digest(mesh),focus=args.focus or "",
                resume=str(resume) if resume else None,port=args.port or free_port(),idle_timeout=args.idle_timeout,
                phase="plan",round=0,step=0,steps_used=0,revision=0,serial=0,checkpoints={},snapshots=[],
                violations=[],pending=None,round_log=[],progress=[],plan_sources=[],plan_images=[],overlays={},
                accepted=False,exported=False,score=None,half=None)


def inspect(bl, state, name, args):
    if name == "render":
        views = args.get("views", state["config"]["views"])
        return bl.preview("step", state["step"], views, args.get("display", "overlay"))
    return bl.inspect(name, args, state.get("half"))


class Engine:
    def __init__(self, run, state, cmd):
        self.run, self.s, self.command = run, state, cmd
        self.store = RunStore(run)
        self.cfg = Config(**state["config"],blender_port=state["port"])
        self.plan = Planning(run,state,cmd)

    def save(self,event,**data):
        self.store.commit(self.s,event,**data)

    def connect(self, required=True):
        client = BlenderClient(self.cfg,token=load_token(self.run))
        pong = client.ping()
        if pong and pong["pid"] == self.s.get("pid"):
            return client
        if required:
            raise RuntimeError(f"Blender unavailable. Restore the last saved revision: {self.command('revive')}")
        return None

    def open_scene(self, bl, path):
        return bl.initialize(self.run, self.s["mesh"], path, self.cfg.render_resolution)

    def launch(self, ui, revive=False):
        s = self.s
        record = None
        path = s["resume"]
        if revive:
            if digest(Path(s["mesh"])) != s["input_id"]:
                raise RuntimeError("The original mesh changed. Restore the source before reviving.")
            record, path = self.store.latest(s)
            existing = self.connect(False)
            if existing:
                if not s["pending"]:
                    return "Blender is alive."
                existing.stop_detached(s["pid"])
            s["port"] = self.cfg.blender_port = free_port()
        bl = BlenderClient(self.cfg)
        bl.launch(ui=ui,detach=True,idle_timeout=s["idle_timeout"])
        try:
            save_token(self.run,bl.token)
            s["pid"] = bl.pid
            size = self.open_scene(bl, None if record and not record["verts"] else path)
            if revive:
                if (size["verts"],size["faces"]) != (record["verts"],record["faces"]):
                    raise RuntimeError("Restored mesh does not match checkpoint counts.")
                old = s["revision"]
                if record["revision"] != old:
                    s.update(phase="build" if s["round"] else "plan",accepted=False,review=None,score=None,
                             stats=None,gate=[],verdict=None,round_log=[],steps_used=0,exported=False)
                s.update(pending=None,revision=record["revision"],violations=list(record["violations"]))
                self.save("revived",previous_revision=old)
                return f"revived revision {s['revision']} ({size['faces']} faces), previously at {old}. {s['phase']}"
            reference = bl.reference()
            area, high = reference["area"], reference["topology"]
            center = reference["box"]["center"]
            symmetry = reference["mirror"]
            center[0] = symmetry["plane"]
            s.update(area=area,center=center,target_edge=math.sqrt(area/self.cfg.target_faces),
                     symmetry=symmetry,high_open_chains=high["open_chains"])
            if path:
                s["initial_stats"] = inspect(bl,s,"get_stats",{})
            s["checkpoints"]["round0"] = 0
            self.snapshot(bl,size,initial=True)
            self.save("start")
            return f"session started: {self.run}\n{high['faces']} input faces. Next: {self.command('plan-render')}"
        except BaseException:
            with contextlib.suppress(OSError,RuntimeError):
                bl.stop_detached(bl.pid)
            raise

    def snapshot(self, bl, size, initial=False):
        s = self.s
        rev = 0 if initial else s["serial"]+1
        rec = self.store.capture(bl,rev,size,s["violations"])
        write(self.run/"autosave.obj",(self.run/rec["path"]).read_bytes())
        s["snapshots"].append(rec)
        s.update(revision=rev,serial=rev,pending=None,exported=False)
        return rec

    def bookmark(self, tag):
        if tag.startswith(("round","before-")) or tag in self.s["checkpoints"]:
            raise ValueError("checkpoint tag is reserved or already in use")
        self.s["checkpoints"][tag] = self.s["revision"]
        return dict(checkpoint=tag,revision=self.s["revision"])

    def mutate(self, bl, op, args, note):
        s = self.s
        if op.name == "symmetrize" and (s["half"] != "+X" or args["axis"]!="X" or args["keep"]!="positive"):
            raise ValueError("symmetrize requires an X-symmetric plan and keep=positive")
        checkpoint = None
        if op.kind == "restore":
            rev = s["checkpoints"].get(args["tag"])
            checkpoint = next((r for r in s["snapshots"] if r["revision"]==rev),None)
            if not checkpoint or not (path := self.store.locate(s,checkpoint)):
                raise ValueError("missing or damaged checkpoint")
            if not checkpoint["verts"] and digest(Path(s["mesh"])) != s["input_id"]:
                raise ValueError("The original mesh changed. Restore it before rollback.")
        before = bl.state()
        s["pending"] = dict(step=s["step"],tool=op.name,previous=s["revision"])
        self.save("pending",tool=op.name)
        if checkpoint:
            if checkpoint["verts"]:
                result = bl.restore(path.relative_to(self.run))
            else:
                self.open_scene(bl,None)
                result = {"restored":args["tag"]}
            s["violations"] = list(checkpoint["violations"])
        else:
            try:
                result = bl.modify(op.name, args, before["geometry"])
            except BlenderError as exc:
                # Compare live geometry on the same worker. OBJ round trips
                # can reorder wire edges without changing their geometry.
                try:
                    unchanged = before == bl.state()
                except (OSError, ValueError, RuntimeError):
                    unchanged = False
                if not unchanged:
                    raise RuntimeError("Unconfirmed edit. Run detail revive before continuing.") from exc
                s["pending"] = None
                raise
        try:
            size = bl.state()
        except (OSError,ValueError,RuntimeError,StopIteration) as exc:
            raise RuntimeError("Changed mesh could not be verified. Run detail revive.") from exc
        if checkpoint and any(size[k]!=checkpoint[k] for k in ("verts","faces")):
            raise RuntimeError("restored counts mismatch. Run detail revive.")
        delta = size["faces"]-before["faces"]
        bad = violation(op.name,delta,s["step"],self.cfg)
        if bad:
            s["checkpoints"][bad["restore"]] = s["revision"]
            s["violations"].append(bad)
        try:
            self.snapshot(bl,size)
        except (OSError,ValueError,RuntimeError) as exc:
            raise RuntimeError(f"Edit may be live but could not be saved. Do not repeat it. "
                               f"Run detail revive for revision {s['revision']}. {exc}") from exc
        s["round_log"].append(dict(step=s["step"],revision=s["revision"],tool=op.name,
                                   faces=delta,note=(args["tag"] if checkpoint else note[:300])))
        if bad:
            result = dict(result=result,warning="PROCESS RULE: rollback required",restore=bad["restore"])
        return result

    def step(self,name,args,note=""):
        s = self.s
        require(s,"build")
        if s["steps_used"] >= (self.cfg.max_react_steps or STEP_SAFETY_CAP) and name != "finish":
            return dict(ok=False,error="step limit reached. Use finish.")
        if name not in REGISTRY:
            return dict(ok=False,error=f"unknown tool {name}")
        op = REGISTRY[name]
        if op.kind == "edit" and s["violations"]:
            tag = s["violations"][0]["restore"]
            return dict(ok=False, changed=False, error=f"Rollback to {tag} before further edits.")
        s["step"] += 1
        s["steps_used"] += 1
        old = s["revision"]
        try:
            op.validate(args)
            bl = self.connect()
            if op.kind == "finish":
                return self.finish(bl,args["summary"])
            if op.kind == "bookmark":
                result = self.bookmark(args["tag"])
            elif op.mutates:
                result = self.mutate(bl,op,args,note)
            else:
                result = inspect(bl,s,name,args)
        except (ValueError, BlenderError) as exc:
            if s["pending"]:
                raise RuntimeError(f"Unverified change. Run detail revive. {exc}") from exc
            msg = str(exc).strip().splitlines()[-1]
            self.save("rejected",tool=name,error=msg)
            return dict(ok=False,error=("in Blender: " if isinstance(exc,BlenderError) else "")+msg,
                        revision=s["revision"],changed=False)
        self.save("tool",tool=name,args=args,note=note[:300])
        return dict(ok=True, result=result, changed=s["revision"]!=old, revision=s["revision"],
                    steps_used=s["steps_used"], violations=s["violations"])

    def finish(self,bl,summary):
        s = self.s
        folder = self.run / f"round{s['round']:02d}"
        folder.mkdir(exist_ok=True)
        stats = inspect(bl,s,"get_stats",{})
        views = list(self.cfg.views)
        for item in stats.get("shape_local",[]):
            if item["view"] not in views and len(views)<len(self.cfg.views)+2:
                views.append(item["view"])
        renders = bl.preview("review", s["round"], views)
        if stats["faces"]:
            renders += bl.preview("review", s["round"], views[:1], "raw")
        rec = self.snapshot(bl,stats)
        write(folder/"retopo.obj",(self.run/rec["path"]).read_bytes())
        gate = assess(stats,self.cfg,s["high_open_chains"],s["violations"])
        review = dict(review_id=uuid.uuid4().hex, revision=rec["revision"],sha256=rec["sha256"],plan_id=s["plan_id"],
                      budget=budget(stats,self.cfg),gate=gate,stats=stats)
        s["checkpoints"][f"round{s['round']}"] = rec["revision"]
        s.update(phase="review",review=review,summary=summary,stats=stats,gate=gate,renders=renders)
        write(folder/"critic_prompt.md",critic_text(s,renders,stats))
        dump(folder/"review.json",review)
        self.save("finish",gate=gate)
        return dict(ok=True, result=dict(message="metric gate: "+("FAIL" if gate else "PASS"),
                   review=str(folder/"critic_prompt.md"),budget=review["budget"],failures=gate,
                   renders=renders,next=self.command("verdict")),revision=s["revision"],changed=False)

    def verdict(self,v,source):
        s = self.s
        require(s,"review")
        folder = self.run / f"round{s['round']:02d}"
        if digest(folder/"retopo.obj") != s["review"]["sha256"]:
            raise ValueError("round OBJ changed since review")
        advance(s,v,source)
        dump(folder/"verdict.json",dict(verdict=v,review=s["review"]))
        self.save("verdict",source=source,accepted=s["accepted"])
        if s["phase"] == "done":
            return ("ACCEPTED" if s["accepted"] else "Not accepted")+". "+self.command("export")
        return f"round {s['round']} starts\n"+self.plan.brief(True)
