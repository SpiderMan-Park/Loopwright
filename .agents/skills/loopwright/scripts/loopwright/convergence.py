# SPDX-License-Identifier: MIT
"""Iterate visible proportions without equating a silhouette match with identity."""
from pathlib import Path
from .store import digest, read

RANGES = {"head": (.055,.22), "shoulder": (.13,.39), "waist": (.07,.32),
          "hip": (.09,.35), "depth": (.05,.28)}
VIEWS = ("front","side","back")
DEFAULTS = {"min_iou":.995,"max_outline_error":.002}


class EvidenceError(ValueError):
    """An input or output view cannot support reliable measurements."""


def assess(measure, comparison, observed, thresholds):
    """Combine worst and average losses for ranking, but require each view to pass."""
    views={}
    for name in VIEWS:
        row=comparison["views"][name]
        iou,outline=row["iou"],row["outline_error"]
        if not (0<=iou<=1 and 0<=outline<=2):
            raise ValueError("Invalid metrics for "+name)
        regions={k:v for k,v in row.get("region_iou",{}).items() if v is not None}
        views[name]=dict(iou=iou,outline_error=outline,region_iou=regions,
                         passed=iou>=thresholds["min_iou"] and outline<=thresholds["max_outline_error"],
                         loss=round(1-iou+4*outline,7))
    losses=[v["loss"] for v in views.values()]
    failed=[k for k,v in views.items() if not v["passed"]]
    worst=max(failed or VIEWS,key=lambda k:views[k]["loss"])
    regions=views[worst]["region_iou"]
    residual={k:round(goal-observed[k],6) for k,goal in measure["profile"].items() if k in observed}
    return dict(targets=thresholds,views=views,loss=round((max(losses)+sum(losses)/len(losses))/2,7),
                unmet_views=failed,target_met=not failed,worst_view=worst,
                worst_region=min(regions,key=regions.get) if regions else "unknown",
                residual=residual,observed=observed,missing=[k for k in RANGES if k not in residual],
                locked=sorted(measure["explicit"]),low_confidence=measure["confidence"]=="low")


def rank(c):
    fit=c["fit"]
    return (not c["failures"],fit["target_met"],-fit["loss"],c["silhouette"],c["score"])


def _proposal(best,candidates):
    """Try measured, novel steps only. Limit each step to a quarter of current size."""
    profile,fit=best["profile"],best["fit"]
    errors=fit["residual"]
    # Registration grid height is 512 px. Smaller differences are unresolved.
    keys=sorted((k for k in errors if k not in fit["locked"] and abs(errors[k])>=.00195),
                key=lambda k:-abs(errors[k]))
    if not keys:
        return None
    tried=[c["profile"] for c in candidates]
    def step(strategy,section,gain):
        result=dict(profile)
        for k in section:
            p=profile[k]
            delta=errors[k]*gain
            if strategy=="proportional":
                delta*=p/fit["observed"][k]
            lo,hi=RANGES[k]
            result[k]=round(min(hi,p*1.25,max(lo,p*.75,p+delta)),5)
        if any(max(abs(prev.get(k,v)-v) for k,v in result.items())<.00095 for prev in tried):
            return None
        return dict(strategy=strategy,base=best["folder"],profile=result)
    # On regression, try a damped correction, then isolate each measurable section.
    proposal=step("proportional",keys,1.) or step("damped",keys,.5)
    if proposal:
        return proposal
    for gain in (1.,.5):
        for key in keys:
            proposal=step(f"local-{key}-{gain:g}",[key],gain)
            if proposal:
                return proposal
    return None


def decide(candidates):
    if not candidates:
        return "running",dict(strategy="measure",base=None,profile={})
    best=max(candidates,key=rank)
    fit=best["fit"]
    if best["failures"]:
        return "technical_failed",None
    if fit["target_met"]:
        return "silhouette_matched",None
    plan=_proposal(best,candidates)
    if plan:
        return "running",plan
    if not fit["residual"]:
        return "insufficient_evidence",None
    return "stalled",None


def local_review(fit):
    """Hand the modeler specific gaps rather than another attempt at the same measurements."""
    tasks=[]
    for name in fit["unmet_views"]:
        view=fit["views"][name]
        regions=view["region_iou"]
        worst=min(regions,key=regions.get) if regions else "unknown"
        task={"head":"核对颅顶、发束、颌线与领口，另用原图复核眼鼻唇。",
              "torso":"核对肩线、袖口、手臂姿态和衣物外轮廓。",
              "lower":"核对下摆、垂布、腿部姿态和鞋靴。"}.get(worst,"人工核对正侧背参考。")
        tasks.append(dict(view=name,region=worst,region_iou=regions.get(worst),
                          iou_gap=round(max(0,fit["targets"]["min_iou"]-view["iou"]),7),
                          outline_excess=round(max(0,view["outline_error"]-fit["targets"]["max_outline_error"]),7),
                          action=task))
    return tasks


def summary(state,best,report):
    """Report projection, technical checks and actual review separately."""
    reason=state.get("stop_reason","running")
    next_trial=state.get("next_trial")
    fit=best["fit"] if best else {}
    met=fit.get("target_met",False)
    if best and state.get("best_folder")!=best["folder"]:
        reason="candidate_changed"
        next_trial=None
    if reason!="batch_budget":
        next_trial=None
    if not best:
        reason=reason if reason in ("insufficient_evidence","worker_failed") else "no_valid_candidate"
        next_trial=None
    technical=bool(best and not report["failures"])
    review=report.get("review",{})
    verdict=("passed" if review.get("passed") else "rejected") if review else "pending"
    if met and verdict=="rejected" and technical:
        reason="review_rejected"
    focus=fit.get("worst_view","")+"/"+fit.get("worst_region","")
    actions={
        "batch_budget":"本批预算已用完。原参数和目录加 --retry --attempts N 继续。",
        "stalled":f"截面调整已无可验证的改善。交给建模师对照原图局部重建 {focus}，换造型方法后重新对照三视图。",
        "insufficient_evidence":"截面证据不足。核对遮挡、视角和姿态，查同版资料或向用户索取原图，补证后重新建形。",
        "technical_failed":"先修复网格硬约束失败项，保持原预算和保护项。",
        "review_rejected":"按独立复核中的原图差距返修局部结构和材质后重新复核。",
        "silhouette_matched":("已登记原图复核。" if verdict=="passed" else
                              "轮廓达标。交给独立复核者核对原图、衣发、面部、材质和遮挡。")}
    return dict(reason=reason,technical_passed=technical,silhouette_met=met,review=verdict,
                local_review=local_review(fit) if fit else [],
                low_confidence=fit.get("low_confidence",True),unmeasured=fit.get("missing",list(RANGES)),
                unmatched=fit.get("unmet_views",list(VIEWS)),views=fit.get("views",{}),
                targets=state["job"]["workflow"]["thresholds"],best_folder=best["folder"] if best else None,
                rounds=len(state["candidates"]),batch=state["batch"],batch_attempts=state["attempt"],
                batch_budget=state["job"]["attempts"],next_trial=next_trial,
                next_action=actions.get(reason,"检查输入、上轮异常与证据文件。恢复有效数据后再接续。"),
                scope="轮廓仅与输入三视图比较。原始参考还原与身份相似度均需独立复核。")


def check_review(flow,result,verdict):
    """Tie an affirmative verdict to the named original references."""
    if (result["convergence"]["reason"] not in ("silhouette_matched","review_rejected") or
            not result["convergence"]["silhouette_met"]):
        raise ValueError("Cannot accept before all three silhouette targets are met")
    evidence=verdict.get("original_evidence")
    if (verdict.get("independent") is not True or not isinstance(evidence,list) or not evidence
            or not all(isinstance(s,str) and s.strip() for s in evidence)):
        raise ValueError("Provide independent=true and original_evidence listing reviewed sources")
    if flow.get("ortho_dir"):
        sources=read(Path(flow["ortho_dir"])/"ortho.json")["sources"]
    else:
        sources={name:digest(Path(name)) for name in flow["images"].values()}
    matched=set()
    for item in evidence:
        hits=[]
        for name,sha in sources.items():
            filename=Path(name).name
            n=filename.split("_")[0]
            if item in (name,filename,sha) or (n.isdecimal() and item.lstrip("#")==n):
                hits.append(name)
        if len(hits)!=1:
            raise ValueError("Missing or ambiguous original evidence: "+item)
        matched.add(hits[0])
    if not flow.get("ortho_dir") and len(matched)!=3:
        raise ValueError("Review all three original views and list each in original_evidence")
