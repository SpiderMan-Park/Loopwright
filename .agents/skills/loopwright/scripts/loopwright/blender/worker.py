# SPDX-License-Identifier: MIT
"""Single-use Blender process. Source files are opened read-only and never saved in place."""
from __future__ import annotations
import json
import os
from pathlib import Path
import sys
import traceback
import math

import bpy
from mathutils import Vector

sys.dont_write_bytecode=True
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from asset_checks import evaluate, signature
from loom_geometry.viewport import Preview


def write(path, value):
    tmp=path.with_suffix(".partial")
    tmp.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
    os.replace(tmp,path)


def meshes(group, names):
    choices=[o for o in group if o.type=="MESH" and len(o.data.polygons)]
    if names:
        byname={o.name:o for o in choices}
        missing=set(names)-byname.keys()
        if missing:
            raise ValueError(f"Unknown mesh {sorted(missing)}. Available: {list(byname)[:80]}")
        choices=[byname[n] for n in names]
    if not choices:
        raise ValueError("No mesh faces in selection")
    return sorted(choices,key=lambda o:o.name)


def load(path, primary):
    path=Path(path)
    ext=path.suffix.lower()
    if primary:
        if ext==".blend":
            bpy.ops.wm.open_mainfile(filepath=str(path),load_ui=False,use_scripts=False)
            if bpy.context.object and bpy.context.object.mode!="OBJECT":
                bpy.ops.object.mode_set(mode="OBJECT")
            return list(bpy.context.scene.objects)
        bpy.ops.wm.read_factory_settings(use_empty=True)
    before=set(bpy.data.objects)
    if ext==".blend":
        with bpy.data.libraries.load(str(path),link=False) as (src,dst):
            names=list(src.objects)
            dst.objects=names[:]
        for name,o in zip(names,dst.objects):
            if o:
                o["_lw_reference_name"]=name
                bpy.context.scene.collection.objects.link(o)
    else:
        importer={".glb":bpy.ops.import_scene.gltf,".gltf":bpy.ops.import_scene.gltf,
                  ".obj":bpy.ops.wm.obj_import,".fbx":bpy.ops.import_scene.fbx,
                  ".ply":bpy.ops.wm.ply_import,".stl":bpy.ops.wm.stl_import}[ext]
        extra={}
        if ext in (".glb",".gltf") and "disable_bone_shape" in importer.get_rna_type().properties:
            extra["disable_bone_shape"]=True
        status=importer(filepath=str(path),**extra)
        if "FINISHED" not in status:
            raise ValueError("Import failed: "+str(path))
    bpy.context.view_layer.update()
    return [o for o in bpy.data.objects if o not in before]


def select_targets(group,names):
    if not names:
        return meshes(group,[])
    resolved=[]
    for n in names:
        exact=[o for o in group if o.type=="MESH" and o.get("_lw_reference_name",o.name)==n]
        if not exact:
            exact=[o for o in group if o.type=="MESH" and o.name.rpartition(".")[0]==n and o.name.rpartition(".")[2].isdigit()]
        if len(exact)!=1:
            raise ValueError("Missing or ambiguous reference mesh: "+n)
        resolved.append(exact[0])
    return resolved


def retain_rigs(parts,group):
    keep=set()
    for part in parts:
        obj=part.find_armature()
        while obj is not None:
            keep.add(obj)
            obj=obj.parent
    for o in group:
        if o not in keep:
            bpy.data.objects.remove(o,do_unlink=True)
        elif "_lw_reference_name" in o:
            del o["_lw_reference_name"]
    bpy.context.view_layer.update()


def render(folder,objects,job,prefix="view"):
    scene=bpy.context.scene
    scene.render.use_compositing=False
    scene.render.use_sequencer=False
    scene.render.use_border=False
    scene.render.use_multiview=False
    scene.render.pixel_aspect_x=scene.render.pixel_aspect_y=1
    material=job["workflow"]["route"]!="edit" or bool(job["workflow"].get("changes"))
    if material:
        scene.view_settings.view_transform="Standard"
        scene.display.shading.show_specular_highlight=False
    # Silhouette measurements must not confuse grey clay highlights with the background.
    scene.render.image_settings.file_format="PNG"
    scene.render.image_settings.color_mode="RGBA"
    scene.render.use_file_extension=True
    # Use a world-space box for all selected components, including transformed children.
    corners=[o.matrix_world @ Vector(c) for o in objects for c in o.bound_box]
    box=bpy.data.meshes.new("ReviewFrame")
    box.from_pydata(corners,[],[])
    frame=bpy.data.objects.new("ReviewFrame",box)
    scene.collection.objects.link(frame)
    bpy.context.view_layer.update()
    for o in objects:
        if o.name not in bpy.context.view_layer.objects:
            raise ValueError(f"Object excluded from view layer: {o.name}")
    try:
        camera = Preview(frame=frame.name, show=tuple(o.name for o in objects), grid=False,
                         resolution=768, material=material, transparent=True)
        views = camera.write(folder, prefix=prefix, views=job["views"])
        return [Path(v).name for v in views]
    finally:
        bpy.data.objects.remove(frame,do_unlink=True)
        bpy.data.meshes.remove(box)


def proof(folder,objects,job,prefix):
    """Render evaluated meshes in an isolated scene, without changing source render settings."""
    original=bpy.context.window.scene
    deps=bpy.context.evaluated_depsgraph_get()
    copies=[]
    stage=bpy.data.scenes.new("Inspection")
    try:
        for obj in objects:
            evaluated=obj.evaluated_get(deps)
            data=bpy.data.meshes.new_from_object(evaluated,depsgraph=deps)
            item=bpy.data.objects.new("InspectionMesh",data)
            copies.append(item)
            stage.collection.objects.link(item)
            item.matrix_world=evaluated.matrix_world.copy()
        bpy.context.window.scene=stage
        bpy.context.view_layer.update()
        return render(folder,copies,job,prefix)
    finally:
        bpy.context.window.scene=original
        for item in copies:
            data=item.data
            bpy.data.objects.remove(item,do_unlink=True)
            bpy.data.meshes.remove(data)
        bpy.data.scenes.remove(stage)


def export(folder,parts,formats):
    # A .blend retains all source parts and the rig. Exchange formats use the selection.
    bpy.context.preferences.filepaths.save_version=0
    bpy.ops.wm.save_as_mainfile(filepath=str(folder/"model.blend"),relative_remap=True,
                                check_existing=False,compress=True)
    if "blend" not in formats:
        raise ValueError("Master format is required")
    if len(formats)==1:
        return
    bpy.ops.object.select_all(action="DESELECT")
    for o in {*parts,*(obj.find_armature() for obj in parts)}-{None}:
        o.hide_select=False
        o.hide_viewport=False
        o.hide_set(False)
        o.select_set(True)
    bpy.context.view_layer.objects.active=parts[0]
    for f in formats:
        path=str(folder/("model."+f))
        if f=="obj":
            bpy.ops.wm.obj_export(filepath=path,export_selected_objects=True,apply_modifiers=True,
                                  export_materials=False)
        if f=="fbx":
            bpy.ops.export_scene.fbx(filepath=path,use_selection=True,add_leaf_bones=False,
                                     use_mesh_modifiers=False,bake_anim=False)
        if f=="glb":
            bpy.ops.export_scene.gltf(filepath=path,use_selection=True,export_format="GLB",
                                     export_animations=False,export_all_influences=True)


def linear_color(color):
    def channel(pair):
        c=int(pair,16)/255
        return c/12.92 if c<=.04045 else ((c+.055)/1.055)**2.4
    return (*[channel(color[i:i+2]) for i in (1,3,5)],1.)


def check_color(parts, color):
    expected=linear_color(color)
    for obj in parts:
        if len(obj.material_slots)!=1 or not obj.material_slots[0].material:
            raise RuntimeError("Missing edit material after readback")
        mat=obj.material_slots[0].material
        node=mat.node_tree.nodes.get("Principled BSDF") if mat.use_nodes else None
        if not node or any(abs(v-w)>1.e-5 for rgba in (mat.diffuse_color,node.inputs["Base Color"].default_value)
                           for v,w in zip(rgba,expected)):
            raise RuntimeError("Saved material differs from requested color")


def edit_parts(parts, changes):
    """Change only selected mesh data. Keep object transforms and child transforms intact."""
    if any(o.library or o.data.library or o.override_library for o in parts):
        raise ValueError("Make selected assets local before editing")
    if "scale" in changes or "offset" in changes:
        for o in parts:
            if o.data.shape_keys or o.modifiers or o.find_armature() or o.vertex_groups:
                raise ValueError(f"{o.name}: protected geometry, use native or garment fitting")
    mat=None
    if "color" in changes:
        color=changes["color"]
        rgba=linear_color(color)
        mat=bpy.data.materials.new("LW_Edit_"+color[1:])
        mat.use_nodes=True
        mat.diffuse_color=rgba
        mat.node_tree.nodes.get("Principled BSDF").inputs["Base Color"].default_value=rgba
    scale=Vector(changes.get("scale",(1,1,1)))
    offset=Vector(changes.get("offset",(0,0,0)))
    for o in parts:
        if o.data.users>1:
            o.data=o.data.copy()
        if "scale" in changes or "offset" in changes:
            center=sum((Vector(c) for c in o.bound_box),Vector())/8
            for v in o.data.vertices:
                v.co=center+(v.co-center)*scale+offset
        if mat:
            o.data.materials.clear()
            o.data.materials.append(mat)
            o.material_slots[0].link="DATA"
            for polygon in o.data.polygons:
                polygon.material_index=0
        o.data.update()
    bpy.context.view_layer.update()


def run(job,folder):
    flow=job["workflow"]
    generated=flow["route"] in ("create","reference")
    if generated:
        from character import build
        bpy.ops.wm.read_factory_settings(use_empty=True)
        authoring=build(flow["spec"])
        source=list(bpy.context.scene.objects)
    else:
        authoring=flow.get("changes",{})
        source=load(job["input"],True)
    parts=meshes(source,job["objects"])
    mode=job["mode"]
    if mode=="garment" and any(o.data.users>1 for o in parts):
        raise ValueError("Linked mesh instances: make selected mesh data single-user first")
    names=[o.name for o in parts]
    before,issues=evaluate(parts,job)
    protected={}
    if mode in ("garment","native"):
        protected={o.name:signature(o,mode=="native",False) for o in parts}
    refs=[]
    targets=[]
    if job["target"]:
        if job["target"]==job["input"]:
            targets=meshes(source,job["target_objects"])
        else:
            refs=load(job["target"],False)
            targets=select_targets(refs,job["target_objects"])
    bpy.context.view_layer.update()
    pictures=[]
    if mode!="audit" and not generated:
        pictures+=proof(folder,parts,job,"input")
        if "scale" in authoring or "offset" in authoring:
            edit_parts(parts,{k:v for k,v in authoring.items() if k!="color"})
    if targets:
        pictures+=proof(folder,targets,job,"target")
    if mode=="audit":
        result=dict(metrics={},score=1.0 if not issues else 0.0,notes=[],failures=[],terminal=True)
    else:
        if mode=="mesh":
            from loom_geometry.mesh_policy import run as solve
        elif mode=="native":
            from loom_geometry.nativefit import run as solve
        elif mode=="garment":
            from loom_geometry.garment import run as solve
        else:
            raise ValueError("Unknown edit mode")
        # Keep nearby eye and mouth meshes in the face solver's contact mask
        # even when the user exports only the explicitly selected head.
        solve_parts=parts
        if mode=="native" and job["objects"]:
            solve_parts=[o for o in source if o.type=="MESH" and o not in targets]
        result=solve(job,solve_parts,targets)
        if not isinstance(result,dict):
            raise RuntimeError("Solver returned no report")
        if result.get("metrics",{}).get("blocked") or (result["failures"] and (
                mode=="native" and not result["metrics"].get("preserved") and "residual_before" not in result["metrics"]
                or mode=="garment" and "after" not in result["metrics"])):
            raise ValueError("; ".join(result["failures"]))
        if "color" in flow.get("changes",{}):
            edit_parts(parts,{"color":authoring["color"]})
        if generated and any(p.get("lost_attributes") for p in result["metrics"]["parts"]):
            result["failures"].append("重建丢失了角色 UV 或材质，请修复属性或更改建模预算。")
        if mode=="garment":
            pictures+=proof(folder,parts+targets,job,"worn")
        retain_rigs(parts,refs)
        if [o.name for o in parts]!=names:
            raise ValueError("Solver changed source object identity")
        if any(signature(o,mode=="native",False)!=protected[o.name] for o in parts if o.name in protected):
            raise RuntimeError("Topology, UV, material index or protected weights changed")
    if mode=="audit":
        after=before
    else:
        after,issues=evaluate(parts,job)
    if mode=="mesh":
        a,b=before["totals"],after["totals"]
        result["mesh_policy"]=dict(topology=job["topology"],reduce_allowed=job["reduce"],
                                   target_faces=job["faces"],face_tolerance=job["face_tolerance"],
                                   face_limit=job["face_limit"],max_triangles=job["max_triangles"],
                                   input_faces=a["faces"],output_faces=b["faces"],
                                   input_triangles=a["triangles"],output_triangles=b["triangles"],
                                   reduced=b["triangles"]<a["triangles"])
        if not job["reduce"]:
            for original, current in zip(before["objects"],after["objects"],strict=True):
                if current["triangles"]<original["triangles"] or current["vertices"]<original["vertices"]:
                    raise RuntimeError("Unexpected reduction in no-reduce mode")
            result["terminal"]=True
    # The interchange mesh can contain more geometry than the editable cage.
    deps=bpy.context.evaluated_depsgraph_get()
    evaluated,eval_issues=evaluate([o.evaluated_get(deps) for o in parts],job)
    result["evaluated"]=evaluated
    if mode=="mesh":
        result["mesh_policy"]["evaluated_triangles"]=evaluated["totals"]["triangles"]
        if not job["reduce"]:
            for raw, live in zip(after["objects"],evaluated["objects"],strict=True):
                if live["triangles"]<raw["triangles"] or live["vertices"]<raw["vertices"]:
                    eval_issues.append(f"{raw['name']}: existing modifiers reduce the evaluated mesh")
    issues.extend("Evaluated: "+msg for msg in eval_issues if msg not in issues)
    result["failures"]=list(dict.fromkeys([*result["failures"],*issues]))
    if mode=="audit" and result["failures"]:
        result["score"]=0.0
    result.update(authoring=authoring,before=before,after=after,focus=job["focus"],attempt=job["attempt"],
                  engine=bpy.app.version_string,artifacts=[],readback=False)
    if mode!="audit":
        hashes={o.name:signature(o,True,True) for o in parts}
        export(folder,parts,job["formats"])
        result["artifacts"]=["model."+f for f in job["formats"]]
        load(folder/"model.blend",True)
        parts=meshes(bpy.context.scene.objects,names)
        if hashes!={o.name:signature(o,True,True) for o in parts}:
            raise RuntimeError("Saved BLEND readback differs from the fitted mesh")
        if "color" in flow.get("changes",{}):
            check_color(parts,authoring["color"])
        result["readback"]=True
        result["mesh_signatures"]=hashes
    result["views"]=pictures+proof(folder,parts,job,"output" if mode!="audit" else "input")
    if generated:
        closeup=[o for o in parts if o.name in {"LW_Head","LW_Face"}]
        face_job=dict(job,views=["front",flow.get("side_view","left"),"three_quarter"])
        result["views"]+=proof(folder,closeup,face_job,"face")
    if not math.isfinite(result["score"]):
        raise ValueError("Nonfinite score")
    write(folder/"candidate.json",result)


if __name__=="__main__":
    request=Path(sys.argv[sys.argv.index("--")+1])
    try:
        run(json.loads(request.read_text(encoding="utf-8")),request.parent)
    except Exception as exc:
        traceback.print_exc()
        write(request.parent/"error.json",dict(error=str(exc),invalid=isinstance(exc,ValueError)))
        raise
