# SPDX-License-Identifier: MIT
"""Native-pixel portrait diagnostics. The material study is optional and separate."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from . import __version__, photo_input, photo_report, refine
from .config import PKG, find_blender
from .store import digest, dump, read


def commands(subs):
    p = subs.add_parser("photo", allow_abbrev=False,
                        help="Check native pixels and silhouettes against calibrated original photographs")
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--run", help="Retained face refinement, including all its check views")
    source.add_argument("--asset", help="Existing BLEND with calibrated cameras. Requires --spec")
    p.add_argument("--spec", help="Original views or custom measurement regions for --run")
    target = p.add_mutually_exclusive_group(required=True)
    target.add_argument("--output", help="New directory, outside any input run")
    target.add_argument("--verify", help="Recompute a saved study with the original source arguments")
    p.add_argument("--panels", action="store_true", help="Include private side-by-side original and render crops")
    p.add_argument("--samples", type=int, help="Cycles samples per view (default 32)")
    p.add_argument("--seed", type=int, help="Fixed Cycles seed (default 0)")
    p.add_argument("--repeat-samples", type=int, help="Repeat at seed + 1 and this sample count")
    p.add_argument("--target-rgb", type=float, help="Optional normalized colour threshold in percent, not identity")
    p.add_argument("--fit-material", nargs="+", metavar="MESH",
                   help="Fit a bounded diffuse correction on static meshes in a separate BLEND")
    p.add_argument("--fit-view", metavar="CAMERA", help="One fit view (default primary or sole fit view)")
    p.add_argument("--fit-region", help="One region to optimize (default face_box or sole region)")
    p.add_argument("--steps", type=int, help="Material trial limit, 1..24 (default 3)")
    p.add_argument("--max-gain", type=float, help="Reciprocal/symmetric pigment bound, 1.01..4 (default 2)")


def _options(a):
    samples = 32 if a.samples is None else a.samples
    seed = 0 if a.seed is None else a.seed
    for n in (samples, a.repeat_samples):
        if n is not None and (type(n) is not int or not 1 <= n <= 4096):
            raise ValueError("Use 1 to 4096 samples")
    if type(seed) is not int or not 0 <= seed <= 2147483646:
        raise ValueError("Invalid seed")
    if a.target_rgb is not None:
        refine.number(a.target_rgb, "target_rgb", 0., 100.)
    return dict(samples=samples, seed=seed, repeat_samples=a.repeat_samples, target_rgb=a.target_rgb, panels=a.panels)


def _launch(asset, directory, job):
    blender = shutil.which(find_blender())
    if not blender:
        raise ValueError("Set BLENDER_BIN to a Blender executable")
    request = directory / "request.json"
    dump(request, job)
    args = [blender, "-b", "--factory-startup", "--disable-autoexec", "--offline-mode", str(asset),
            "--python-exit-code", "19", "--python", str(PKG / "blender/photo_worker.py"), "--", str(request)]
    try:
        cp = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            timeout=3600, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Photo worker timed out") from exc
    if (directory / "error.txt").exists():
        raise ValueError((directory / "error.txt").read_text(encoding="utf8"))
    if cp.returncode or not (directory / "capture.json").exists():
        raise RuntimeError("Blender capture failed: " + cp.stdout.decode("utf8", "replace")[-1250:])
    return read(directory / "capture.json")


def _camera_request(view, i):
    names = ("camera", "centre", "pixels_per_m", "window", "locked", "matte_objects")
    return dict(index=i, matte=bool(view["contours"]), **{k:view[k] for k in names})


def _aligned(original, candidate, indices, packed=False):
    expected = [] if packed else original["dependencies"]
    if original["scene"] != candidate["scene"] or candidate["dependencies"] != expected:
        raise ValueError("Measurement scene or its dependencies changed")
    if indices:
        if any(original[k] != candidate[k] for k in ("blender", "device")):
            raise ValueError("Keep the renderer fixed across a study")
        if {n:original["cameras"][n] for n in indices} != candidate["cameras"]:
            raise ValueError("Calibrated capture changed between versions")


def _file(folder, name):
    path = folder / name
    if path.resolve().parent != folder or not path.is_file() or path.is_symlink():
        raise ValueError("Missing or redirected photo evidence: " + name)
    return path


def _check_frame(path, samples):
    """A render layer can silently override the requested Cycles sample budget."""
    from PIL import Image
    with Image.open(path) as img:
        if "File" in img.info:
            raise ValueError("Remove the source path stamp from render metadata")
        stamps = [v for k, v in img.info.items() if k.startswith("cycles.") and k.endswith(".samples")]
        if stamps and stamps != [str(samples)]:
            raise ValueError("Cycles sample count changed during capture")


def _observations(folder, protocol, sources):
    from .photo_metrics import measure
    rows = {}
    options = protocol["options"]
    for i, (view, src) in enumerate(zip(protocol["views"], sources, strict=True)):
        camera = view["camera"]
        path = _file(folder, f"view-{i:02}.png")
        matte = _file(folder, f"matte-{i:02}.png") if view["contours"] else None

        def evaluate(file, *, repeat=False):
            if digest(file) == view["source_sha256"]:
                raise ValueError("A captured file cannot double as the source")
            _check_frame(file, options["repeat_samples" if repeat else "samples"])
            info = measure(src, file, view["window"], view["regions"],
                           contours=None if repeat else view["contours"],
                           matte_path=None if repeat else matte, pixels_per_m=view["pixels_per_m"])
            if options["target_rgb"] is not None:
                for row in info["regions"].values():
                    row["meets_rgb_target"] = row["normalized_rgb_percent"] >= options["target_rgb"]
            return dict(file=file.name, sha256=digest(file), **info)

        result = evaluate(path)
        result.update(role=view["role"], source_sha256=view["source_sha256"])
        if matte:
            _check_frame(matte, options["samples"])
            result["matte"] = dict(file=matte.name, sha256=digest(matte))
        if options["repeat_samples"]:
            result["repeat"] = evaluate(_file(folder, f"repeat-{i:02}.png"), repeat=True)
        rows[camera] = result
    return rows


def _deltas(before, after):
    return {name:{key:round(after[name]["regions"][key]["rgb_mae"] - item["rgb_mae"], 7)
                  for key, item in view["regions"].items()} for name, view in before.items()}


def _copy_frames(staged, target, data):
    target.mkdir()
    for view in data.values():
        for item in (view, view.get("repeat"), view.get("matte")):
            if item:
                source = _file(staged, item["file"])
                if digest(source) != item["sha256"]:
                    raise ValueError("Captured image changed before publication")
                shutil.copyfile(source, target / source.name)


def _study(work, bundle, asset, sources, protocol):
    options, fit, views = (protocol[k] for k in ("options", "material", "views"))
    cams = [_camera_request(v, i) for i, v in enumerate(views)]
    names = [v["camera"] for v in views]
    neutral = work / "base"
    neutral.mkdir()
    job = dict(mode="base", options=options, views=cams)
    if fit:
        import numpy as np
        from .photo_metrics import region_masks
        idx = fit["index"]
        primary = views[idx]
        mask = region_masks(primary["window"], primary["regions"])[fit["region"]]
        np.save(neutral / "mask.npy", mask, allow_pickle=False)
        job.update(objects=fit["objects"], capture=idx)
    first = _launch(asset, neutral, job)
    if set(first["cameras"]) != set(names):
        raise ValueError("Incomplete photo capture")
    base = _observations(neutral, protocol, sources)
    _copy_frames(neutral, bundle / "Neutral", base)
    result = dict(capture=first, neutral=base)
    if not fit:
        return result

    from .photo_fit import optimize

    def trial(i, value):
        d = work / f"trial-{i:02}"
        d.mkdir()
        np.save(d / "gain.npy", value, allow_pickle=False)
        payload = dict(mode="trial", options=options, views=[cams[idx]], objects=fit["objects"],
                       max_gain=fit["max_gain"], gain=str(d / "gain.npy"))
        captured = _launch(asset, d, payload)
        _aligned(first, captured, [fit["camera"]])
        frame = _file(d, f"view-{idx:02}.png")
        _check_frame(frame, options["samples"])
        return frame

    summary, correction = optimize(fit, primary, sources[idx], neutral / f"view-{idx:02}.png",
                                   neutral / "rays.npz", trial)
    result["optimization"] = summary
    if correction is None:
        summary["status"] = "no_improvement"
        return result
    saved = work / "save"
    saved.mkdir()
    np.save(saved / "gain.npy", correction, allow_pickle=False)
    packaged = _launch(asset, saved, dict(mode="save", objects=fit["objects"], max_gain=fit["max_gain"],
                                        gain=str(saved / "gain.npy")))
    _aligned(first, packaged, [])
    model = _file(saved, "look.blend")
    # The selected gain field is frozen before check-view results are inspected.
    review = work / "readback"
    review.mkdir()
    capture = _launch(model, review, dict(mode="readback", options=options, views=cams))
    _aligned(first, capture, names, packed=True)
    look = _observations(review, protocol, sources)
    delta = _deltas(base, look)
    winner = delta[fit["camera"]][fit["region"]]
    if winner >= 0:
        summary["status"] = "readback_did_not_improve"
        return result
    summary["status"] = "retained"
    summary["selected_gain_bounds"] = [float(correction.min()), float(correction.max())]
    shutil.copyfile(model, bundle / "look.blend")
    _copy_frames(review, bundle / "Look", look)
    result.update(look=look, look_sha256=digest(model), look_capture=capture, geometry_unchanged=True,
                  packed_images=packaged["packed_count"], delta_rgb_mae=delta)
    return result


def _manifest(folder):
    files = {}
    for path in sorted(folder.rglob("*")):
        if path.is_symlink() or not path.resolve().is_relative_to(folder):
            raise ValueError("Redirected file inside study")
        if path.is_file() and path != folder / "files.json":
            files[path.relative_to(folder).as_posix()] = digest(path)
    return files


def _verify(folder, sources, current, asset):
    record = read(_file(folder, "files.json"))
    if not isinstance(record, dict) or record != _manifest(folder):
        raise ValueError("Missing, added or changed study files")
    protocol = read(_file(folder, "protocol.json"))
    report = read(_file(folder, "report.json"))
    if (protocol.get("version") != __version__ or report.get("version") != __version__ or
            report.get("protocol_sha256") != digest(folder / "protocol.json") or
            any(protocol.get(k) != value for k, value in current.items()) or
            report.get("accepted") is not False or report.get("diagnostic_only") is not True):
        raise ValueError("Study version, inputs or measurement protocol changed")
    if report["capture"]["dependencies"]:
        with tempfile.TemporaryDirectory(prefix="lw-dependencies-") as work:
            actual = _launch(asset, Path(work).resolve(), {"mode": "dependencies"})
        if actual["dependencies"] != report["capture"]["dependencies"]:
            raise ValueError("External Blender assets changed since measurement")
    for name in ("Neutral", "Look"):
        if name == "Look" and "look" not in report:
            continue
        sub = folder / name
        if sub.resolve().parent != folder or sub.is_symlink():
            raise ValueError("Unexpected evidence folder")
        if _observations(sub, protocol, sources) != report[name.lower()]:
            raise ValueError("Recorded measurements changed: " + name)
    if "look" in report:
        if (digest(_file(folder, "look.blend")) != report["look_sha256"] or
                _deltas(report["neutral"], report["look"]) != report["delta_rgb_mae"]):
            raise ValueError("Calibrated copy or measured deltas changed")
        _aligned(report["capture"], report["look_capture"], list(report["neutral"]), packed=True)
        settings = protocol["material"]
        if report["delta_rgb_mae"][settings["camera"]][settings["region"]] >= 0:
            raise ValueError("Retained material did not improve its fit region")
    if any(report.get(k) != v for k, v in photo_report.diagnostics(report, protocol).items()):
        raise ValueError("Per-view diagnostics changed")
    if photo_report.panels(folder, sources, report, protocol, verify=True) != report.get("panels"):
        raise ValueError("Photo comparison panels changed")
    return report


def run(a):
    asset, sources, current = photo_input.prepare(a)
    if a.verify:
        if a.panels or any(getattr(a, k) is not None for k in ("samples", "seed", "repeat_samples", "target_rgb",
                                                    "fit_material", "fit_view", "fit_region", "steps", "max_gain")):
            raise ValueError("Verification uses the recorded settings, supply only original input arguments")
        return _verify(Path(a.verify).expanduser().resolve(), sources, current, asset)
    requested = Path(a.output).expanduser()
    out = requested.resolve()
    if requested.is_symlink() or out.exists() or (a.run and out.is_relative_to(Path(a.run).expanduser().resolve())):
        raise ValueError("Choose a new photo directory outside the refinement run")
    fit = photo_input.fitting(current["views"], current["evidence"].get("primary"),
                              a.fit_material, a.fit_view, a.fit_region, a.steps, a.max_gain)
    protocol = dict(version=__version__, options=_options(a), material=fit, **current)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".photo-", dir=out.parent) as temp:
        work = Path(temp).resolve()
        bundle = work / "study"
        bundle.mkdir()
        dump(bundle / "protocol.json", protocol)
        data = _study(work, bundle, asset, sources, protocol)
        if (asset, sources, current) != photo_input.prepare(a):
            raise ValueError("Input selection or original files changed during capture")
        report = dict(version=__version__, diagnostic_only=True, accepted=False,
                      protocol_sha256=digest(bundle / "protocol.json"), **data,
                      **photo_report.diagnostics(data, protocol),
                      scope="Native RGB MAE and projected outer edges only. A repeat tests rendering noise, "
                            "not a new angle. Colour agreement is not identity or 3D accuracy. "
                            "A material fit can bake illumination. Check views never drive selection. "
                            "Positive look deltas indicate regression. Inspect hair, gaze and expression separately.")
        report["panels"] = photo_report.panels(bundle, sources, report, protocol)
        if any(digest(p) != v["source_sha256"] for p, v in zip(sources, current["views"], strict=True)):
            raise ValueError("Original photographs changed while preparing comparison evidence")
        dump(bundle / "report.json", report)
        dump(bundle / "files.json", _manifest(bundle))
        if requested.is_symlink() or requested.resolve() != out or out.exists():
            raise ValueError("Output directory was created during capture")
        bundle.rename(out)
    return report


def execute(a):
    report = run(a)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    final = "look" if "look" in report else "neutral"
    missed = any(final in item or final + "_repeat" in item for item in report["below_rgb_target"].values())
    failed = report.get("optimization", {}).get("status") in {"no_improvement", "readback_did_not_improve"}
    return 3 if report["incomplete_contours"] or missed or failed else 0
