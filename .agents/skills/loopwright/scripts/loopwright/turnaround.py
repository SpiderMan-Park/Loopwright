# SPDX-License-Identifier: MIT
"""Measure clean, orthographic standing silhouettes. Pillow only, no model service."""
from pathlib import Path
import re
from statistics import median

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps


_VIEWS = ("front", "side", "back")
_H = 512  # Shared crown-to-sole height. Never scale width independently.
_RUN = re.compile(rb"\xff+")
# Percentages down from the crown, plausible spans / height, robust quantile.
_BANDS = {
    "head":     (4, 11, .055, .22, .75),
    # In an A-pose the arms flare out just below the shoulders.
    "shoulder": (17, 23, .13, .39, .20),
    "waist":    (33, 39, .07, .32, .25),
    "hip":      (43, 49, .09, .35, .70),
    "depth":    (24, 38, .05, .28, .50),
}


def _foreground(path):
    with Image.open(path) as src:
        if src.width * src.height > 32_000_000 or getattr(src, "is_animated", False):
            raise ValueError("Use a single still image up to 32 megapixels.")
        img = ImageOps.exif_transpose(src).convert("RGBA")
    img.thumbnail((1600, 1600), Image.Resampling.BILINEAR)
    w, h = img.size
    edges = [(x, y) for x in range(w) for y in (0, h-1)]
    edges += [(x, y) for y in range(h) for x in (0, w-1)]
    border = [img.getpixel(p) for p in edges]
    bg = tuple(int(median(c)) for c in zip(*border))
    if bg[3] < 32:
        mode, signal, threshold = "alpha", img.getchannel("A"), 64
    else:
        mode, threshold = "flat_background", 18
        background = Image.new("RGBA", img.size, bg[:3]+(255,))
        diff = ImageChops.difference(Image.alpha_composite(background, img), background)
        r, g, b, _ = diff.split()
        signal = ImageChops.lighter(ImageChops.lighter(r, g), b)
    mask = signal.point(lambda x: 255 if x >= threshold else 0).filter(ImageFilter.MedianFilter(3))
    if sum(mask.getpixel(p) > 0 for p in edges) > .02 * len(edges):
        raise ValueError("Foreground cropped or background nonuniform. Leave clean margins.")
    box = mask.getbbox()
    if not box or box[3] - box[1] < 96:
        raise ValueError("Blank image or subject shorter than 96 pixels.")
    subject = mask.crop(box)
    ratio = subject.width / subject.height
    if not .045 <= ratio <= 1.4:
        raise ValueError("Expected an upright full-body view.")
    meta = dict(source=str(path), mode=mode, size=[w, h], bbox=list(box),
                touches_border=0 in box[:2] or box[2] == w or box[3] == h)
    return subject.resize((round(_H * ratio), _H), Image.Resampling.NEAREST), meta


def _rows(mask):
    """Half-open runs of foreground. Bridge only one-pixel raster gaps."""
    pixels = mask.tobytes()
    for y in range(_H):
        row = pixels[y * mask.width:(y+1) * mask.width]
        runs = []
        for m in _RUN.finditer(row):
            a, b = m.span()
            if runs and a - runs[-1][1] <= 1:
                a = runs.pop()[0]
            runs.append((a, b))
        yield runs


def _align(mask, meta):
    rows = list(_rows(mask))
    area = mask.histogram()[255] / _H**2
    if not .03 <= area <= .48 or sum(not row for row in rows) > 8:
        raise ValueError("Sparse, disconnected or implausibly broad silhouette.")
    if area * _H / mask.width > .98:
        raise ValueError("A featureless rectangle cannot establish body sections.")
    # Two repeated head-sized runs usually indicate a contact sheet, not one view.
    heads = rows[round(.04*_H):round(.11*_H)]
    if sum(sum(b-a >= .05*_H for a, b in row) > 1 for row in heads) > len(heads)/2:
        raise ValueError("Multiple head-sized silhouettes. Supply a single standing figure per image.")
    # Arms can shift the outer box. The broadest interval in mid-torso rows
    # estimates the body axis without averaging the left and right hands.
    trunk = [max(row, key=lambda p: p[1]-p[0]) for row in rows[128:220] if row]
    axis = round(median((a+b)/2 for a, b in trunk))
    if max(axis, mask.width-axis) > _H:
        raise ValueError("Off-centre silhouette extends outside the aligned frame.")
    aligned = Image.new("L", (2*_H, _H))
    aligned.paste(mask, (_H-axis, 0))
    meta.update(axis_from_left=round(axis/_H, 5), area=round(area, 5))
    return aligned


def _read(views, warnings, label):
    if not isinstance(views, dict) or set(views) != set(_VIEWS):
        raise ValueError("Expected exactly front, side and back image paths.")
    masks, info = {}, {}
    for name in _VIEWS:
        path = views[name]
        if not isinstance(path, (str, Path)) or not Path(path).is_file():
            raise ValueError(f"{label}/{name}: expected a readable local image.")
        try:
            subject, meta = _foreground(path)
            masks[name] = _align(subject, meta)
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            raise ValueError(f"{label}/{name}: {exc}") from exc
        info[name] = meta
        if meta["touches_border"]:
            warnings.append(f"{label}/{name} 轮廓触及画布边缘，请核实头顶与足底是否完整。")
    if masks["front"] == masks["side"] == masks["back"]:
        raise ValueError(f"{label}: three identical silhouettes cannot establish three views.")
    if masks["front"] == masks["back"]:
        warnings.append(f"{label} 正背轮廓完全相同，请核对视角。")
    if masks["side"] in (masks["front"], masks["back"]):
        warnings.append(f"{label} 侧面与正面或背面轮廓完全相同，请核对视角。")
    return masks, info


def _sample(mask):
    """Rows 1..99 from top, in full-height units. Do not span detached arms."""
    rows = list(_rows(mask))
    samples = []
    for pct in range(1, 100):
        runs = rows[round(pct * _H / 100)]
        middle = next(((a, b) for a, b in runs if a <= _H < b), None)
        samples.append(dict(from_top_pct=pct, runs=len(runs),
                            span=round((runs[-1][1]-runs[0][0])/_H, 5) if runs else None,
                            start=round((middle[0]-_H)/_H, 5) if middle else None,
                            center=round((middle[1]-middle[0])/_H, 5) if middle else None))
    return samples


def _measure(samples, key, rendered=False):
    start, end, low, high, q = _BANDS[key]
    if rendered and key=="head":
        high=.33  # Candidate hair and accessories may extend past the head parameter range.
    valid = [row for row in samples[start-1:end] if low <= (row["center"] or 0) <= high]
    if len(valid) < (end-start+2)//2:
        return None
    valid.sort(key=lambda row: row["center"])
    return valid[round((len(valid)-1)*q)]


def _save(image, folder, name):
    # Exclusive creation also protects source pictures and earlier reviews.
    root = Path(folder).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Expected an existing output directory.")
    for i in range(1000):
        path = root / (name + (f"_{i}" if i else "") + ".png")
        try:
            with path.open("xb") as stream:
                image.save(stream, "PNG")
            return str(path)
        except FileExistsError:
            continue
    raise ValueError("Choose another output directory.")


def _panel(masks, profile, selected):
    extent = max(abs(x-_H) for m in masks.values() for x in m.getbbox()[::2])
    half = max(112, extent + 24)
    out = Image.new("RGB", (6*half, _H+52), "#f5f6f8")
    draw = ImageDraw.Draw(out)
    for index, (name, mask) in enumerate(masks.items()):
        x = (2*index+1)*half
        clip = mask.crop((_H-half, 0, _H+half, _H))
        out.paste("#34475e", (x-half, 26, x+half, 26+_H), clip)
        draw.text((x-18, 6), name.upper(), fill="#243447")
        for key, row in selected[name].items():
            if key in profile:
                y = 26+round(row["from_top_pct"]*_H/100)
                left = x+round(row["start"]*_H)
                draw.line((left, y, left+round(row["center"]*_H)-1, y), fill="#ffab3b", width=3)
                draw.text((x+4, y-15), f"{key} {row['center']:.3f}", fill="#bd5100", stroke_width=1, stroke_fill="white")
    draw.text((8, _H+33), "Band estimates / full height. Outer silhouette includes clothing and hair.", fill="#243447")
    return out


def analyze(views: dict, folder: Path, *, rendered=False) -> dict:
    """Estimate visible widths, never infer hidden anatomy or a person's identity."""
    warnings, profile = [], {}
    masks, info = _read(views, warnings, "reference")
    samples = {name: _sample(mask) for name, mask in masks.items()}
    selected = {name: {key: _measure(rows, key, rendered) for key in _BANDS if (key == "depth") == (name == "side")}
                for name, rows in samples.items()}
    for key in ("head", "shoulder", "waist", "hip"):
        a, b = ((selected[name][key] or {}).get("center") for name in ("front", "back"))
        if not a or not b or abs(a-b) > .25*max(a, b):
            warnings.append(f"{key} 正背截面不足或相差超过 25%，已省略。")
        else:
            profile[key] = round((a+b)/2, 5)
    if len(profile) < 2:
        raise ValueError("Insufficient consistent head and torso sections across front and back.")
    if "head" in profile and "shoulder" in profile and profile["head"] >= .9 * profile["shoulder"]:
        warnings.append("头部与肩部宽度接近，请核对发型、头饰与姿势。")
    depth = (selected["side"]["depth"] or {}).get("center")
    if (not depth or masks["side"] in (masks["front"], masks["back"])
            or depth >= profile.get("shoulder", .39)):
        warnings.append("侧面躯干厚度无法可靠估计，已省略。")
    else:
        profile["depth"] = depth
    for name in ("front", "back"):
        if sum(r["runs"] >= 2 for r in samples[name][27:49]) < 3:
            warnings.append(f"{name} 上臂与躯干分离不足，衣物或手臂可能放大宽度。")
    return dict(profile=profile, warnings=warnings, confidence="low" if warnings else "high",
                units="visible full span / crown-to-sole height", samples=samples, selected=selected, views=info,
                bands={k: list(v[:2]) for k, v in _BANDS.items()},
                images=[_save(_panel(masks, profile, selected), folder, "turnaround_sections")] if not rendered else [])


def _outline_error(a, b):
    """Mean left and right outer contour offsets, in full-height units."""
    total = 0
    for p, q in zip(_rows(a), _rows(b)):
        if p and q:
            total += abs(p[0][0]-q[0][0]) + abs(p[-1][1]-q[-1][1])
        elif p or q:
            row = p or q
            total += row[-1][1]-row[0][0]
    return total/(2*_H**2)


def compare(views: dict, renders: dict, folder: Path) -> dict:
    """Height-normalized silhouette overlap only. This cannot score identity."""
    warnings, metrics, images = [], {}, []
    refs, _ = _read(views, warnings, "reference")
    outputs, _ = _read(renders, warnings, "render")
    for name in _VIEWS:
        a, b = refs[name], outputs[name]
        both, union = ImageChops.darker(a, b), ImageChops.lighter(a, b)
        iou = both.histogram()[255] / union.histogram()[255]
        left, _, right, _ = union.getbbox()
        frame = (max(0, left-24), 0, min(2*_H, right+24), _H)
        w = max(416, frame[2]-frame[0])
        overlay = Image.new("RGB", (w, _H+64), "#f5f6f8")
        x = (w-frame[2]+frame[0])//2
        for mask, color in ((a, "#009da7"), (b, "#eb682c"), (both, "#34475e")):
            overlay.paste(color, (x, 32, x+frame[2]-frame[0], 32+_H), mask.crop(frame))
        draw = ImageDraw.Draw(overlay)
        draw.text((10, 9), f"{name.upper()}    IoU {iou:.4f}    Silhouette only, no identity score", fill="#243447")
        for i, (color, text) in enumerate((("#009da7", "Reference only"), ("#eb682c", "Render only"), ("#34475e", "Overlap"))):
            x = 10+i*135
            draw.rectangle((x, _H+43, x+10, _H+53), fill=color)
            draw.text((x+16, _H+42), text, fill="#243447")
        path = _save(overlay, folder, "overlay_"+name)
        images.append(path)
        regions={}
        for region, y0, y1 in (("head",0,.20),("torso",.20,.57),("lower",.57,1)):
            box=(left,round(y0*_H),right,round(y1*_H))
            area=union.crop(box).histogram()[255]
            regions[region]=round(both.crop(box).histogram()[255]/area,6) if area else None
        metrics[name] = dict(iou=round(iou, 6), error=round(1-iou, 6),region_iou=regions,
                             outline_error=round(_outline_error(a, b), 6), overlay=path)
    mean = sum(v["iou"] for v in metrics.values()) / len(metrics)
    outline = sum(v["outline_error"] for v in metrics.values()) / len(metrics)
    return dict(mean_iou=round(mean, 6), mean_error=round(1-mean, 6), views=metrics,
                mean_outline_error=round(outline, 6), warnings=warnings, images=images,
                metric="error 为 1−IoU，outline_error 为两侧外轮廓横向平均偏差除以身高。不能据此判定身份相似度。")
