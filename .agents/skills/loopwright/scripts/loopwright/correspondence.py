# SPDX-License-Identifier: MIT
"""Projection residuals in calibrated orthographic frames. NumPy is optional outside refine."""
from __future__ import annotations
import numpy as np
from . import face_features

# Internal eye and lip contours vary with expression. Score all six regions separately.
GROUPS = {
    "brows":[70,63,105,66,107,55,65,52,53,46,300,293,334,296,336,285,295,282,283,276],
    "eyes":[7,163,144,145,153,154,155,173,157,158,159,160,161,246,249,390,373,374,380,381,382,398,384,385,386,387,388,466],
    "nose":[168,6,197,195,5,4,1,19,94,2,64,294,98,327,45,275,129,358],
    "cheeks":[50,101,117,205,280,330,346,425,123,352,147,376],
    "jaw":[58,172,136,150,149,176,148,152,377,400,378,379,365,397,288],
    "mouth":[61,291,0,13,14,17,185,40,39,37,267,269,270,409,321,405,314,84,181,91],
}
def face_detector(model):
    """No network. Model selection and installation remain under the operator's control."""
    import sys
    from .config import resource
    libs=resource("LOOPWRIGHT_FACE_LIBS")
    if libs:
        if not libs.is_dir():raise ValueError("Check LOOPWRIGHT_FACE_LIBS in the project .env file")
        if str(libs) not in sys.path:sys.path.append(str(libs))
    try:
        from mediapipe.tasks.python import BaseOptions, vision
    except ImportError as exc:
        raise ValueError("Automatic face measurements require the optional mediapipe package.") from exc
    return vision.FaceLandmarker.create_from_options(vision.FaceLandmarkerOptions(
        base_options=BaseOptions(model_asset_buffer=model.read_bytes()),num_faces=2,
        min_face_detection_confidence=.28,min_face_presence_confidence=.35,min_tracking_confidence=.4))
def landmarks(detector,path,crop=None,exposure=1,*,with_depth=False,with_iris=False):
    from PIL import Image
    import mediapipe as mp
    with Image.open(path) as src:
        src.load()
        x,y,w,h=(crop or [0,0,*src.size])
        if (not all(type(v) is int for v in (x,y,w,h)) or min(x,y)<0 or min(w,h)<32 or
                x+w>src.width or y+h>src.height):
            raise ValueError(f"Invalid face region [x,y,w,h] in {path.name}")
        im=np.array(src.crop((x,y,x+w,y+h)).convert("RGB"),np.uint8)
    if exposure!=1:
        im=np.clip(np.rint(im.astype(float)*exposure),0,255).astype(np.uint8)
    result=detector.detect(mp.Image(image_format=mp.ImageFormat.SRGB,data=im))
    # Low-light detail (for example a mouth) can trigger a second nested detection.
    # Only discard it when its entire box lies inside the selected face and it is <1/2 as wide.
    found=result.face_landmarks
    if len(found)>1:
        def box(face):
            t=np.array([[k.x,k.y] for k in face[:468]])
            return t.min(axis=0),t.max(axis=0)
        def size(face):
            low,high=box(face)
            return high[0]-low[0]
        largest=max(found,key=size)
        lo,hi=box(largest)
        if all(f is largest or (size(f)<.5*size(largest) and np.all(box(f)[0]>=lo) and np.all(box(f)[1]<=hi)) for f in found):
            found=[largest]
    if len(found)!=1 or len(found[0])<468:
        raise ValueError("Require one unambiguous face, check framing and subject: "+str(path))
    if with_iris:
        if with_depth or len(found[0])<478:
            raise ValueError("Iris inspection requires 478 two-dimensional landmarks")
        return np.array([(p.x*w+x,p.y*h+y) for p in found[0][:478]],float)
    if with_depth:
        # Relative image-scale depth is only an initialization for the shared guide.
        return np.array([(p.x*w+x,p.y*h+y,p.z*w) for p in found[0][:468]],float)
    return np.array([(p.x*w+x,p.y*h+y) for p in found[0][:468]],float)

def observe(view,cam,target,seen):
    """No best-fit between render and source. Camera, optical centre and scale stay fixed."""
    expected=(np.asarray(target,dtype=float)-np.asarray(view["centre"]))/view["pixels_per_m"]
    scale=cam["span"]/cam["size"]
    observed=(np.asarray(seen,dtype=float)-cam["size"]*.5)*scale
    if expected.shape!=observed.shape or not np.isfinite([observed,expected]).all():
        raise ValueError("Invalid or missing paired observations")
    residual=expected-observed
    groups=GROUPS if "pins" not in view else {}
    if "pins" in view:
        for i,p in enumerate(view["pins"]):
            groups.setdefault(p["group"],[]).append(i)
    error=1000*np.linalg.norm(residual,axis=1)
    records={}
    for region,indices in groups.items():
        d=error[indices]
        records[region]=dict(count=len(d),mean_mm=round(float(d.mean()),6),
            p90_mm=round(float(np.quantile(d,.9)),6),
            delta_mm=(residual[indices].mean(axis=0)*1e3).round(5).tolist())
    score=float(np.mean([item["mean_mm"] for item in records.values()]))
    result={"mean_mm":round(score,6),"groups":records}
    if "pins" not in view:
        result["features"]=face_features.measure(residual)
    return result,residual,observed

def _regions(view):
    if "pins" not in view:return face_features.CONTROLS
    groups={}
    for i,pin in enumerate(view["pins"]):
        groups.setdefault(pin["group"],[]).append(i)
    return groups

def local_regions(samples):
    """Order the current best's regions by weighted fit error, never by check views."""
    train=[s for s in samples if s["role"]=="fit"]
    groups=_regions(train[0])
    errors=np.linalg.norm(np.asarray([s["residual"] for s in train]),axis=2)
    priorities={}
    for group,indices in groups.items():
        weights=np.array([s.get("weights",{}).get(group,1.) for s in train])
        priority=float(np.mean(errors[:,indices]*weights[:,None]))
        if priority>0:priorities[group]=priority
    return sorted(priorities,key=priorities.get,reverse=True)

def proposal(samples,method,step,blur,symmetry):
    """Backproject *training* residuals only. Hold-out points cannot affect the field."""
    train=[s for s in samples if s['role']=="fit"]
    if len(train)<2:
        raise ValueError("At least two fitting directions are needed")
    a=np.array([s['camera']['axes'] for s in train],float)
    if np.linalg.svd(a.reshape(-1,3),compute_uv=False)[-1]<.14:
        raise ValueError("Fitting views have insufficient angular separation")
    o=np.array([s['camera']['location'] for s in train],float)
    observed=np.array([s['observed'] for s in train],float)
    offsets=np.asarray([s["residual"] for s in train])
    names=[s.get("weights",{}) for s in train]
    axis=(a@o[:,:,None])[:,:,0]
    projected=observed+axis[:,None,:]
    region_index=_regions(train[0])
    ids=np.concatenate(list(region_index.values()))
    w=np.ones((len(train),observed.shape[1]))
    for group,indices in region_index.items():
        for row,values in enumerate(names):w[row,indices]=values.get(group,1.)
    ids=np.unique(ids)
    if "pins" not in train[0]:
        from .face_fit import solve,detail
        pts,shift=solve(train,a,observed,projected,offsets,w,step)
        if method in ("contour","shape") or method.startswith(("contour:","opening:")):
            return detail(pts,shift,method,step,blur,symmetry)
    else:
        # Manual binding triangulates the same vertex in every fit camera.
        pts=np.linalg.lstsq(a.reshape(-1,3),projected.transpose(0,2,1).reshape(-1,observed.shape[1]),rcond=None)[0].T
        w/=np.maximum(1,np.linalg.norm(offsets,axis=2)/max(step*1.5,.0006))
        mat=np.einsum("ij,ika,ikb->jab",w,a,a)
        rhs=np.einsum("ij,ika,ijk->ja",w,a,offsets)
        shift=np.linalg.solve(mat+np.eye(3)*.38,rhs[...,None])[:,:,0]
    if method=="local" or method.startswith("local:"):
        region=method.partition(":")[2] if method!="local" else next(iter(local_regions(train)),None)
        if region not in region_index:raise ValueError("Unknown or empty local fit region")
        ids=np.array(region_index[region])
        method="local"
    centres=pts[ids]
    gain={"broad":.79,"damped":.38,"local":.54,"fine":.195}[method]
    shift=shift[ids]*gain
    shift/=np.maximum(1,np.linalg.norm(shift,axis=1,keepdims=True)/step)
    if symmetry:
        centres=np.vstack([centres,centres*[-1,1,1]])
        shift=np.vstack([shift,shift*[-1,1,1]])
    return dict(points=centres.tolist(),offsets=shift.tolist(),radius=blur*dict(broad=1.,damped=.85,local=.63,fine=.54)[method])

def score(views,role):
    rows=[(name,v) for name,v in views.items() if v["role"]==role]
    if not rows:return None
    worst=max(((s["mean_mm"],name,k) for name,v in rows for k,s in v["groups"].items()))
    result=dict(mean_mm=round(float(np.mean([v["mean_mm"] for _,v in rows])),6),
                max_region_mm=worst[0],worst_view=worst[1],worst_region=worst[2])
    if "features" in rows[0][1]:
        result["features"]=face_features.summarize(rows)
    return result


def ranking(score):
    loss=score["mean_mm"]+.12*score["max_region_mm"]
    if "features" in score:
        features=score["features"]
        loss+=features["mean_mm"]
        if "primary" in features:
            main=features["primary"]
            loss+=.5*(main["mean_mm"]+main["features_mm"])
    return loss


def within(score,target,regional):
    if not score or score["mean_mm"]>target or score["max_region_mm"]>regional:
        return False
    if "features" not in score:
        return True
    features=score["features"]
    main=features.get("primary")
    if main and max(main["mean_mm"],main["features_mm"])>target:
        return False
    return features["mean_mm"]<=target and max(features["max_region_mm"],features["max_vector_mm"])<=regional


def source_consistency(views, observed, references, threshold):
    """Compare *source* marks before blaming the sculpt. No fitting or score change.

    In two calibrated orthographic views the planes share a unit tangent u.
    Any one fixed 3D vertex has the same coordinate along u in both views.
    The two projected distances must sum to at least the absolute disagreement
    of those coordinates. Half the regional mean is a lower bound on the
    worse regional mean, if the landmarks really describe the same vertices.
    Jaw silhouettes and expression-dependent detections may slide between views.
    """
    import itertools
    records={}
    for view in views:
        if view["role"]!="fit":
            continue
        name=view["camera"]
        cam=observed[name]
        axes=np.asarray(cam["axes"],float)
        target=(np.asarray(references[name],float)-view["centre"])/view["pixels_per_m"]
        records[name]=(axes,target@axes+cam["location"])
    if "pins" in views[0]:
        groups={}
        for j,p in enumerate(views[0]["pins"]):
            groups.setdefault(p['group'],[]).append(j)
    else:
        groups=GROUPS
    result={};vectors={}
    for first,second in itertools.combinations(records,2):
        a,ta=records[first]
        b,tb=records[second]
        axis=np.cross(np.cross(*a),np.cross(*b))
        length=np.linalg.norm(axis)
        dirs=(axis/length,) if length>1e-6 else tuple(a)
        for direction in dirs:
            difference=500*((ta-tb)@direction)
            gaps=np.abs(difference)
            if "pins" not in views[0]:
                # The same shared axis also bounds errors of oriented segments.
                # Subtract signed endpoint disagreements before taking magnitude.
                for name,(i,j) in face_features.LENGTHS.items():
                    bound=round(float(abs(difference[i]-difference[j])),5)
                    if name not in vectors or vectors[name]["pair_bound_mm"]<bound:
                        vectors[name]=dict(pair_bound_mm=bound,views=[first,second],
                                           over_region_target=bound>threshold)
            for name,ids in groups.items():
                bound=round(float(gaps[ids].mean()),5)
                if name not in result or result[name]["pair_bound_mm"]<bound:
                    result[name]=dict(pair_bound_mm=bound,views=[first,second],
                                      over_region_target=bound>threshold)
    report=dict(scope="fit",assumption="Same fixed 3D points and calibrated orthographic cameras",
                regions=result,conflicts=[k for k,t in result.items() if t["over_region_target"]],
                caution="Review pose, occlusion and drifting contours. Never use this to lower the target.")
    if vectors:
        report.update(vectors=vectors,vector_conflicts=[k for k,t in vectors.items() if t["over_region_target"]])
    return report
