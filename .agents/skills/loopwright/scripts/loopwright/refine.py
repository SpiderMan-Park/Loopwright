# SPDX-License-Identifier: MIT
"""Closed-loop, non-destructive correction against independent images and fixed cameras."""
from __future__ import annotations
from contextlib import nullcontext
import math, json, subprocess, shutil, uuid, hashlib, sys, os
from pathlib import Path
from . import __version__
from .config import PKG, find_blender, resource
from .store import dump, digest, locked, read

STRATEGIES=("broad","damped","local","fine")

def strategies_for(samples):
    from .correspondence import local_regions
    regions=local_regions(samples)
    coarse=STRATEGIES+tuple("local:"+name for name in regions[1:])
    if "pins" in next(s for s in samples if s["role"]=="fit"):
        return coarse
    # Align the large forms first. Then separate neighbouring contours.
    detail=tuple("contour:"+name for name in regions)
    openings=tuple("opening:"+name for name in regions if name in ("eyes","mouth"))
    return ("broad","contour","shape")+coarse[1:4]+detail+openings+coarse[4:]

class UnmeasurableRender(ValueError):
    """A measured baseline exists, but the latest warp may have obscured the face."""

def commands(subs):
    p=subs.add_parser("refine",help="Fit selected meshes to calibrated photos or marked views",allow_abbrev=False)
    p.add_argument("asset",help="BLEND with calibrated orthographic cameras and local static objects")
    p.add_argument("--spec",required=True,help="Targets, camera calibration and correction scope JSON")
    p.add_argument("--output",required=True,help="New or matching run directory")
    p.add_argument("--sources",help="Originals root for relative source names, verified against the recorded hashes")
    p.add_argument("--detector",help="Path to a local MediaPipe face_landmarker.task for face mode")
    p.add_argument("--rounds",type=int,help="Optional budget for this invocation. Repeat to continue.")
    p.add_argument("--timeout",type=int,default=1200,help="Blender process timeout in seconds")
    p.add_argument("--plan",action="store_true",help="Check the reference manifest without changing files")
    p.add_argument("--status",action="store_true",help="Recheck the current result without running another round")
def number(v,name,lo,hi):
    if type(v) not in (int,float) or not math.isfinite(v) or not lo<=v<=hi:
        raise ValueError(f"Expected {name} in [{lo},{hi}]")
def validate(spec,base):
    from PIL import Image
    if not isinstance(spec,dict):raise ValueError("Expected a JSON object")
    defaults=dict(mode="pins",size=640,samples=12,step_mm=2.,radius_mm=17.,max_total_mm=7.,
                  symmetry_x=False,mean_mm=1.5,region_mm=3.,topology="keep",faces=None)
    extra=set(spec)-set(defaults)-{"objects","views","protect","primary_view"}
    if extra:raise ValueError("Unknown refinement fields: "+", ".join(sorted(extra)))
    p={**defaults,**spec}
    if p["mode"] not in ("face","pins") or p['topology'] not in ("quads","triangles","keep"):
        raise ValueError("Choose face or pins and a supported topology")
    if type(p["symmetry_x"]) is not bool:raise ValueError("symmetry_x requires true or false")
    if p["faces"] is not None and (type(p["faces"]) is not int or p["faces"]<=0):
        raise ValueError("Expected a positive integer face count")
    for name,lo,hi in (("size",128,4096),("samples",1,4096),("step_mm",.001,1000),("max_total_mm",.001,5000),
                    ("radius_mm",.01,10000),("mean_mm",.001,1000),("region_mm",.001,1000)):
        number(p[name],name,lo,hi)
    if type(p["size"]) is not int or type(p["samples"]) is not int:raise ValueError("Use integer size and samples")
    if p["step_mm"]>p["max_total_mm"] or p["region_mm"]<p["mean_mm"]:raise ValueError("Inconsistent step or tolerance")
    if not isinstance(p.get("objects"),list) or not p["objects"] or not all(isinstance(o,str) and o.strip() for o in p["objects"]):
        raise ValueError("Select the editable object names explicitly")
    if len(set(p["objects"]))!=len(p["objects"]):raise ValueError("Select each object only once")
    zones=p.get("protect",[])
    if not isinstance(zones,list):raise ValueError("protect requires an array of world-space ellipsoids")
    for zone in zones:
        if not isinstance(zone,dict) or set(zone)!={"centre_m","radii_mm","feather"}:
            raise ValueError("Protection needs centre_m, radii_mm and feather")
        for key,lo in (("centre_m",-1e7),("radii_mm",.001)):
            if not isinstance(zone[key],list) or len(zone[key])!=3:raise ValueError(key+" needs three numbers")
            for val in zone[key]:number(val,key,lo,1e7)
        number(zone["feather"],"feather",.01,10)
    if not isinstance(p.get("views"),list):raise ValueError("Missing views")
    cameras=set();imgs=set();pixels=set();pin_order=None;p["views"]=[]
    for raw in spec["views"]:
        v=dict(raw);key=v["camera"];v.setdefault("role","fit")
        if set(v)-{"camera","role","source","sha256","centre","pixels_per_m","crop","exposure","pins","weights"}:
            raise ValueError("Unsupported view fields")
        if not isinstance(key,str) or not key or key in cameras or v['role'] not in {"fit","check"}:
            raise ValueError("Expected unique camera names and fit/check roles")
        cameras.add(key)
        src=(base/Path(v['source'])).resolve()
        sig=digest(src)
        if sig in imgs or v.get("sha256",sig)!=sig:
            raise ValueError("Repeated or changed reference: "+src.name)
        imgs.add(sig);v["source"]=str(src);v["sha256"]=sig
        with Image.open(src) as im:
            w,h=im.size
            if min(w,h)<32:raise ValueError("Reference too small")
            rgb=im.convert("RGBA")
            pixel_id=hashlib.sha256(f"{w}x{h}".encode()+rgb.tobytes()).hexdigest()
            if pixel_id in pixels:
                raise ValueError("The same pixels cannot represent separate references")
            pixels.add(pixel_id)
        if len(v['centre'])!=2:raise ValueError("Camera centre must have two pixel coordinates")
        for a in v['centre']:number(a,"centre",-1e7,1e7)
        number(v["pixels_per_m"],"pixels_per_m",1,1e8)
        number(v.get("exposure",1.),"exposure",.25,4.)
        if not isinstance(v.get("weights",{}),dict):raise ValueError("Expected group weights")
        for val in v.get("weights",{}).values():number(val,"weight",.01,10)
        if p["mode"]=="pins":
            if not v.get("pins"):raise ValueError("Each view needs measured source pixels and vertex bindings")
            order=[]
            for pin in v["pins"]:
                if not isinstance(pin["group"],str) or not pin["group"].strip():raise ValueError("Missing pin group")
                if pin["object"] not in p["objects"] or type(pin["vertex"]) is not int or pin["vertex"]<0:
                    raise ValueError("Pins must reference vertices on selected objects")
                x,y=pin["xy"];number(x,'x',0,w-1);number(y,'y',0,h-1)
                order.append((pin["object"],pin["vertex"],pin["group"]))
            if len(set(order))!=len(order) or (pin_order is not None and order!=pin_order):
                raise ValueError("Use the same unique ordered vertex bindings in every view")
            pin_order=order
        elif "pins" in v:
            raise ValueError("Do not mix automatic face and manual pins")
        p["views"].append(v)
    if sum(1 for v in p['views'] if v["role"]=="fit")<2:
        raise ValueError("Provide two or more independent fitting views")
    if "primary_view" in p:
        name=p["primary_view"]
        if (p["mode"]!="face" or not isinstance(name,str) or
                name not in {v["camera"] for v in p["views"] if v["role"]=="fit"}):
            raise ValueError("primary_view must name a fit camera in face mode")
    return p

def signature(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
def launch(asset,job,folder,timeout):
    cli=shutil.which(find_blender())
    if not cli:raise ValueError("Set BLENDER_BIN to Blender")
    dump(folder/'request.json',job)
    argv=[cli,'-b','--factory-startup','--disable-autoexec','--offline-mode',str(asset),
          '--python-exit-code','19','--python',str(PKG/'blender'/'refine_worker.py'),'--',str(folder/'request.json')]
    with (folder/'blender.log').open('wb') as log:
        try:
            r=subprocess.run(argv,timeout=timeout,stdout=log,stdin=subprocess.DEVNULL,stderr=subprocess.STDOUT,
                              creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("Timed out. Resume the same directory after checking "+str(folder/'blender.log')) from exc
    if r.returncode:
        # --python-exit-code=19 with the worker's explicit rejection marker.
        if r.returncode==19 and job.get("fields") and (folder/"rejection.json").is_file():
            rejection=read(folder/"rejection.json")
            if rejection["code"] in ("normal_flip","degenerate"):
                return dict(rejection=rejection,dependencies=rejection["dependencies"])
        raise RuntimeError("Blender failed. Inspect "+str(folder/'blender.log'))
    return read(folder/'observations.json')
def collect(config,detector):
    from .correspondence import landmarks
    refs={}
    for v in config["views"]:
        if config["mode"]=="face":
            pts=landmarks(detector,Path(v["source"]),v.get('crop'),v.get("exposure",1.)).tolist()
        else:
            pts=[p['xy'] for p in v['pins']]
        refs[v["camera"]]=pts
    return refs
def evaluate(config,detector,folder,refs,raw,stored=None):
    from .correspondence import landmarks,observe,score
    views={};samples=[];measured={};missing_check=False
    frames=set()
    for cam in raw["views"].values():
        frame=tuple(round(q,6) for row in cam['axes'] for q in row)
        if frame in frames:
            raise ValueError("Repeated camera orientation, supply independent directions")
        frames.add(frame)
    for v in config['views']:
        key=v["camera"];cam=raw['views'][key]
        unavailable=None
        if stored is not None:
            pts=stored[key]["measured_px"]
            if pts is None:
                unavailable=stored[key]["unmeasured"]
        elif config["mode"]=="face":
            render=folder/cam["render"]
            if digest(render) in {o["sha256"] for o in config["views"]}:
                raise ValueError("A generated view cannot also be its own reference")
            try:
                pts=landmarks(detector,render).tolist()
            except ValueError as exc:
                if v["role"]=="fit":raise UnmeasurableRender(str(exc)) from exc
                unavailable=str(exc)
        else:pts=cam["points"]
        if unavailable is not None:
            # A reserved view cannot change which trial is retained or proposed.
            if v["role"]!="check" or config["mode"]!="face":raise ValueError("Missing fit observation")
            missing_check=True
            measured[key]=dict(target_px=refs[key],measured_px=None,unmeasured=unavailable)
            views[key]=dict(role="check",source_sha256=v["sha256"],unmeasured=unavailable)
            continue
        scores,residual,seen=observe(v,cam,refs[key],pts)
        views[key]=dict(scores,role=v['role'],source_sha256=v['sha256'])
        primary=key==config.get("primary_view")
        if primary:views[key]["primary"]=True
        samples.append(dict(v,camera=cam,residual=residual,observed=seen,primary=primary))
        measured[key]=dict(target_px=refs[key],measured_px=pts,delta_mm=(1000*residual).round(6).tolist())
    if stored is None:dump(folder/'pins.json',measured)
    result=dict(views=views,fit=score(views,"fit"),check=None if missing_check else score(views,"check"),
                counts=raw["counts"],peak_mm=raw["peak_mm"])
    if raw.get("precision_repairs"):result["precision_repairs"]=raw["precision_repairs"]
    return result,samples

def check_reason(choice,p):
    from .correspondence import within
    if not choice["check"]:
        return "check_failed" if any(v["role"]=="check" for v in choice["views"].values()) else "no_check"
    return "needs_review" if within(choice["check"],p["mean_mm"],p["region_mm"]) else "check_failed"

def gain_floor(p):
    # A fixed 2-micron cut-off can exceed the entire requested pin tolerance.
    return min(.002,.01*p["mean_mm"]) if p.get("mode")=="pins" else .002

def improve(candidate,current,p,floor=None):
    from .correspondence import ranking,within
    # Preserve the main expression before considering a threshold crossing.
    if current is None:return True
    new=within(candidate,p["mean_mm"],p["region_mm"])
    old=within(current,p["mean_mm"],p["region_mm"])
    if "features" in current:
        before,after=current["features"],candidate["features"]
        # A gain on a conflicting expression must not buy a worse overall fit
        # or a worse main expression. Weights never change the measured errors.
        if candidate["mean_mm"]>current["mean_mm"] or after["mean_mm"]>before["mean_mm"]:
            return False
        if "primary" in before:
            a,b=before["primary"],after["primary"]
            if b["features_mm"]>a["features_mm"] or b["mean_mm"]>a["mean_mm"]:
                return False
            if any(b["groups_mm"][k]>value for k,value in a["groups_mm"].items()):
                return False
    if new!=old:return new
    return ranking(candidate)<ranking(current)-(gain_floor(p) if floor is None else floor)

def checked_step(root,entry,state,p):
    folder=root/entry["folder"]
    if (folder.resolve().parent!=root or folder.name!=entry["folder"] or not entry["hashes"] or any(
            Path(file).name!=file or (folder/file).resolve().parent!=folder or
            digest(folder/file)!=sig for file,sig in entry["hashes"].items())):
        raise ValueError("Recorded results changed, choose a new run directory")
    job=read(folder/"request.json")
    if any(job.get(k)!=v for k,v in p.items()):raise ValueError("Candidate settings changed")
    files={"request.json"}
    if "code" in entry:
        failed=read(folder/"rejection.json")
        expected=dict(code=entry["code"],message=entry["message"],dependencies=state["dependencies"])
        if (not job["fields"] or entry["code"] not in {"normal_flip","degenerate","face_detection"}
                or failed!=expected):
            raise ValueError("Invalid rejection record")
        files.add("rejection.json")
    if entry.get("code") in ("normal_flip","degenerate"):
        raw=None
    else:
        raw=read(folder/"observations.json")
        files.update({"model.blend","observations.json"})
        if raw.get("dependencies",{})!=state.get("dependencies",{}):
            raise ValueError("Incomplete external resource ledger")
        if p["mode"]=="face":files.update(cam["render"] for cam in raw["views"].values())
        if "code" not in entry:files.add("pins.json")
        elif p["mode"]!="face":raise ValueError("Unexpected face detection failure")
    if files!=set(entry["hashes"]):raise ValueError("Incomplete candidate files")
    return raw

def verify_history(root,state,p):
    from .correspondence import within
    if state.get("version")!=__version__:raise ValueError("New version, choose a new run directory")
    if any(digest(Path(f))!=sig for f,sig in state.get("dependencies",{}).items()):
        raise ValueError("External BLEND resource changed. Use a new run.")
    best=None;method=0;refs=None;reason="running";strategies=STRATEGIES
    records=state.get("rejections",[])
    if not isinstance(records,list) or not all(isinstance(r,dict) for r in records):
        raise ValueError("Invalid rejection history")
    rejected=iter(records)
    failure=next(rejected,None)
    for index in range(len(state["history"])+1):
        while failure is not None and failure["after"]==index:
            if (reason!="running" or best is None or failure["base"]!=best
                    or failure["method"]!=strategies[method]):
                raise ValueError("Invalid rejection order")
            checked_step(root,failure,state,p)
            method+=1
            if method==len(strategies):reason="stalled"
            failure=next(rejected,None)
        if index==len(state["history"]):break
        entry=state["history"][index]
        if reason!="running" or "code" in entry:raise ValueError("Invalid candidate order")
        folder=root/entry["folder"]
        raw=checked_step(root,entry,state,p)
        if raw.get("mesh_id")!=entry.get("mesh_id") or raw.get("repeated")!=entry.get("repeated"):
            raise ValueError("Candidate geometry record changed")
        duplicate=raw.get("repeated")
        if duplicate is not None:
            if not 0<=duplicate<index or state["history"][duplicate]["mesh_id"]!=raw["mesh_id"]:
                raise ValueError("Invalid duplicate geometry reference")
        pins=read(folder/'pins.json')
        measured={k:row["target_px"] for k,row in pins.items()}
        if refs is None:refs=measured
        if refs!=measured:raise ValueError("Moving reference points detected")
        scores,samples=evaluate(p,None,folder,refs,raw,pins)
        if any(v!=entry.get(k) for k,v in scores.items()):raise ValueError("Candidate measurements changed")
        # Existing runs used .002 for every mode. Preserve their exact decisions.
        floor=entry.get("gain_floor_mm",.002)
        if floor not in (.002,gain_floor(p)):raise ValueError("Invalid improvement threshold")
        better=improve(scores["fit"],None if best is None else state["history"][best]["fit"],p,floor)
        strategy="initial" if best is None else strategies[method]
        if entry['retained']!=better or entry["base"]!=best or entry["method"]!=strategy:
            raise ValueError("Invalid revision history")
        if better:
            best=index;method=0;strategies=strategies_for(samples)
        else:method+=1
        choice=state["history"][best]
        if within(choice["fit"],p["mean_mm"],p["region_mm"]):
            reason=check_reason(choice,p)
        elif method>=len(strategies):reason="stalled"
    state_reason=state.get("reason")
    # A checked four-strategy record can continue at its first untried region.
    prior_stop=("region_search" not in state and reason=="running" and
                state_reason=="stalled" and method==len(STRATEGIES))
    if (failure is not None or best!=state["best"] or method!=state["method"] or
            not (reason==state_reason or prior_stop or (reason=="running" and state_reason=="batch_budget"))):
        raise ValueError("Invalid retention or termination record")
    return strategies,refs,prior_stop
def summarize(root,state,config):
    from .correspondence import within,source_consistency
    best=state["history"][state["best"]]
    fit_ok=within(best['fit'],config['mean_mm'],config['region_mm'])
    check_ok=within(best['check'],config['mean_mm'],config['region_mm'])
    reason=state["reason"]
    action={"stalled":"Change the local sculpt, landmark coverage or camera calibration, then run a new revision.",
            "batch_budget":"Repeat this command in the same directory to continue from the best round.",
            "needs_review":"Inspect source and render independently for expression, hair, costume and material likeness.",
            "check_failed":"Check pose and visibility on reserved views. Do not train on reserved results.",
            "no_check":"Collect a separate check view before claiming a match."}.get(reason,"Continue correction.")
    failures=state.get("rejections",[])
    report=dict(version=__version__,id=state["id"],reason=reason,accepted=False,fit_within_tolerance=fit_ok,
                check_within_tolerance=check_ok,rounds=len(state["history"])+len(failures),best=best,
                model=str(root/best["folder"]/'model.blend'),sha256=best['hashes']['model.blend'],next_action=action)
    if failures:
        report.update(rejected=len(failures),last_rejection={k:failures[-1][k] for k in ("method","code","message","folder")})
    folder=root/best["folder"]
    if (folder/"observations.json").is_file() and (folder/"pins.json").is_file():
        observed=read(folder/"observations.json")["views"]
        refs={k:row["target_px"] for k,row in read(folder/"pins.json").items()}
        consistency=source_consistency(config["views"],observed,refs,config["region_mm"])
        report["source_consistency"]=consistency
        if reason=="stalled" and consistency.get("vector_conflicts"):
            report["next_action"]=("Inspect the camera pairs in source_consistency.vectors for expression, "
                                   "landmark drift or occlusion. Keep the measured conflicts. A single static "
                                   "shape cannot meet those limits if these are fixed points.")
    if "features" in best["fit"]:
        from .face_features import CONTROLS
        first=state["history"][0]
        report["feature_progress"]=dict(
            fit_initial_mm=first["fit"]["features"]["mean_mm"],
            fit_retained_mm=best["fit"]["features"]["mean_mm"],
            control_points=sum(map(len,CONTROLS.values())), scope="Calibrated projections, fit images only")
        if "primary_view" in config:
            name=config["primary_view"]
            start=first["views"][name]["features"]["groups_mm"]
            current=best["views"][name]["features"]["groups_mm"]
            report["feature_progress"].update(primary_view=name, primary_groups={
                key:dict(initial_mm=start[key],retained_mm=current[key],gain_mm=round(start[key]-current[key],6))
                for key in start})
    return report
def run(a):
    asset=Path(a.asset).resolve();spec=Path(a.spec).resolve();root=Path(a.output).resolve()
    if asset.suffix.lower()!='.blend' or not asset.is_file():raise ValueError("Select an existing .blend")
    manifest=read(spec)
    base=spec.parent
    if getattr(a,"sources",None):
        base=Path(a.sources).resolve()
        if not base.is_dir():raise ValueError("Provide an existing original photos directory")
        if not isinstance(manifest,dict) or not isinstance(manifest.get("views"),list):
            raise ValueError("Expected a refinement manifest with views")
        for row in manifest["views"]:
            image=Path(row["source"])
            if image.is_absolute() or not (base/image).resolve().is_relative_to(base) or not row.get("sha256"):
                raise ValueError("--sources requires relative references and a SHA256 for each original")
    p=validate(manifest,base)
    detector=Path(a.detector).resolve() if a.detector else (
        resource("LOOPWRIGHT_FACE_TASK") if p["mode"]=="face" else None)
    if (p["mode"]=="face")!=bool(detector):
        raise ValueError("Set --detector or LOOPWRIGHT_FACE_TASK for face mode only")
    if detector and not detector.is_file():raise ValueError("Face detector file not found: "+str(detector))
    if a.rounds is not None and a.rounds<1 or a.timeout<1:raise ValueError("Use positive budgets")
    sources=[asset,spec,*[Path(i['source']) for i in p['views']]]+([detector] if detector else [])
    if any(src.is_relative_to(root) for src in sources):raise ValueError("Keep immutable input files outside the run directory")
    files={str(s):digest(s) for s in sources}
    run_id=signature([__version__,p,files])
    if a.plan:return dict(spec=p,id=run_id,asset=str(asset),output=str(root))
    try:
        from .correspondence import proposal,face_detector,within
    except ImportError as exc:
        raise ValueError("Install NumPy to use refine") from exc
    if a.status and not (root/'state.json').is_file():raise ValueError("Missing refinement run")
    with locked(root):
        path=root/'state.json'
        if path.is_file():
            state=read(path)
            if state['id']!=run_id:raise ValueError("Inputs or settings changed. Choose a new refinement directory.")
            strategies,refs,prior_stop=verify_history(root,state,p)
            if a.status or (not prior_stop and state["reason"] not in {"batch_budget","running"}):
                if not state["history"]:return {"reason":"interrupted","accepted":False}
                report=summarize(root,state,p)
                if prior_stop:
                    report["pending_methods"]=list(strategies[state["method"]:])
                    report["next_action"]="Run the same command without --status to try remaining fit regions."
                return report
        else:
            if any(f.name!='.session.lock' for f in root.iterdir()):raise ValueError("Select a new refinement folder")
            strategies=STRATEGIES;refs=None
            state=dict(id=run_id,version=__version__,history=[],best=None,method=0,reason="running",files=files)
            dump(path,state)
        n=0;state.update(reason="running",region_search=True)
        with (face_detector(detector) if detector else nullcontext(None)) as engine:
            # Reuse the immutable target points from the verified first measurement.
            if refs is None:refs=collect(p,engine)
            while state["reason"]=="running":
                history=state["history"];parent=state['best']
                method="initial" if parent is None else strategies[state["method"]]
                fields=[]
                if parent is not None:
                    accepted=root/history[parent]["folder"]
                    base=read(accepted/'request.json')
                    _,samples=evaluate(p,engine,accepted,refs,read(accepted/'observations.json'),read(accepted/'pins.json'))
                    update=proposal(samples,method,p["step_mm"]*.001,p["radius_mm"]*.001,p["symmetry_x"])
                    fields=base["fields"]+[update]
                rejected=state.setdefault("rejections",[])
                folder=root/f"step-{len(history)+len(rejected)+1:03}-{uuid.uuid4().hex[:8]}"
                folder.mkdir()
                seen={v["mesh_id"]:i for i,v in enumerate(history) if v.get("mesh_id") and v.get("repeated") is None}
                job=dict(p,fields=fields,max_total_m=p['max_total_mm']*.001,save=True,seen_geometry=seen)
                raw=launch(asset,job,folder,a.timeout)
                if state.setdefault("dependencies",raw["dependencies"])!=raw["dependencies"]:
                    raise ValueError("External BLEND resources changed while rendering.")
                duplicate=raw.get("repeated")
                reuse=None
                if duplicate is not None:
                    if seen.get(raw["mesh_id"])!=duplicate:raise ValueError("Invalid cached geometry")
                    prior=root/history[duplicate]["folder"]
                    raw["views"]=read(prior/"observations.json")["views"]
                    for cam in raw["views"].values():
                        if "render" in cam:
                            name=cam["render"]
                            if Path(name).name!=name or digest(prior/name)!=history[duplicate]["hashes"][name]:
                                raise ValueError("Cached render changed")
                            shutil.copyfile(prior/name,folder/name)
                    reuse=read(prior/'pins.json')
                    dump(folder/'observations.json',raw);dump(folder/'pins.json',reuse)
                failure=raw.get("rejection")
                if not failure:
                    try:
                        summary,samples=evaluate(p,engine,folder,refs,raw,reuse)
                    except UnmeasurableRender as exc:
                        if parent is None:raise
                        failure=dict(code="face_detection",message=str(exc),dependencies=raw["dependencies"])
                        dump(folder/"rejection.json",failure)
                    if parent is None:
                        proposal(samples,"broad",p["step_mm"]*.001,p["radius_mm"]*.001,p["symmetry_x"])
                if any(digest(Path(f))!=sig for f,sig in files.items()):raise ValueError("Source changed while measuring")
                hashes={f.name:digest(f) for f in folder.iterdir() if f.suffix in {".png",".json",".blend"}}
                record=dict(folder=folder.name,method=method,base=parent,hashes=hashes)
                if failure:
                    rejected.append(dict(record,after=len(history),code=failure["code"],message=failure["message"]))
                    state["method"]+=1
                else:
                    if "model.blend" not in hashes:raise RuntimeError("Missing candidate")
                    better=improve(summary['fit'],None if parent is None else history[parent]['fit'],p)
                    rec=dict(summary,**record,retained=better,gain_floor_mm=gain_floor(p),
                             mesh_id=raw.get("mesh_id"),repeated=duplicate)
                    history.append(rec)
                    if better:
                        state.update(best=len(history)-1,method=0)
                        strategies=strategies_for(samples)
                    else:state["method"]+=1
                n+=1
                best=history[state["best"]]
                if within(best["fit"],p["mean_mm"],p["region_mm"]):
                    state["reason"]=check_reason(best,p)
                elif state["method"]>=len(strategies):state["reason"]="stalled"
                elif a.rounds and n>=a.rounds:state["reason"]="batch_budget"
                dump(path,state)
                dump(root/'result.json',summarize(root,state,p))
        return summarize(root,state,p)
def execute(a):
    result=run(a)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0 if a.plan or a.status or result["reason"]=="needs_review" else 3
