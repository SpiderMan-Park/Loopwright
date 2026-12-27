# SPDX-License-Identifier: MIT
"""Headless asset jobs. Stable input identity, bounded retries and resumable queues."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid

from . import __version__, character_flow, convergence
from .config import find_blender, PKG
from .dependencies import resources
from .mesh_prompt import parse_prompt
from .store import digest, dump, locked, read
from .workflow import parse_object, validate_verdict

INPUTS = {".obj", ".fbx", ".glb", ".gltf", ".ply", ".stl", ".blend"}
MODES = ("native", "garment", "audit", "mesh")
KINDS = ("auto", "character", "garment", "prop", "hard-surface")
FORMATS = {"blend", "obj", "glb", "fbx"}
DEFAULTS = dict(mode=None, category="auto", objects=[], target_objects=[], target=None, options={},
                faces=None, face_limit=None, face_tolerance=None, strict_quads=False, focus="",
                prompt=None, topology=None, reduce=None,
                formats=[], max_triangles=None, max_influences=None, max_materials=None, require_uv=False,
                require_rig=False, attempts=3, timeout=900, retries=1, views=["front","left","three_quarter"])
VIEWS = {"front", "back", "left", "right", "top", "bottom", "three_quarter"}
MODE_KEYS = dict(
    mesh=set(),
    audit=set(),
    native=set("lock_groups lock_vertices passes alignment source target region landmarks iterations max_shift strength".split()),
    garment=set("clearance thickness fit_strength fit_distance shell_radius max_shift seam_tolerance iterations rigid_parts pose_bones pose_degrees require_rig".split()),
)
LIMITS={"max_triangles","max_influences","max_materials","require_uv","require_rig","face_limit","strict_quads"}
JOB_ERRORS = (OSError, ValueError, TypeError, LookupError, RuntimeError, OverflowError, AttributeError)


def commands(subs):
    for cmd, help_text in (("create","Create an original character"),
                           ("reference","Model from a front, side and back turnaround"),
                           ("edit","Edit or inspect an existing asset"),
                           ("batch","Process a folder or JSON list of existing assets")):
        p = subs.add_parser(cmd, help=help_text, allow_abbrev=False)
        if cmd in ("edit","batch"):
            p.add_argument("input")
            p.add_argument("--mode",choices=MODES,help="Default: mesh, retain topology and detail")
        else:
            p.set_defaults(mode="mesh")
        character_flow.arguments(p,cmd)
        p.add_argument("--prompt",help="Short mesh instruction, e.g. '三角面，减到 2000 面'")
        p.add_argument("--topology",choices=("keep","triangles","quads"),help="Output polygon type for mesh mode")
        reduction=p.add_mutually_exclusive_group()
        reduction.add_argument("--reduce",action="store_true",default=None,
                               help="Allow reducing detail to meet a mesh budget (off by default)")
        reduction.add_argument("--no-reduce",dest="reduce",action="store_false",default=None,
                               help="Forbid reduction, including in a batch manifest")
        p.add_argument("--output",help="New or matching resumable output directory")
        p.add_argument("--category",choices=KINDS,default="auto")
        p.add_argument("--target",help="Reference shape for native, body for garment")
        p.add_argument("--object",dest="objects",action="append",default=[])
        p.add_argument("--target-object",dest="target_objects",action="append",default=[])
        p.add_argument("--focus",default="",help="Brief for Codex review")
        p.add_argument("--formats",default="",help="Additional formats: obj,glb,fbx. BLEND is retained.")
        p.add_argument("--views",default="front,left,three_quarter")
        p.add_argument("--options",default="{}",help="Mode options JSON or @filename")
        p.add_argument("--profile",help="JSON with shared asset limits. Stricter limits take priority.")
        p.add_argument("--faces",type=int,help="Target polygon count")
        p.add_argument("--face-tolerance",type=float)
        for key in ("face-limit","max-triangles","max-influences","max-materials"):
            p.add_argument("--"+key,type=int)
        for key in ("strict-quads","require-uv","require-rig","detach","retry"):
            p.add_argument("--"+key,action="store_true")
        p.add_argument("--attempts",type=int,default=None if cmd=="reference" else 3,
                       help="Positive batch budget. Reference defaults to measured convergence or stagnation.")
        p.add_argument("--retries",type=int,default=1,help="Process restarts per attempt, 0..3")
        p.add_argument("--timeout",type=int,default=900,help="Seconds per Blender process")
    p = subs.add_parser("progress",help="Read a single job or queue")
    p.add_argument("--run",required=True)
    p = subs.add_parser("judge",help="Record an actual Codex inspection against a verified asset")
    p.add_argument("--run",required=True)
    p.add_argument("verdict",help="JSON path or - for stdin")


def canonical(data):
    return hashlib.sha256(json.dumps(data,sort_keys=True,allow_nan=False,
                                     ensure_ascii=False,separators=(",",":")).encode()).hexdigest()


def _mesh_settings(j):
    """Translate a short prompt once. A count alone never permits simplification in mesh mode."""
    mesh_flags=any(j[k] is not None for k in ("topology","reduce","prompt"))
    if j["mode"] is None:
        j["mode"]="mesh"
    if j["mode"]!="mesh":
        if mesh_flags:
            raise ValueError("--prompt, --topology and --[no-]reduce require mesh mode")
        return
    if j["reduce"] is not None and type(j["reduce"]) is not bool:
        raise ValueError("reduce must be boolean")
    if j["prompt"] is not None:
        if not isinstance(j["prompt"],str) or not j["prompt"].strip():
            raise ValueError("Expected nonempty --prompt")
        for key, value in parse_prompt(j["prompt"]).items():
            if j[key] is not None and (j[key]!=value or (type(j[key]) is bool) != (type(value) is bool)):
                if key in ("face_limit","max_triangles") and type(j[key]) is int:
                    value=min(j[key],value)
                else:
                    raise ValueError(f"Prompt conflicts with {key}")
            j[key]=value
    if j["topology"] is None:
        j["topology"]="quads" if j["strict_quads"] else "keep"
    if j["topology"] not in ("keep","triangles","quads"):
        raise ValueError("Expected keep, triangles or quads")
    if j["reduce"] is None:
        j["reduce"]=False
    if j["reduce"] and (j["topology"]=="keep" or
                        all(j[k] is None for k in ("faces","face_limit","max_triangles"))):
        raise ValueError("Reduction requires triangles or quads and an explicit budget")
    if j["topology"]=="triangles" and j["strict_quads"]:
        raise ValueError("Triangles conflict with strict_quads")
    if j["topology"]=="quads":
        j["strict_quads"]=True
    if j["face_tolerance"] is not None and j["faces"] is None:
        raise ValueError("A tolerance requires a target face count")
    if j["faces"] is not None and j["face_tolerance"] is None:
        j["face_tolerance"]=0


def validate(task, root, *, flow=None):
    extra = set(task)-set(DEFAULTS)-{"input"}
    if extra:
        raise ValueError("Unknown job fields: "+", ".join(sorted(extra)))
    j = dict(DEFAULTS,**task)
    for k in ("strict_quads","require_uv","require_rig"):
        if type(j[k]) is not bool:
            raise ValueError(k+" must be boolean")
    _mesh_settings(j)
    generated=bool(flow and flow["route"] in ("create","reference"))
    if generated:
        if j["objects"] or j["mode"]!="mesh" or j["category"] not in ("auto","character"):
            raise ValueError("Generate the full character before selecting individual objects")
        j["category"]="character"
        j["input"]=None
    j["workflow"]=flow or {"route":"edit"}
    if j["mode"] not in MODES or j["category"] not in KINDS:
        raise ValueError("Unknown mode or category")
    if not isinstance(j["options"],dict) or not isinstance(j["focus"],str):
        raise ValueError("Expected options object and text focus")
    unknown=set(j["options"])-MODE_KEYS[j["mode"]]
    if unknown:
        raise ValueError("Unknown mode options: "+", ".join(sorted(unknown)))
    reference=j["workflow"]["route"]=="reference"
    if reference and "attempts" not in task:
        j["attempts"]=None
    if not (reference and j["attempts"] is None):
        if type(j["attempts"]) is not int or j["attempts"]<1:
            raise ValueError("attempts must be a positive integer")
    for k,low,high in (("retries",0,3),("timeout",1,86400),("faces",1,100_000_000),
                       ("max_triangles",1,10**9),("max_influences",1,10000),("max_materials",1,100000),
                       ("face_limit",1,10**9)):
        if k=="faces" and j[k] is None:
            continue
        if j[k] is None and k not in ("retries","timeout","faces"):
            continue
        if type(j[k]) is not int or not low <= j[k] <= high:
            raise ValueError(f"{k} must be an integer in [{low}, {high}]")
    tol = j["face_tolerance"]
    if tol is not None and (type(tol) not in (int,float) or not 0 <= tol <= 100):
        raise ValueError("Invalid face tolerance")
    if tol is not None and j["faces"] is None:
        raise ValueError("Tolerance requires a face target")
    if tol is not None and j["face_limit"] and j["faces"]*(100-tol)>100*j["face_limit"]:
        raise ValueError("Contradictory face limits")
    if j["mode"]=="mesh" and tol is not None and j["max_triangles"]:
        factor=2 if j["strict_quads"] else 1
        if j["faces"]*(100-tol)>100*(j["max_triangles"]//factor):
            raise ValueError("Target conflicts with triangle limit")
    if j["mode"]!="mesh" and (tol is not None or j["faces"] is not None):
        raise ValueError("Use --face-limit or --max-triangles outside mesh mode")
    for key in ("objects","target_objects","formats","views"):
        if key in ("formats","views") and isinstance(j[key],str):
            j[key]=[x.strip().lower() for x in j[key].split(",") if x.strip()]
        if not isinstance(j[key],list) or not all(isinstance(x,str) and x.strip() for x in j[key]):
            raise ValueError("Expected list of names: "+key)
        j[key]=list(dict.fromkeys(j[key]))
    if not j["views"] or set(j["views"])-VIEWS or set(j["formats"])-FORMATS:
        raise ValueError("Invalid views or formats")
    if generated:
        j["views"]=list(dict.fromkeys(["front",flow.get("side_view","left"),"back","three_quarter",*j["views"]]))
    if j["mode"] == "audit":
        if j["formats"]:
            raise ValueError("Audit only creates reports and views")
        j["attempts"]=1
    else:
        j["formats"]=list(dict.fromkeys(["blend"]+j["formats"]))
    needs_target = j["mode"] in ("native","garment")
    if bool(j["target"]) != needs_target or (not needs_target and j["target_objects"]):
        raise ValueError("Only native and garment require --target")
    for field in ("input","target"):
        if (field=="input" and generated) or (field=="target" and not needs_target):
            continue
        path = (root/Path(j[field]).expanduser()).resolve()
        if not path.is_file() or path.suffix.lower() not in INPUTS:
            raise ValueError(f"Missing or unsupported {field}: {path}")
        resources(path)  # reject missing or remote glTF dependencies before any worker starts
        j[field]=str(path)
    if j["target"] and j["target"]==j["input"] and (not j["objects"] or not j["target_objects"] or
                                    set(j["objects"]) & set(j["target_objects"])):
        raise ValueError("For one file use disjoint explicit --object and --target-object selections")
    if j["require_rig"] and j["mode"]=="garment":
        j["options"]=dict(j["options"],require_rig=True)
    canonical(j)
    return j


def _settings(j):
    # A reference batch budget controls scheduling only. It cannot change the asset identity.
    if j["workflow"]["route"]=="reference":
        return {k:v for k,v in j.items() if k!="attempts"}
    return j


def identity(j):
    files={}
    for name in (j["input"], j["target"]):
        if name and name not in files:
            path=Path(name)
            files[name]=digest(path)
            for resource in resources(path):
                if str(resource) not in files:
                    files[str(resource)]=digest(resource)
    for name in j["workflow"].get("images",{}).values():
        files[name]=digest(Path(name))
    if j["workflow"].get("ortho_dir"):
        folder=Path(j["workflow"]["ortho_dir"])
        if digest(folder/"ortho.json")!=j["workflow"]["ortho_id"]:
            raise ValueError("Orthographic record changed")
        character_flow.verify_ortho(folder)
    if j["workflow"].get("pins_path"):
        path=Path(j["workflow"]["pins_path"])
        if parse_object(path.read_text(encoding="utf-8-sig"))!=j["workflow"]["pins"]:
            raise ValueError("Face pins changed during processing")
        files[str(path)]=digest(path)
    return canonical(dict(version=__version__,config=_settings(j),files=files))


def valid_files(root, record):
    try:
        checks=record["hashes"]
        if not isinstance(checks,dict):
            return False
        if "folder" in record:
            folder=root/record["folder"]
            if (folder.resolve().parent!=root.resolve() or folder.name!=record["folder"]
                    or f"{folder.name}/candidate.json" not in checks):
                return False
        if not checks or not all((root/p).resolve().is_relative_to(root.resolve())
                                 and digest(root/p)==sig for p,sig in checks.items()):
            return False
        if "fit" in record and "folder" in record:
            data=read(folder/"candidate.json")
            work=data["workflow"]
            return (record["fit"]==work["fit"] and record["profile"]==work["profile"]
                    and record["failures"]==data["failures"] and record["score"]==data["score"]
                    and record["silhouette"]==work["mean_iou"])
        return True
    except JOB_ERRORS:
        return False


def launch(folder, task):
    worker = PKG/"blender"/"worker.py"
    blender = shutil.which(find_blender())
    if not blender:
        raise ValueError("Blender missing. Set BLENDER_BIN and run doctor.")
    task,measure=character_flow.prepare(task,folder)
    dump(folder/"job.json",task)
    args=[blender,"-b","--factory-startup","--disable-autoexec","--offline-mode",
          "--python-exit-code","19","--python",str(worker),"--",str(folder/"job.json")]
    with (folder/"blender.log").open("wb") as log:
        try:
            cp=subprocess.run(args,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,
                              creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),timeout=task["timeout"])
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"Blender timeout ({task['timeout']}s)") from exc
    if cp.returncode or not (folder/"candidate.json").is_file():
        if (folder/"error.json").exists():
            err=read(folder/"error.json")
            raise (ValueError if err.get("invalid") else RuntimeError)(err["error"])
        raise RuntimeError(f"Blender exited {cp.returncode}. See {folder/'blender.log'}")
    return character_flow.finish(task,folder,read(folder/"candidate.json"),measure)


def commit_candidate(root, folder, result, job):
    score=result["score"]
    if type(score) not in (int,float) or not 0 <= score <= 1:
        raise ValueError("Invalid quality score")
    if not isinstance(result["failures"],list) or not result["views"]:
        raise ValueError("Incomplete candidate")
    names=[*result["views"],*result["artifacts"],*result.get("evidence",[])]
    if job["mode"]!="audit" and set(result["artifacts"])!={"model."+f for f in job["formats"]}:
        raise RuntimeError("Missing requested exports")
    if any(Path(n).name!=n or not (folder/n).is_file() or not (folder/n).stat().st_size for n in names):
        raise RuntimeError("Incomplete output files")
    fit={}
    if job["workflow"]["route"]=="reference":
        fit=dict(fit=result["workflow"]["fit"],profile=result["workflow"]["profile"])
    return dict(folder=folder.name,score=score,failures=result["failures"],**fit,
                silhouette=result.get("workflow",{}).get("mean_iou",0.),
                hashes={str((folder/n).relative_to(root).as_posix()):digest(folder/n)
                        for n in [*names,"candidate.json"]})


def candidate_report(root, state, candidate):
    """Derive all visible paths and decisions from one checked candidate."""
    folder=root/candidate["folder"]
    data=read(folder/"candidate.json")
    expected={f"{folder.name}/{n}" for n in [*data["artifacts"],*data["views"],*data.get("evidence",[]),"candidate.json"]}
    if expected != set(candidate["hashes"]):
        raise ValueError("Candidate file list does not match its digests")
    check_id=canonical([state["id"],candidate["hashes"]])
    decision=state.get("reviews",{}).get(check_id,{})
    primary=folder/("model.blend" if data["artifacts"] else "candidate.json")
    passed=not data["failures"]
    if state["job"]["workflow"]["route"]=="reference":
        # A structurally valid draft can still miss every visual target.
        passed=passed and candidate["fit"]["target_met"]
    status="verified" if passed else "draft"
    if decision:
        status="accepted" if passed and decision["passed"] else "draft"
    return dict(data,output=str(primary),sha256=candidate["hashes"][f"{folder.name}/{primary.name}"],
                review_id=check_id,review=decision,hashes=candidate["hashes"],status=status,
                accepted=status=="accepted",views=[str(folder/n) for n in data["views"]],
                evidence=[str(folder/n) for n in data.get("evidence",[])],
                artifacts=[str(folder/n) for n in data["artifacts"]])


def publish(root, state):
    valid = [c for c in state["candidates"] if valid_files(root,c)]
    try:
        stable=identity(state["job"])==state["id"]
    except JOB_ERRORS:
        stable=False
    if not stable:
        valid=[]
    report = dict(version=__version__,status="failed",accepted=False,mode=state["job"]["mode"],id=state["id"],
                  input=state["job"]["input"],output=None,errors=state["errors"],attempts=len(state["history"]))
    best=None
    reference=state["job"]["workflow"]["route"]=="reference"
    if valid:
        def rank(c):
            review=state.get("reviews",{}).get(canonical([state["id"],c["hashes"]]),{})
            if reference:
                return (review.get("passed") is True,*convergence.rank(c))
            return (not c["failures"],review.get("passed") is True,review.get("passed") is not False,
                    c["silhouette"],c["score"],-len(c["failures"]))
        best=max(valid,key=rank)
        report.update(candidate_report(root,state,best))
    if reference:
        report["convergence"]=convergence.summary(state,best,report)
    if not stable:
        report["errors"]=[*state["errors"],"Source or target changed. Run in a new directory."]
    elif len(valid)!=len(state["candidates"]):
        report["errors"]=[*state["errors"],"Changed or incomplete candidates excluded by digest verification"]
    dump(root/"result.json",report)
    state["phase"]="complete"
    dump(root/"state.json",state)
    return report


def _current(path):
    state=read(path)
    if not isinstance(state,dict) or state.get("version")!=__version__:
        raise ValueError(f"Unsupported job version. Start a new {__version__} run.")
    return state


def _advance(state,valid):
    # Every state commit contains enough information to continue after interruption.
    best=max(valid,key=convergence.rank) if valid else None
    reason,plan=convergence.decide(valid)
    limit=state["job"]["attempts"]
    if plan and limit is not None and state["attempt"]>=limit:
        reason="batch_budget"
    state.update(stop_reason=reason,next_trial=plan,best_folder=best["folder"] if best else None)
    return best


def run_one(job, root, retry=False, launcher=None):
    key=identity(job)
    reference=job["workflow"]["route"]=="reference"
    with locked(root):
        path=root/"state.json"
        if path.exists():
            state=_current(path)
            if state["id"]!=key or _settings(state["job"])!=_settings(job):
                raise ValueError("Input, settings or version changed. Choose a new output directory.")
            if state["phase"]=="complete":
                if not retry:
                    return publish(root,state)
                state.update(attempt=0,restarts=0,phase="pending",job=job,batch=state["batch"]+1)
            else:
                job=state["job"]
        else:
            if any(p.name not in {".session.lock"} and not p.name.startswith("background-") for p in root.iterdir()):
                raise ValueError(f"Use an empty or matching job directory: {root}")
            state=dict(version=__version__,id=key,job=job,attempt=0,batch=1,restarts=0,errors=[],history=[],candidates=[],phase="pending")
        # In-flight records cannot authorize an export. Retry in a new directory.
        if state["phase"]=="running":
            state["errors"].append("Controller interrupted in "+state["history"][-1]["folder"])
            state["restarts"]+=1
        if reference:
            valid=[c for c in state["candidates"] if valid_files(root,c)]
            best=_advance(state,valid)
        while state["restarts"]<=job["retries"]:
            if reference:
                if state["stop_reason"]!="running":
                    break
                attempt=len(state["candidates"])+1
            elif state["attempt"]>=job["attempts"]:
                break
            else:
                attempt=state["attempt"]+1
            previous={}
            if reference:
                if best:
                    if not valid_files(root,best):
                        state["errors"].append("Best reference candidate changed during fitting")
                        state["stop_reason"]="candidate_changed"
                        break
                    previous=read(root/best["folder"]/"candidate.json")
            elif state["candidates"] and job["mode"]=="mesh":
                last=state["candidates"][-1]
                if valid_files(root,last):
                    previous=read(root/last["folder"]/"candidate.json")
            folder=root/f"try-{len(state['history'])+1:03d}-{uuid.uuid4().hex[:8]}"
            folder.mkdir()
            options=dict(job["options"])
            if job["mode"]=="mesh" and job["reduce"] and job["topology"]=="quads" and state["restarts"]:
                options["auto_backend"]="fallback"
            task=dict(job,attempt=attempt,previous=previous,options=options)
            rec=dict(folder=folder.name,attempt=attempt,batch=state["batch"],start=time.time())
            if reference:
                task["correction"]=state["next_trial"]
                rec["correction"]=task["correction"]
            state["history"].append(rec)
            state["phase"]="running"
            dump(path,state)
            try:
                result=(launcher or launch)(folder,task)
                if key!=identity(job):
                    raise ValueError("Input changed during processing")
                candidate=commit_candidate(root,folder,result,job)
            except (OSError,RuntimeError,ValueError) as exc:
                state["errors"].append(str(exc))
                rec["error"]=str(exc)
                state["restarts"]+=1
                if isinstance(exc,ValueError):
                    if reference:
                        state["stop_reason"]=("insufficient_evidence" if isinstance(exc,convergence.EvidenceError)
                                              else "worker_failed")
                    break
                continue
            state["attempt"]+=1
            state["restarts"]=0
            state["candidates"].append(candidate)
            state["phase"]="scored"
            rec["score"]=candidate["score"]
            if reference:
                valid.append(candidate)
                old=best
                best=_advance(state,valid)
                rec.update(profile=candidate["profile"],fit=candidate["fit"],
                           failures=candidate["failures"],best_folder=best["folder"],
                           rolled_back=best is not candidate,
                           gain=round(old["fit"]["loss"]-candidate["fit"]["loss"],7) if old else None,
                           decision=state["stop_reason"])
            dump(path,state)
            if reference:
                continue
            if result.get("terminal") or (not candidate["failures"] and
               (job["mode"] not in ("native","garment") or state["attempt"]>=3)):
                break
        if reference and state["restarts"]>job["retries"] and state["stop_reason"]=="running":
            state["stop_reason"]="worker_failed"
        return publish(root,state)


def judge(root, verdict):
    with locked(root):
        state=_current(root/"state.json")
        if state["phase"]!="complete" or identity(state["job"])!=state["id"]:
            raise ValueError("Stale or incomplete job")
        result=publish(root,state)
        validate_verdict(verdict)
        if not result["output"] or any(verdict.get(k)!=result[k] for k in ("review_id","sha256")):
            raise ValueError("Stale or incomplete review")
        if verdict["passed"] and result["failures"]:
            raise ValueError("Cannot override failed checks")
        if verdict["passed"] and state["job"]["workflow"]["route"]=="reference":
            convergence.check_review(state["job"]["workflow"],result,verdict)
        state.setdefault("reviews",{})[result["review_id"]]=dict(verdict,source="codex")
        return publish(root,state)


def compact(report):
    return {k:report[k] for k in ("version","input","mode","status","accepted","output","artifacts","failures",
            "notes","score","errors","review_id","sha256","views","mesh_policy","workflow","evidence","convergence")
            if k in report}


def limits(data, profile):
    """A job may tighten production constraints, never silently relax them."""
    result=dict(data)
    for k,v in profile.items():
        if k not in LIMITS:
            raise ValueError("Unknown profile field: "+k)
        expected=bool if isinstance(DEFAULTS[k],bool) else int
        if type(v) is not expected or (expected is int and v<1):
            raise ValueError("Unsupported profile field or value: "+k)
        current=result.get(k)
        if current is None:
            result[k]=v
        elif type(current) is not type(v):
            raise ValueError("Unexpected type for "+k)
        else:
            result[k]=(v or current) if type(v) is bool else min(v,current)
    return result


def queue(source, root, defaults, retry, profile=None):
    shared_mesh=defaults.get("mode")=="mesh" or any(
        defaults.get(key) is not None for key in ("topology","reduce","prompt"))
    shared_prompt=parse_prompt(defaults["prompt"]) if defaults.get("prompt") is not None else {}
    no_reduce=defaults.get("reduce") is False or shared_prompt.get("reduce") is False
    keep=defaults.get("topology")=="keep" or shared_prompt.get("topology")=="keep"
    if source.is_dir():
        if source==root or source.is_relative_to(root):
            raise ValueError("Batch output must not contain the input folder")
        items=[dict(input=str(p)) for p in sorted(source.rglob("*"))
               if p.is_file() and p.suffix.lower() in INPUTS and not p.resolve().is_relative_to(root)
               and not (defaults.get("target") and p.resolve()==Path(defaults["target"]).resolve())]
        base=source
    else:
        items=json.loads(source.read_text(encoding="utf-8-sig"))
        base=source.parent
    if not isinstance(items,list) or not items:
        raise ValueError("Expected a nonempty list of jobs or a folder of assets")
    with locked(root):
        path=root/"queue.json"
        if not path.exists() and any(p.name!=".session.lock" and not p.name.startswith("background-") for p in root.iterdir()):
            raise ValueError("Choose an empty or matching queue directory")
        listing=dict(version=__version__,source=str(source),total=len(items),jobs=[],phase="running")
        if path.exists() and _current(path)["source"]!=str(source):
            raise ValueError("Queue source differs")
        dump(path,listing)
        for index,item in enumerate(items,1):
            info=dict(index=index,status="running")
            listing["jobs"].append(info)
            dump(path,listing)
            try:
                if not isinstance(item,dict):
                    raise ValueError("Expected a job object")
                if defaults.get("mode")=="audit" and item.get("mode","audit")!="audit":
                    raise ValueError("Manifest mode conflicts with --mode audit. Only audit jobs are allowed.")
                j=validate(limits({**defaults,**item},profile or {}),base)
                if shared_mesh and j["mode"]!="mesh":
                    raise ValueError("Manifest mode conflicts with mesh settings")
                if no_reduce and j["reduce"]:
                    raise ValueError("Manifest conflicts with --no-reduce")
                if keep and j["topology"]!="keep":
                    raise ValueError("Manifest conflicts with keep topology")
                info["input"]=j["input"]
                out=root/("asset-"+identity(j)[:24])
                info["run"]=str(out)
                dump(path,listing)
                info.update(compact(run_one(j,out,retry)))
            except JOB_ERRORS as exc:
                info.update(_failed(str(exc)))
            dump(path,listing)
        listing.update(phase="complete")
        dump(path,listing)
        return listing


_CLI_PATHS = {"source", "run", "log", "input", "target", "output", "artifacts", "views",
              "evidence", "ortho_dir", "pins_path", "images"}


def _cli_report(value, field=None):
    """Display paths relative to the caller. Keep job identities and resume data untouched."""
    if isinstance(value, dict):
        return {key: _cli_report(item, field if field == "images" else key)
                for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_cli_report(item, field) for item in value]
    if field in _CLI_PATHS and isinstance(value, str) and Path(value).is_absolute():
        try:
            return Path(os.path.relpath(value)).as_posix()
        except ValueError:  # Windows cannot express a relative path between volumes.
            return value
    return value


def execute(args):
    if args.cmd in ("progress","judge"):
        root=Path(args.run).resolve()
        if not root.is_dir():
            raise ValueError("Missing run directory")
        if args.cmd=="judge":
            data=sys.stdin.read() if args.verdict=="-" else Path(args.verdict).read_text(encoding="utf-8-sig")
            result=compact(judge(root,parse_object(data)))
        elif (root/"queue.json").is_file():
            result=queue_progress(root)
        else:
            result=progress(root)
        print(json.dumps(_cli_report(result),ensure_ascii=False,indent=2))
        return 0
    src=Path(args.input).expanduser().resolve() if args.cmd in ("edit","batch") else None
    root=Path(args.output or f"runs/{args.cmd}-{uuid.uuid4().hex[:8]}").expanduser().resolve()
    defaults={k:getattr(args,k) for k in DEFAULTS}
    if args.target:
        defaults["target"]=str(Path(args.target).expanduser().resolve())
    opts=args.options
    defaults["options"]=parse_object(Path(opts[1:]).read_text(encoding="utf-8-sig") if opts.startswith("@") else opts)
    profile=parse_object(Path(args.profile).read_text(encoding="utf-8-sig")) if args.profile else {}
    limits({},profile)
    if args.cmd!="batch":
        flow=character_flow.request(args)
        job=validate(limits(dict(defaults,input=str(src) if src else None),profile),Path.cwd(),flow=flow)
        if args.plan:
            plan = dict(job=job, steps=character_flow.steps(job), output=str(root))
            print(json.dumps(_cli_report(plan), ensure_ascii=False, indent=2))
            return 0
    elif not src.exists():
        raise ValueError("Batch input missing")
    if args.detach:
        root.mkdir(parents=True,exist_ok=True)
        log=root/f"background-{uuid.uuid4().hex[:12]}.log"
        flags=sys.argv[1:]
        end=flags.index("--") if "--" in flags else len(flags)
        options=[x for x in flags[:end] if x!="--detach"]
        if not args.output:
            options.extend(["--output",str(root)])
        argv=[sys.executable,"-B","-X","utf8",str(PKG.parent/"rt.py"),*options,*flags[end:]]
        with log.open("xb") as stream:
            proc=subprocess.Popen(argv,stdout=stream,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,
                                  creationflags=getattr(subprocess,"DETACHED_PROCESS",0) |
                                                getattr(subprocess,"CREATE_NEW_PROCESS_GROUP",0),
                                  start_new_session=os.name!="nt")
        print(json.dumps(_cli_report(dict(pid=proc.pid,run=str(root),log=str(log))),ensure_ascii=False))
        return 0
    if args.cmd!="batch":
        result=compact(run_one(job,root,args.retry))
        entries=[result]
    else:
        result=queue(src,root,defaults,args.retry,profile)
        entries=result["jobs"]
    print(json.dumps(_cli_report(result),ensure_ascii=False,indent=2))
    if any(x["status"]=="failed" for x in entries):
        return 1
    return 3 if any(x["status"]=="draft" for x in entries) else 0


def _failed(message):
    return dict(status="failed",accepted=False,output=None,errors=[message])


def progress(root):
    """Read a coherent verified report or return a failure with no stale output paths."""
    try:
        state=_current(root/"state.json")
        if state["phase"] in ("pending","running","scored"):
            return state
        if state["phase"]!="complete":
            raise ValueError("Invalid job phase")
        result=read(root/"result.json")
        if result.get("version")!=state["version"] or result["id"]!=state["id"] or result["input"]!=state["job"]["input"]:
            raise ValueError("Result belongs to a different job")
        if result["status"]=="failed":
            failed=dict(_failed("No valid candidate"), errors=result.get("errors") or ["No valid candidate"],
                        input=state["job"]["input"],mode=state["job"]["mode"],id=state["id"])
            if state["job"]["workflow"]["route"]=="reference":
                failed["convergence"]=convergence.summary(state,None,failed)
            return failed
        if identity(state["job"])!=state["id"]:
            raise ValueError("Input or dependencies changed after verification")
        candidate=next((c for c in state["candidates"] if c["hashes"]==result["hashes"]),None)
        if not candidate or not valid_files(root,candidate):
            raise ValueError("Output changed after verification")
        expected=candidate_report(root,state,candidate)
        if state["job"]["workflow"]["route"]=="reference":
            expected["convergence"]=convergence.summary(state,candidate,expected)
        if any(result.get(k)!=v for k,v in expected.items()):
            raise ValueError("Result no longer matches the verified candidate")
        return result
    except JOB_ERRORS as exc:
        return _failed(str(exc))


def queue_progress(root):
    """Rebuild every row so a damaged job cannot retain an old review or file list."""
    listing=_current(root/"queue.json")
    jobs=[]
    for index,entry in enumerate(listing["jobs"],1):
        row=dict(index=index)
        jobs.append(row)
        try:
            if isinstance(entry.get("input"),str):
                row["input"]=entry["input"]
            if entry["status"]=="running" and listing["phase"]=="running":
                row["status"]="running"
                if entry.get("run") and Path(entry["run"]).resolve().parent==root.resolve():
                    row["run"]=entry["run"]
                continue
            if entry["status"]=="failed":
                row.update(_failed("Job failed"))
                row["errors"]=entry.get("errors") or row["errors"]
                continue
            folder=Path(entry["run"]).resolve()
            if folder.parent!=root.resolve():
                raise ValueError("Queue entry outside its root")
            row["run"]=str(folder)
            result=progress(folder)
            if result.get("status")!="failed":
                if not result.get("status") or folder.name!="asset-"+result["id"][:24]:
                    raise ValueError("Incomplete or mismatched queue job")
                if row.get("input")!=result["input"]:
                    raise ValueError("Queue input changed")
            row.update(compact(result))
        except JOB_ERRORS as exc:
            row.update(_failed(str(exc)))
    return dict(listing,jobs=jobs)
