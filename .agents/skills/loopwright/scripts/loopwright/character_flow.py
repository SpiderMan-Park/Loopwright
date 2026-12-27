# SPDX-License-Identifier: MIT
"""One brief, three routes. Codex owns artistic decisions and the independent review."""
from __future__ import annotations

from copy import deepcopy
import math
from pathlib import Path
import re

from . import convergence
from .convergence import RANGES
from .store import digest, dump, read

VIEWS = {"front": "front", "side": "left", "back": "back"}
COLORS = {"primary": "#326579", "accent": "#D87947", "skin": "#E9B996", "hair_color": "#392C40"}
NAMES = {"红": "#A83640", "蓝": "#335C9B", "绿": "#34785E", "紫": "#70468F",
         "黑": "#282736", "白": "#EDEBE6", "黄": "#DDA932", "青": "#287E86"}


def arguments(p, route):
    if route == "batch":
        return
    p.add_argument("--plan", action="store_true", help="Validate and print job and review steps without writing files")
    if route == "edit":
        p.add_argument("--color", help="Replace the selected mesh material with #RRGGBB")
        p.add_argument("--scale", type=float, nargs=3, metavar=("X","Y","Z"), help="Scale around local bounds center")
        p.add_argument("--offset", type=float, nargs=3, metavar=("X","Y","Z"), help="Move geometry in local mesh units")
        return
    if route == "reference":
        p.add_argument("--min-iou",type=float,default=convergence.DEFAULTS["min_iou"],
                       help="Minimum silhouette intersection over union in each view (default 0.995)")
        p.add_argument("--max-outline-error",type=float,default=convergence.DEFAULTS["max_outline_error"],
                       help="Maximum mean contour error / height in each view (default 0.002)")
        p.add_argument("--ortho",help="Directory reviewed after ortho normalization")
        p.add_argument("--side-view",choices=("left","right"),help="Blender view matching the side drawing")
        for key in VIEWS:
            p.add_argument("--"+key, help="Aligned full-body "+key+" reference")
    p.add_argument("--face-pins",help="JSON containing paired front and side head landmarks in pixels")
    p.add_argument("--brief", required=route=="create", default="", help="Design brief retained for Codex review")
    p.add_argument("--height", type=float, default=1.75, help="Height in metres")
    p.add_argument("--build", choices=("slim","regular","broad"))
    p.add_argument("--hair", choices=("short","long","none"))
    for key in COLORS:
        p.add_argument("--"+key.replace("_","-"), help="Color in #RRGGBB")
    p.add_argument("--segments", type=int, default=16, help="Even section resolution from 8 to 48")
    for key in RANGES:
        p.add_argument("--"+key+"-ratio", type=float, help="Override full "+key+" span / height")


def _color(value):
    if not re.fullmatch(r"#[0-9A-Fa-f]{6}", value):
        raise ValueError("Expected a color like #35608A")
    return value.upper()


def verify_ortho(folder):
    record=read(folder/"ortho.json")
    if not isinstance(record,dict) or record.get("side_view") not in {"left","right"}:
        raise ValueError("Invalid orthographic preparation record")
    if not all(isinstance(record.get(key),dict) and record[key] for key in ("outputs","sources","inputs")):
        raise ValueError("Missing original sources or view fingerprints")
    if "path_base" in record:
        if record["path_base"]!="view_parent":
            raise ValueError("Unknown path base")
        base=folder.resolve().parent
        def resolve_portable(name):
            path=(base/name).resolve()
            if Path(name).is_absolute() or not path.is_relative_to(base):
                raise ValueError("Portable reference escapes the project")
            return str(path)
        record["source_dir"]=resolve_portable(record["source_dir"])
        record["inputs"]={resolve_portable(path):sha for path,sha in record["inputs"].items()}
    source=Path(record["source_dir"]).resolve()
    for rel,expected in record["sources"].items():
        path=(source/rel).resolve()
        if not path.is_relative_to(source) or digest(path)!=expected:
            raise ValueError(f"Source changed since view preparation: {rel}")
    for path,expected in record["inputs"].items():
        if not Path(path).is_absolute() or digest(Path(path))!=expected:
            raise ValueError(f"Prepared sheet changed: {path}")
    for name in VIEWS:
        if digest(folder/(name+".png"))!=record["outputs"].get(name):
            raise ValueError("Normalized view changed: "+name)
    if digest(folder/"alignment.png")!=record["alignment_sha256"]:
        raise ValueError("Alignment proof changed")
    return record


def request(a):
    flow = {"route":a.cmd}
    if a.cmd == "edit":
        changes = {k:getattr(a,k) for k in ("color","scale","offset") if getattr(a,k) is not None}
        if changes:
            if not a.objects or a.mode not in (None,"mesh"):
                raise ValueError("Part edits require --object NAME and mesh mode")
            if "color" in changes:
                changes["color"] = _color(a.color)
            if a.scale and not all(math.isfinite(v) and v>0 for v in a.scale):
                raise ValueError("Scale must be positive and finite")
            if a.offset and not all(math.isfinite(v) for v in a.offset):
                raise ValueError("Offset must be finite")
            flow["changes"] = changes
        return flow
    if a.cmd == "reference":
        if not 0<a.min_iou<=1 or not 0<=a.max_outline_error<1:
            raise ValueError("Expected 0 < min_iou <= 1 and 0 <= max_outline_error < 1")
        flow["thresholds"]=dict(min_iou=a.min_iou,max_outline_error=a.max_outline_error)
        if a.ortho:
            if any(getattr(a,k) for k in VIEWS):
                raise ValueError("Use either --ortho or three explicit views")
            folder=Path(a.ortho).expanduser().resolve()
            record=verify_ortho(folder)
            if a.side_view and a.side_view!=record["side_view"]:
                raise ValueError("Side orientation conflicts with ortho record")
            paths={k:folder/(k+".png") for k in VIEWS}
            flow["ortho_dir"]=str(folder)
            flow["ortho_id"]=digest(folder/"ortho.json")
            flow["ortho_notes"]=record.get("warnings",[])
            flow["side_view"]=record["side_view"]
        else:
            if not all(getattr(a,k) for k in VIEWS):
                raise ValueError("Use --ortho DIR or --front, --side and --back")
            paths = {k:Path(getattr(a,k)).expanduser().resolve() for k in VIEWS}
            flow["side_view"]=a.side_view or "left"
        if len(set(paths.values()))!=3 or any(not p.is_file() for p in paths.values()):
            raise ValueError("Supply three distinct files for --front, --side and --back")
        flow["images"] = {k:str(p) for k,p in paths.items()}
    if a.face_pins:
        from .workflow import parse_object
        from .face_pins import solve
        path=Path(a.face_pins).expanduser().resolve()
        pins=parse_object(path.read_text(encoding="utf-8-sig"))
        flow.update(pins_path=str(path),pins=pins,face_fit=solve(pins))
    brief = a.brief.strip()
    if a.cmd=="create" and not brief:
        raise ValueError("Provide a character brief")
    if not .25 <= a.height <= 5 or not 8 <= a.segments <= 48 or a.segments%2:
        raise ValueError("Height must be 0.25–5 m and segments must be even, 8–48")
    words=re.sub(r"(?:不要|拒绝|避免|不想要|不要用|不用|不喜欢|no |without )[^，,。；;]*","",brief,flags=re.I)
    hair = "long" if re.search(r"长发|long hair",words,re.I) else (
        "none" if re.search(r"光头|无发|bald",words,re.I) else "short")
    build = "slim" if re.search(r"纤细|纤瘦|苗条|slim",words,re.I) else (
        "broad" if re.search(r"魁梧|壮硕|宽肩|broad",words,re.I) else "regular")
    palette = dict(COLORS)
    for col, item in re.findall(r"([红蓝绿紫黑白黄青])色?(外套|大衣|风衣|衣|围巾|发)",words):
        palette[{"围巾":"accent","发":"hair_color"}.get(item,"primary")] = NAMES[col]
    profile = {}
    for key, (low, high) in RANGES.items():
        ratio = getattr(a,key+"_ratio")
        if ratio is not None:
            if not low <= ratio <= high:
                raise ValueError(f"{key} ratio must be within {low}–{high}")
            profile[key]=ratio
    flow.update(brief=brief, spec=dict(height=a.height, segments=a.segments, hair=a.hair or hair,
                build=a.build or build, profile=profile,
                **{k:_color(getattr(a,k) or v) for k,v in palette.items()}))
    if "face_fit" in flow:
        flow["spec"]["face"]=flow["face_fit"]["applied"]
    return flow


def steps(job):
    reference = {"create":"从设定提取轮廓、比例、色板和待定细节",
                 "reference":"对齐正侧背，测量截面并检查冲突、衣物和遮挡",
                 "edit":"检查原件、选择范围和必须保留的属性"}[job["workflow"]["route"]]
    return [{"role":"lw-"+role,"task":task} for role,task in (
        ("planner","确认目标、分件、面型、预算、减面权限与交付条件"),
        ("reference",reference),
        ("modeler","只读核查网格" if job["mode"]=="audit" else "按已确认的分件和范围建形或修改"),
        ("tech-art","检查回读、面数、三角形开销、材质、UV 和绑定"),
        ("critic","独立对照原件、视图和要求，标明失败项及待补证据"))]


def prepare(task, folder):
    flow=task["workflow"]
    if flow["route"]!="reference":
        return task,None
    try:
        from .turnaround import analyze
    except ImportError as exc:
        raise ValueError("Install Pillow >= 9.1 in the controller Python for reference modeling") from exc
    try:
        measure=analyze(flow["images"],folder)
    except ValueError as exc:
        raise convergence.EvidenceError(str(exc)) from exc
    task=deepcopy(task)
    spec=task["workflow"]["spec"]
    learned=task["correction"]["profile"]
    measure["explicit"]=spec["profile"]
    # An explicit ratio remains locked across all later feedback and resumed batches.
    spec["profile"]={**measure["profile"],**learned,**spec["profile"]}
    return task,measure


def finish(task, folder, result, measure):
    flow=task["workflow"]
    summary={"route":flow["route"]}
    evidence=["handoff.json"]
    if "face_fit" in flow:
        summary["face_fit"]=flow["face_fit"]
        if flow["face_fit"]["clipped"]:
            summary["warnings"]=["超出基础脸型可调整范围，已限制幅度并需人工复核："+
                                 "、".join(flow["face_fit"]["clipped"])]
    if measure:
        from .turnaround import compare, analyze
        matched=dict(VIEWS,side=flow["side_view"])
        renders={k:str(folder/f"output_{v}.png") for k,v in matched.items()}
        try:
            check=compare(flow["images"],renders,folder)
        except ValueError as exc:
            raise convergence.EvidenceError(str(exc)) from exc
        if "ortho_id" in flow:
            summary["ortho_id"]=flow["ortho_id"]
            check["warnings"].extend(flow["ortho_notes"])
            check["warnings"].append("轮廓指标只对照标准化参考。还原度需另对照原始材料，标明补全和遮挡区域。")
        try:
            visible=analyze(renders,folder,rendered=True)
            observed=visible["profile"]
            measure["rendered_warnings"]=visible["warnings"]
        except ValueError as exc:
            observed={}
            check["warnings"].append("候选截面不足，无法自动校正比例。"+str(exc))
        measure["rendered_profile"]=observed
        summary["correction"]=task["correction"]
        summary["fit"]=convergence.assess(measure,check,observed,flow["thresholds"])
        check["warnings"].extend(summary.get("warnings",[]))
        for report in (measure,check):
            report["images"]=[Path(path).name for path in report["images"]]
            result["views"].extend(report["images"])
        dump(folder/"reference.json",dict(measurements=measure,comparison=check,fit=summary["fit"],
                                          correction=task["correction"]))
        evidence.append("reference.json")
        summary.update(confidence=measure["confidence"],profile=flow["spec"]["profile"],
                       mean_iou=check["mean_iou"],mean_outline_error=check["mean_outline_error"],
                       warnings=measure["warnings"]+check["warnings"])
    result["notes"].extend(summary.get("warnings",[]))
    if "spec" in flow:
        result["notes"].append("参数化静态角色初稿。需复核设定、衣发、面部及遮挡区域，未验证绑定和动作。")
    result.update(workflow=summary,evidence=evidence)
    dump(folder/"handoff.json",dict(request=flow,source=task["input"],target=task["target"],
         local_review=convergence.local_review(summary["fit"]) if measure else [],
         focus=task["focus"],objects=task["objects"],mode=task["mode"],steps=steps(task),
         policy=result.get("mesh_policy"),authoring=result.get("authoring"),verification=summary,
         totals=result["after"]["totals"],views=result["views"],artifacts=result["artifacts"],
         blockers=result["failures"],notes=result["notes"],
         review="Independent inspection required. Read progress for the current review_id and sha256."))
    dump(folder/"candidate.json",result)
    return result
