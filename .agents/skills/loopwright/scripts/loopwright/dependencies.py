# SPDX-License-Identifier: MIT
"""Local glTF resources that must change the identity of an automated job."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import struct
from urllib.parse import unquote, urlsplit


def _document(path: Path):
    if path.suffix.lower() == ".gltf":
        return json.loads(path.read_text(encoding="utf-8-sig"))
    # GLB 2 can also name external files. Only its first (JSON) chunk is needed.
    with path.open("rb") as f:
        header = f.read(20)
        if len(header) != 20:
            raise ValueError(f"Truncated GLB header: {path}")
        magic, version, size, length, kind = struct.unpack("<4sIII4s", header)
        if (magic != b"glTF" or version != 2 or kind != b"JSON"
                or size != path.stat().st_size or length > size - len(header)):
            raise ValueError(f"Invalid GLB 2 header: {path}")
        return json.loads(f.read(length).decode("utf-8-sig"))


def _local(base: Path, uri: str) -> Path:
    # Check both literal and escaped schemes and network shares before any I/O.
    if re.search(r"%(?![0-9a-fA-F]{2})", uri) or "?" in uri or "#" in uri:
        raise ValueError("Malformed resource URI. Escape literal %, ? and # in file names.")
    raw = unquote(uri, errors="strict")
    if not raw or any(ord(c) < 32 for c in raw):
        raise ValueError("Invalid glTF resource path")
    raw = raw.replace("\\", "/")
    parsed = urlsplit(raw)
    if parsed.scheme == "file" and not parsed.netloc:
        raw = raw[5:]
        if raw.startswith("///"):
            raw = raw[2:]
        if os.name == "nt" and re.match(r"^/[a-zA-Z]:/", raw):
            raw = raw[1:]
    elif parsed.scheme and not (os.name == "nt" and re.match(r"^[a-zA-Z]:/", raw)):
        raise ValueError("Only local glTF resource files and data URIs are supported")
    if raw.lstrip().startswith("//") or not raw:
        raise ValueError("Remote glTF resource paths are not supported")
    resource = (base / raw).resolve()
    if not resource.is_file():
        raise ValueError(f"Missing glTF resource: {resource}")
    return resource


def resources(path: Path) -> set[Path]:
    suffix = path.suffix.lower()
    if suffix not in (".gltf", ".glb"):
        return set()
    model = _document(path)
    if not isinstance(model, dict):
        raise ValueError(f"Expected a glTF object: {path}")
    result = set()
    for key in ("buffers", "images"):
        entries = model.get(key, [])
        if not isinstance(entries, list):
            raise ValueError(f"Invalid glTF {key} array")
        for i, entry in enumerate(entries):
            if not isinstance(entry, dict):
                raise ValueError(f"Invalid glTF {key}[{i}]")
            if "uri" not in entry:
                if (key == "images" and "bufferView" in entry) or (key == "buffers" and suffix == ".glb" and i == 0):
                    continue
                raise ValueError(f"Missing glTF URI in {key}[{i}]")
            uri = entry["uri"]
            if not isinstance(uri, str) or not uri.strip():
                raise ValueError(f"Invalid glTF URI in {key}[{i}]")
            if uri[:5].lower() == "data:":
                if "," not in uri:
                    raise ValueError("Malformed glTF data URI")
                continue  # already covered by the digest of the source document
            result.add(_local(path.parent, uri))
    return result
