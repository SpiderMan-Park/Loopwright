# SPDX-License-Identifier: MIT
"""A plan and explicit image manifest shared by planning, building and review."""
from __future__ import annotations
import json
from pathlib import Path
from .store import digest, dump, read, write
from .workflow import require, validate_plan
from .instructions import compose as prompt
from .config import STEP_SAFETY_CAP


def pretty(x):
    return json.dumps(x, ensure_ascii=False, indent=1)


def images(names):
    return prompt("images", paths="\n".join(f"{i}. {x}" for i,x in enumerate(names,1)))


def task_header(s):
    rules = {k: s["config"][k] for k in ("target_faces","face_limit","face_tolerance","strict_quads")}
    return "\n".join([f"Loopwright · revision {s['revision']} · round {s['round']}",
                      f"区域 / region: {s.get('region') or '待规划'}",
                      f"用户要求 / focus: {s.get('focus') or '按计划'}",
                      f"预算 / budget: {pretty(rules)}"])


def references(s):
    return [s["overlays"].get(view, src) for view, src in zip(s["config"]["views"], s["plan_sources"])]


def valid_image(p):
    with p.open("rb") as f:
        h = f.read(12)
    return ((p.suffix.lower() == ".png" and h.startswith(b"\x89PNG\r\n\x1a\n"))
            or (p.suffix.lower() in (".jpg",".jpeg") and h.startswith(b"\xff\xd8\xff"))
            or (p.suffix.lower() == ".webp" and h[:4] == b"RIFF" and h[8:12] == b"WEBP"))


def manifest(s):
    return {k: s[k] for k in ("input_id","config","focus")}


class Planning:
    def __init__(self, run, s, command):
        self.dir, self.s, self.command = run/"plan", s, command

    def refresh(self):
        s = self.s
        views = s["config"]["views"]
        s["plan_images"] = [s["overlays"][v] for v in views if v in s["overlays"]]
        src, overlays = s["plan_sources"], s["plan_images"]
        text = prompt("plan.inputs", n_renders=len(src), renders=[Path(p).stem for p in src],
                      overlays=[Path(p).stem for p in overlays], target_faces=s["config"]["target_faces"])
        path = self.dir/"planner_prompt.md"
        write(path, "\n\n".join([prompt("plan.rules"), task_header(s), images(src+overlays), text,
                                  prompt("plan.submit", cmd=self.command("plan-set"))]))
        return f"Planner prompt: {path}\n" + images(src+overlays)

    def render(self, bl):
        s = self.s
        require(s, "plan")
        cfg = s["config"]
        s["plan_sources"] = bl.preview("plan", 0, cfg["views"])
        s["overlays"] = {}
        for v in cfg["views"]:
            write(self.dir/f"overlay_prompt_{v}.txt", prompt("guide.draw",view=v,
                  target_faces=cfg["target_faces"])+"\n"+prompt("guide.adjust"))
        return self.refresh()

    def overlay(self, view, file, remove):
        s = self.s
        require(s, "plan")
        if not s["plan_sources"] or view not in s["config"]["views"]:
            raise ValueError("run detail plan-render first and select a configured view")
        if remove:
            s["overlays"].pop(view, None)
        else:
            raw = Path(file or "")
            if not raw.is_file() or not valid_image(raw):
                raise ValueError("overlays must be PNG, JPEG or WebP images")
            path = self.dir / f"plan_{view}{raw.suffix.lower()}"
            if path.resolve() != raw.resolve():
                write(path, raw.read_bytes())
            s["overlays"][view] = str(path)
        return self.refresh()

    def reuse(self, source):
        s = self.s
        require(s,"plan")
        src = Path(source).resolve()
        m = read(src/"manifest.json")
        for key in ("input_id","focus"):
            if s[key] != m.get(key):
                raise ValueError(f"{key} differs. Render and plan this input afresh.")
        if any(s["config"][k] != m["config"][k] for k in ("target_faces","face_limit","face_tolerance",
                                                        "strict_quads","views","render_resolution")):
            raise ValueError("plan views or face budget differ")
        plan = validate_plan(read(src/"plan.json"))
        if digest(src/"plan.json") != m["plan_id"]:
            raise ValueError("the stored plan changed")
        refs = m["files"]
        views = set(s["config"]["views"])
        expected = {f"high_{view}.png" for view in views}
        for view, name in m["overlays"].items():
            if view not in views or Path(name).stem != f"plan_{view}":
                raise ValueError("invalid plan overlay")
            expected.add(name)
        if not isinstance(refs, dict) or set(refs) != expected:
            raise ValueError("incomplete or unexpected plan images")
        pending = []
        for name, signature in refs.items():
            file = src/name
            if (not file.is_file() or file.resolve().parent != src or Path(name).name != name
                    or not valid_image(file) or digest(file) != signature):
                raise ValueError("invalid plan image")
            pending.append(file)
        for file in pending:
            write(self.dir/file.name, file.read_bytes())
        s["plan_sources"] = [str(self.dir/f"high_{v}.png") for v in s["config"]["views"]]
        s["overlays"] = {v:str(self.dir/n) for v,n in m["overlays"].items() if n in refs}
        self.refresh()
        self.accept(plan)

    def accept(self, plan):
        s = self.s
        require(s, "plan")
        validate_plan(plan)
        if not s["plan_sources"]:
            raise ValueError("run detail plan-render first")
        files = {Path(f).name:digest(Path(f)) for f in s["plan_sources"] + s["plan_images"]}
        dump(self.dir/"plan.json",plan)
        pid = digest(self.dir/"plan.json")
        dump(self.dir/"manifest.json", dict(**manifest(s), plan_id=pid, files=files,
                                            overlays={v:Path(p).name for v,p in s["overlays"].items()}))
        s.update(plan=plan,plan_id=pid,phase="build",round=1,half="+X" if plan["symmetry"]=="x" else None,
                 region=plan["build_steps"][0]["region"])

    def brief(self, short=False):
        s = self.s
        if s["phase"] == "plan":
            raise ValueError("No plan yet.")
        c = s["config"]
        sections = [task_header(s)]
        if not short:
            sections.extend([prompt("model.start", tool=self.command("tool"),tools=self.command("tools")),
                             prompt("model.rules",high="HighPoly",retopo="Retopo",edge=s["target_edge"],
                                    faces=c["target_faces"],center=tuple(s["center"]))])
        if s["round"] > 1:
            task = prompt("task.next",log=pretty(s["progress"][-6:]),stats=pretty(s.get("stats")),
                          review=pretty(dict(verdict=s.get("verdict"),gate=s.get("gate"),unresolved=s["violations"])))
        elif s["round_log"]:
            task = "已开始本轮。先检查 get_stats、chains 和 render，再从当前版本继续。"
        elif s["resume"]:
            task = prompt("task.resume",stats=pretty(s["initial_stats"]))
        else:
            task = prompt("task.begin")
        if s["round_log"]:
            task += "\n本轮编辑记录（包含回滚）\n" + pretty(s["round_log"])
        if s["focus"]:
            task += "\n"+prompt("task.focus",focus=s["focus"])
        sections.append(prompt("model.round", plan=pretty(s["plan"]) if not short else self.command("brief"),
                               label=images(references(s)), task=task))
        sections.append(f"steps: {s['steps_used']}/{c['max_react_steps'] or STEP_SAFETY_CAP}")
        return "\n\n".join(sections)


def critic_text(s, renders, stats):
    ref = references(s)
    log = "\n".join(f"{r['step']}. {r['tool']} {r['faces']:+d} faces {r['note']}" for r in s["round_log"])
    user = prompt("review.inputs", n_ref=len(ref), label="按视角选用草图或原始高模",
                  stats=pretty(stats), plan=pretty(s["plan"]), build_log=log or "(无编辑)")
    evidence = {k: v for k,v in s["review"].items() if k != "stats"}
    return "\n\n".join([prompt("review.rules"),task_header(s),images(ref+renders),user,
                        "建模者小结（仅供核实）\n" + s["summary"],pretty(evidence),prompt("review.output")])
