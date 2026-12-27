# SPDX-License-Identifier: MIT
"""One modeling workspace owns the reference, the draft and all worker output."""
from __future__ import annotations

from pathlib import Path
from types import MappingProxyType

from command_catalog import REGISTRY, VIEWS
from loom_geometry import boundary, construction, document, evaluation, projection, repairs, viewport


class Workspace:
    """The host can submit tasks. Only this object selects Blender meshes."""

    def __init__(self):
        self.directory = None
        self.source = "HighPoly"
        self.draft = "Retopo"
        self.pixels = 768
        domains = dict(construction=construction, repairs=repairs)
        self.edits = {name: getattr(domains[tool.domain], name)
                      for name, tool in REGISTRY.items() if tool.kind == "edit"}

    def routes(self):
        return MappingProxyType({
            "initialize": self.initialize, "state": self.state, "reference": self.reference,
            "inspect": self.inspect, "modify": self.modify, "restore": self.restore,
            "snapshot": self.snapshot, "preview": self.preview,
        })

    def _within(self, relative):
        if self.directory is None:
            raise RuntimeError("No open workspace")
        destination = (self.directory / relative).resolve()
        if not destination.is_relative_to(self.directory):
            raise ValueError("The destination leaves this run")
        return destination

    def initialize(self, directory, source, resume, pixels):
        root = Path(directory).resolve(strict=True)
        if not root.is_dir() or not 4 <= pixels <= 8192:
            raise ValueError("Invalid workspace settings")
        if self.directory is not None and self.directory != root:
            raise RuntimeError("This worker already belongs to a different run")
        document.reset_scene()
        self.directory = root
        self.pixels = pixels
        self.source = document.import_mesh(source, self.source)
        if resume:
            document.import_retopo(resume, self.draft)
        else:
            document.ensure_retopo(self.draft)
        return self.state()

    def state(self):
        return document.geometry_state(self.draft)

    def reference(self):
        area = document.surface_area(self.source)
        if area <= 0:
            raise ValueError("The reference needs a nonzero surface area")
        return dict(area=area, box=document.bounds(self.source),
                    mirror=projection.symmetry_plane(self.source),
                    topology=evaluation.mesh_stats(self.source))

    def inspect(self, name, parameters, half=None):
        action = REGISTRY[name]
        if action.kind != "inspect" or name == "render":
            raise ValueError("Expected a geometry query")
        action.validate(parameters)
        if name == "get_stats":
            return evaluation.mesh_stats(self.draft, self.source, half=half)
        if name == "bounds":
            return document.bounds(self.source)
        if name == "pick_points":
            return viewport.pick_points(frame=self.source, **parameters)
        if name == "shape_check":
            return evaluation.shape_check(self.draft, self.source, **parameters)
        if name == "chains":
            return boundary.chains(self.draft)
        if name == "chain_points":
            return boundary.chain_points(self.draft, **parameters)
        raise ValueError("Unknown geometry query")

    def modify(self, name, parameters, expected):
        command = REGISTRY[name]
        if name not in self.edits:
            raise ValueError("Expected a mesh edit")
        command.validate(parameters)
        if self.state()["geometry"] != expected:
            raise RuntimeError("The mesh changed before this edit")
        inputs = dict(obj=self.draft)
        if command.target:
            inputs["target"] = self.source
        return self.edits[name](**inputs, **parameters)

    def restore(self, relative):
        source = self._within(relative)
        if source.suffix.lower() != ".obj":
            raise ValueError("The checkpoint must be an OBJ")
        return document.import_retopo(str(source), self.draft)

    def snapshot(self, filename):
        if not filename.startswith(".pending-") or not filename.endswith(".obj") or Path(filename).name != filename:
            raise ValueError("Invalid checkpoint name")
        target = self._within(Path("snapshots") / filename)
        if target.exists():
            raise FileExistsError("The checkpoint already exists")
        return document.export_mesh(self.draft, str(target))

    def preview(self, stage, number, views, display="overlay"):
        if not views or any(view not in VIEWS for view in views):
            raise ValueError("Unknown inspection view")
        if type(number) is not int or number < 0:
            raise ValueError("Invalid sequence number")
        layouts = {
            "plan": ("plan", "high"),
            "step": ("steps", f"step{number:03d}"),
            "review": (f"round{number:02d}", "retopo"),
        }
        folder, label = layouts[stage]
        show_draft = stage != "plan"
        camera = viewport.Preview(frame=self.source, show=(self.source,),
                                  retopo=self.draft if show_draft else None,
                                  target=self.source if show_draft else None,
                                  resolution=self.pixels, grid=show_draft, display=display)
        return camera.write(self._within(folder), prefix=label, views=views)
