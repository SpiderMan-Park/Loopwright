# SPDX-License-Identifier: MIT
"""Offline project layout and CLI contracts. No Blender process is started."""
import contextlib
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / ".agents" / "skills" / "loopwright"
sys.dont_write_bytecode = True
sys.path.insert(0, str(SKILL / "scripts"))

from loopwright import __version__, automation
from loopwright.session import parser
from loopwright.store import RunStore

ROLES = {"lw-planner", "lw-reference", "lw-modeler", "lw-tech-art", "lw-critic"}


class ProjectTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        self.home = Path(tmp.name).resolve()
        os.chdir(self.home)

    def test_project_layout(self):
        self.assertEqual(__version__.split(".")[0], "2")
        for p in (ROOT / "AGENTS.md", SKILL / "SKILL.md", SKILL / "scripts/rt.py",
                  SKILL / "references/team.md", SKILL / "agents/openai.yaml"):
            self.assertTrue(p.is_file(), p)
        for p in (ROOT / "install.py", ROOT / "skills/loopwright"):
            self.assertFalse(p.exists(), p)
        agents = list((ROOT / ".codex/agents").glob("*.toml"))
        self.assertEqual({p.stem for p in agents}, ROLES)
        for p in agents:
            with self.subTest(role=p.stem):
                text = p.read_text(encoding="utf-8")
                if sys.version_info >= (3, 11):
                    import tomllib
                    fields = tomllib.loads(text)
                else:
                    # Python 3.10 has no TOML reader. Check the three string fields only.
                    fields = dict(re.findall(r'(?ms)^(\w+)\s*=\s*("{3}.*?"{3}|"[^"\n]*")\s*$', text))
                    fields = {k: v.strip('"') for k, v in fields.items()}
                self.assertEqual(fields["name"], p.stem)
                for key in ("description", "developer_instructions"):
                    self.assertTrue(fields[key].strip())
                self.assertFalse({"model", "model_reasoning_effort"} & fields.keys())

    def test_local_settings_are_relative_to_the_config_file(self):
        from loopwright import config, session

        folder = self.home / "skill with spaces"
        folder.mkdir()
        (folder / ".env").write_text(
            'BLENDER_BIN="tools/Blender App/blender"\n'
            'LOOPWRIGHT_FACE_TASK="models/face.task"\n'
            'LOOPWRIGHT_FACE_LIBS="models/libs"\n', encoding="utf-8")
        with patch.object(config, "SKILL", folder), patch.dict(os.environ):
            for key in ("BLENDER_BIN", "LOOPWRIGHT_FACE_TASK", "LOOPWRIGHT_FACE_LIBS"):
                os.environ.pop(key, None)
            binary = folder / "tools/Blender App/blender"
            self.assertEqual(Path(config.find_blender()), binary)
            self.assertEqual(config.resource("LOOPWRIGHT_FACE_TASK"), folder / "models/face.task")
            self.assertEqual(config.resource("LOOPWRIGHT_FACE_LIBS"), folder / "models/libs")
            with patch("shutil.which", return_value=str(binary)):
                report = session.doctor()
                self.assertEqual(report["blender"], binary.name)
                self.assertNotIn(str(folder), str(report))
            os.environ["BLENDER_BIN"] = "custom-blender"
            self.assertEqual(config.find_blender(), "custom-blender")

    def test_cli_paths_are_portable_without_modifying_resume_data(self):
        handle = self.home / "views" / "front image.png"
        report = {"job": {"workflow": {"images": {"front": str(handle)}}},
                  "jobs": [{"artifacts": [str(handle)], "run": str(handle.parent)}],
                  "brief": str(handle)}
        result = automation._cli_report(report)
        self.assertEqual(result["job"]["workflow"]["images"]["front"], "views/front image.png")
        self.assertEqual(result["jobs"][0], {"artifacts": ["views/front image.png"], "run": "views"})
        self.assertEqual(report["jobs"][0]["run"], str(handle.parent))
        self.assertEqual(result["brief"], str(handle))

    def test_procedural_inputs(self):
        import runpy

        examples = ROOT / "examples"
        generator = runpy.run_path(str(examples / "make_fixtures.py"))
        for key, width, total in (("sphere", 3, 5120), ("primate_head", 4, 24576)):
            with self.subTest(stem=key):
                model = generator[key]()
                self.assertEqual(len(model.faces), total)
                self.assertTrue(all(len(f) == width for f in model.faces))
                self.assertEqual(model.encode(), (examples / (key + "_high.obj")).read_bytes())

    def test_instruction_manifest(self):
        from loopwright.instructions import INSTRUCTIONS, sections

        self.assertEqual(len(INSTRUCTIONS), 16)
        self.assertIn("plan.rules", INSTRUCTIONS)
        with self.assertRaises(TypeError):
            INSTRUCTIONS["model.start"] = "modified"
        for path in (SKILL / "roles").glob("*.md"):
            (self.home / path.name).write_bytes(path.read_bytes())
        common = self.home / "common.md"
        self.assertEqual(sections(self.home), INSTRUCTIONS)
        common.write_bytes(common.read_bytes() * 2)
        with self.assertRaises(ValueError):
            sections(self.home)

    def test_public_license(self):
        self.assertTrue((ROOT / "LICENSE").read_text(encoding="utf-8").startswith("MIT License\n"))
        for folder in (SKILL / "scripts", ROOT / "tests"):
            for path in folder.rglob("*.py"):
                with self.subTest(module=path.name):
                    header = path.read_text(encoding="utf-8").splitlines()[:2]
                    self.assertIn("# SPDX-License-Identifier: MIT", header)

    def test_reject_retired_commands_and_abbreviations(self):
        cli = parser("rt")
        for args in (["auto", "part.obj"], ["tools"], ["edit", "part.obj", "--mode", "retopo"],
                     ["start", "part.obj", "--run", "r", "--faces", "144"],
                     ["detail", "plan-render", "--run", "r", "--overlay", "none"],
                     ["create", "--brief", "Test", "--det"], ["edit", "part.obj", "--det"],
                     ["reference", "--front", "a", "--side", "b", "--back", "c", "--det"],
                     ["batch", "examples", "--det"]):
            with self.subTest(args=args), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as err:
                    cli.parse_args(args)
                self.assertEqual(err.exception.code, 2)

    def test_old_session_is_rejected(self):
        store = RunStore(self.home)
        store.state.write_text('{"version":2}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "version"):
            store.load()

    def test_unknown_versions_cannot_resume_or_report_progress(self):
        (self.home/"state.json").write_text('{"phase":"running"}',encoding="utf-8")
        (self.home/"queue.json").write_text('{"version":"1","phase":"running","jobs":[]}',encoding="utf-8")
        self.assertEqual(automation.progress(self.home)["status"],"failed")
        with self.assertRaisesRegex(ValueError,"version"):
            automation.queue_progress(self.home)

    @patch("subprocess.Popen")
    def test_plan_does_not_write(self, spawn):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            args = parser("rt").parse_args(["create", "--brief", "蓝色外套", "--plan"])
            self.assertEqual(automation.execute(args), 0)
        plan = json.loads(out.getvalue())
        self.assertFalse(plan["job"]["reduce"])
        self.assertEqual(Path(plan["output"]).parent, Path("runs"))
        self.assertEqual({step["role"] for step in plan["steps"]}, ROLES)
        self.assertEqual(list(self.home.iterdir()), [])
        spawn.assert_not_called()

    @patch("subprocess.Popen")
    def test_detached_child_uses_reported_directory(self, spawn):
        argv = [str(SKILL / "scripts/rt.py"), "create", "--brief", "蓝色外套", "--detach"]
        spawn.return_value.pid = 123
        cli, out = parser("rt"), io.StringIO()
        with patch.object(sys, "argv", argv), contextlib.redirect_stdout(out):
            self.assertEqual(automation.execute(cli.parse_args(argv[1:])), 0)
        spawn.assert_called_once()
        command = spawn.call_args.args[0]
        child = cli.parse_args(command[command.index(argv[0]) + 1:])
        report = json.loads(out.getvalue())
        self.assertFalse(child.detach)
        self.assertFalse(Path(report["run"]).is_absolute())
        self.assertEqual(Path(child.output).resolve(), Path(report["run"]).resolve())
        self.assertEqual(Path(report["log"]).parent, Path(report["run"]))


if __name__ == "__main__":
    unittest.main()
