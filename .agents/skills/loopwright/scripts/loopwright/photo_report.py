# SPDX-License-Identifier: MIT
"""Recomputable, role-separated diagnostics. Panels contain private original pixels only by request."""
from __future__ import annotations

from .store import digest


def _complete(row):
    return [name for name, item in row["contours"].items() if not item["complete"]]


def diagnostics(report, protocol):
    """Record failures by region. Never pool check views or transform these into acceptance."""
    regressions = {"fit": {}, "check": {}}
    incomplete = {}
    over = {}
    for camera, view in report["neutral"].items():
        places = {"neutral": view}
        if "look" in report:
            places["look"] = report["look"][camera]
            changes = report["delta_rgb_mae"][camera]
            worse = {name: value for name, value in changes.items() if value > 0}
            if worse:
                regressions[view["role"]][camera] = worse
        for key, frame in places.items():
            missing = _complete(frame)
            if missing:
                incomplete.setdefault(camera, {})[key] = missing
            for name, item in [(key, frame), (key + "_repeat", frame.get("repeat"))]:
                if item is None:
                    continue
                failed = [n for n, r in item["regions"].items() if r.get("meets_rgb_target") is False]
                if failed:
                    over.setdefault(camera, {})[name] = failed
    return dict(missing_check=not any(v["role"] == "check" for v in protocol["views"]),
                incomplete_contours=incomplete, below_rgb_target=over, regressions_rgb_mae=regressions)


def panels(folder, sources, report, protocol, *, verify=False):
    """Place each untouched integer sample once. No interpolation, overlay, or colour transforms."""
    from PIL import Image
    from .photo_metrics import source_pixels
    if not protocol["options"]["panels"]:
        return {}
    target = folder / "Panels"
    if not verify:
        target.mkdir()
    result = {}
    for i, (view, source) in enumerate(zip(protocol["views"], sources, strict=True)):
        camera = view["camera"]
        x, y, w, h = view["window"]
        order = ["source", "neutral"] + (["look"] if "look" in report else [])
        plate = Image.new("RGB", (w * len(order), h))
        plate.paste(Image.fromarray(source_pixels(source, view["window"])), (0, 0))
        for col, name in enumerate(order[1:], 1):
            with Image.open(folder / name.title() / f"view-{i:02}.png") as frame:
                plate.paste(frame.convert("RGB"), (col * w, 0))
        out = target / f"view-{i:02}.png"
        if verify:
            with Image.open(out) as saved:
                if (saved.mode != "RGB" or saved.size != plate.size or saved.format != "PNG"
                        or saved.tobytes() != plate.tobytes()):
                    raise ValueError("Comparison pixels changed for " + camera)
        else:
            plate.save(out, "PNG")
        result[camera] = dict(file=out.relative_to(folder).as_posix(), columns=order, width_per_column=w,
                              height=h, sha256=digest(out))
    return result
