# SPDX-License-Identifier: MIT
"""Compare native, unregistered RGB samples and optional outer silhouettes.

Coordinates are absolute in the original file, with the origin at the top left.
No exposure correction, rescaling, pose selection or measurement of identity.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from PIL import Image


MAX_SIDE = 4096
MAX_REGIONS = 64
MAX_MASK_PIXELS = 128 * 1024 * 1024
MAX_POINTS = 4096


def _window(window):
    if (not isinstance(window, (tuple, list)) or len(window) != 4
            or not all(type(v) is int for v in window)):
        raise ValueError("Use a four-integer [x, y, width, height] window")
    x, y, width, height = window
    if not (0 <= x < 2**31 and 0 <= y < 2**31 and
            1 <= width <= MAX_SIDE and 1 <= height <= MAX_SIDE):
        raise ValueError(f"Require a nonnegative origin and dimensions from 1 to {MAX_SIDE}")
    return x, y, width, height


def _groups(groups):
    if not isinstance(groups, dict) or not 1 <= len(groups) <= MAX_REGIONS:
        raise ValueError(f"Expected 1 to {MAX_REGIONS} named groups")
    seen = set()
    for name, value in groups.items():
        if not isinstance(name, str) or not name or name != name.strip() or name.casefold() in seen:
            raise ValueError("Expected unique, nonblank group names without surrounding spaces")
        seen.add(name.casefold())
        yield name, value


def _point(pt, window):
    if not isinstance(pt, (list, tuple)) or len(pt) != 2:
        raise ValueError("Expected [x, y] pairs")
    x, y, w, h = window
    if (not all(type(v) in (int, float) for v in pt)
            or not (x <= pt[0] <= x + w and y <= pt[1] <= y + h)):
        raise ValueError("Coordinates must be finite numbers inside the fixed window")
    return tuple(pt)


def _cross(a, b, c):
    return (b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0])


def _intersects(a, b, c, d):
    for i in (0, 1):
        if max(a[i], b[i]) < min(c[i], d[i]) or max(c[i], d[i]) < min(a[i], b[i]):
            return False
    return (_cross(a, b, c) * _cross(a, b, d) <= 0 and
            _cross(c, d, a) * _cross(c, d, b) <= 0)


def _polygon(shape, window):
    if not 3 <= len(shape) <= 256:
        raise ValueError("Expected a simple polygon with 3 to 256 vertices")
    pts = [_point(pt, window) for pt in shape]
    if len(set(pts)) != len(pts):
        raise ValueError("Repeated polygon vertex. The last edge closes automatically")
    edges = list(zip(pts, pts[1:] + pts[:1]))
    for i, (a, b) in enumerate(edges):
        c = pts[(i + 2) % len(pts)]
        if _cross(a, b, c) == 0 and sum((a[k]-b[k])*(c[k]-b[k]) for k in (0, 1)) > 0:
            raise ValueError("Overlapping adjacent polygon edges")
        for j in range(i + 2, len(edges)):
            if not (i == 0 and j == len(edges)-1) and _intersects(a, b, *edges[j]):
                raise ValueError("Nonadjacent polygon edges must not touch or intersect")
    return edges


def region_masks(window, regions):
    """Rasterize half-open rectangles and simple polygons at pixel centers."""
    x, y, width, height = _window(window)
    if isinstance(regions, dict) and len(regions) * width * height > MAX_MASK_PIXELS:
        raise ValueError("Region masks exceed the memory limit")
    xs, ys = np.arange(width) + x + .5, np.arange(height) + y + .5
    masks = {}
    for name, shape in _groups(regions):
        if not isinstance(shape, (list, tuple)):
            raise ValueError("A region must be a rectangle or polygon")
        if len(shape) == 4 and not isinstance(shape[0], (tuple, list)):
            a, b = _point(shape[:2], window)
            c, d = _point(shape[2:], window)
            mask = ((a <= xs) & (xs < c)) & ((b <= ys) & (ys < d))[:, None]
        else:
            edges = _polygon(shape, window)
            # Toggle at each exact scanline crossing. Using integer parity avoids
            # a temporary width x height float grid for every edge.
            changes = np.zeros((height, width + 1), np.uint8)
            for (a, b), (c, d) in edges:
                if b == d:
                    continue
                rows = np.flatnonzero((b > ys) != (d > ys))
                crossings = a + (ys[rows]-b)*(c-a)/(d-b)
                changes[rows, np.searchsorted(xs, crossings)] ^= 1
            np.bitwise_xor.accumulate(changes, axis=1, out=changes)
            mask = changes[:, :-1].view(np.bool_)
        if not mask.any():
            raise ValueError("Region has no pixel centers: " + name)
        masks[name] = mask
    return masks


def validate_contours(window, contours):
    """Check original-image annotations before launching a render."""
    x, y, w, h = _window(window)
    if contours is None or (isinstance(contours, dict) and not contours):
        return
    total = 0
    for name, spec in _groups(contours):
        if (not isinstance(spec, dict) or set(spec) != {"side", "points"}
                or spec["side"] not in ("left", "right", "top", "bottom")):
            raise ValueError("Each contour requires a side and points: " + name)
        if not isinstance(spec["points"], (list, tuple)) or not spec["points"]:
            raise ValueError("Missing contour points: " + name)
        total += len(spec["points"])
        if total > MAX_POINTS:
            raise ValueError("Too many contour points")
        seen = set()
        for value in spec["points"]:
            pt = _point(value, window)
            if pt[0] >= x+w or pt[1] >= y+h or pt in seen:
                raise ValueError("Expected distinct points inside the pixel window: " + name)
            seen.add(pt)


def _image(path, window, kind):
    """Check file encoding before Pillow can silently map a 16-bit PNG to RGB."""
    x, y, w, h = window
    with Path(path).open("rb") as stream:
        header = stream.read(26)
        stream.seek(0)
        with Image.open(stream) as image:
            if image.mode not in ("RGB", "RGBA") or getattr(image, "n_frames", 1) != 1:
                raise ValueError("Expected one RGB or RGBA image for " + kind)
            if image.format == "PNG":
                if len(header) < 26 or header[24] != 8 or header[25] not in (2, 6):
                    raise ValueError("Require true-color 8-bit PNG samples")
            elif kind != "source":
                raise ValueError("The render and matte must be PNG files")
            elif image.format == "TIFF" and any(v != 8 for v in image.tag_v2[258]):
                raise ValueError("Require 8-bit TIFF samples")
            if kind == "source":
                if x+w > image.width or y+h > image.height:
                    raise ValueError("Window outside source image")
                image = image.crop((x, y, x+w, y+h))
            elif image.size != (w, h):
                raise ValueError("Image dimensions differ from the fixed window")
            if kind == "matte":
                if image.mode != "RGBA":
                    raise ValueError("Use an RGBA8 silhouette matte")
                return np.asarray(image.getchannel("A")) >= 128
            # RGB PNGs may specify a transparent color via a tRNS chunk.
            if image.mode == "RGBA" or "transparency" in image.info:
                if image.convert("RGBA").getchannel("A").getextrema() != (255, 255):
                    raise ValueError("Transparent pixels in " + kind + " window")
            return np.asarray(image.convert("RGB"))


def source_pixels(path, window):
    """Read the fixed source rectangle as an unmodified (height, width, 3) uint8 array."""
    return _image(path, _window(window), "source")


def _stats(errors):
    worst = errors.max(axis=1)
    mae = float(errors.mean())
    return dict(pixels=len(errors), rgb_mae=round(mae, 7),
                normalized_rgb_percent=round(100 * (1 - mae / 255), 6),
                p95_channel_error=float(np.percentile(errors, 95)),
                all_rgb_equal_percent=round(100 * float((worst == 0).mean()), 5),
                all_rgb_within_5_percent=round(100 * float((worst <= 5).mean()), 5))


def _contour(mask, window, spec, scale):
    """Use the outward pixel boundary on each ray. Positive is right or down."""
    side = spec["side"]
    axis = 0 if side in ("left", "right") else 1
    far = side in ("right", "bottom")
    rows, valid = [], []
    missing = clipped = 0
    for point in spec["points"]:
        index = math.floor(point[1-axis]) - window[1-axis]
        ray = mask[index, :] if axis == 0 else mask[:, index]
        hits = np.flatnonzero(ray)
        row = dict(xy=list(point), observed_px=None, delta_px=None, delta_mm=None)
        if not hits.size:
            row["status"] = "missing"
            missing += 1
        elif ray[-1 if far else 0]:
            row["status"] = "clipped"
            clipped += 1
        else:
            edge = window[axis] + (int(hits[-1]) + 1 if far else int(hits[0]))
            delta = edge - point[axis]
            valid.append(delta)
            row.update(status="measured", observed_px=edge, delta_px=delta,
                       delta_mm=delta * scale if scale is not None else None)
        rows.append(row)
    mean = math.fsum(valid) / len(valid) if valid else None
    mae = math.fsum(map(abs, valid)) / len(valid) if valid else None
    return dict(diagnostic_only=True, side=side, count=len(rows), measured=len(valid),
                missing=missing, clipped=clipped, complete=len(valid) == len(rows),
                signed_mean_px=mean, mae_px=mae,
                signed_mean_mm=mean*scale if valid and scale is not None else None,
                mae_mm=mae*scale if valid and scale is not None else None, points=rows)


def measure(source_path, frame_path, window, regions, *, contours=None, matte_path=None, pixels_per_m=None):
    """Return RGB diagnostics and optional model-minus-source silhouette offsets."""
    window = _window(window)
    validate_contours(window, contours)
    if bool(contours) != (matte_path is not None):
        raise ValueError("Provide both contour points and a matching silhouette matte")
    if pixels_per_m is not None and (type(pixels_per_m) not in (int, float)
                                     or not 1 <= pixels_per_m <= 1e8):
        raise ValueError("Invalid pixels_per_m")
    if Path(source_path).samefile(frame_path):
        raise ValueError("Source and render must be separate files")
    masks = region_masks(window, regions)
    source = source_pixels(source_path, window)
    frame = _image(frame_path, window, "render")
    delta = np.subtract(frame, source, dtype=np.int16)
    np.abs(delta, out=delta)
    errors = delta.astype(np.uint8)
    del delta, source, frame
    results = {name: _stats(errors[mask]) for name, mask in masks.items()}
    outlines = {}
    if contours:
        matte = _image(matte_path, window, "matte")
        scale = None if pixels_per_m is None else 1000. / pixels_per_m
        outlines = {name: _contour(matte, window, spec, scale) for name, spec in contours.items()}
    return dict(regions=results, contours=outlines)
