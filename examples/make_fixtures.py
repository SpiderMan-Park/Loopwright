# SPDX-License-Identifier: MIT
"""Rebuild the sphere and the three-shell training head with the Python standard library."""
from __future__ import annotations

from math import cos, exp, pi, sin, sqrt, tan
from pathlib import Path
import argparse


class Mesh:
    def __init__(self, name):
        self.name = name
        self.positions = []
        self.faces = []

    def add(self, x, y, z):
        self.positions.append((x, z, -y))  # OBJ is Y up.
        return len(self.positions)

    def encode(self):
        lines = ["# Loopwright procedural exercise, Y up", f"o {self.name}"]
        for point in self.positions:
            lines.append("v " + " ".join(f"{v:.7f}" if abs(v) >= 5e-8 else "0" for v in point))
        lines.extend("f " + " ".join(map(str, face)) for face in self.faces)
        return ("\n".join(lines) + "\n").encode("ascii")


def sphere():
    """Join latitude rings by sweeping their angular intervals in order."""
    mesh = Mesh("LatitudeStudy")
    # A closed triangle surface with 2,562 vertices has 5,120 faces.
    sine = [sin(i * pi / 45) for i in range(1, 23)]
    sizes = [max(4, 4 * round(320 * weight / sum(sine))) for weight in sine]
    sizes[-1] += 1280 - sum(sizes)
    south = mesh.add(0, 0, -1)
    previous = []
    for band, n in enumerate(sizes + sizes[::-1], 1):
        lat = pi * (band / 45 - .5)
        ring = [mesh.add(cos(lat) * cos(2*pi*j/n), cos(lat) * sin(2*pi*j/n), sin(lat))
                for j in range(n)]
        if not previous:
            mesh.faces.extend((south, ring[j], ring[j-1]) for j in range(n))
        else:
            a = b = 0
            m = len(previous)
            while a < m or b < n:
                lower, upper = previous[a % m], ring[b % n]
                if (a + 1)*n <= (b + 1)*m:
                    a += 1
                    mesh.faces.append((lower, previous[a % m], upper))
                else:
                    b += 1
                    mesh.faces.append((lower, ring[b % n], upper))
        previous = ring
    north = mesh.add(0, 0, 1)
    mesh.faces.extend((previous[j-1], previous[j], north) for j in range(len(previous)))
    return mesh


def _round_socket(x, z):
    # Blend from an elliptical lid to the surrounding square grid.
    dx, dz = (abs(x)-12)/8, (z-4)/4
    weight = max(0., min(1., 2.5-1.5*max(abs(dx), abs(dz))))
    if not weight:
        return x, z
    dist = sqrt(dx*dx + dz*dz)
    scale = 1 + weight*(max(abs(dx), abs(dz))/dist-1) if dist else 1
    return (1 if x >= 0 else -1)*(12+8*dx*scale), 4+4*dz*scale


def _sculpt(x, y, z, eye=0.):
    a, b, c = (tan(v*pi/128) for v in (x, y, z))
    size = sqrt(a*a + b*b + c*c)
    x, y, z = a/size, b/size, c/size
    front = max(-y, 0.)**2
    side = abs(x)

    def mound(horizontal, vertical, width, height):
        return exp(-((side-horizontal)/width)**2 - ((z-vertical)/height)**2)

    brow = .14*mound(.29, .265, .31, .135)
    cheek = .12*mound(.43, -.13, .26, .165)
    chin = .33*mound(0, -.56, .42, .25)
    nose = .24*mound(0, -.22, .16, .17) + .075*mound(.112, -.256, .08, .075)
    lip = .07*mound(0, -.43, .30, .07) - .065*mound(0, -.486, .33, .03)
    temple = mound(.29, .085, .19, .11)
    ear = exp(-((y+.03)/.31)**2 - ((z+.04)/.29)**2)
    rim = ear * (1.45 - 1.28*ear)
    width = .85 + .09*z + .43*rim*side**4 - .12*mound(0, -.67, .8, .3)
    depth = .88*y - front*(brow + cheek + chin + nose + lip - .103*temple + eye)
    return x*width, depth, 1.04*z


def primate_head():
    """A rounded cubical skull with paired orbital openings and separate eye caps."""
    mesh = Mesh("MuzzleStudy")
    shared = {}

    def point(u, v, depth, axis):
        key = tuple((u, v, depth)[i] for i in axis)
        if key not in shared:
            x, y, z = key
            if y == -32:
                x, z = _round_socket(x, z)
            shared[key] = mesh.add(*_sculpt(x, y, z))
        return shared[key]

    def grid(arrange, columns, rows, skip=None):
        for v in rows:
            for u in columns:
                if skip and skip(u, v):
                    continue
                mesh.faces.append(tuple(arrange(u+i, v+j) for i, j in ((0,0), (1,0), (1,1), (0,1))))

    def socket(x, z):
        return 4 < abs(x + .5) < 20 and 0 <= z < 8

    for normal, axes in ((32,(2,0,1)), (-32,(2,1,0)), (32,(1,2,0)),
                         (-32,(0,2,1)), (32,(0,1,2)), (-32,(1,0,2))):
        grid(lambda u, v: point(u, v, normal, axes), range(-32, 32), range(-32, 32),
             socket if axes == (0,2,1) else None)
    for side in (-1, 1):
        dome = {}
        for j in range(-4, 5):
            for i in range(-8, 9):
                # Map the corners smoothly onto the rim of a separate oval patch.
                a = i/8 * sqrt(1 - (j/4)**2/2)
                b = j/4 * sqrt(1 - (i/8)**2/2)
                dome[i,j] = mesh.add(*_sculpt(12*side + 7.8*a, -32, 4+3.9*b,
                                               .135*(1 - a*a - b*b) + .012))
        grid(lambda u, v: dome[u,v], range(-8, 8), range(-4, 4))
    return mesh


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="A fresh directory for the OBJ files")
    dest = parser.parse_args().destination
    dest.mkdir(parents=True, exist_ok=False)
    for stem, create in (("primate_head", primate_head), ("sphere", sphere)):
        (dest / f"{stem}_high.obj").write_bytes(create().encode())
