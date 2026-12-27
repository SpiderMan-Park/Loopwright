# SPDX-License-Identifier: MIT
"""Run native operations exclusively on scratch geometry. No scene patches or file IO."""
from __future__ import annotations

from contextlib import contextmanager
import math

import bmesh
import bpy
from .boundary import is_degenerate
from .subdivision import collapse_level


def _strips(bm):
    """Follow opposite edges through quad faces, omitting self-intersections and rim junctions."""
    unused = set(bm.edges)
    for start in bm.edges:
        if start not in unused:
            continue
        unused.remove(start)
        strip = [start]
        for edge in strip:
            for loop in edge.link_loops:
                other = loop.link_loop_next.link_loop_next.edge
                if other in unused:
                    unused.remove(other)
                    strip.append(other)
        verts = {v for e in strip for v in e.verts}
        if len(verts) != 2*len(strip) or any(len(v.link_edges)<3 for v in verts):
            continue
        if any(e.verts[0].is_boundary != e.verts[1].is_boundary for e in strip):
            continue
        yield strip


def simplify_flow(s, wanted):
    """Reduce a subdivision surface, then split or collapse whole strips to adjust density."""
    bm = s.bm.copy()
    try:
        steps = round(math.log(max(1, len(bm.faces)/wanted), 4))
        for _ in range(steps):
            coarse = collapse_level(bm)
            if coarse is None:
                bmesh.ops.unsubdivide(bm, verts=bm.verts[:], iterations=2)
                if any(len(f.verts) != 4 for f in bm.faces):
                    break
            else:
                bm.free()
                bm = coarse
        # Every pass traverses the remaining edges. Bound the work for dense input meshes.
        for _ in range(min(42, 160000//max(1,len(bm.faces)))):
            delta = len(bm.faces) - wanted
            if delta == 0 or any(len(f.verts) != 4 for f in bm.faces):
                break
            bm.normal_update()
            ranked = []
            for strip in _strips(bm):
                size = len({face for e in strip for face in e.link_faces})
                # A long strip can take the count just below the cap. In that
                # case shorter strips can be split on the following pass.
                if (delta < 0 and size > -delta) or (delta > 0 and size > delta + max(3,delta*2//3)):
                    continue
                mean = sum(e.calc_length()*(1+e.calc_face_angle(0.)) for e in strip)/len(strip)
                if delta < 0:
                    ranked.append((-math.inf if size == -delta else -mean*size**.55, strip))
                else:
                    # Avoid stripping small features to their last row when
                    # a larger, lower-cost band can resolve the whole gap.
                    ranked.append((mean*abs(delta - size)/max(size, delta), strip))
            if not ranked:
                break
            best = min(ranked,key=lambda r:r[0])[1]
            if delta < 0:
                bmesh.ops.subdivide_edges(bm,edges=best,cuts=1,use_grid_fill=True)
                continue
            weld = {}
            for edge in best:
                a,b = edge.verts
                a.co = a.co.lerp(b.co,.5)
                weld[b] = a
            bmesh.ops.weld_verts(bm,targetmap=weld)
        return bm
    except Exception:
        bm.free()
        raise


@contextmanager
def scratch(s):
    """No selection edits to source meshes. Isolate all topology-changing operations."""
    mesh = bpy.data.meshes.new("Loopwright.Work")
    s.bm.verts.index_update()
    mesh.from_pydata([v.co[:] for v in s.bm.verts], [],
                     [[v.index for v in f.verts] for f in s.bm.faces])
    mesh.update()
    temp = bpy.data.objects.new("Loopwright.Work", mesh)
    bpy.context.scene.collection.objects.link(temp)
    bpy.context.view_layer.update()
    try:
        with bpy.context.temp_override(active_object=temp, object=temp, selected_objects=[temp],
                                       selected_editable_objects=[temp]):
            yield temp
    finally:
        current = temp.data
        bpy.data.objects.remove(temp, do_unlink=True)
        for data in {current, mesh}:
            if data.users == 0:
                bpy.data.meshes.remove(data)


def native(s, wanted, seed):
    with scratch(s) as tmp:
        result = bpy.ops.object.quadriflow_remesh(
            mode="FACES", target_faces=max(8, wanted), seed=seed,
            use_mesh_symmetry=False, use_preserve_sharp=s.category == "hard-surface",
            use_preserve_boundary=bool(s.rims), preserve_attributes=False)
        if "FINISHED" not in result or not tmp.data.polygons:
            raise ValueError("QuadriFlow 未生成可用表面")
        bm = bmesh.new()
        bm.from_mesh(tmp.data)
    return bm


def _collapse(s, target_tris):
    """Evaluate a temporary quadric collapse modifier. Source modifiers remain untouched."""
    with scratch(s) as tmp:
        count = sum(len(f.vertices)-2 for f in tmp.data.polygons)
        if target_tris < count:
            dec = tmp.modifiers.new("Reduction", "DECIMATE")
            dec.decimate_type = "COLLAPSE"
            dec.ratio = max(1, target_tris) / count
            dec.use_collapse_triangulate = True
        bpy.context.view_layer.update()
        bm = bmesh.new()
        bm.from_object(tmp, bpy.context.evaluated_depsgraph_get())
    return bm


def fallback(s, wanted):
    """Collapse + conforming face partition. Every adjacent pair shares an edge midpoint."""
    # Start near one third the final count. Refine first when upsampling a coarse input.
    src = _collapse(s, max(4 if not s.rims else 1, round(wanted/3)))
    out = bmesh.new()
    try:
        if not src.faces:
            raise ValueError("简化后表面为空")
        bmesh.ops.triangulate(src, faces=src.faces[:])
        while len(src.faces) * 3 < wanted * .55:
            bmesh.ops.subdivide_edges(src, edges=src.edges[:], cuts=1, use_grid_fill=True)
        originals = {v:out.verts.new(v.co) for v in src.verts if v.link_faces}
        middle = {e:out.verts.new((e.verts[0].co + e.verts[1].co)*.5)
                  for e in src.edges if e.link_faces}
        for face in src.faces:
            center = out.verts.new(face.calc_center_median())
            for loop in face.loops:
                out.faces.new((originals[loop.vert], middle[loop.edge], center,
                               middle[loop.link_loop_prev.edge]))
        return out
    except Exception:
        out.free()
        raise
    finally:
        src.free()


def align(s, bm, smooth=False):
    """Refit to the original surface and orient components by their nearest reference normals."""
    if not bm.faces:
        raise ValueError("候选网格没有面")
    bm.normal_update()
    origin = {v:v.co.copy() for v in bm.verts}
    normals = {f:f.normal.copy() for f in bm.faces}
    if smooth:
        movable = [v for v in bm.verts if v.is_manifold and not v.is_boundary]
        if movable:
            bmesh.ops.smooth_vert(bm, verts=movable, factor=.3, use_axis_x=True,
                                  use_axis_y=True, use_axis_z=True)
    for v in bm.verts:
        hit = s.bvh.find_nearest(v.co)[0]
        if hit is None:
            raise ValueError("回贴失败")
        v.co = hit
    # Thin shells can attract the projection to a different surface. Retract only
    # the affected one-ring toward its prefit shape, never discard folded faces.
    pending = set(bm.faces)
    for blend in (.5,.25,0.,0.):
        bad = set()
        for face in pending:
            face.normal_update()
            if is_degenerate(face) or face.normal.dot(normals[face]) < .2:
                bad.update(face.verts)
        if not bad:
            break
        pending = set()
        for v in bad:
            v.co = origin[v].lerp(v.co,blend)
            pending.update(v.link_faces)
    bm.normal_update()
    if any(not e.is_contiguous and len(e.link_faces)==2 for e in bm.edges):
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        bm.normal_update()
    unseen = set(bm.faces)
    components = 0
    while unseen:
        island = [unseen.pop()]
        components += 1
        for face in island:
            for edge in face.edges:
                for other in edge.link_faces:
                    if other in unseen:
                        unseen.remove(other)
                        island.append(other)
        normal = 0.
        for face in island[::max(1,len(island)//64)]:
            hit = s.bvh.find_nearest(face.calc_center_median())[1]
            if hit:
                normal += face.normal.dot(hit)
        if normal < 0:
            bmesh.ops.reverse_faces(bm, faces=island)
    bm.normal_update()
    return components
