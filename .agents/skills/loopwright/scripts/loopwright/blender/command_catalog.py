# SPDX-License-Identifier: MIT
"""Operation catalog shared by the host CLI and the Blender process.

The catalog is pure Python. Only a worker binds the allowed operations to bpy.
Wire arguments from an agent cannot override the input mesh or the output path.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
import math
from types import MappingProxyType

VIEWS = ("front", "back", "left", "right", "top", "bottom", "three_quarter")


def array(item, low=1, high=5000):
    return dict(type="array", items=item, minItems=low, maxItems=high)


REAL = {"type": "number"}
POSITIVE = {"type": "number", "exclusiveMinimum": 0}
FRACTION = {"type": "number", "minimum": 0, "maximum": 1}
BOOL = {"type": "boolean"}
TEXT = {"type": "string", "minLength": 1}
INDEX = {"type": "integer", "minimum": 0}
COUNT = {"type": "integer", "minimum": 1}
POSITION = array(REAL, 3, 3)
PIXEL = array(FRACTION, 2, 2)
DIRECTION = dict(type="string", enum=list(VIEWS))
INTERVAL = array(INDEX, 2, 2)
BOUNDARY = dict(anyOf=[INDEX, POSITION],
                description="Boundary ID for this revision or a point near the desired edge.")
TRACE = dict(view=DIRECTION, xy=array(PIXEL, 2), points=array(POSITION, 2))
PIN = dict(center=POSITION, view=DIRECTION)


def accepts(schema, value):
    """Check the same type, size and range constraints exposed by the CLI."""
    if "anyOf" in schema:
        return any(accepts(item, value) for item in schema["anyOf"])
    kind = schema["type"]
    if kind == "string":
        return isinstance(value, str) and bool(value.strip()) and (
            "enum" not in schema or value in schema["enum"])
    if kind == "boolean":
        return isinstance(value, bool)
    if kind == "array":
        return (isinstance(value, list)
                and schema["minItems"] <= len(value) <= schema["maxItems"]
                and all(accepts(schema["items"], member) for member in value))
    if type(value) not in (float, int) or (kind == "integer" and type(value) != int):
        return False
    if isinstance(value, float) and not math.isfinite(value):
        return False
    return (schema.get("minimum", -math.inf) <= value <= schema.get("maximum", math.inf)
            and value > schema.get("exclusiveMinimum", -math.inf))


@dataclass(frozen=True)
class Command:
    name: str
    domain: str
    description: str
    params: dict = field(default_factory=dict)
    required: tuple = ()
    kind: str = "inspect"
    target: bool = False
    position_key: str = ""

    @property
    def mutates(self):
        return self.kind in {"edit", "restore"}

    def spec(self):
        schema = dict(type="object", properties=copy.deepcopy(self.params),
                      additionalProperties=False, required=list(self.required))
        if self.position_key:
            schema["oneOf"] = [dict(required=[self.position_key]), dict(required=["view", "xy"])]
        return dict(type="function",
                    function=dict(name=self.name, description=self.description, parameters=schema))

    def validate(self, args):
        if not isinstance(args, dict):
            raise ValueError("Tool arguments must be a JSON object")
        missing = set(self.required).difference(args)
        if missing:
            raise ValueError(f"{self.name} requires {', '.join(sorted(missing))}")
        for key in args:
            if key not in self.params or not accepts(self.params[key], args[key]):
                raise ValueError(f"Invalid argument for {self.name}: {key}")
        if ("view" in args) != ("xy" in args):
            raise ValueError("Supply both view and xy")
        if self.position_key and (self.position_key in args) == ("xy" in args):
            raise ValueError(f"Choose {self.position_key} or an image location")
        if self.name == "relax" and ("center" in args) != ("radius" in args):
            raise ValueError("A local relax requires a center and radius")
        if self.name == "add_loop":
            minimum = 3 if args.get("closed", True) else 2
            nodes = args.get("points", args.get("xy", []))
            if args["n"] < minimum or len(nodes) < minimum:
                raise ValueError("A closed path needs three vertices and an open path needs two")


def _build(name, description, must, *, position="", **parameters):
    return Command(name, "construction", description, parameters, tuple(must.split()),
                   "edit", target=True, position_key=position)


def _repair(name, description, must="", *, project=True, **parameters):
    return Command(name, "repairs", description, parameters, tuple(must.split()),
                   "edit", target=project)


def _commands():
    yield Command("bounds", "document", "Measure the reference extents in world coordinates.")
    yield Command("get_stats", "evaluation", "Check topology, shape, coverage and orientation.")
    yield Command("shape_check", "evaluation", "Measure bidirectional surface error inside a sphere.",
                  dict(PIN, xy=PIXEL, radius=POSITIVE), position_key="center")
    yield Command("render", "viewport", "Show the reference with edge flow or inspect the raw result.",
                  dict(views=array(DIRECTION, 1, len(VIEWS)),
                       display=dict(type="string", enum=["overlay", "raw"])))
    yield Command("pick_points", "viewport", "Cast rays from normalized top-left image coordinates.",
                  dict(view=DIRECTION, xy=array(PIXEL)), ("view", "xy"))
    yield Command("chains", "boundary", "List edge paths and their reference points.")
    yield Command("chain_points", "boundary", "Read a path in vertex order for range selection.",
                  dict(chain=BOUNDARY), ("chain",))

    yield _build("add_contour", "Intersect the reference with a plane and sample the nearest section.",
                 "plane_co plane_no n", plane_co=POSITION, plane_no=POSITION, n=COUNT)
    yield _build("add_ring", "Project an ellipse onto a feature at a world or image position.",
                 "n radius", position="center", **PIN, xy=PIXEL, radius=POSITIVE,
                 radius2=POSITIVE, axis=POSITION, n=dict(COUNT, minimum=3))
    yield _build("add_loop", "Distribute vertices along a traced path. Set closed=false for an arc.",
                 "n", position="points", **TRACE, n=COUNT, closed=BOOL)
    yield _build("add_strip", "Sweep a ribbon of faces along a trace, with width in scene units.",
                 "n_segments width", position="points", **TRACE, width=POSITIVE, n_segments=COUNT)
    yield _build("extrude_chain", "Extend a boundary by rows. An inclusive range limits the affected arc.",
                 "chain", chain=BOUNDARY, vrange=INTERVAL, distance=POSITIVE, steps=COUNT,
                 toward=POSITION, flip=BOOL, smooth=INDEX)
    yield _build("bridge_chains", "Match equal edge counts and insert the requested intermediate rows.",
                 "a b", a=BOUNDARY, b=BOUNDARY, a_range=INTERVAL, b_range=INTERVAL, cuts=INDEX)
    yield _build("fill_chain", "Cap an even perimeter with a grid. Offset selects the first corner.",
                 "chain", chain=BOUNDARY, span=COUNT, offset={"type": "integer"})
    yield _build("add_quad", "Add a face from four ordered corners, reusing nearby vertices.",
                 "points", points=array(POSITION, 4, 4))

    yield _repair("delete_region", "Clear faces and loose geometry in the requested volume.",
                  "center radius", project=False, center=POSITION, radius=POSITIVE)
    yield _repair("merge_by_distance", "Close a seam between nearby boundary vertices.",
                  project=False, dist=POSITIVE)
    yield _repair("move_vertex", "Find a vertex near the first point and project its new position.",
                  "near to", near=POSITION, to=POSITION)
    yield _repair("relax", "Redistribute interior vertices while preserving the rim.",
                  iterations=COUNT, factor=dict(POSITIVE, maximum=1), center=POSITION, radius=POSITIVE)
    yield _repair("symmetrize", "Reflect the retained half across the chosen plane and join the seam.",
                  "axis keep", axis=dict(type="string", enum=list("XYZ")),
                  keep=dict(type="string", enum=["positive", "negative"]), plane=REAL)
    for name, role, key, help_text in (
        ("checkpoint", "bookmark", "tag", "Save the current revision by tag."),
        ("rollback", "restore", "tag", "Recover a saved revision by tag."),
        ("finish", "finish", "summary", "Submit this region for review and list remaining defects."),
    ):
        yield Command(name, "session", help_text, {key: TEXT}, (key,), role)


REGISTRY = MappingProxyType({entry.name: entry for entry in _commands()})
