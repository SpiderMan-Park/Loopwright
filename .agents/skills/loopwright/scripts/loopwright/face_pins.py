# SPDX-License-Identifier: MIT
"""Paired, level orthographic head measurements. Input pixels are local to each image."""
import math

FRONT = {"crown","chin","eye_l","eye_r","lip_l","lip_r","nose"}
SIDE = {"crown","chin","eye","bridge","nose","lip"}
FRONT_GROUPS = (
    *({f"eye_{part}_{side}" for part in ("inner","outer","upper","lower")} for side in "lr"),
    *({f"brow_{part}_{side}" for part in ("inner","arch","outer")} for side in "lr"),
    {"ala_l","ala_r"}, {"lip_upper","lip_center","lip_lower"}, {"jaw_l","jaw_r"},
    {"temple_l","temple_r"}, {"cheek_l","cheek_r"},
)
SIDE_GROUPS = ({"subnasale","chin_front"}, {"ear_top","ear_bottom"})


def _details(f, s, values, limits):
    """Distances in skull heights. Left/right refer to the viewer, not the character."""
    def add(key, value, lo, hi):
        values[key] = value
        limits[key] = (lo, hi)

    def bounded(key):
        lo, hi = limits[key]
        return max(lo,min(hi,values[key]))

    if not (f["eye_l"][0] < f["nose"][0] < f["eye_r"][0] and
            f["lip_l"][0] < f["lip_r"][0]):
        raise ValueError("Mark left and right in image order")
    # The sampled surface can support higher eye and nose lines than the legacy warp.
    # Keep the tip, nasal base and lip in distinct rings even at the clip limits.
    limits["lip"] = .145, .245
    limits["eye"] = max(.355,bounded("lip")+.125), .505
    limits["nose"] = max(.245,bounded("lip")+.075), min(.36,bounded("eye")-.05)
    # Only two fully marked apertures distinguish a common pupil translation from
    # an eye-spacing change. Use the crown-to-chin axis at the front eye level.
    paired = "eye_inner_l" in f and "eye_inner_r" in f
    eye_level = (f["eye_l"][1]+f["eye_r"][1])/2
    midline = f["crown"][0]*eye_level
    shift = (f["eye_l"][0]+f["eye_r"][0])/2-midline if paired else 0.
    for side, direction in (("l",-1),("r",1)):
        suffix = "_" + side
        px, pz = f["eye" + suffix]
        # Remove the full observation here, even when the pupil itself will be clipped.
        socket = px-shift
        if "eye_inner" + suffix in f or "brow_inner" + suffix in f:
            add("eye_offset" + suffix, pz-eye_level, -.018, .018)
        if "eye_inner" + suffix in f:
            upper, lower = (f["eye_"+key+suffix] for key in ("upper","lower"))
            if not upper[1] > pz > lower[1] or max(abs(p[0]-px) for p in (upper,lower)) > .03:
                raise ValueError("Mark upper and lower lids through pupil" + suffix)
            add("eye_upper" + suffix, upper[1]-pz, .009, .055)
            add("eye_lower" + suffix, pz-lower[1], .009, .055)
            for key, sign in (("inner",-1),("outer",1)):
                x, z = f["eye_"+key+suffix]
                span = sign*direction*(x-socket)
                if (sign*direction*(x-px) <= 0 or span <= 0
                        or direction*(x-f["nose"][0]) <= 0 or abs(z-pz) > .055):
                    raise ValueError("Check inner and outer eye corners" + suffix)
                add("eye_"+key+suffix, span, .035, .105)
                add("eye_"+key+"_rise"+suffix, z-pz, -.025, .025)
        if "brow_inner" + suffix in f:
            points = [f["brow_"+key+suffix] for key in ("inner","arch","outer")]
            offsets = [direction*(x-socket) for x,z in points]
            if not (offsets[0] < min(0,offsets[1]) and offsets[2] > max(0,offsets[1])
                    and all(pz < z < 1 and direction*(x-f["nose"][0]) > 0 for x,z in points)):
                raise ValueError("Mark brow from inner end to arch to outer end above eye" + suffix)
            for key, dx, (_,z), bounds in zip(("inner","arch","outer"), offsets, points,
                                              ((-.11,-.035),(-.02,.055),(.07,.135))):
                add("brow_"+key+"_x"+suffix, dx, *bounds)
                lid = bounded("eye_upper"+suffix) if "eye_upper"+suffix in values else .05
                add("brow_"+key+"_rise"+suffix, z-pz, max(.055,lid+.019), .165)
    if paired:
        # A round iris takes up at most .72 of either half-span. Leave clearance
        # at the nearer corner of each eye, including on a narrow head.
        left = min(bounded("eye_outer_l"),bounded("eye_inner_r"))
        right = min(bounded("eye_outer_r"),bounded("eye_inner_l"))
        add("pupil_shift", shift, -min(.025,left*.25), min(.025,right*.25))
    # Leave the measured outer corners and brow ends inside the contour.
    def clearance(key, default):
        reach = max(bounded(key+side) if key+side in values else default for side in "lr")
        return bounded("eye_gap")+2*reach+.025

    for name, width_range in (("ala",(.09,.195)), ("jaw",(.39,.68)),
                              ("cheek",(max(.54,clearance("eye_outer_",.105)),.79)),
                              ("temple",(max(.54,clearance("brow_outer_x_",.119)),.79))):
        if name+"_l" not in f:
            continue
        left, right = f[name+"_l"], f[name+"_r"]
        z = (left[1]+right[1])/2
        if not left[0] < f["nose"][0] < right[0] or abs(left[1]-right[1]) > .035:
            raise ValueError("Check the level and order of " + name + " pins")
        add(name+"_width", right[0]-left[0], *width_range)
        if name == "ala":
            if abs(z-f["nose"][1]) > .07:
                raise ValueError("Place ala pins at the widest points of the nostril wings")
            add("ala_drop", f["nose"][1]-z, -.005, .04)
        elif name == "jaw":
            if not 0 < z < f["eye_l"][1]:
                raise ValueError("Mark jaw angles above chin and below eyes")
            add("jaw_height", z, .145, .275)
        elif name == "cheek":
            if not values.get("jaw_height",0.) < z <= values["eye"]:
                raise ValueError("Mark the cheekbones between jaw and eye line")
            add("cheek_height", z, .305, min(.46,bounded("eye")))
        else:
            if not values["eye"] < z < 1:
                raise ValueError("Mark the temples above the eye line")
            add("temple_height", z, max(.46,bounded("eye")+.04), .68)
    if "lip_center" in f:
        x, z = f["lip_center"]
        upper, lower = f["lip_upper"], f["lip_lower"]
        if not (f["lip_l"][0] < x < f["lip_r"][0] and
                f["nose"][1] > upper[1] > z > lower[1] > 0 and
                max(abs(p[0]-x) for p in (upper,lower)) <= .03):
            raise ValueError("Mark the central upper lip, seam and lower lip in order")
        add("lip_upper", upper[1]-z, .008, .035)
        add("lip_lower", z-lower[1], .01, .045)
        for side in "lr":
            add("lip_rise_"+side, f["lip_"+side][1]-z, -.025, .025)
    if "subnasale" in s:
        bridge, tip = s["bridge"], s["nose"]
        base, chin = s["subnasale"], s["chin_front"]
        if not (1 > bridge[1] > tip[1] > base[1] > s["lip"][1] > chin[1] > 0
                and tip[0] != bridge[0]):
            raise ValueError("Check side bridge, tip, subnasale, lip and chin_front order")
        direction = 1 if tip[0] > bridge[0] else -1
        if direction*(tip[0]-base[0]) <= 0:
            raise ValueError("The nose tip must project beyond the subnasale")
        add("bridge_height", bridge[1], max(.345,bounded("nose")+.03), .5)
        add("base_height", base[1], max(.213,bounded("lip")+.045), min(.315,bounded("nose")-.025))
        add("chin_height", chin[1], .048, .11)
        for key, point, bounds in (("base",base,(-.035,min(.035,bounded("projection")-.012))),
                                   ("lip",s["lip"],(-.055,.035)),
                                   ("chin",chin,(-.095,.01))):
            add(key+"_depth", direction*(point[0]-bridge[0]), *bounds)
    if "ear_top" in s:
        top, bottom = s["ear_top"],s["ear_bottom"]
        bridge, tip = s["bridge"],s["nose"]
        if not (1 > top[1] > s["eye"][1] > bottom[1] > 0 and bridge[0]!=tip[0]):
            raise ValueError("Mark ear_top and ear_bottom on opposite sides of the eye line")
        direction = 1 if tip[0]>bridge[0] else -1
        if min(direction*(bridge[0]-p[0]) for p in (top,bottom)) <= 0:
            raise ValueError("Mark the ear behind the nose bridge in the side view")
        add("ear_center", (top[1]+bottom[1])/2, .31, .45)
        add("ear_height", top[1]-bottom[1], .15, .335)
        add("ear_depth", direction*(bridge[0]-(top[0]+bottom[0])/2), .245, .515)
        add("ear_tilt", direction*(bottom[0]-top[0]), -.065, .105)
        add("ear_bridge_height", bridge[1], .345, .5)


def _estimate_ears(applied):
    """Fallback only for the detailed mesh. Keep estimates out of measured evidence."""
    brows = [applied["brow_inner_rise_"+side]+applied["eye_offset_"+side]
             for side in "lr" if "brow_inner_rise_"+side in applied]
    top = applied["eye"]+(sum(brows)/len(brows) if brows else .095)
    bottom = applied.get("base_height", applied["nose"]-.03)
    return dict(ear_center=round((top+bottom)/2,6),
                ear_height=round(max(.15,min(.335,top-bottom)),6),
                ear_tilt=.025, ear_depth=.39,
                ear_bridge_height=applied.get("bridge_height",applied["eye"]))


def solve(data):
    if not isinstance(data,dict) or set(data)!={"front","side"}:
        raise ValueError("Face pins require front and side views")
    views={}
    for name,keys,groups in (("front",FRONT,FRONT_GROUPS),("side",SIDE,SIDE_GROUPS)):
        pins=data[name]
        if not isinstance(pins,dict) or not keys.issubset(pins):
            raise ValueError(f"{name} pins must include {sorted(keys)}")
        unknown=set(pins)-keys.union(*groups)
        if unknown:
            raise ValueError(f"Unknown {name} pins: {sorted(unknown)}")
        for group in groups:
            if group.intersection(pins) and not group.issubset(pins):
                raise ValueError(f"Incomplete {name} group. Mark all of {sorted(group)}")
        for key,point in pins.items():
            if (not isinstance(point,list) or len(point)!=2 or
                not all(type(x) in (int,float) and math.isfinite(x) and x>=0 for x in point)):
                raise ValueError(f"Invalid {name}/{key} pixel")
        cx,cy=pins["chin"]
        size=cy-pins["crown"][1]
        if size<32:
            raise ValueError("Use a level face crop of at least 32 pixels from skull crown to chin")
        views[name]={key:((x-cx)/size,(cy-y)/size) for key,(x,y) in pins.items()}
    f,s=views["front"],views["side"]
    heights={}
    residuals={}
    for key in ("eye","lip","nose"):
        if key=="nose":
            z=f[key][1]
        else:
            left,right=f[key+"_l"],f[key+"_r"]
            if abs(left[1]-right[1])>.035:
                raise ValueError(f"Level the front crop before marking {key} pins")
            z=f["lip_center"][1] if key=="lip" and "lip_center" in f else (left[1]+right[1])/2
        residuals[key]=round(abs(z-s[key][1]),5)
        if residuals[key]>.055:
            raise ValueError(f"Inconsistent {key} heights across views. Check tilt, pin positions and expression.")
        heights[key]=(z+s[key][1])/2
    if not 0 < heights["lip"] < heights["nose"] < heights["eye"] < 1:
        raise ValueError("Check the order of lip, nose and eye anchors")
    # Keep mild deformations within the supported range of the stylized head.
    values=dict(eye_gap=abs(f["eye_l"][0]-f["eye_r"][0]),
                lip_width=abs(f["lip_l"][0]-f["lip_r"][0]),
                projection=abs(s["nose"][0]-s["bridge"][0]),**heights)
    limits=dict(eye_gap=(.245,.355),lip_width=(.125,.225),projection=(.025,.105),
                eye=(.355,.465),nose=(.245,.325),lip=(.145,.215))
    detailed = set(f)!=FRONT or set(s)!=SIDE
    if detailed:
        _details(f,s,values,limits)
    applied={k:round(max(lo,min(hi,values[k])),6) for k,(lo,hi) in limits.items()}
    clipped=[k for k,(lo,hi) in limits.items() if not lo<=values[k]<=hi]
    report = dict(applied=applied,measured=values,clipped=clipped,height_residuals=residuals)
    if detailed and "ear_top" not in s:
        report["estimated"] = _estimate_ears(applied)
        applied.update(report["estimated"])
    return report
