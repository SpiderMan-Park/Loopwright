# SPDX-License-Identifier: MIT
"""Run with python tests/test_pipeline.py. Requires a real Blender 4.2 or later.

The CLI and Blender subprocesses work exclusively in a fresh temporary directory.
Only the first worker launch is simulated. All successful work uses real assets,
exports and Blender readbacks.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]
SCRIPTS = ROOT / ".agents" / "skills" / "loopwright" / "scripts"
RT = SCRIPTS / "rt.py"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def make_budget_probe(folder):
    import bpy
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_cube_add()
    bpy.context.object.modifiers.new("Density", "SUBSURF").levels=2
    bpy.ops.wm.save_as_mainfile(filepath=str(folder/"subdivision.blend"),check_existing=True)


def readback(folder):
    """Verify actual exported geometry and skinning in a fresh Blender."""
    import bpy
    paths = read(folder / "exports.json")
    bpy.ops.wm.open_mainfile(filepath=paths["native"], use_scripts=False, load_ui=False)
    head = bpy.data.objects["Head"].data
    keys = head.shape_keys.key_blocks
    check(len(keys) == 2 and keys[1].value == 1, "fitted head shape key missing")
    check(max((a.co-b.co).length for a,b in zip(keys[0].data, keys[1].data)) > .001,
          "empty fitted shape key")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.obj_import(filepath=paths["obj"])
    polygons = [p for obj in bpy.context.scene.objects if obj.type == "MESH" for p in obj.data.polygons]
    check(len(polygons) == 144 and all(len(p.vertices) == 4 for p in polygons), "OBJ quad mismatch")
    for fmt in ("fbx","glb"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        if fmt == "fbx":
            bpy.ops.import_scene.fbx(filepath=paths[fmt])
        else:
            bpy.ops.import_scene.gltf(filepath=paths[fmt], disable_bone_shape=True)
        parts = [o for o in bpy.context.scene.objects if o.type == "MESH"]
        check({o.name for o in parts} == {"Vest_Back","Vest_Front","Badge"}, f"{fmt} parts")
        for obj in parts:
            rig = obj.find_armature()
            check(rig and obj.data.uv_layers, f"{fmt} missing rig or UV")
            deform = {b.name for b in rig.data.bones if b.use_deform}
            for v in obj.data.vertices:
                weights = [g.weight for g in v.groups if obj.vertex_groups[g.group].name in deform and g.weight > 0]
                check(1 <= len(weights) <= 4 and abs(sum(weights)-1) < 1e-4, f"{fmt} malformed skin")
    (folder / "checked.json").write_text(json.dumps(sorted(paths)), encoding="utf-8")


def fail_first_launch():
    """Inject the worker exception at its process boundary, then run the actual CLI."""
    sys.path.insert(0, str(SCRIPTS))
    from loopwright import automation
    original = automation.launch

    def interrupted(folder, task):
        automation.launch = original
        raise RuntimeError("simulated first Blender exit")

    automation.launch = interrupted
    sys.argv = [str(RT), *sys.argv[2:]]
    runpy.run_path(str(RT), run_name="__main__")


def exercise(folder):
    sys.path.insert(0, str(SCRIPTS))
    from loopwright.config import find_blender

    exe = shutil.which(find_blender())
    check(exe, "Set BLENDER_BIN to the Blender executable")
    env = dict(os.environ, BLENDER_BIN=exe, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1",
               TEMP=str(folder), TMP=str(folder), TMPDIR=str(folder))
    for key in ("CONFIG","SCRIPTS","DATAFILES","EXTENSIONS"):
        env["BLENDER_USER_"+key] = str(folder / ("blender-"+key.lower()))
    blender = [exe, "-b", "--factory-startup", "--disable-autoexec", "--offline-mode",
               "--python-exit-code", "17", "--python"]
    python = [sys.executable, "-B", "-X", "utf8"]

    def execute(*command):
        proc = subprocess.run([str(x) for x in command], cwd=folder, env=env,
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=300,
                              encoding="utf-8", errors="replace")
        if proc.returncode:
            logs = [p.read_text(encoding="utf-8",errors="replace")[-1000:]
                    for p in folder.rglob("blender.log")]
            raise AssertionError(f"{command}: {proc.returncode}\n{proc.stdout[-3000:]}\n"
                                 f"{proc.stderr[-2000:]}\n{logs[-2:]}")
        return proc.stdout

    execute(*blender, HERE, "--", "budget", folder)
    execute(*python, ROOT / "examples" / "prepare.py", folder/"outfit")
    sample_jobs = read(folder/"outfit"/"jobs.json")
    check([j["mode"] for j in sample_jobs] == ["native", "garment"], "Unexpected demo modes")
    for sample in sample_jobs:
        for field in ("input", "target"):
            check((folder/"outfit"/sample[field]).is_file(), "Missing example asset")
    inputs = {p:hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.rglob("*.blend")}
    probe = subprocess.run([*python, str(RT), "edit", "subdivision.blend", "--mode", "audit",
                            "--views", "front", "--output", "probe", "--max-triangles", "20"],
                           cwd=folder, env=env, capture_output=True, timeout=120)
    check(probe.returncode==3, "Subdivision budget not enforced")
    report=read(folder/"probe"/"result.json")
    check(report["after"]["totals"]["triangles"]==12 and report["evaluated"]["totals"]["triangles"]==192
          and report["status"]=="draft" and report["score"]==0, "Invalid evaluated mesh checks")
    print("Evaluated budget caught 192 triangles behind a 12-triangle base mesh",flush=True)
    native = folder / "native"
    args = ["edit",folder/"outfit"/sample_jobs[0]["input"],"--target",folder/"outfit"/sample_jobs[0]["target"],"--mode","native",
            "--category","character","--output",native,"--views","front","--attempts","3","--retries","1"]
    execute(*python, HERE, "--fail-first", *args)
    state = read(native/"state.json")
    result = read(native/"result.json")
    check(state["errors"] == ["simulated first Blender exit"], state["errors"])
    first, second = state["history"][:2]
    check(first["attempt"] == second["attempt"] and first["folder"] != second["folder"],
          "interrupted attempt reused a partial output")
    metrics = result["metrics"]
    check(result["status"] == "verified" and result["readback"] and metrics["preserved"]
          and metrics["region"] == "face" and metrics["improvement"] > 0, metrics)
    execute(*python, RT, *args)
    check(read(native/"state.json")["history"] == state["history"], "resume repeated completed work")
    print("Native face fit, isolated worker restart and completed-job reuse passed", flush=True)

    manifest = [
        dict(mode="audit", input="outfit/Head.blend"),
        dict(mode="mesh", input=str(ROOT / "examples" / "sphere_high.obj"),
             topology="quads", reduce=True, faces=144, formats=["obj"]),
        dict(sample_jobs[1], input="outfit/"+sample_jobs[1]["input"], target="outfit/"+sample_jobs[1]["target"]),
    ]
    (folder/"jobs.json").write_text(json.dumps(manifest),encoding="utf-8")
    queue = folder/"queue"
    batch = ["batch","jobs.json","--output",queue,"--views","front","--attempts","1"]
    execute(*python, RT, *batch)
    results = json.loads(execute(*python, RT, "progress","--run",queue))
    check(results["phase"] == "complete" and len(results["jobs"]) == len(manifest), results)
    check(all(not Path(item["run"]).is_absolute() for item in results["jobs"]), "non-portable queue paths")
    runs = [folder / item["run"] for item in results["jobs"]]
    reports = [read(p/"result.json") for p in runs]
    check(all(r["status"] == "verified" and not r["accepted"] for r in reports), "unexpected batch status")
    audit, sphere, garment = reports
    # A grey clay highlight can equal the background. The foreground is the alpha plane.
    from PIL import Image
    with Image.open(next(v for v in audit["views"] if v.endswith("input_front.png"))) as front:
        check(front.mode=="RGBA" and front.getchannel("A").getextrema()==(0,255),
              "audit must preserve the silhouette independently of grey lighting")
    check(not audit["artifacts"] and sphere["metrics"]["quads"] == 144
          and sphere["metrics"]["reduced"], "audit or quad mesh output")
    g = garment["metrics"]
    check(g["verified_poses"] >= 2 and g["pose_status"] == "passed" and g["seam_pairs"] > 0
          and g["before"]["penetrating_samples"] > 0 and g["after"]["penetrating_samples"] == 0,
          "incomplete garment verification")
    prior = [read(p/"state.json")["history"] for p in runs]
    execute(*python, RT, *batch)
    check(prior == [read(p/"state.json")["history"] for p in runs], "batch resume repeated a job")
    print("Audit, 144-quad reduction, garment binding, pose checks and queue reuse passed",flush=True)

    files = {"native":result["output"]}
    for r in [sphere,garment]:
        for artifact in r["artifacts"]:
            if Path(artifact).suffix in {".obj",".fbx",".glb"}:
                files[Path(artifact).suffix[1:]] = artifact
    (folder/"exports.json").write_text(json.dumps(files),encoding="utf-8")
    execute(*blender, HERE, "--", "readback", folder)
    check(read(folder/"checked.json") == ["fbx","glb","native","obj"], "readback missing")
    check(all(hashlib.sha256(p.read_bytes()).hexdigest() == h for p,h in inputs.items()), "source changed")
    print("Native BLEND, OBJ, GLB and FBX actual re-import passed. Source assets unchanged.")


if __name__ == "__main__":
    if "--" in sys.argv:
        operation, directory = sys.argv[sys.argv.index("--")+1:]
        {"budget": make_budget_probe, "readback": readback}[operation](Path(directory))
    elif sys.argv[1:2] == ["--fail-first"]:
        fail_first_launch()
    else:
        # Keep nested atomic job paths under MAX_PATH in long Windows workspaces.
        with tempfile.TemporaryDirectory(prefix="lp-") as tmp:
            exercise(Path(tmp).resolve())
