# SPDX-License-Identifier: MIT
"""Read an immutable BLEND, apply a bounded world-space displacement and render its own views."""
from pathlib import Path
import bpy,sys,json,hashlib,os,numpy as np
sys.dont_write_bytecode=True
sys.path.insert(0,str(Path(__file__).resolve().parent))
from deformation import displacement, collapsed_triangles, preserve_cap

path=Path(sys.argv[sys.argv.index('--')+1])
job=json.loads(path.read_text(encoding='utf-8'))
root=path.parent
scene=bpy.context.scene
def dependencies():
    deps={}
    for file in bpy.utils.blend_paths(absolute=True,packed=False):
        if not file:continue
        source=Path(file)
        if not source.is_file():
            raise ValueError("Missing external file or unsupported sequence, pack it first: "+file)
        key=str(source.resolve())
        if key in deps:continue
        h=hashlib.sha256()
        with source.open("rb") as f:
            for block in iter(lambda:f.read(1<<20),b""):h.update(block)
        deps[key]=h.hexdigest()
    return deps
external=dependencies()
def reject_candidate(code,message):
    # The baseline must be valid. Only known faults caused by a proposed warp
    # can trigger another strategy, never unrelated Blender or input failures.
    if job.get("fields"):
        record=dict(code=code,message=message,dependencies=external)
        (root/"rejection.json").write_text(json.dumps(record),encoding="utf-8")
    raise ValueError(message)

scope=job['objects']
objects={o.name:o for o in scene.objects if o.type=="MESH"}
if not scope or len(set(scope))!=len(scope) or set(scope)-objects.keys():
    raise ValueError('Select existing mesh objects explicitly')
if "occlusion_hide" in job:
    hidden=job["occlusion_hide"]
    if (job.get("save") is not False or job["mode"]!="face" or job["fields"] or job.get("seen_geometry")
            or not isinstance(hidden,list) or not hidden or len(set(hidden))!=len(hidden)):
        raise ValueError("Occlusion requires a fresh, render-only face diagnostic")
    if set(hidden)&set(scope):
        raise ValueError("Cannot hide measured face objects")
    for name in hidden:
        o=objects.get(name)
        if o is None or not o.data.polygons or o.hide_render:
            raise ValueError("Select a renderable mesh to hide: "+name)
    # Only this private Blender process sees the changed visibility. Never save this scene.
    for name in hidden:objects[name].hide_render=True
if not bpy.data.filepath:
    raise ValueError('An asset must be open')
if not .999999<=scene.unit_settings.scale_length<=1.000001:
    raise ValueError('Use one scene unit per metre for calibrated correction')
for name in scope:
    o=objects[name]
    if o.modifiers or o.data.shape_keys or o.data.users!=1 or o.data.library or o.library:
        raise ValueError("Refine a local, static single-user mesh without shape keys or modifiers: "+name)
    if abs(o.matrix_world.determinant())<1e-12:
        raise ValueError("Singular object transform")
def coordinates(o):
    buf=np.empty(3*len(o.data.vertices),np.float32)
    o.data.vertices.foreach_get("co",buf)
    t=np.asarray(o.matrix_world,float)
    return buf.reshape(-1,3)@t[:3,:3].T+t[:3,3]
def collapsed(mesh,stored,linear):
    mesh.calc_loop_triangles()
    tris=np.empty(3*len(mesh.loop_triangles),np.int32)
    mesh.loop_triangles.foreach_get("vertices",tris)
    return collapsed_triangles(stored,tris.reshape(-1,3),linear)

precision_repairs={}
def deform(o):
    p=coordinates(o);q=p.copy()
    limit=job['max_total_m']
    # Evaluate the protection region on the immutable input vertices at every step.
    allowed=np.ones((len(p),1))
    for zone in job.get("protect",[]):
        axes=np.array(zone["radii_mm"])*.001
        r=np.linalg.norm((p-zone["centre_m"])/axes,axis=1)
        t=np.clip((r-1.)/zone["feather"],0.,1.)
        allowed=np.minimum(allowed,(t*t*(3.-2.*t))[:,None])
    mesh=o.data
    linear=np.asarray(o.matrix_world.to_3x3(),float)
    source=np.empty(len(p)*3,np.float32)
    mesh.vertices.foreach_get("co",source)
    source=source.reshape(-1,3)
    if len(collapsed(mesh,source,linear)):
        raise ValueError("Collapsed input triangle on "+o.name)
    for f in job["fields"]:
        previous=q
        q=q+displacement(q,f)*allowed
        amount=np.linalg.norm(q-p,axis=-1)
        if not np.isfinite(amount).all():raise ValueError("Non-finite offsets")
        mask=amount>limit
        if mask.any():q[mask]=p[mask]+(q[mask]-p[mask])*(limit/amount[mask,None])
    if job["fields"]:
        t=np.asarray(o.matrix_world.inverted(),float)
        local=(q@t[:3,:3].T)+t[:3,3]
        # Require consistent winding before and after the warp in every nondegenerate face.
        before=np.array([tuple(poly.normal) for poly in mesh.polygons])
        # Never round-trip protected vertices or points outside field support.
        frozen=np.all(q==p,axis=1)
        stored=np.asarray(local,dtype=np.float32)
        stored[frozen]=source[frozen]
        mesh.vertices.foreach_set("co",stored.ravel())
        mesh.update()
        bad=collapsed(mesh,stored,linear)
        if len(bad):
            # Tiny bevels can go flat even when the polygon itself has area.
            fixed=frozen | (allowed[:,0]<1.)
            for tri in bad:
                if not preserve_cap(source,stored,tri,linear,fixed,limit):
                    reject_candidate("degenerate","Collapsed triangle on "+o.name)
            affected=np.unique(bad)
            observed=p[affected]+(stored[affected].astype(float)-source[affected])@linear.T
            step=min(job["step_mm"]*.001,job["fields"][-1].get("limit_m",limit))
            if np.any(np.linalg.norm(observed-previous[affected],axis=1)>step):
                reject_candidate("degenerate","Precision correction would exceed the step on "+o.name)
            mesh.vertices.foreach_set("co",stored.ravel())
            mesh.update()
            if len(collapsed(mesh,stored,linear)):
                reject_candidate("degenerate","Collapsed triangle after precision check on "+o.name)
            precision_repairs[o.name]=len(bad)
        q=coordinates(o)
        after=np.array([tuple(poly.normal) for poly in mesh.polygons])
        if np.min((before*after).sum(axis=1))<=.02:
            reject_candidate("normal_flip","An excessive local change reversed a normal in "+o.name)
    return round(float(np.max(np.linalg.norm(q-p,axis=1)))*1000,6)
peak=max(deform(objects[n]) for n in scope)
bpy.context.view_layer.update()
counts={'faces':0,'quads':0,'triangles':0,'n_gons':0,'degenerate':0}
for o in objects.values():
    m=o.data
    counts["faces"]+=len(m.polygons)
    for poly in m.polygons:
        counts[{3:'triangles',4:'quads'}.get(len(poly.vertices),'n_gons')]+=1
        counts['degenerate']+=int(poly.area<=1.e-15)
if counts['degenerate']:reject_candidate("degenerate","Zero-area polygons")
if job.get("faces") and counts["faces"]!=job["faces"]:raise ValueError("Face count mismatch")
if job.get("topology") in {"quads","triangles"} and counts[job["topology"]]!=counts["faces"]:
    raise ValueError("Topology does not meet the requested polygon type")
# Mesh state is compared before spending another render on a saturated proposal.
geometry=hashlib.sha256()
for name in sorted(scope):
    geometry.update(name.encode())
    geometry.update(np.round(coordinates(objects[name]),8).astype("<f8",copy=False).tobytes())
mesh_id=geometry.hexdigest()
repeated=job.get("seen_geometry",{}).get(mesh_id)
if job.get('save'):
    bpy.context.preferences.filepaths.save_version=0
    bpy.ops.wm.save_as_mainfile(filepath=str(root/'model.blend'),check_existing=False,compress=True,relative_remap=True)
if repeated is None and job["mode"]=="face":
    sc=scene
    sc.render.engine='CYCLES';sc.render.resolution_percentage=100
    sc.cycles.samples=job["samples"];sc.cycles.use_denoising=True
    sc.render.image_settings.file_format='PNG';sc.render.use_file_extension=True
    sc.render.use_stamp_filename=False
    sc.render.use_border=False;sc.render.pixel_aspect_x=1.;sc.render.pixel_aspect_y=1.
    sc.render.use_compositing=False;sc.render.use_sequencer=False
    sc.render.resolution_x=sc.render.resolution_y=job["size"]
    device=os.getenv("LOOPWRIGHT_DEVICE","AUTO").upper()
    if device not in {"AUTO","CPU"}:
        raise ValueError("LOOPWRIGHT_DEVICE must be AUTO or CPU")
    if device=="CPU":
        sc.cycles.device="CPU"
        sc.cycles.denoiser="OPENIMAGEDENOISE"
        if os.getenv("LOOPWRIGHT_THREADS"):
            threads=int(os.environ["LOOPWRIGHT_THREADS"])
            if not 1<=threads<=1024:raise ValueError("Invalid LOOPWRIGHT_THREADS")
            sc.render.threads_mode="FIXED"
            sc.render.threads=threads
    else:
        sc.cycles.device="CPU"
        try:
            pref=bpy.context.preferences.addons['cycles'].preferences
            pref.compute_device_type='OPTIX';pref.get_devices()
            if any(d.type=='OPTIX' for d in pref.devices):
                for d in pref.devices:d.use=d.type=="OPTIX"
                sc.cycles.device="GPU"
        except Exception:
            sc.cycles.device="CPU"
ret={}
for i,v in enumerate(job["views"] if repeated is None else []):
    cam=scene.objects[v["camera"]]
    if cam.type!="CAMERA" or cam.data.type!="ORTHO" or abs(cam.data.shift_x)+abs(cam.data.shift_y)>1e-6:
        raise ValueError("Require an orthographic camera without shift")
    r=np.array(cam.matrix_world.to_3x3(),float)
    if np.linalg.det(r)<=1.e-12:
        raise ValueError("Invalid or reflected camera transform")
    r/=np.linalg.norm(r,axis=0)
    if not np.allclose(r.T@r,np.eye(3),atol=1e-5):
        raise ValueError("Sheared camera transform")
    origin=np.array(cam.matrix_world.translation)
    axes=r[:,:2].T*[ [1],[-1] ]
    size=job["size"];span=float(cam.data.ortho_scale)
    item={"location":origin.tolist(),"axes":axes.tolist(),"size":size,"span":span}
    if job["mode"]=="face":
        scene.camera=cam
        item["render"]="view-%02d.png"%i
        scene.render.filepath=str(root/item["render"])
        bpy.ops.render.render(write_still=True)
    else:
        marks=[]
        for pin in v["pins"]:
            o=objects[pin["object"]]
            if pin["object"] not in scope or not 0<=pin["vertex"]<len(o.data.vertices):
                raise ValueError("Pin must be on the selected geometry")
            co=np.array(o.matrix_world@o.data.vertices[pin["vertex"]].co)
            marks.append(((axes@(co-origin)/span+.5)*size).tolist())
        item["points"]=marks
    ret[v["camera"]]=item
if dependencies()!=external:raise ValueError("External dependencies changed during refinement")
result=dict(counts=counts,peak_mm=peak,views=ret,dependencies=external,mesh_id=mesh_id,repeated=repeated)
if precision_repairs:result["precision_repairs"]=precision_repairs
if "occlusion_hide" in job:
    if not all(objects[name].hide_render for name in hidden):
        raise ValueError("Visibility was overridden during occlusion rendering")
    result["occlusion_hide"]=hidden
(root/'observations.json').write_text(json.dumps(result,allow_nan=False),encoding='utf-8')
