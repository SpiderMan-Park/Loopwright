# SPDX-License-Identifier: MIT
"""Paired, level orthographic head measurements. Input pixels are local to each image."""
import math

FRONT = {"crown","chin","eye_l","eye_r","lip_l","lip_r","nose"}
SIDE = {"crown","chin","eye","bridge","nose","lip"}


def solve(data):
    if set(data)!={"front","side"}:
        raise ValueError("Face pins require front and side views")
    views={}
    for name,keys in (("front",FRONT),("side",SIDE)):
        pins=data[name]
        if not isinstance(pins,dict) or set(pins)!=keys:
            raise ValueError(f"{name} pins must be exactly {sorted(keys)}")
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
            z=(left[1]+right[1])/2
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
    applied={k:round(max(lo,min(hi,values[k])),6) for k,(lo,hi) in limits.items()}
    clipped=[k for k,(lo,hi) in limits.items() if not lo<=values[k]<=hi]
    return dict(applied=applied,measured=values,clipped=clipped,height_residuals=residuals)
