# SPDX-License-Identifier: MIT
"""A parametric, static, fully clothed traveller in metres. Front is -Y, up is +Z."""
from __future__ import annotations

from math import cos, exp, pi, sin, tanh

import bpy

if __package__:
    from .character_parts import Part, palette
else:
    from character_parts import Part, palette


def _head(part, width, hair):
    # Facial stations from chin to crown in units of character height.
    h = width/.14
    d = .72 + .28*h
    top = .992 if hair!="none" else 1.
    stations = [
        (.818,.008,.014,-.036),(.823,.023,.028,-.026),(.836,.042,.043,-.015),
        (.850,.054,.053,-.009),(.862,.061,.060,-.004),(.873,.065,.064,-.002),
        (.884,.068,.067,-.001),(.895,.069,.069,.000),(.912,.070,.070,.001),
        (.928,.069,.069,.002),(.943,.064,.066,.004),(.958,.057,.059,.005),
        (top-.023,.050,.051,.006),(top-.009,.034,.035,.006),(top-.002,.017,.018,.006),
        (top,.004,.005,.006)]
    # Vary nose projection across continuous skin instead of adding a floating primitive.
    def nose(x,z):
        return .0095*exp(-((z-.867)/.008)**2-(x/.008)**2) + .003*exp(-((z-.881)/.017)**2-(x/.006)**2)

    def contour(i,a,p):
        # More samples along the bridge of the nose than at the back of the skull.
        a -= .59*sin(a)
        z,rx,ry,cy = stations[i]
        x = rx*abs(sin(a))**.86*(1 if sin(a)>=0 else -1)
        y = cy-ry*abs(cos(a))**.86*(1 if cos(a)>=0 else -1)
        return h*x,d*(y-nose(x,z)*max(0.,cos(a))),z

    def front(x,z):
        for a,b in zip(stations,stations[1:]):
            if z <= b[0]:
                t = (z-a[0])/(b[0]-a[0])
                rx,ry,cy = [a[i]*(1-t)+b[i]*t for i in range(1,4)]
                f = max(0,1-(abs(x)/rx)**(2/.86))**.43
                return d*(cy-ry*f-nose(x,z)*f)
        return 0.

    head, face = part("Head"), part("Face")
    head.loft("Skin",[(z,h*rx,d*ry,0,d*y) for z,rx,ry,y in stations],
              n=max(40,head.n*2),power=.86,contour=contour)
    def disk(color,x,z,w,r,lift,slant=0.,roundness=1.):
        rings = []
        # Sample both sides of the convex eye. A single cap spans too far across the
        # curved cheek and can cross the next colour layer after triangulation.
        for scale,off in ((.25,-.00038),(.50,-.00038),(.75,-.00038),(.94,-.00036),
                          (1.,-.00016),(.96,0.),(.75,.00007),(.50,.00011),(.25,.00014)):
            ring = []
            for j in range(20):
                a = 2*pi*j/20
                dx = scale*w*cos(a)
                dz = scale*r*sin(a)*(1-roundness*.37*cos(a)**2)
                u,v = x+dx,z+dz+dx*slant
                ring.append((h*u,front(u,v)-lift-off,v))
            rings.append(ring)
        face.grid(color,rings,[(x*h,front(x,z)-lift+.00045,z),(x*h,front(x,z)-lift-.0002,z)])

    def line(color, data, offset):
        face.stroke(color,[(u*h,front(u,v)-offset,v,t,.7*t) for u,v,t in data],n=8,steps=3)

    for side in (-1,1):
        hside = side*h
        head.gem("Skin",.066*hside,.001,.870,.010*h,.008,.016)
        face.gem("Lip",.070*hside,-.005,.871,.004,.0025,.009)
        face.gem("Trim",.070*hside,-.006,.857,.004,.003,.005)
        x = side*.027
        disk("Ink",x,.889,.0208,.0132,.00085,side*.13)
        disk("Sclera",x,.8878,.0192,.0110,.00145,side*.11)
        x = side*.0252
        disk("Iris",x,.8885,.0090,.0105,.0022,0.,0.)
        disk("Sea",x,.8855,.0072,.0065,.00265,0.,0.)
        disk("Ink",x,.8905,.0058,.0074,.0030,0.,0.)
        disk("Light",x-.0033,.894,.00255,.0025,.0035,0.,0.)
        disk("Light",x+.0036,.884,.00104,.0011,.0034,0.,0.)
        line("Ink",[(side*u,v,t) for u,v,t in
                    ((.006,.886,.00022),(.014,.896,.0013),(.027,.901,.0020),
                     (.041,.899,.0021),(.048,.895,.0015),(.053,.899,.00018))],.0026)
        line("Hair",[(side*u,v,t) for u,v,t in
                     ((.010,.909,.00045),(.020,.913,.0021),(.034,.915,.00155),(.048,.910,.00016))],.00145)
        line("Lip",[(side*.0026,.864,.00017),(side*.0043,.8643,.00054),
                    (side*.0054,.865,.00014)],.00085)
    line("Lip",[(-.014,.851,.0002),(-.008,.849,.00093),(0,.848,.0012),
                (.008,.849,.00093),(.014,.851,.0002)],.0012)
    line("Skin",[(-.006,.844,.00028),(0,.843,.0017),(.006,.844,.00028)],.0007)
    if hair=="none":
        return
    locks = part("Hair")
    rings = []
    for i in range(14):
        ring = []
        for j in range(max(32,locks.n*2)):
            a = 2*pi*j/max(32,locks.n*2)
            limit = 1.39 + 1.31*min(1,max(0,(.84-cos(a))/.96))
            angle = limit*(1-i/13)*.986+.014
            pinch = .74 if i==0 else 1.
            ring.append((h*.080*sin(a)*sin(angle)*pinch,
                         d*(.006-.082*cos(a)*sin(angle)*pinch),.917+.083*cos(angle)))
        rings.append(ring)
    locks.grid("Hair",rings,[(0,.01,.908),(0,.006*d,1.)])
    def lock(path):
        locks.stroke("Hair",[(h*x,d*y,z,h*w,d*r) for x,y,z,w,r in path],n=10,steps=3)

    # Broad overlapping bangs with a swept part, tapered at the cheeks.
    lock([(.022,-.023,.989,.007,.005),(.012,-.057,.967,.026,.012),
          (-.006,-.071,.934,.021,.009),(-.033,-.070,.908,.002,.001)])
    lock([(.027,-.024,.988,.005,.004),(.036,-.051,.962,.018,.011),
          (.049,-.058,.928,.015,.009),(.060,-.049,.890,.001,.0008)])
    lock([(.011,-.035,.980,.007,.005),(-.031,-.055,.956,.022,.010),
          (-.052,-.052,.916,.013,.007),(-.060,-.046,.875,.001,.0009)])
    lock([(.019,-.040,.976,.002,.005),(.013,-.069,.948,.015,.009),
          (.014,-.075,.923,.009,.006),(.004,-.076,.902,.0009,.0007)])
    for side in (-1,1):
        for off in (0,1):
            lock([(side*.046,.005-off*.031,.973,.011,.008),
                  (side*(.071-.007*off),.005-off*.038,.928,.017,.016),
                  (side*(.075-.010*off),.004-off*.040,.870,.011,.012),
                  (side*(.070-.009*off),-.010-off*.028,.815+off*.020,.001,.0009)])
    for i in range(-3,4):
        q=i/3
        end = .792 + .018*abs(q) if hair=="short" else .585+.049*abs(q)+.013*cos(i*4)
        path = [(.037*q,.043-.025*q*q,.976,.012,.006),(.066*q,.071-.044*q*q,.924,.025,.017),
                (.069*q,.066-.034*q*q,.860,.020,.022)]
        if hair=="long":
            path += [(.079*q,.086-.026*q*q,.774,.022,.020),
                     (.086*q+.016,.089-.024*q*q,.687,.018,.013)]
        path += [(.083*q+.008,.075-.047*q*q,end,.001,.001)]
        lock(path)
    for z in (.921,.930):
        locks.stroke("Trim",[(x*h,y*d,z+dz,.0018) for x,y,dz in
                             ((.043,-.068,0),(.052,-.069,.004),(.063,-.060,.009))],steps=2)

def _body(part, shoulder, waist, hip, depth):
    top, hem, mid = shoulder*.46,hip*.61,waist*.50
    d = depth/.14
    base = part("Torso")
    base.loft("Skin",[(.745,.035,.034,0,.005),(.778,.029,.028,0,.002),
                      (.813,.025,.025,0,.002),(.846,.028,.031,0,.003)])
    base.loft("Lining",[(.471,hip*.31,.046*d,0,.002),(.485,hip*.45,.058*d,0,.002),
                        (.525,hip*.45,.064*d,0,.001),(.585,mid,.054*d,0,0)])
    coat = part("Coat")
    rows = [(.433,hem,.082),(.442,hem,.082),(.496,.54*hip,.078),(.53,.50*hip,.072),
            (.577,mid+.005,.059),(.600,mid,.057),(.644,.87*mid+.20*top,.061),
            (.693,.87*top,.071),(.724,.934*top,.069),(.744,top,.061),
            (.756,.98*top,.053),(.770,.71*top,.040),(.780,.042,.036)]
    def drape(i,a,p):
        fade = max(0,1-i/4)
        wave = .026*cos(10*a)*fade
        return p[0]*(1+wave),p[1]*(1+wave),p[2]+fade*(.021*cos(a)+.020*abs(sin(a)))
    coat.loft("Coat",[(z,x,y*d,0,0) for z,x,y in rows],max(28,coat.n),.93,drape)
    detail = part("Details")
    detail.loft("Trim",[(z,hem+.001,.083*d,0,0) for z in (.437,.441)],max(28,coat.n),.93,
                lambda i,a,p: drape(0,a,p))
    # Central placket, double rows of studs, belt and enamel clasp.
    for sign in (-1,1):
        detail.stroke("Lining",[(sign*.012,-d*r-.001,z,.0021,.0018)
                                for z,x,r in rows[4:-2]])
        for z,r in ((.630,.060),(.677,.068),(.717,.0705)):
            detail.gem("Trim",sign*.022,-r*d,z,.0032,.0027,.0032,8)
    belt_width = max(mid+.018, .23*hip+.57*mid+.008)
    detail.loft("Boot",[(.557,belt_width,.069*d,0,0),(.565,belt_width-.003,.067*d,0,0),
                        (.588,mid+.009,.063*d,0,0)],max(28,coat.n),.89)
    detail.loft("Trim",[(.558,belt_width+.001,.070*d,0,0),(.562,belt_width,.069*d,0,0)],max(28,coat.n),.89)
    detail.loft("Trim",[(.560,.019,.006,0,-.068*d),(.586,.019,.006,0,-.066*d)],12,.42)
    detail.loft("Lining",[(.565,.014,.005,0,-.071*d),(.581,.014,.005,0,-.069*d)],12,.42)
    detail.gem("Trim",0,-.075*d,.573,.005,.002,.005,8)
    # Folded scarf and a short tail across one shoulder.
    detail.loft("Scarf",[(.741,.045,.043*d,0,-.005),(.755,.066,.054*d,0,-.004),
                         (.775,.058,.049*d,0,-.004),(.792,.050,.043*d,0,-.003),
                         (.796,.041,.037*d,0,-.003)],max(20,detail.n),1.,
                lambda i,a,p: (p[0],p[1],p[2]-.013*cos(a)+.007*sin(a)))
    detail.stroke("Scarf",[(.027,-.038*d,.770,.014,.010),(.039,-.063*d,.743,.017,.010),
                           (.051,-.066*d,.694,.013,.006),(.066,-.054*d,.669,.003,.003)],steps=3)
    detail.gem("Trim",.035,-.072*d,.749,.012,.006,.012)
    detail.gem("Sea",.035,-.078*d,.749,.0075,.003,.0075)
    # Envelope pouch mounted on the opposite hip.
    detail.loft("Boot",[(z,.027,.015,-mid*.87,y*d) for z,y in
                        ((.505,-.054),(.510,-.057),(.556,-.055),(.565,-.053))],12,.46)
    detail.loft("Lining",[(.537,.028,.018,-mid*.87,-.056*d),(.559,.028,.018,-mid*.87,-.054*d)],12,.5)
    detail.gem("Trim",-mid*.87,-.075*d,.543,.004,.002,.004,8)


def _limbs(part, s, shoulder, hip):
    side = ".L" if s==1 else ".R"
    k = max(.78,min(1.24,shoulder/.222))
    arm, hand = part("Arm"+side),part("Hand"+side)
    def sleeve(mat, rows):
        arm.stroke(mat,[(s*(shoulder*.42+x*k),y,z,w*k,r*k) for x,y,z,w,r in rows],n=arm.n)
    sleeve("Coat",[(.000,0,.748,.024,.028),(.012,0,.736,.035,.039),
                   (.028,0,.699,.033,.037),(.045,.002,.666,.028,.031),
                   (.061,.005,.632,.025,.027),(.069,.004,.618,.026,.027),
                   (.079,-.001,.597,.029,.030),(.088,-.006,.578,.028,.029),
                   (.098,-.014,.549,.020,.022),(.106,-.018,.534,.017,.018)])
    sleeve("Lining",[(.000,0,.760,.011,.017),(.006,0,.755,.026,.030),(.009,0,.746,.036,.038),
                     (.017,0,.731,.039,.041),(.029,0,.703,.035,.039)])
    sleeve("Trim",[(.027,0,.707,.0358,.0396),(.029,0,.702,.0358,.0396)])
    sleeve("Boot",[(.094,-.011,.559,.025,.026),(.104,-.018,.532,.021,.021)])
    sleeve("Trim",[(.095,-.012,.557,.0256,.0265),(.097,-.013,.552,.025,.026)])
    sleeve("Scarf",[(.102,-.017,.537,.022,.022),(.104,-.018,.531,.022,.022)])
    x = shoulder*.42+.105*k
    hand.stroke("Boot",[(s*x,-.019,.540,.014,.016),(s*(x+.006),-.023,.517,.015,.018),
                        (s*(x+.012),-.027,.500,.014,.018),(s*(x+.012),-.028,.492,.010,.015)],n=12)
    for i in range(4):
        y = -.041+i*.00835
        z = (.467,.462,.465,.472)[i]
        w = .0047-i*.00017
        hand.stroke("Boot",[(s*(x+.013),y,.504,w),(s*(x+.016),y,.486,w),
                            (s*(x+.014),y-.003,z+.004,w*.86),(s*(x+.011),y-.004,z,w*.43)],8,2)
    hand.stroke("Boot",[(s*(x+.002),-.033,.518,.007),(s*(x-.002),-.043,.503,.0068),
                        (s*x,-.051,.490,.0055),(s*(x+.003),-.052,.486,.003)],8,2)
    # Shaped legs, high boots with cuffs, contrasting welt and a rounded toe.
    leg, boot = part("Leg"+side),part("Boot"+side)
    x = hip*.25
    def section(obj, mat, rows, power=1.):
        obj.loft(mat,[(z,w*k,r*k,s*(x+off),y) for z,w,r,off,y in rows],power=power)
    section(leg,"Lining",[(.117,.021,.026,.018,.005),(.188,.031,.034,.014,.009),
                          (.225,.031,.035,.011,.007),(.266,.026,.030,.008,-.002),
                          (.286,.029,.033,.007,-.004),(.300,.031,.035,.006,-.003),
                          (.351,.037,.040,.004,.002),(.418,.043,.048,.001,.005),
                          (.463,.046,.053,0,.005),(.508,.046,.054,-.003,.008),
                          (.527,.036,.041,-.004,.008)])
    section(boot,"Boot",[(.035,.026,.035,.020,.000),(.077,.024,.028,.020,.004),
                         (.113,.024,.027,.019,.005),(.167,.033,.035,.015,.009),
                         (.206,.035,.038,.013,.009),(.222,.034,.037,.012,.007)])
    section(boot,"Coat",[(.202,.036,.039,.013,.009),(.229,.036,.039,.011,.006)])
    section(boot,"Trim",[(.221,.037,.040,.012,.007),(.226,.037,.040,.011,.006)])
    section(boot,"Lining",[(.076,.026,.030,.020,.004),(.093,.026,.030,.020,.004)])
    section(boot,"Trim",[(.083,.0265,.031,.020,.004),(.086,.0265,.031,.020,.004)])
    section(boot,"Ink",[(0,.029,.061,.020,-.021),(.004,.032,.064,.020,-.021),
                        (.014,.032,.064,.020,-.021),(.018,.031,.063,.020,-.021)],.72)
    section(boot,"Boot",[(.014,.031,.063,.020,-.021),(.028,.031,.060,.020,-.020),
                         (.040,.029,.056,.020,-.018),(.050,.027,.043,.020,-.009),
                         (.066,.024,.033,.020,-.002),(.080,.022,.026,.020,.003)],.76)
    section(boot,"Trim",[(.015,.032,.064,.020,-.021),(.018,.032,.064,.020,-.021)],.72)


def _fit_face(parts, pins, width):
    """One smooth displacement field shared by skin, mouth, brows, eye shells and hairline."""
    # All observations are expressed relative to the visible skull height.
    def move(point):
        x,y,z=point
        if y>=0 or z<.818 or z>.955:
            return point
        eye=exp(-((z-.889)/.018)**2)
        mouth=exp(-((z-.849)/.011)**2)
        nose=exp(-((z-.867)/.010)**2-(x/.013)**2)
        center=exp(-(abs(x)/(.4*width))**6)*min(1.,-y/.044)
        # A smooth shift of both eyes avoids shrinking the iris and pupil.
        dx=(pins["eye_gap"]*.18-.0504*width/.14)*.5*tanh(x/.009)*eye
        dx+=(pins["lip_width"]*.18-.028*width/.14)*.5*tanh(x/.011)*mouth
        dz=((.818+.18*pins["eye"]-.889)*eye+(.818+.18*pins["lip"]-.849)*mouth
            +(.818+.18*pins["nose"]-.867)*nose)
        dy=-(pins["projection"]*.18-.0095)*nose
        return (x+center*dx,y+center*dy,z+center*dz)
    for p in parts:
        p.vertices=[move(v) for v in p.vertices]


def build(spec: dict) -> dict:
    """Build the named parts in the caller's empty scene. No files, armature or modifiers."""
    height = spec["height"]
    n = max(8,min(48,2*((int(spec["segments"])+1)//2)))
    dimensions = {
        "slim":(.204,.128,.182,.137,.129),
        "regular":(.222,.143,.198,.140,.140),
        "broad":(.251,.167,.211,.144,.153)
    }
    names = ("shoulder","waist","hip","head","depth")
    ratios = dict(zip(names,dimensions[spec["build"]]))
    ratios.update({k:v for k,v in (spec.get("profile") or {}).items() if k in names})
    mats, parts = palette(spec), []
    def part(name):
        p = Part("LW_"+name,height,n,mats)
        parts.append(p)
        return p
    _head(part,ratios["head"],spec["hair"])
    if spec.get("face"):
        _fit_face(parts,spec["face"],ratios["head"])
    _body(part,ratios["shoulder"],ratios["waist"],ratios["hip"],ratios["depth"])
    for side in (-1,1):
        _limbs(part,side,ratios["shoulder"],ratios["hip"])
    objects = [p.finish() for p in parts]
    bpy.context.view_layer.update()
    return dict(design="Wayfinder", spec=spec, proportions=ratios, segments=n,
                objects=[o.name for o in objects], vertices=sum(len(o.data.vertices) for o in objects),
                faces=sum(len(o.data.polygons) for o in objects), topology="quads",
                materials=sorted({mat.name for obj in objects for mat in obj.data.materials}),
                uv="UVMap", rigged=False, orientation="Z up, -Y forward",
                notes=["独立可编辑分件，闭合截面组成。面部、发束与服装细节为独立壳体，允许局部嵌合。",
                       "按输入比例调整主要截面。外套、头发与姿态会影响外轮廓。",
                       "含基础材质和分件 UV，未绑定骨架、未制作表情、未验证动作与引擎兼容性。"])
