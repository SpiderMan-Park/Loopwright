# SPDX-License-Identifier: MIT
"""Bounded inverse diffuse fitting from a single registered fit view.

The observation map contains ray intersections and barycentric weights, never a
camera-dependent shader. No new UVs, image textures or geometry are generated.
"""
from __future__ import annotations

import numpy as np
from .photo_metrics import region_masks, source_pixels


def _linear(samples):
    v = samples.astype(np.float32) / 255.
    return np.where(v <= .04045, v / 12.92, ((v + .055) / 1.055) ** 2.4)


def _feather(mask, rows, cols):
    """Soften only the material edits. The scoring mask always stays intact."""
    ys = np.flatnonzero(mask.any(axis=1))
    xs = np.flatnonzero(mask.any(axis=0))
    extent = min(ys[-1] - ys[0] + 1, xs[-1] - xs[0] + 1)
    radius = max(1, min(48, int(round(extent * .14))))
    if radius < 2:
        return np.ones(len(rows))
    # Distance to a boundary inside the original mask. No SciPy dependency.
    inside = mask[ys[0]:ys[-1]+1, xs[0]:xs[-1]+1]
    y, x = rows - ys[0], cols - xs[0]
    distance = np.full(len(rows), .5)
    for _ in range(radius):
        v = np.pad(inside, 1)
        inside = (inside & v[1:-1, :-2] & v[1:-1, 2:] & v[:-2, 1:-1] & v[2:, 1:-1])
        distance += inside[y, x]
    t = np.clip(distance / radius, 0., 1.)
    return t*t*(3.-2.*t)


class DiffuseFit:
    def __init__(self, rays, target, maximum, mask):
        with np.load(rays, allow_pickle=False) as data:
            self.ids, self.weights = data["ids"], data["weights"]
            self.row, self.col = data["pixels"].T
            self.offsets = data["offsets"]
            self.stride = int(data["stride"])
        self.count = int(self.offsets[-1])
        self.target = _linear(target[self.row, self.col])
        self.maximum = maximum
        self.window = [0, 0, target.shape[1], target.shape[0]]
        self.coverage = self._sum(self.weights)
        self.support = np.clip(self.coverage / .55, 0., 1.)
        edge = _feather(mask, self.row, self.col)
        self.fade = self._sum(self.weights * edge[:, None]) / np.maximum(self.coverage, 1.e-8)
        self.gain = np.ones((self.count, 3), np.float32)

    def _sum(self, data):
        return np.bincount(self.ids.ravel(), data.ravel(), self.count)

    def step(self, render):
        frame = source_pixels(render, self.window)
        observed = _linear(frame[self.row, self.col])
        # Dampen noise in near-black samples and limit any single exposure step.
        offset = np.log((self.target + .006) / (observed + .006))
        offset = np.clip(offset, -.58, .58)
        den = np.maximum(self.coverage, 1.e-8)
        update = np.column_stack([self._sum(self.weights * v[:, None])/den for v in offset.T])
        # Reduce isolated colour changes near silhouettes. No gain on unseen vertices.
        lum = update.mean(1, keepdims=True)
        update = lum + .78*(update - lum)
        q = np.log(self.gain) + .72 * self.support[:, None] * update
        # Smooth along the sampled faces, without leaking onto occluded vertices.
        mixed = np.sum(q[self.ids] * self.weights[:, :, None], axis=1)
        mixed /= np.maximum(self.weights.sum(axis=1, keepdims=True), 1.e-8)
        smooth = np.column_stack([self._sum(self.weights * v[:, None])/den for v in mixed.T])
        q = (.75*q + .25*smooth) * self.fade[:, None]
        limit = np.log(self.maximum) * self.fade[:, None]
        self.gain = np.exp(np.clip(q, -limit, limit)).astype(np.float32)
        return self.gain

    def summary(self, names):
        result = {}
        for name, a, b in zip(names, self.offsets, self.offsets[1:]):
            result[name] = dict(vertices=int(b-a), touched=int(np.count_nonzero(self.coverage[a:b])))
        return dict(ray_hits=len(self.row), fit_stride=self.stride, coverage=result)


def optimize(settings, view, source, frame, rays, trial):
    """Keep only strict improvements over the current winner. Never evaluate a check view here."""
    from .photo_metrics import measure
    if view["role"] != "fit" or view["camera"] != settings["camera"]:
        raise ValueError("Only the chosen fit photograph may drive a material edit")
    region = settings["region"]
    window = view["window"]
    region_set = {region: view["regions"][region]}
    opt_mask = region_masks(window, region_set)[region]
    optim = DiffuseFit(rays, source_pixels(source, window), settings["max_gain"], opt_mask)

    def score(path):
        return measure(source, path, window, region_set)["regions"][region]["rgb_mae"]

    best = score(frame)
    history = [{"step": 0, "rgb_mae": best, "improved": False}]
    winner = 0
    values = None
    for i in range(1, settings["steps"] + 1):
        proposal = optim.step(frame)
        frame = trial(i, proposal)
        error = score(frame)
        improved = error < best
        history.append({"step": i, "rgb_mae": error, "improved": improved})
        if improved:
            winner, best, values = i, error, proposal.copy()
        if error == 0 or i - winner >= 2:
            break
    summary = dict(**settings, **optim.summary(settings["objects"]), history=history, selected_step=winner,
                   criterion="Strictly lower RGB MAE on the one selected fit region. At most two stale trials.")
    return summary, values
