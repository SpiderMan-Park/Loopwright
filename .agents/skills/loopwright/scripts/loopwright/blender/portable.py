# SPDX-License-Identifier: MIT
"""Pack still images in memory and check the saved scene after a fresh open."""
import hashlib
from pathlib import Path

import bpy


def _images():
    if bpy.data.libraries:
        raise ValueError("Make linked libraries local before bundling the scene")
    for im in bpy.data.images:
        if im.source == "VIEWER":
            continue
        if (im.source not in {"FILE", "GENERATED"} or im.type == "MULTILAYER"
                or im.is_multiview or len(im.packed_files) > 1):
            raise ValueError("Use single-file still textures: " + im.name)
        yield im


def _record(im):
    size = list(im.size)  # Request decoding, including after reopening the BLEND.
    if (min(size) < 1 or not im.has_data or im.is_dirty or len(im.packed_files) != 1
            or not im.packed_file or not im.packed_file.size):
        raise ValueError("Cannot read a complete packed image: " + im.name)
    path = im.filepath_raw.replace("\\", "/")
    if not path.startswith("//textures/") or path != im.packed_files[0].filepath.replace("\\", "/"):
        raise ValueError("Image path did not remain relative: " + im.name)
    return dict(size=size, path=path, sha256=hashlib.sha256(im.packed_file.data).hexdigest())


def _independent():
    if any(bpy.utils.blend_paths(absolute=False, packed=False)):
        raise ValueError("Remove unresolved external dependencies before bundling the scene")
    # Packed libraries, fonts or sounds can retain their original machine paths.
    for path in bpy.utils.blend_paths(absolute=False, packed=True):
        if path and not path.replace("\\", "/").startswith("//textures/"):
            raise ValueError("Remove or localize non-image resources before bundling the scene")


def pack_images():
    """Call before saving with relative_remap=False. Never write unpacked files."""
    images = {}
    for i, im in enumerate(_images()):
        if im.name in images:
            raise ValueError("Ambiguous image name: " + im.name)
        if im.source == "FILE" and not im.packed_file and not im.is_dirty:
            if not Path(bpy.path.abspath(im.filepath_raw)).is_file():
                raise ValueError("Missing texture: " + im.name)
        if min(im.size) < 1 or not im.has_data:
            raise ValueError("Cannot decode texture: " + im.name)
        if not im.packed_file or im.is_dirty:
            im.pack()
        if not im.packed_file:
            raise ValueError("Cannot pack texture: " + im.name)
        # Repeated basenames and repeated payloads still receive independent paths.
        suffix = {"OPEN_EXR": "exr", "JPEG": "jpg", "TARGA_RAW": "tga",
                  "TARGA": "tga", "JPEG2000": "jp2"}.get(im.file_format, im.file_format.lower())
        key = hashlib.sha256(im.packed_file.data).hexdigest()[:16]
        target = f"//textures/{i:04d}-{key}.{suffix}"
        # Blender serializes the full fixed-size path fields, including old tails.
        im.filepath_raw = im.packed_files[0].filepath = "//" + " " * 1020
        im.filepath_raw = im.packed_files[0].filepath = target
        images[im.name] = _record(im)
    for screen in bpy.data.screens:
        for area in screen.areas:
            for space in area.spaces:
                if space.type == "FILE_BROWSER" and space.params:
                    space.params.directory = b"//" + b" " * 765
                    space.params.directory = b"//"
                    space.params.filename = " " * 255
                    space.params.filename = ""
    for scene in bpy.data.scenes:
        scene.render.use_stamp_filename = False
        scene.render.filepath = "//" + " " * 1020
        scene.render.filepath = "//renders/"
    _independent()
    return dict(count=len(images), images=images)


def verify_images(manifest):
    """Verify packed payloads, dimensions and paths, independent of the original folder."""
    images = {im.name: _record(im) for im in _images()}
    _independent()
    if manifest != dict(count=len(images), images=images):
        raise ValueError("Saved images differ from the packed scene")
    if any(s.render.use_stamp_filename or not s.render.filepath.startswith("//") for s in bpy.data.scenes):
        raise ValueError("Scene still records a local render path")
