# SPDX-License-Identifier: MIT
"""Controller tests. Mock only the Blender process boundary."""
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/".agents"/"skills"/"loopwright"/"scripts"))
from loopwright import automation as auto
from loopwright.store import dump, read


def fixture(folder,task,score=.9,fail=False):
    data=dict(metrics={},score=score,failures=["budget"] if fail else [],
              artifacts=["model."+f for f in task["formats"]],views=["output_front.png"])
    for name in data["artifacts"]+data["views"]:
        (folder/name).write_bytes(b"fixture")
    dump(folder/"candidate.json",data)
    return data


class ControllerTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name)
        self.root=self.home/"out"
        self.mesh=self.home/"piece.obj"
        self.mesh.write_bytes(b"input A")
        self.other=self.home/"reference.obj"
        self.other.write_bytes(b"input B")

    def task(self,**kw):
        return auto.validate(dict(input=self.mesh.name,**kw),self.home)

    def quad_job(self):
        return self.task(mode="mesh",topology="quads",reduce=True,faces=144)

    def test_unattended_retry_uses_fallback_and_stops(self):
        tries=[]
        def invoke(p,j):
            tries.append(j["options"].get("auto_backend"))
            if len(tries)==1:
                raise RuntimeError("mesh process died")
            return fixture(p,j)
        job=self.quad_job()
        result=auto.run_one(job,self.root,launcher=invoke)
        self.assertEqual(tries,[None,"fallback"])
        self.assertEqual(result["status"],"verified")
        self.assertFalse(result["accepted"])
        again=auto.run_one(job,self.root,launcher=invoke)
        self.assertEqual(again["review_id"],result["review_id"])
        self.assertEqual(len(tries),2)

    def test_retry_does_not_enable_reduction(self):
        tries=[]
        def invoke(p,j):
            tries.append((j["topology"],j["reduce"],j["options"]))
            if len(tries)==1:
                raise RuntimeError("mesh process died")
            return fixture(p,j)
        result=auto.run_one(self.task(),self.root,launcher=invoke)
        self.assertEqual(tries,[("keep",False,{})]*2)
        self.assertEqual(result["status"],"verified")

    def test_interruption_budget_persists(self):
        def interrupt(p,j):
            raise KeyboardInterrupt()
        for _ in range(2):
            with self.assertRaises(KeyboardInterrupt):
                auto.run_one(self.task(retries=1),self.root,launcher=interrupt)
        result=auto.run_one(self.task(retries=1),self.root,launcher=interrupt)
        self.assertEqual(result["status"],"failed")
        self.assertEqual(result["attempts"],2)

    def test_only_intact_best_is_returned(self):
        def invoke(p,j):
            return fixture(p,j,score=[.7,.85,.6][j["attempt"]-1])
        job=self.task(mode="native",target=self.other.name)
        result=auto.run_one(job,self.root,launcher=invoke)
        self.assertEqual(result["score"],.85)
        Path(result["views"][0]).write_bytes(b"tampered")
        self.assertEqual(auto.progress(self.root)["status"],"failed")
        self.assertEqual(auto.run_one(job,self.root,launcher=invoke)["score"],.7)

    def test_no_failed_mesh_promoted(self):
        def invoke(p,j):
            return fixture(p,j,score=.99 if j["attempt"]==1 else .3,fail=j["attempt"]==1)
        result=auto.run_one(self.quad_job(),self.root,launcher=invoke)
        self.assertEqual(result["score"],.3)
        self.assertEqual(result["attempts"],2)

    def test_changed_input_invalidates_previous_round(self):
        def invoke(p,j):
            if j["attempt"]==2:
                self.other.write_bytes(b"different body")
            return fixture(p,j)
        job=self.task(mode="garment",target=self.other.name)
        result=auto.run_one(job,self.root,launcher=invoke)
        self.assertEqual(result["status"],"failed")
        self.assertIsNone(result["output"])

    def test_review_tied_to_source_and_result(self):
        job=self.task()
        result=auto.run_one(job,self.root,launcher=fixture)
        vote=dict(review_id=result["review_id"],sha256=result["sha256"],passed=True,score=9,summary="fixture")
        with self.assertRaisesRegex(ValueError,"Stale"):
            auto.judge(self.root,dict(vote,review_id="another"))
        self.assertTrue(auto.judge(self.root,vote)["accepted"])
        self.assertTrue(auto.run_one(job,self.root,launcher=fixture)["accepted"])
        self.mesh.write_bytes(b"modified")
        with self.assertRaises(ValueError):
            auto.judge(self.root,vote)
        with self.assertRaises(ValueError):
            auto.run_one(job,self.root,launcher=fixture)

    def test_quality_gate_cannot_be_overridden(self):
        result=auto.run_one(self.quad_job(),self.root,launcher=lambda p,j:fixture(p,j,fail=True))
        self.assertEqual(result["status"],"draft")
        self.assertEqual(result["attempts"],3)
        with self.assertRaisesRegex(ValueError,"override"):
            auto.judge(self.root,dict(passed=True,score=8,summary="fixture",sha256=result["sha256"],
                                      review_id=result["review_id"]))

    def test_input_contract(self):
        for opts in (dict(mode="garment"),dict(mode="native",target="piece.obj"),
                     dict(mode="mesh",options={"unknown":True}),dict(timeout=0),dict(retries=-1),
                     dict(strict_quads="false"),dict(formats=["../model"]),dict(face_tolerance=float("nan")),
                     dict(faces=300,face_limit=50,face_tolerance=10),dict(mode="audit",formats=["glb"])):
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                self.task(**opts)
        t=self.task(mode="garment",target="piece.obj",objects=["Shirt"],target_objects=["Skin"])
        self.assertEqual(t["target"],t["input"])

    def test_mesh_settings(self):
        for flags in ({},dict(mode="mesh"),dict(prompt="保留原拓扑"),dict(reduce=False)):
            job=self.task(**flags)
            self.assertEqual((job["mode"],job["topology"],job["faces"],job["reduce"]),
                             ("mesh","keep",None,False))
            self.assertEqual(job["formats"],["blend"])
        budget_only=self.task(faces=144)
        self.assertEqual((budget_only["topology"],budget_only["reduce"]),("keep",False))
        job=self.task(prompt="四边面，最多3万面，不减面")
        self.assertEqual((job["mode"],job["topology"],job["strict_quads"],job["face_limit"],job["reduce"]),
                         ("mesh","quads",True,30000,False))
        job=self.task(prompt="约 1500 三角面")
        self.assertEqual((job["faces"],job["face_tolerance"],job["reduce"]),(1500,5,False))
        self.assertNotEqual(auto.identity(job),auto.identity(self.task(prompt="约 1500 三角面",reduce=True)))
        for flags in (dict(topology="triangles",reduce=True),dict(mode="mesh",reduce=True,faces=2000),
                      dict(topology="quads",faces=100,max_triangles=199),dict(topology="triangles",strict_quads=True),
                      dict(topology="keep",reduce="false"),dict(mode="mesh",face_tolerance=0),
                      dict(mode="audit",prompt="全四边面"),dict(prompt="保留原网格",topology="quads"),
                      dict(prompt="不减面",reduce=True,topology="triangles",faces=20)):
            with self.subTest(flags=flags), self.assertRaises(ValueError):
                self.task(**flags)

    def test_mesh_batch_cannot_override_no_reduction(self):
        manifest=self.home/"mesh.json"
        dump(manifest,[dict(input="piece.obj",topology="triangles",reduce=True,faces=100),
                       dict(input="reference.obj",prompt="三角面，减到 100 面"),
                       dict(input="reference.obj",topology="keep")])
        with patch.object(auto,"launch",side_effect=fixture) as launch:
            q=auto.queue(manifest,self.root,{"mode":"mesh","reduce":False},False)
        self.assertEqual([x["status"] for x in q["jobs"]],["failed","failed","verified"])
        self.assertEqual(launch.call_count,1)
        for i,rule in enumerate((dict(topology="keep"),dict(prompt="保留原拓扑"))):
            with patch.object(auto,"launch",side_effect=fixture) as launch:
                q=auto.queue(manifest,self.home/f"keep{i}",rule,False)
            self.assertEqual([x["status"] for x in q["jobs"]],["failed","failed","verified"])
            self.assertEqual(launch.call_count,1)

    def test_profile_cannot_weaken_limits(self):
        a=auto.limits(dict(max_triangles=600,require_uv=True,max_influences=6),
                      dict(max_triangles=800,require_uv=False,max_influences=4))
        self.assertEqual(a,dict(max_triangles=600,require_uv=True,max_influences=4))
        for p in ({"max_triangles":True},{"require_uv":0},{"mode":"audit"}):
            with self.assertRaises(ValueError):
                auto.limits({},p)

    def test_manifest_isolates_bad_input(self):
        path=self.home/"jobs.json"
        dump(path,[dict(input="missing.obj"),dict(input="piece.obj"),dict(input="reference.obj",mode="audit")])
        with patch.object(auto,"launch",side_effect=fixture) as launch:
            for _ in range(2):
                result=auto.queue(path,self.root,{},False)
                self.assertEqual([r["status"] for r in result["jobs"]],["failed","verified","verified"])
            self.assertEqual(launch.call_count,2)

    def test_interruption_does_not_erase_best(self):
        def invoke(p,j):
            if j["attempt"]==1:
                return fixture(p,j,score=.63,fail=True)
            raise RuntimeError("timeout")
        result=auto.run_one(self.quad_job(),self.root,launcher=invoke)
        self.assertEqual((result["status"],result["score"],result["attempts"]),("draft",.63,3))

    def test_no_user_directory_overwrite(self):
        self.root.mkdir()
        (self.root/"model.blend").write_bytes(b"unrelated")
        with self.assertRaises(ValueError):
            auto.run_one(self.task(),self.root,launcher=fixture)
        self.assertEqual((self.root/"model.blend").read_bytes(),b"unrelated")

    def test_local_gltf_resources_affect_source_and_target_identity(self):
        path=self.home/"asset.gltf"
        buffer=self.home/"mesh 01.bin"
        image=self.home/"纹理 #1.png"
        buffer.write_bytes(b"1234")
        image.write_bytes(b"fixture")
        dump(path,dict(asset={"version":"2.0"},buffers=[{"uri":"mesh%2001.bin","byteLength":4}],
                       images=[{"uri":"%E7%BA%B9%E7%90%86%20%231.png"},{"bufferView":0},
                               {"uri":"data:image/png;base64,YQ=="}]))
        for task,dep in [(auto.validate(dict(input=path.name),self.home),buffer),
                         (self.task(mode="native",target=path.name),image)]:
            with self.subTest(resource=dep.name):
                out=self.home/("job-"+dep.stem)
                record=auto.run_one(task,out,launcher=fixture)
                self.assertEqual(auto.progress(out)["status"],"verified")
                dep.write_bytes(b"updated")
                self.assertNotEqual(record["id"],auto.identity(task))
                self.assertEqual(auto.progress(out)["status"],"failed")
                with self.assertRaisesRegex(ValueError,"changed"):
                    auto.run_one(task,out,launcher=fixture)

    def test_inline_assets_need_only_the_input_hash(self):
        inlined=self.home/"embedded.gltf"
        dump(inlined,dict(buffers=[{"uri":"data:application/octet-stream;base64,AAAA"}]))
        for path in (self.mesh,inlined):
            job=auto.validate(dict(input=path.name),self.home)
            previous=auto.canonical(dict(version=auto.__version__,config=job,files={str(path):auto.digest(path)}))
            self.assertEqual(auto.identity(job),previous)

    def test_glb_with_embedded_buffer_and_external_image(self):
        raw=json.dumps(dict(asset={"version":"2.0"},buffers=[{"byteLength":4}],
                            images=[{"uri":"color.png"}])).encode()
        raw+=b" "*(-len(raw)%4)
        blob=struct.pack("<I4s4s",4,b"BIN\0",b"abcd")
        path=self.home/"asset.glb"
        path.write_bytes(struct.pack("<4sIII4s",b"glTF",2,20+len(raw)+len(blob),len(raw),b"JSON")+raw+blob)
        image=self.home/"color.png"
        image.write_bytes(b"A")
        job=auto.validate(dict(input=path.name),self.home)
        key=auto.identity(job)
        image.write_bytes(b"B")
        self.assertNotEqual(key,auto.identity(job))

    def test_invalid_gltf_only_fails_its_own_row(self):
        bad=[{"buffers":[{"uri":"https://example.invalid/mesh.bin"}]},
             {"images":[{"uri":"//server/image.png"}]}, {"images":[{"uri":"%2F%2Fserver/file.png"}]},
             {"images":[{"uri":"missing.png"}]}, {"buffers":[{}]}, {"images":[{"uri":123}]},
             {"buffers":1},["not a document"]]
        files=[]
        for i,document in enumerate(bad):
            path=self.home/f"bad{i}.gltf"
            dump(path,document)
            files.append(dict(input=path.name))
        (self.home/"broken.gltf").write_text("{",encoding="utf-8")
        files.extend([dict(input="broken.gltf"),dict(input="piece.obj")])
        manifest=self.home/"jobs.json"
        dump(manifest,files)
        with patch.object(auto,"launch",side_effect=fixture) as launch:
            result=auto.queue(manifest,self.root,{},False)
        self.assertEqual([x["status"] for x in result["jobs"]],["failed"]*(len(files)-1)+["verified"])
        self.assertEqual(launch.call_count,1)

    def test_resource_disappearing_before_publication_cannot_reuse_previous_candidate(self):
        image=self.home/"color.png"
        image.write_bytes(b"texture")
        path=self.home/"body.gltf"
        dump(path,dict(images=[{"uri":"color.png"}]))
        def launch(folder,job):
            if job["attempt"]==2:
                image.rename(self.home/"moved.png")
            return fixture(folder,job)
        report=auto.run_one(self.task(mode="garment",target=path.name),self.root,launcher=launch)
        self.assertEqual(report["status"],"failed")
        self.assertIsNone(report["output"])
        self.assertFalse(auto.progress(self.root)["accepted"])

    def test_batch_audit_conflict_never_starts_a_model_worker(self):
        path=self.home/"jobs.json"
        dump(path,[dict(input="piece.obj",mode="mesh",topology="quads",reduce=True,faces=144),dict(input="piece.obj"),
                   dict(input="reference.obj",mode="audit")])
        with patch.object(auto,"launch",side_effect=fixture) as launch:
            q=auto.queue(path,self.root,{"mode":"audit"},False)
        self.assertEqual([r["status"] for r in q["jobs"]],["failed","verified","verified"])
        self.assertIn("--mode audit",q["jobs"][0]["errors"][0])
        self.assertEqual([c.args[1]["mode"] for c in launch.call_args_list],["audit","audit"])
        self.assertFalse(list(self.root.rglob("model.*")))

    def test_progress_isolates_corrupt_queue_rows_and_removes_stale_paths(self):
        manifest=self.home/"jobs.json"
        items=[dict(input="piece.obj",focus=str(i)) for i in range(8)]
        items[0]["input"]="reference.obj"
        dump(manifest,items)
        with patch.object(auto,"launch",side_effect=fixture):
            queue=auto.queue(manifest,self.root,{},False)
        rows=queue["jobs"]
        self.other.rename(self.home/"moved.obj")
        Path(rows[1]["views"][0]).write_bytes(b"changed")
        Path(rows[2]["run"],"result.json").rename(self.home/"old-result.json")
        Path(rows[3]["run"],"state.json").write_bytes(b"{")
        path=Path(rows[4]["run"],"result.json")
        dump(path,dict(read(path),output=str(self.home/"old-model.blend")))
        rows[5]["run"]=str(self.home)
        rows[6]=None
        dump(self.root/"queue.json",queue)
        refreshed=auto.queue_progress(self.root)
        for item in refreshed["jobs"][:-1]:
            self.assertEqual(item["status"],"failed")
            self.assertIsNone(item["output"])
            self.assertFalse(item["accepted"])
            self.assertFalse({"views","review_id","sha256","artifacts"} & set(item))
        self.assertEqual(refreshed["jobs"][-1],rows[-1])


class PublicExamples(unittest.TestCase):
    def test_readme_navigation_and_commands(self):
        import re
        import shlex
        from loopwright.session import parser

        languages = [
            ("English", "README.md"),
            ("Deutsch", "README.de.md"),
            ("Español", "README.es.md"),
            ("Français", "README.fr.md"),
            ("Italiano", "README.it.md"),
            ("日本語", "README.ja.md"),
            ("한국어", "README.ko.md"),
            ("Polski", "README.pl.md"),
            ("Português do Brasil", "README.pt-BR.md"),
            ("Русский", "README.ru.md"),
            ("简体中文", "README.zh-CN.md"),
        ]
        links = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
        examples = None
        for _, name in languages:
            with self.subTest(readme=name):
                text = (ROOT / name).read_text(encoding="utf-8")
                self.assertEqual(text.splitlines()[0], "# Loopwright")
                self.assertEqual(links.findall(text.splitlines()[2]), languages)
                self.assertIn("[MIT](LICENSE)", text)
                for _, target in links.findall(text):
                    path = Path(target.split("#", 1)[0])
                    self.assertFalse(path.is_absolute(), target)
                    self.assertTrue((ROOT / path).resolve().is_relative_to(ROOT), target)
                    self.assertTrue((ROOT / path).is_file(), target)
                commands = [line for block in re.findall(r"```sh\n(.*?)```", text, re.DOTALL)
                            for line in block.splitlines() if line.strip()]
                self.assertTrue(commands)
                if name == "README.md":
                    examples = commands
                self.assertEqual(commands, examples)
        for example in examples:
            executable, script, *args = shlex.split(example)
            self.assertEqual(executable, "python")
            if script == "-m":
                self.assertEqual(args, ["pip", "install", "-r", "requirements.txt"])
                self.assertTrue((ROOT / args[-1]).is_file())
            else:
                self.assertEqual(script, ".agents/skills/loopwright/scripts/rt.py")
                self.assertTrue((ROOT / script).is_file())
                parser("rt").parse_args(args)

    def test_demo_manifest_and_profile(self):
        folder = ROOT / "examples"
        jobs = [auto.validate(item,folder) for item in read(folder/"jobs.json")]
        self.assertEqual({job["mode"] for job in jobs},{"mesh","audit"})
        mesh=[j for j in jobs if j["mode"]=="mesh"]
        self.assertEqual([j["faces"] for j in mesh],[192,144])
        for job in mesh:
            self.assertEqual((job["topology"],job["reduce"],job["face_tolerance"]),("quads",True,0))
            self.assertIn("obj",job["formats"])
        limits = auto.limits({}, read(folder/"rigged.profile.json"))
        self.assertTrue(limits["require_uv"] and limits["require_rig"])


if __name__=="__main__":
    unittest.main()
