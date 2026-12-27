# SPDX-License-Identifier: MIT
"""Structured quad charts for boxes, sheets, rounded solids and two-ended sleeves."""
from __future__ import annotations

import math

import bmesh
import numpy as np
from mathutils import Vector


def perimeter(loop):
    return float(np.linalg.norm(np.roll(loop, -1, axis=0) - loop, axis=1).sum())


def samples(loop, n):
    p = np.vstack((loop, loop[0]))
    lengths = np.r_[0., np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))]
    if lengths[-1] <= 0:
        raise ValueError("零长边界")
    steps = np.arange(n) * (lengths[-1] / n)
    return np.column_stack([np.interp(steps, lengths, axis) for axis in p.T])


def identify(s):
    if not s.clean or s.shells != 1:
        return None
    x, y, z = s.extent
    if len(s.rims) == 2 and s.euler == 0:
        a, b = s.rims
        if np.linalg.norm(a.mean(axis=0) - b.mean(axis=0)) > .08:
            return "sleeve"
    if len(s.rims) == 1 and s.euler == 1 and min(s.extent) < 1e-5:
        if abs(s.area - x*y - y*z - z*x) < 1e-4 * s.area:
            return "sheet"
    if not s.rims and s.euler == 2:
        if abs(s.area - 2*(x*y + y*z + z*x)) < 1e-5 * s.area:
            return "box"
        if min(s.extent) > 1e-6:
            r = np.linalg.norm(s.coords / (s.extent*.5), axis=1)
            if r.min() > .975 and r.max() < 1.025 and len(r) > 32:
                return "ellipsoid"
    return None


def _cost(faces, wanted, shape, hard):
    return ((faces > wanted and hard), abs(faces - wanted) / wanted + .04 * shape, shape)


def _dimensions(lengths, wanted, closed, hard, min_u=1):
    """Search nearby integer row counts. Penalize anisotropic cells and cap overshoot."""
    widths = np.asarray(lengths)
    area = sum(widths[i] * widths[i-1] for i in range(3)) * 2 if closed else math.prod(widths)
    estimate = widths * math.sqrt(wanted / max(area, 1e-16))

    def near(value, lower=1):
        c = min(wanted, int(round(value)))
        return range(max(lower, c - 7), max(lower, c + 7) + 1)

    candidates = []
    for a in near(estimate[0], min_u):
        for b in near(estimate[1]) if closed else (1,):
            target = (wanted / 2 - a*b) / (a+b) if closed else wanted / a
            for c in {max(1, math.floor(target)), max(1, math.ceil(target))}:
                dims = (a,b,c) if closed else (a,c)
                f = 2*(a*b+b*c+a*c) if closed else a*c
                resolution = [width / n for width, n in zip(widths, dims)]
                shape = math.log(max(resolution) / max(min(resolution), 1e-12))
                candidates.append((_cost(f,wanted,shape,hard), dims))
    return min(candidates)[1]


def _shell(s, bm, wanted, hard, kind):
    closed = kind != "sheet"
    axes = sorted(range(3), key=lambda i: -s.extent[i])
    dims = [0,0,0]
    for axis, count in zip(axes, _dimensions(s.extent[axes if closed else axes[:2]], wanted, closed, hard)):
        dims[axis] = count
    vertices = {}

    def at(key):
        key = tuple(key)
        if key not in vertices:
            p = (np.array(key) / np.maximum(dims, 1) - .5) * s.extent
            if kind == "ellipsoid":
                ray = Vector(np.tan(p / s.extent * math.pi / 2) * s.extent).normalized()
                hit = s.bvh.ray_cast(Vector((0,0,0)), ray)[0]
                if hit is None:
                    raise ValueError("椭球中心射线未命中")
                p = hit
            vertices[key] = bm.verts.new(p)
        return vertices[key]

    for axis in range(3) if closed else (axes[-1],):
        u, v = (axis+1)%3, (axis+2)%3
        for side in (0, dims[axis]) if closed else (0,):
            for i in range(dims[u]):
                for j in range(dims[v]):
                    corners = []
                    for du, dv in ((0,0),(1,0),(1,1),(0,1)):
                        key = [0,0,0]
                        key[axis], key[u], key[v] = side, i+du, j+dv
                        corners.append(at(key))
                    bm.faces.new(corners if side else corners[::-1])


def _sleeve(s, bm, wanted, hard):
    a, b = s.rims
    width = .5 * (perimeter(a) + perimeter(b))
    n, rows = _dimensions((width, s.area / width), wanted, False, hard, min_u=4)
    a, b = samples(a, n), samples(b, n)
    # Both orderings and all cyclic shifts, via circular correlation.
    def match(points):
        corr = np.fft.irfft(np.fft.rfft(a, axis=0) * np.fft.rfft(points, axis=0).conj(), n=n, axis=0)
        return np.roll(points, int(np.argmax(corr.sum(axis=1))), axis=0)
    b = min((match(b), match(b[::-1])), key=lambda q: np.sum((a-q)**2))
    last = []
    for j in range(rows+1):
        blend = j/rows
        pts = (1-blend)*a + blend*b
        if 0 < j < rows:
            pts = [s.bvh.find_nearest(Vector(p))[0] for p in pts]
        this = [bm.verts.new(p) for p in pts]
        if last:
            for i in range(n):
                bm.faces.new([last[i-1],last[i],this[i],this[i-1]])
        last = this


def chart(s, wanted, hard):
    bm = bmesh.new()
    try:
        if s.chart == "sleeve":
            _sleeve(s, bm, wanted, hard)
        else:
            _shell(s, bm, wanted, hard, s.chart)
        return bm
    except Exception:
        bm.free()
        raise
