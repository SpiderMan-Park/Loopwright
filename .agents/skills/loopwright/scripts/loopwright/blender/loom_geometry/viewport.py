# SPDX-License-Identifier: MIT
"""Orthographic inspection in world coordinates, isolated from the working scene."""

from collections.abc import Sequence
from contextlib import ExitStack
from dataclasses import dataclass
from math import ceil, isfinite, sqrt
from pathlib import Path

import bmesh
import bpy
from mathutils import Matrix, Vector

from .document import bounds, object_mesh
from .projection import projector


# Camera local Z points out of the image. Local Y points to the top of the page.
_BACK = {
    "front": (0, -1, 0), "back": (0, 1, 0),
    "left": (-1, 0, 0), "right": (1, 0, 0),
    "top": (0, 0, 1), "bottom": (0, 0, -1),
    "three_quarter": (0.7, -0.7, 0.35),
}
_DEFAULT_VIEWS = ("front", "left", "three_quarter")


@dataclass(frozen=True)
class _Frame:
    pose: Matrix
    width: float

    @classmethod
    def build(cls, box, view):
        if view not in _BACK:
            raise ValueError(f"Unknown orthographic view {view!r}")
        width = 1.1 * box["diag"]
        if not isfinite(width) or width <= 0:
            raise ValueError("A camera frame needs nonzero, finite bounds")
        back = Vector(_BACK[view]).normalized()
        north = Vector((0, back.z, 0)) if abs(back.z) == 1 else Vector((0, 0, 1))
        right = north.cross(back).normalized()
        pose = Matrix((right, back.cross(right), back)).transposed().to_4x4()
        pose.translation = Vector(box["center"]) + 2 * width * back
        return cls(pose.freeze(), width)

    def uv(self, point):
        local = self.pose.inverted() @ Vector(point)
        return [0.5 + local.x / self.width, 0.5 - local.y / self.width]

    @property
    def direction(self):
        return self.pose.to_3x3() @ Vector((0, 0, -1))

    def cast(self, tree, u, v):
        if not (0 <= u <= 1 and 0 <= v <= 1):
            return None
        start = self.pose @ Vector(((u - 0.5) * self.width, (0.5 - v) * self.width, 0))
        hit = tree.ray_cast(start, self.direction, 4 * self.width)[0]
        return list(hit) if hit is not None else None

    def place(self, camera):
        camera.matrix_world = self.pose
        camera.data.ortho_scale = self.width
        camera.data.clip_start = self.width * 0.001
        camera.data.clip_end = self.width * 4


def locate_point(obj: str, xyz, normal) -> tuple[str, list[float]]:
    """Choose the most face-on inspection direction for a world-space sample."""
    axis = Vector(normal)
    view = max(_BACK, key=lambda name: axis.dot(Vector(_BACK[name]).normalized()))
    return view, _Frame.build(bounds(obj), view).uv(xyz)


def pick_points(view: str, xy: list[list[float]], frame: str = "HighPoly",
                target: str | None = None) -> list[list[float] | None]:
    """Cast one ray per normalized top-left image coordinate, keeping misses in place."""
    lens = _Frame.build(bounds(frame), view)
    tree = projector(target or frame).bvh
    return [lens.cast(tree, u, v) for u, v in xy]


class _Studio(ExitStack):
    """A disposable scene with explicit ownership of every temporary datablock."""

    def own(self, group, value):
        self.callback(group.remove, value, do_unlink=True)
        return value

    def link(self, data, tint=None, clearance=0.0):
        obj = self.own(bpy.data.objects, bpy.data.objects.new("Inspection", data))
        self.scene.collection.objects.link(obj)
        if clearance:
            self.lifts.append((obj, clearance))
        if tint:
            obj.color = (*tint, 1)
            if self.material:
                paint = self.own(bpy.data.materials, bpy.data.materials.new("Inspection"))
                paint.diffuse_color = obj.color
                data.materials.append(paint)
        return obj

    def setup(self, size, material, transparent):
        self.material = material
        self.lifts = []
        self.scene = scene = self.own(bpy.data.scenes, bpy.data.scenes.new("Inspection"))
        scene.world = self.own(bpy.data.worlds, bpy.data.worlds.new("Inspection"))
        scene.world.color = (0.045, 0.045, 0.045)
        camera = self.own(bpy.data.cameras, bpy.data.cameras.new("Inspection"))
        camera.type = "ORTHO"
        scene.camera = self.link(camera)
        scene.view_settings.view_transform = "Standard"
        light = scene.display.shading
        light.light = "STUDIO"
        light.color_type = "MATERIAL" if material else "OBJECT"
        light.show_specular_highlight = False
        light.show_object_outline = False
        render = scene.render
        render.engine = "BLENDER_WORKBENCH"
        render.resolution_x = render.resolution_y = size
        render.resolution_percentage = 100
        render.film_transparent = transparent
        render.image_settings.file_format = "PNG"
        render.image_settings.color_mode = "RGBA" if transparent else "RGB"
        # Blender writes stamp metadata into PNG even with the visible stamp off.
        for prop in render.bl_rna.properties:
            if prop.identifier.startswith("use_stamp"):
                setattr(render, prop.identifier, False)

    def include(self, name, depsgraph):
        original = object_mesh(name)
        source = original.evaluated_get(depsgraph)
        data = original.data
        if original.modifiers or data.shape_keys:
            copy = bpy.data.meshes.new_from_object(source, depsgraph=depsgraph)
            data = self.own(bpy.data.meshes, copy)
        obj = self.link(data)
        obj.matrix_world = source.matrix_world
        obj.color = (0.68, 0.69, 0.70, 1)
        if self.material:
            for src, dst in zip(source.material_slots, obj.material_slots):
                if src.link == "OBJECT":
                    dst.link = "OBJECT"
                    dst.material = src.material

    def draw(self, lens, destination):
        lens.place(self.scene.camera)
        # Bias depth only. The overlay stays registered even on two-sided scans or
        # inconsistent winding, and the source mesh continues to occlude its far side.
        for obj, distance in self.lifts:
            obj.location = -distance * lens.direction
        self.scene.render.filepath = str(destination.absolute())
        result = bpy.ops.render.render(scene=self.scene.name, write_still=True)
        if "FINISHED" not in result or not destination.is_file():
            raise RuntimeError(f"Workbench failed to render {destination.name}")


def _ink(studio, radius, tint, clearance):
    pen = studio.own(bpy.data.curves, bpy.data.curves.new("Edges", "CURVE"))
    pen.dimensions = "3D"
    pen.bevel_depth = radius
    pen.bevel_resolution = 1
    pen.use_fill_caps = True
    studio.link(pen, tint, clearance)
    return pen


def _draw_cage(studio, name, surface, width, size):
    """Drape a temporary tessellation over the scan, drawing only the original edges."""
    low = object_mesh(name)
    pixel = width / size
    mesh = bmesh.new()
    try:
        mesh.from_mesh(low.data)
        mesh.transform(low.matrix_world)
        if not mesh.edges:
            return
        edges = [(e.verts[0].co.copy(), e.verts[1].co.copy(), len(e.link_faces) < 2)
                 for e in mesh.edges]
        segments = 1
        if surface:
            # Approximate the curvature between cage vertices without changing the cage.
            # Bound temporary face growth when inspecting a densely retopologized asset.
            longest = max((a - b).length for a, b, _ in edges)
            budget = max(1, int(sqrt(300_000 / max(len(mesh.faces), 1))))
            segments = min(budget, 32, max(1, ceil(longest * 4 * sqrt(size) / width)))

        def drape(point):
            return point if surface is None else surface.nearest(point)[0]

        if mesh.faces:
            if segments > 1:
                ngons = [f for f in mesh.faces if len(f.verts) > 4]
                if ngons:
                    bmesh.ops.triangulate(mesh, faces=ngons)
                bmesh.ops.subdivide_edges(mesh, edges=list(mesh.edges), cuts=segments - 1,
                                          use_grid_fill=True)
            if surface:
                for vertex in mesh.verts:
                    vertex.co = drape(vertex.co)
            for face in mesh.faces:
                face.material_index = 0
            mesh.normal_update()
            skin = studio.own(bpy.data.meshes, bpy.data.meshes.new("Preview"))
            mesh.to_mesh(skin)
            studio.link(skin, (0.13, 0.40, 0.91), pixel if surface else 0)
    finally:
        mesh.free()

    pens = {}
    for start, end, boundary in edges:
        if boundary not in pens:
            radius, tint = (1.55, (1, 0.21, 0.012)) if boundary else (0.85, (0.009, 0.02, 0.046))
            pens[boundary] = _ink(studio, radius * pixel, tint, 1.25 * pixel if surface else 0)
        line = pens[boundary].splines.new("POLY")
        line.points.add(segments)
        for index, point in enumerate(line.points):
            sample = start.lerp(end, index / segments)
            point.co = (*drape(sample), 1)


def grid_overlay(src: str, dst: str, step: float = 0.1) -> str:
    """Paint a normalized grid with Blender's image API, in display RGB."""
    import numpy as np

    if not 0 < step < 1:
        raise ValueError("Grid spacing must lie between zero and one")
    destination = Path(dst).absolute()
    source = bpy.data.images.load(str(Path(src).absolute()), check_existing=False)
    try:
        # Keep stored sRGB values instead of applying another display transform.
        source.colorspace_settings.name = "Non-Color"
        w, h = source.size
        if not w or not h:
            raise OSError("Cannot read the preview image")
        pixels = np.empty((h, w, 4), dtype=np.float32)
        source.pixels.foreach_get(pixels.ravel())
    finally:
        bpy.data.images.remove(source)

    def weights(length):
        centers = np.arange(length, dtype=np.float32) + 0.5
        positions = np.rint(centers / (length * step)) * step
        distance = np.abs(centers - positions * length)
        # Allow for chroma subsampling in Blender's JPEG encoder on the half lines.
        thickness = np.where(np.isclose(positions, 0.5), 2.15, 0.72)
        weight = np.clip(0.5 + thickness - distance, 0, 1)
        return np.where((positions > 0) & (positions < 1), weight, 0).astype(np.float32)

    # Blender stores rows bottom first. The normalized grid starts at the top left.
    alpha = 0.76 * np.maximum(weights(w)[None, :], weights(h)[::-1, None])[:, :, None]
    rgb = pixels[:, :, :3]
    background = 60 / 255
    rgb[:] = background + (rgb - background) * pixels[:, :, 3:]
    rgb += alpha * (np.array((244, 38, 46), dtype=np.float32) / 255 - rgb)
    pixels[:, :, 3] = 1
    # A fresh buffer prevents image metadata from the source following the grid.
    output = bpy.data.images.new("Inspection", width=w, height=h, alpha=False)
    try:
        output.colorspace_settings.name = "Non-Color"
        output.pixels.foreach_set(pixels.ravel())
        output.filepath_raw = str(destination)
        output.file_format = "PNG" if destination.suffix.lower() == ".png" else "JPEG"
        output.save(quality=95)
    finally:
        bpy.data.images.remove(output)
    return str(dst)


@dataclass(frozen=True, slots=True)
class Preview:
    """Reusable inspection settings. Resolve live scene geometry on each write."""

    frame: str = "HighPoly"
    show: tuple[str, ...] | None = None
    retopo: str | None = None
    target: str | None = None
    resolution: int = 768
    grid: bool = True
    display: str = "overlay"
    material: bool = False
    transparent: bool = False

    def __post_init__(self):
        if self.display not in ("raw", "overlay"):
            raise ValueError(f"Unknown display mode {self.display!r}")
        if self.display == "raw" and not self.retopo:
            raise ValueError("A raw preview requires a retopo mesh")
        if self.resolution < 4:
            raise ValueError("Workbench needs at least four pixels per side")
        if isinstance(self.show, str):
            raise ValueError("Expected a sequence of mesh names for show")
        if self.show is not None:
            object.__setattr__(self, "show", tuple(dict.fromkeys(self.show)))

    def _prepare(self, studio, width):
        studio.setup(self.resolution, self.material, self.transparent)
        raw = self.display == "raw"
        if not raw:
            depsgraph = bpy.context.evaluated_depsgraph_get()
            for name in (self.frame,) if self.show is None else self.show:
                if name != self.retopo:
                    studio.include(name, depsgraph)
        if self.retopo:
            surface = None if raw else projector(self.target or self.frame)
            _draw_cage(studio, self.retopo, surface, width, self.resolution)

    def write(self, folder: str | Path, prefix: str = "view",
              views: Sequence[str] | None = None) -> list[str]:
        """Write ordered PNG views and return their paths, or those of gridded JPEGs."""
        if not prefix or Path(prefix).name != prefix or "/" in prefix or "\\" in prefix:
            raise ValueError("Expected a file name prefix")
        bpy.context.view_layer.update()
        box = bounds(self.frame)
        shots = [(name, _Frame.build(box, name)) for name in views or _DEFAULT_VIEWS]
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        stem = f"{prefix}_raw" if self.display == "raw" else prefix
        paths = []
        with _Studio() as studio:
            self._prepare(studio, shots[0][1].width)
            for name, lens in shots:
                path = folder / f"{stem}_{name}.png"
                studio.draw(lens, path)
                if self.grid:
                    paths.append(grid_overlay(str(path), str(path.with_suffix(".jpg"))))
                else:
                    paths.append(str(path))
        return paths
