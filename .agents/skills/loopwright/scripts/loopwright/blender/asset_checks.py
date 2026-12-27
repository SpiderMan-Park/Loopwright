# SPDX-License-Identifier: MIT
"""Portable game asset budgets and topology invariants. Blender worker only."""
import hashlib
import struct

import numpy as np


def buf(items, field, width=1, kind="i"):
    data = np.empty(len(items)*width,dtype=np.float32 if kind=="f" else np.int32)
    if data.size:
        items.foreach_get(field,data)
    if kind=="f" and not np.isfinite(data).all():
        raise ValueError(f"Nonfinite {field} in source or output")
    return data


def signature(o, include_weights, include_coords):
    m=o.data
    h=hashlib.sha256()
    h.update(str((len(m.vertices),len(m.edges),len(m.loops),len(m.polygons))).encode())
    for c,f,w in ((m.edges,"vertices",2),(m.loops,"vertex_index",1),
                  (m.polygons,"loop_total",1),(m.polygons,"material_index",1)):
        h.update(buf(c,f,w))
    for uv in m.uv_layers:
        h.update(uv.name.encode())
        h.update(buf(uv.data,"uv",2,"f"))
    if include_weights:
        h.update(str([(g.name,g.index) for g in o.vertex_groups]).encode())
        arm=o.find_armature()
        h.update((arm.name if arm else "-").encode())
        if o.vertex_groups:
            for v in m.vertices:
                for g in v.groups:
                    h.update(struct.pack("<IIf",v.index,g.group,g.weight))
    if include_coords:
        h.update(buf(m.vertices,"co",3,"f"))
        if m.shape_keys:
            for shape in m.shape_keys.key_blocks:
                h.update(shape.name.encode())
                h.update(buf(shape.data,"co",3,"f"))
                h.update(struct.pack("<f",shape.value))
    return h.hexdigest()


def measure(o, category="auto"):
    m=o.data
    sizes=buf(m.polygons,"loop_total")
    if not len(m.vertices) or not sizes.size:
        raise ValueError(f"Empty surface: {o.name}")
    indices=buf(m.loops,"edge_index")
    use=np.bincount(indices,minlength=len(m.edges))
    # Adjacent polygons with the same start vertex traverse their shared edge in the same direction.
    first=buf(m.edges,"vertices",2).reshape((-1,2))[:,0]
    forward=buf(m.loops,"vertex_index")==first[indices]
    same=np.bincount(indices[forward],minlength=len(m.edges))
    conflicts=int(((use==2)&(same!=1)).sum())
    area=buf(m.polygons,"area",kind="f")
    coords=buf(m.vertices,"co",3,"f").reshape((-1,3))
    if not np.isfinite(coords).all():
        raise ValueError(f"Non-finite mesh coordinates: {o.name}")
    span=np.ptp(coords,axis=0)
    arm=o.find_armature()
    deform=set()
    if arm:
        bones={b.name for b in arm.data.bones if b.use_deform}
        deform={g.index for g in o.vertex_groups if g.name in bones}
    influences=[sum(g.weight>1e-6 and (not arm or g.group in deform) for g in v.groups)
                for v in m.vertices] if o.vertex_groups else []
    low=o.name.lower()
    if category=="auto":
        if any(x in low for x in ("shirt","coat","pant","dress","boot","cloth","glove","jacket","hood","vest","衫","衣","裤")):
            category="garment"
        elif arm or m.shape_keys or any(x in low for x in ("head","body","face","skin","身体","脸")):
            category="character"
        elif not any(f.use_smooth for f in m.polygons) and len(m.polygons)<200:
            category="hard-surface"
        else:
            category="prop"
    return dict(name=o.name,category=category,vertices=len(m.vertices),faces=len(m.polygons),
                triangles=int((sizes-2).sum()),tri_faces=int((sizes==3).sum()),quads=int((sizes==4).sum()),
                max_influences=max(influences,default=0),unweighted=(
                influences.count(0) if influences else len(m.vertices)),armature=arm.name if arm else None,
                uv_sets=[u.name for u in m.uv_layers],material_slots=len(m.materials),
                shape_keys=len(m.shape_keys.key_blocks) if m.shape_keys else 0,
                boundary_edges=int((use==1).sum()),wire_edges=int((use==0).sum()),
                loose_vertices=int((np.bincount(buf(m.edges,"vertices",2),minlength=len(m.vertices))==0).sum()),
                non_manifold_edges=int((use>2).sum()),winding_conflicts=conflicts,zero_area_faces=int((area<=0).sum()),
                local_center=(coords.min(axis=0)+.5*span).tolist(),
                local_dimensions=span.tolist(),mirrored=bool(o.matrix_world.determinant()<0))


def evaluate(parts, job):
    assets=[measure(o,job["category"]) for o in parts]
    totals={k:sum(x[k] for x in assets) for k in
            ("vertices","faces","triangles","tri_faces","quads","material_slots","wire_edges","loose_vertices",
             "non_manifold_edges","zero_area_faces","boundary_edges","winding_conflicts")}
    failures=[]
    for flag,key in (("max_triangles","triangles"),("face_limit","faces"),("max_materials","material_slots")):
        limit=job[flag]
        if limit is not None and totals[key]>limit:
            failures.append(f"{key} {totals[key]} > {limit}")
    if job["strict_quads"] and totals["quads"]!=totals["faces"]:
        failures.append("strict_quads: non-quad faces remain")
    mesh_mode=job.get("mode")=="mesh"
    if mesh_mode and job["topology"]=="triangles" and totals["tri_faces"]!=totals["faces"]:
        failures.append("Non-triangular polygons remain")
    actual=totals["faces"]
    if job["face_tolerance"] is not None and abs(actual-job["faces"])*100>job["faces"]*job["face_tolerance"]:
        failures.append(f"Face count {actual} outside {job['faces']} ±{job['face_tolerance']}%")
    for part in assets:
        name=part["name"]
        if part["winding_conflicts"]:
            failures.append(f"{name}: winding_conflicts={part['winding_conflicts']}")
        if job["require_uv"] and not part["uv_sets"]:
            failures.append(f"{name}: no UV set")
        if job["require_rig"] and (not part["armature"] or part["unweighted"]):
            failures.append(f"{name}: missing rig or unweighted vertices")
        if job["max_influences"] and part["max_influences"]>job["max_influences"]:
            failures.append(f"{name}: maximum bone influences exceeded")
        for key in ("wire_edges","loose_vertices","non_manifold_edges","zero_area_faces"):
            if part[key]:
                failures.append(f"{name}: {key}={part[key]}")
    return dict(totals=totals,objects=assets),failures
