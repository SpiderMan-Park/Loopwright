# SPDX-License-Identifier: MIT
"""Measure an existing edit or audit candidate against an independent turnaround."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path

from . import __version__, automation, character_flow, convergence
from .store import digest, dump, read


def commands(subs):
    p = subs.add_parser("compare", allow_abbrev=False,
                        help="Compare verified edit views with an independent turnaround")
    p.add_argument("--run", required=True, help="Completed edit run with front, side and back renders")
    inputs = p.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--ortho", help="Verified orthographic preparation directory")
    inputs.add_argument("--front", help="Independent front image, requires --side and --back")
    p.add_argument("--side")
    p.add_argument("--back")
    p.add_argument("--side-view", choices=("left", "right"), help="Defaults to the ortho record or left")
    p.add_argument("--output", required=True, help="New comparison directory")


def _references(a):
    originals = {}
    source = {}
    if a.ortho:
        if a.side or a.back or a.front:
            raise ValueError("Use either --ortho or three explicit views")
        folder = Path(a.ortho).expanduser().resolve()
        record = character_flow.verify_ortho(folder)
        if a.side_view and a.side_view != record["side_view"]:
            raise ValueError("Side orientation conflicts with ortho record")
        side = record["side_view"]
        paths = {v: (folder / (v + ".png")).resolve() for v in convergence.VIEWS}
        originals = {(Path(record["source_dir"]) / k).resolve(): v for k, v in record["sources"].items()}
        originals.update({Path(k).resolve(): v for k, v in record["inputs"].items()})
        source = dict(ortho_dir=str(folder), ortho_id=digest(folder / "ortho.json"),
                      warnings=record.get("warnings", []))
    else:
        if not all(getattr(a, v) for v in convergence.VIEWS):
            raise ValueError("Provide --front, --side and --back")
        paths = {v: Path(getattr(a, v)).expanduser().resolve() for v in convergence.VIEWS}
        side = a.side_view or "left"
    if len(set(paths.values())) != 3 or not all(p.is_file() for p in paths.values()):
        raise ValueError("Supply three distinct existing references")
    source.update(side_view=side, images={k: str(v) for k, v in paths.items()},
                  hashes={k: digest(v) for k, v in paths.items()})
    originals.update({p: source["hashes"][k] for k, p in paths.items()})
    return source, originals


def _candidate(root, side):
    result = automation.progress(root)
    if (result.get("status") not in {"verified", "accepted"} or result.get("failures") != []
            or result.get("workflow", {}).get("route") != "edit"):
        raise ValueError("Use a complete, verified edit run with unchanged inputs and outputs")
    job = read(root / "state.json")["job"]
    if result["mode"] != job["mode"] or job["workflow"]["route"] != "edit":
        raise ValueError("Edit mode or workflow changed")
    audit = job["mode"] == "audit"
    prefix = "input" if audit else "output"
    primary = Path(result["output"]).resolve()
    folder = primary.parent
    if (folder.parent != root or primary.name != ("candidate.json" if audit else "model.blend")
            or digest(primary) != result["sha256"]):
        raise ValueError("Invalid primary candidate")
    # A file in the directory is not evidence unless the same candidate recorded it.
    recorded = {}
    for name in result["views"]:
        path = Path(name).resolve()
        if (path.parent != folder or Path(name).is_symlink()
                or digest(path) != result["hashes"].get(f"{folder.name}/{path.name}")):
            raise ValueError("View does not belong to the verified candidate")
        recorded[path.name] = path
    renders = {}
    for key, view in dict(character_flow.VIEWS, side=side).items():
        name = f"{prefix}_{view}.png"
        if name not in recorded or view not in job["views"]:
            raise ValueError(f"Missing verified {name}. Repeat edit with --views front,{side},back")
        renders[key] = str(recorded[name])
    model = Path(result["input"]) if audit else primary
    return result, model, renders, recorded


def _independent(originals, recorded):
    """Catch both direct copies and identical decoded images with changed PNG metadata."""
    from PIL import Image
    def pixels(im):
        return im.size, hashlib.sha256(im.convert("RGBA").tobytes()).digest()
    hashes = set()
    rendered = set()
    for path in recorded.values():
        hashes.add(digest(path))
        with Image.open(path) as im:
            rendered.add(pixels(im))
    sizes = {size for size, _ in rendered}
    for path, signature in originals.items():
        if signature in hashes:
            raise ValueError("A render from the same run cannot be a reference: " + path.name)
        with Image.open(path) as im:
            if im.size in sizes and pixels(im) in rendered:
                raise ValueError("Reference has the same pixels as a candidate render: " + path.name)


def run(a):
    try:
        from .turnaround import analyze, compare
    except ImportError as exc:
        raise ValueError("Install Pillow >= 9.1 to compare views") from exc
    root = Path(a.run).expanduser().resolve()
    out = Path(a.output).expanduser().resolve()
    if out.exists():
        raise ValueError("Choose a new comparison directory")
    source, originals = _references(a)
    result, model, renders, recorded = _candidate(root, source["side_view"])
    _independent(originals, recorded)
    model_hash = digest(model)
    render_hashes = {k: digest(Path(v)) for k, v in renders.items()}
    out.mkdir(parents=True, exist_ok=False)
    comparison = compare(source["images"], renders, out)
    warnings = [*source.get("warnings", []), *comparison["warnings"]]
    # A cloak can hide torso sections while still leaving a measurable outline.
    def sections(paths, rendered):
        try:
            data = analyze(paths, out, rendered=rendered)
            label = "Render" if rendered else "Reference"
            warnings.extend(label + " / " + item.replace("reference ", "") for item in data["warnings"])
            return data
        except ValueError as exc:
            warnings.append(("Render" if rendered else "Reference") + " sections unavailable: " + str(exc))
            return dict(profile={}, confidence="low", images=[])
    target = sections(source["images"], False)
    actual = sections(renders, True)
    measure = dict(profile=target["profile"], confidence="low" if warnings else "high", explicit={})
    fit = convergence.assess(measure, comparison, actual["profile"], dict(convergence.DEFAULTS))
    if (_references(a) != (source, originals) or digest(model) != model_hash
            or automation.progress(root) != result):
        raise ValueError("Run or references changed during comparison")
    report = dict(version=__version__, report=str(out / "report.json"), run=str(root), mode=result["mode"],
                  review_id=result["review_id"], sha256=result["sha256"], asset=str(model),
                  asset_sha256=model_hash, source=source, renders=renders, render_hashes=render_hashes,
                  views=comparison["views"], images=comparison["images"] + target["images"],
                  mean_iou=comparison["mean_iou"], mean_outline_error=comparison["mean_outline_error"],
                  metric=comparison["metric"], warnings=list(dict.fromkeys(warnings)),
                  fit=fit, local_review=convergence.local_review(fit),
                  silhouette_met=fit["target_met"], accepted=False)
    dump(out / "report.json", report)
    return report


def execute(a):
    report = run(a)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["silhouette_met"] else 3
