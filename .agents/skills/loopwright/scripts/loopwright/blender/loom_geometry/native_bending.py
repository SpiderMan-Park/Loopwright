# SPDX-License-Identifier: MIT
"""Linear regularizer for a displacement field, with fixed boundary values."""
from __future__ import annotations

import numpy as np


def _norm(p):
    return np.linalg.norm(p, axis=1)


def _interior_edges(tri):
    # Store the opposite corner beside each undirected edge, then pair adjacent triangles.
    sides = np.concatenate([tri, tri[:, [1, 2, 0]], tri[:, [2, 0, 1]]])
    _, group, counts = np.unique(np.sort(sides[:, :2], axis=1), axis=0,
                                 return_inverse=True, return_counts=True)
    group = group.ravel()
    order = np.argsort(group)
    first = np.flatnonzero((group[order][1:] == group[order][:-1]) & (counts[group[order][1:]] == 2))
    f, g = order[first], order[first + 1]
    indices = np.column_stack([sides[f], sides[g, 2]])
    return indices, f % len(tri), g % len(tri)


class Bending:
    """Suppress jumps in the cross-edge derivative of the proposed displacement.

    For each interior edge, unfold the adjacent triangles into one plane.
    An affine displacement there gives a zero row, regardless of edge length.
    Solve (I + B.T B) u = proposal by diagonally preconditioned conjugate
    gradients, excluding protected positions from the unknowns.
    """
    def __init__(self, points, triangles, free, radius, splits):
        self.n = len(points)
        self.free = free
        idx, self.face_a, self.face_b = _interior_edges(triangles)
        active = free[idx].any(axis=1)
        self.face_a, self.face_b = self.face_a[active], self.face_b[active]
        idx = idx[active]
        a, b, c, d = (points[i] for i in idx.T)
        edge = b - a
        mag = _norm(edge)
        self.coeff = np.zeros((len(idx), 4))
        for opposite, k in ((c, 2), (d, 3)):
            fraction = np.sum((opposite - a) * edge, axis=1) / (mag * mag)
            height = _norm(opposite - a - fraction[:, None] * edge)
            w = radius / np.maximum(height, radius * 0.06)
            self.coeff[:, k] = w
            self.coeff[:, 0] -= w * (1 - fraction)
            self.coeff[:, 1] -= w * fraction
        seam = splits[idx[:, :2]].sum(axis=1)
        penalty = np.where(seam == 2, 4.5, np.where(seam == 1, 1.6, 1.0))
        penalty *= np.where(free[idx].all(axis=1), 1.0, 1.5)
        # Where a locked island ends on a UV cut, keep the first free ring
        # almost tangent to the fixed surface, avoiding a visible crease.
        penalty[(seam == 2) & ~free[idx[:, :2]].any(axis=1)] *= 4
        self.coeff *= free[idx] * penalty[:, None]
        self.idx = idx.ravel()
        self.diagonal = 1 + np.bincount(self.idx, self.coeff.ravel() ** 2, minlength=self.n)

    def apply(self, x):
        y = np.einsum("ij,ijk->ik", self.coeff, x[self.idx].reshape(-1, 4, 3))
        z = self.coeff[:, :, None] * y[:, None, :]
        return x + np.column_stack([np.bincount(self.idx, k.ravel(), minlength=self.n)
                                     for k in z.transpose(2, 0, 1)])

    def smooth(self, field):
        x = np.zeros_like(field)
        r = field * self.free[:, None]
        p = r / self.diagonal[:, None]
        rz = np.sum(r * p)
        tolerance = 1e-9 * rz
        for _ in range(100):
            if rz <= tolerance:
                break
            Ap = self.apply(p)
            alpha = rz / max(np.sum(p * Ap), 1e-30)
            x += alpha * p
            r -= alpha * Ap
            z = r / self.diagonal[:, None]
            new_rz = np.sum(r * z)
            p = z + (new_rz / rz) * p
            rz = new_rz
        return x

    def changes(self, old, new):
        delta = new - old
        return _norm(delta[self.face_a] - delta[self.face_b])
