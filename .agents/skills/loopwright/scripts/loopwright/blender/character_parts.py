# SPDX-License-Identifier: MIT
"""Closed quad sweeps, procedural UV islands and small surface details for a traveller."""
from __future__ import annotations

from math import ceil, cos, pi, sin, sqrt

import bpy
from mathutils import Vector


def palette(spec):
    def linear(hexcode):
        def channel(start):
            c = int(hexcode.lstrip("#")[start:start+2], 16)/255
            return c/12.92 if c <= .04045 else ((c+.055)/1.055)**2.4
        return tuple(channel(i) for i in (0,2,4))

    colors = dict(Coat=spec["primary"], Scarf=spec["accent"], Skin=spec["skin"],
                  Hair=spec["hair_color"], Lining="#222436", Boot="#383446",
                  Trim="#E4B367", Ink="#251F32", Sclera="#FFF8F0",
                  Iris="#22515B", Sea="#4FB6A4", Light="#FFFFFF", Lip="#8C474A")
    result = {}
    for name, code in colors.items():
        mat = bpy.data.materials.new("LW_"+name)
        mat.use_nodes = True
        node = mat.node_tree.nodes.get("Principled BSDF")
        mat.diffuse_color = (*linear(code), 1.)
        node.inputs["Base Color"].default_value = mat.diffuse_color
        node.inputs["Roughness"].default_value = .38 if name in ("Iris","Trim","Hair") else .63
        if name=="Trim":
            node.inputs["Metallic"].default_value = .55
        result[name] = mat
    return result


def _smooth(path, steps):
    if steps == 1:
        return path
    result = []
    for i,(a,b) in enumerate(zip(path,path[1:])):
        p,q = path[max(0,i-1)], path[min(len(path)-1,i+2)]
        for j in range(steps):
            t = j/steps
            result.append(tuple(.5*(2*x + (y-w)*t + (2*w-5*x+4*y-z)*t*t
                                     + (3*x-w-3*y+z)*t**3) for w,x,y,z in zip(p,a,b,q)))
    return result+[path[-1]]


class Part:
    """One independent mesh per editable region. Island coordinates are packed per object."""

    def __init__(self, name, height, segments, materials):
        self.name, self.height, self.n = name, height, segments
        self.materials = materials
        self.vertices, self.faces, self.uv, self.colors = [], [], [], []
        self.islands = 0

    def _face(self, vertices, color, tex):
        self.faces.append(vertices)
        self.colors.append(color)
        self.uv.extend((self.islands, u, v) for u,v in tex)

    def grid(self, color, rings, centers=None):
        """Wrap a series of even rings. Cap each end with radial quads, no repeated pole."""
        n = len(rings[0])
        start = len(self.vertices)
        for ring in rings:
            self.vertices.extend(ring)
        for i in range(len(rings)-1):
            v, w = i/(len(rings)-1), (i+1)/(len(rings)-1)
            for j in range(n):
                a = start+n*i+j
                b = start+n*i+(j+1)%n
                u, s = j/n, (j+1)/n
                self._face((a,b,b+n,a+n), color, [(u,v),(s,v),(s,w),(u,w)])
        self.islands += 1
        for end in (0,-1):
            idx = start if end==0 else start+n*(len(rings)-1)
            center = (centers[end] if centers else
                      tuple(sum(row[k] for row in rings[end])/n for k in range(3)))
            pole = len(self.vertices)
            self.vertices.append(center)
            for j in range(0,n,2):
                order = (j,j+1,(j+2)%n)
                if end==0:
                    order = order[::-1]
                tex = [(.5+.5*cos(2*pi*i/n),.5+.5*sin(2*pi*i/n)) for i in order]
                self._face([idx+i for i in order]+[pole], color, tex+[(.5,.5)])
            self.islands += 1

    def loft(self, color, rows, n=None, power=1., contour=None):
        """Z-aligned profiles are (height, half width, half depth, center X, center Y)."""
        def signed(v):
            return (1 if v>=0 else -1)*abs(v)**power
        n = n or self.n
        rings = []
        for i,(z,rx,ry,x,y) in enumerate(rows):
            ring = []
            for j in range(n):
                a = 2*pi*j/n
                p = (x+rx*signed(sin(a)), y-ry*signed(cos(a)), z)
                ring.append(contour(i,a,p) if contour else p)
            rings.append(ring)
        self.grid(color, rings)

    def stroke(self, color, path, n=8, steps=1, front=(0,-1,0)):
        """Parallel-transport cross sections along a path of x,y,z,width[,depth] samples."""
        path = _smooth([tuple(p) if len(p)==5 else (*p,p[3]) for p in path],steps)
        centers = [Vector(p[:3]) for p in path]
        rings, side = [], None
        for i,point in enumerate(centers):
            axis = (centers[min(i+1,len(path)-1)]-centers[max(i-1,0)]).normalized()
            if side is None:
                side = axis.cross(Vector(front))
                if side.length < .01:
                    side = axis.cross(Vector((0,0,1)))
            side = (side-axis*axis.dot(side)).normalized()
            forward = side.cross(axis)
            rx,ry = (max(.00009,v) for v in path[i][3:])
            rings.append([tuple(point + side*(rx*sin(2*pi*j/n)) + forward*(ry*cos(2*pi*j/n)))
                          for j in range(n)])
        self.grid(color,rings)

    def gem(self, color, x,y,z, rx,ry,rz, n=12):
        self.loft(color,[(z+rz*sin(a),rx*cos(a),ry*cos(a),x,y)
                         for a in (-1.42,-1.08,-.56,0,.56,1.08,1.42)],n)

    def finish(self):
        mesh = bpy.data.meshes.new(self.name)
        mesh.from_pydata([tuple(self.height*v for v in point) for point in self.vertices], [], self.faces)
        names = list(dict.fromkeys(self.colors))
        for name in names:
            mesh.materials.append(self.materials[name])
        mesh.polygons.foreach_set("material_index",[names.index(n) for n in self.colors])
        mesh.polygons.foreach_set("use_smooth",[True]*len(mesh.polygons))
        layer = mesh.uv_layers.new(name="UVMap")
        size = ceil(sqrt(self.islands))
        uv = [d/size for cell,u,v in self.uv for d in
              (cell%size+.025+.95*u,cell//size+.025+.95*v)]
        layer.data.foreach_set("uv",uv)
        mesh.update()
        obj = bpy.data.objects.new(self.name,mesh)
        bpy.context.scene.collection.objects.link(obj)
        return obj
