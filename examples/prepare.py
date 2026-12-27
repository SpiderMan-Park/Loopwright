# SPDX-License-Identifier: MIT
"""Create small, portable inputs for native fitting and garment transfer."""

import argparse
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".agents" / "skills" / "loopwright" / "scripts"))
    from loopwright.config import find_blender

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="A new directory")
    args = parser.parse_args()
    root = args.destination.expanduser().resolve()
    if root.exists():
        parser.error(f"Choose a new directory. Nothing was overwritten at {root}")
    blender = shutil.which(find_blender())
    if not blender:
        parser.error("Set BLENDER_BIN to a Blender executable.")
    proc = subprocess.run([blender, "-b", "--factory-startup", "--disable-autoexec",
                           "--offline-mode", "--python-exit-code", "1", "--python",
                           str(Path(__file__).resolve()), "--", str(root)])
    if proc.returncode:
        sys.exit(proc.returncode)
    print(f"Ready: {root / 'jobs.json'}")


RINGS = [(-1,.35,.23),(-.75,.395,.255),(-.55,.385,.25),(-.33,.35,.22),
         (-.12,.325,.21),(.10,.34,.222),(.32,.38,.25),(.54,.42,.263),
         (.72,.44,.23),(.84,.34,.20),(.94,.17,.145),(1.04,.15,.14)]
N = 40


def material(name, color):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*color,1)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = mat.diffuse_color
    bsdf.inputs["Roughness"].default_value = .63
    return mat


def surface(name, rings, first, count, closed=False):
    width = count if closed else count+1
    xyz = []
    for z,a,b in rings:
        for i in range(first,first+width):
            angle = math.tau*i/N
            xyz.append((a*math.cos(angle),b*math.sin(angle),z))
    faces,uv = [],[]
    rows = len(rings)-1
    for j in range(rows):
        for i in range(count):
            p, q = j*width+i, j*width+(i+1)%width
            faces.append((p,q,q+width,p+width))
            uv.extend([(i/count,j/rows),((i+1)/count,j/rows),
                       ((i+1)/count,(j+1)/rows),(i/count,(j+1)/rows)])
    if closed:
        faces.extend([tuple(reversed(range(width))),tuple(range(rows*width,(rows+1)*width))])
    mesh = bpy.data.meshes.new(name+"Mesh")
    mesh.from_pydata(xyz,[],faces)
    mesh.update()
    if not closed:
        layer = mesh.uv_layers.new(name="Pattern")
        for index,point in enumerate(uv):
            layer.data[index].uv = point
    obj = bpy.data.objects.new(name,mesh)
    bpy.context.scene.collection.objects.link(obj)
    for f in mesh.polygons:
        f.use_smooth = True
    return obj


def make_body():
    body = surface("Torso",RINGS,0,N,True)
    body.data.materials.append(material("Reference",(.47,.55,.61)))
    rig = bpy.data.objects.new("Skeleton",bpy.data.armatures.new("Deform"))
    bpy.context.scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    rig.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    lower = rig.data.edit_bones.new("Pelvis")
    lower.head, lower.tail = (0,0,-1),(0,0,0)
    upper = rig.data.edit_bones.new("Spine")
    upper.head, upper.tail, upper.parent = lower.tail,(0,0,1.04),lower
    bpy.ops.object.mode_set(mode="OBJECT")
    base = body.vertex_groups.new(name="Pelvis")
    chest = body.vertex_groups.new(name="Spine")
    for v in body.data.vertices:
        w = min(1,max(0,.5+v.co.z*1.6))
        if w > 0:
            chest.add([v.index],w,"REPLACE")
        if w < 1:
            base.add([v.index],1-w,"REPLACE")
    body.modifiers.new("Skin","ARMATURE").object = rig


def make_clothes():
    cloth = material("Teal",(.018,.22,.235))
    trim = material("Border",(.033,.06,.10))
    gold = material("Piping",(.92,.49,.14))
    # The low hem starts slightly embedded. All other rows have deliberate ease.
    rows = [(z,a+d,b+d) for (z,a,b), d in zip(RINGS[2:10],[-.008,.022,.031,.031,.034,.037,.033,.026])]
    for name, start in (("Vest_Front",N//2), ("Vest_Back",0)):
        panel = surface(name,rows,start,N//2)
        for mat in (cloth,trim,gold):
            panel.data.materials.append(mat)
        for f in panel.data.polygons:
            row, col = divmod(f.index,N//2)
            f.material_index = 1 if row in (0,6) else 2 if col in (0,19) else 0
    plaque = surface("Badge",[(.36,.465,.303),(.48,.465,.306)],29,2)
    plaque.data.materials.append(gold)


def make_heads(folder):
    """Original procedural head pair, with a local cheek and cheekbone difference."""
    import bpy
    import bmesh

    for name, offset in (("Head", 0), ("Reference", .04)):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        mesh = bpy.data.meshes.new(name + "Mesh")
        bm = bmesh.new()
        try:
            bmesh.ops.create_icosphere(bm, subdivisions=4, radius=1)
            for vertex in bm.verts:
                x, y, z = vertex.co
                if y < 0:
                    y -= .20 * math.exp(-30*x*x - 12*z*z)
                    y -= offset * math.exp(-12*(x-.35)**2 - 18*(z+.1)**2)
                vertex.co = (.8*x, y, 1.14*z)
            bm.to_mesh(mesh)
        finally:
            bm.free()
        mesh.update()
        obj = bpy.data.objects.new(name, mesh)
        bpy.context.scene.collection.objects.link(obj)
        bpy.context.view_layer.update()
        bpy.ops.wm.save_as_mainfile(filepath=str(folder / (name+".blend")), check_existing=True)


def generate(root):
    global bpy
    import bpy
    if not bpy.app.background or bpy.data.filepath:
        raise RuntimeError("Use a fresh background Blender process with --factory-startup")
    root.mkdir(parents=True, exist_ok=False)
    for name,build in (("body",make_body),("vest",make_clothes)):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        build()
        bpy.context.view_layer.update()
        status = bpy.ops.wm.save_as_mainfile(filepath=str(root/f"{name}.blend"),
                                             check_existing=True, compress=True)
        if "FINISHED" not in status:
            raise RuntimeError(f"Could not save {name}.blend")
    make_heads(root)
    jobs = [
        dict(mode="native", input="Head.blend", target="Reference.blend", category="character"),
        dict(mode="garment", input="vest.blend", target="body.blend", category="garment",
             options={"rigid_parts":["Badge"]}, require_uv=True, require_rig=True,
             max_influences=4, formats=["glb","fbx"]),
    ]
    (root/"jobs.json").write_text(json.dumps(jobs, indent=2)+"\n", encoding="utf-8")


if __name__ == "__main__":
    if "--python" in sys.argv and "--" in sys.argv:
        args = sys.argv[sys.argv.index("--")+1:]
        if len(args) != 1:
            raise ValueError("Expected one output directory")
        generate(Path(args[0]).resolve())
    else:
        main()
