# SPDX-License-Identifier: MIT
"""Offline grammar for short mesh instructions. Never infer consent from a count."""
import re
import unicodedata
from fractions import Fraction


_TRI = r"三角(?:形面?|面)|triangles?(?: faces?)?|tris?"
_QUAD = r"四边(?:形面?|面)|quads?(?: faces?)?|quadrilaterals?"
_CONVERT = r"(?:转(?:换)?(?:成|为)?|改(?:成|为)|全(?:部)?|纯|convert to|all[- ]?)?"
_WORDS = re.compile(
    rf"(?P<triangles>三角化|triangulate|{_CONVERT}\s*(?:三角(?=面数)|三角网格|triangle mesh|{_TRI})(?: only)?)"
    rf"|(?P<quads>四边化|quadrangulate|{_CONVERT}\s*(?:四边(?=面数)|四边形网格|quad mesh|{_QUAD})(?: only)?)"
    r"|(?P<keep>(?:保留|保持)(?:原始?|现有)?(?:网格|拓扑)(?:不变)?|(?:keep|preserve) (?:the )?(?:original )?(?:mesh|topology))"
    r"|(?P<no>(?:不(?:要|允许|做)?|禁止|无需)减面|(?:no|without) (?:decimation|reduction|reducing)|do not (?:decimate|reduce))"
    r"|(?P<yes>(?:允许|可以|需要)?减面|allow (?:decimation|reduction)|decimate)"
)
_ERROR = re.compile(r"(?:(?:误差|容差|tolerance)\s*[:=为]?\s*±?|±|\+/-)\s*([0-9]+(?:\.[0-9]+)?)\s*%")
_COUNT = re.compile(
    r"(?:(?P<label>面数|face count)\s*[:=为]?\s*)?"
    r"(?:(?:(?P<reduce>减(?:面|少)?(?:至|到)|(?:reduce|decimate) to)"
    r"|(?P<target>目标(?:面数)?|target(?: faces?)?)"
    r"|(?P<limit>上限|最多|不超过|至多|<=|≤|max(?:imum)?(?: of)?|at most|up to|no more than))\s*[:=为]?\s*)?"
    r"(?:(?P<exact>精确(?:到)?|exact(?:ly)?)|(?P<approx>大?约|大概|~|≈|about|roughly|approx(?:imately)?))?"
    r"\s*(?P<num>(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?)(?![0-9]|,[0-9])"
    r"\s*(?P<scale>万|k)?\s*"
    r"(?:个\s*(?=三角|四边|面))?"
    rf"(?:(?P<triangles>{_TRI})|(?P<quads>{_QUAD})|(?P<faces>面|faces?|polygons?))?"
    r"\s*(?:(?P<cap>以内|以下|封顶|or fewer|or less|max(?:imum)?(?=$|[,;]))|(?P<around>左右))?"
)
_SEPARATOR = re.compile(r"[\s,、;。]*(?:(?:并且?|且|and\b)\s*(?=\S))?")


def parse_prompt(text: str) -> dict:
    """Return explicit options only. The caller must resolve a missing topology."""
    if not isinstance(text, str) or not 0 < len(text) <= 256:
        raise ValueError("Expected a short mesh instruction (1–256 characters).")
    text = " ".join(unicodedata.normalize("NFKC", text).casefold().split()).rstrip(".")
    result = {}
    approximate = exact = False
    triangle_cap = None

    def set_field(name, value):
        if name in result and result[name] != value:
            raise ValueError(f"Conflicting mesh instructions for {name}.")
        result[name] = value

    # Consume every character. An unrelated number, condition or negation must
    # invalidate the whole instruction, even if another clause matched.
    pos = 0
    while pos < len(text):
        if m := _ERROR.match(text, pos):
            value = float(m[1])
            if not 0 <= value <= 100:
                raise ValueError("Tolerance must be 0–100%.")
            set_field("face_tolerance", value)
        elif m := _COUNT.match(text, pos):
            cap = bool(m["limit"] or m["cap"])
            approx = bool(m["approx"] or m["around"])
            if cap and (approx or m["exact"] or m["target"]):
                raise ValueError("Separate a face target from a hard limit.")
            if not any(m[k] for k in ("label", "reduce", "target", "limit", "exact", "triangles", "quads", "faces")):
                raise ValueError("Specify a face unit or an explicit target.")
            number = Fraction(m["num"].replace(",", ""))
            number *= {"万": 10000, "k": 1000, None: 1}[m["scale"]]
            if number.denominator != 1 or not 1 <= number <= (10**9 if cap else 10**8):
                raise ValueError("Expected a positive integer face count within budget limits.")
            if m["reduce"]:
                set_field("reduce", True)
            if cap and m["triangles"]:
                # Resolve the unit after all clauses, including a later quad target.
                if triangle_cap is not None and triangle_cap != number:
                    raise ValueError("Conflicting triangle limits.")
                triangle_cap = int(number)
            else:
                if m["triangles"] or m["quads"]:
                    set_field("topology", "triangles" if m["triangles"] else "quads")
                set_field("face_limit" if cap else "faces", int(number))
            approximate |= approx
            exact |= bool(m["exact"])
        elif m := _WORDS.match(text, pos):
            if m.lastgroup in ("yes", "no"):
                set_field("reduce", m.lastgroup == "yes")
            else:
                set_field("topology", m.lastgroup)
        else:
            raise ValueError(f"Unsupported mesh instruction near {text[pos:pos+24]!r}.")
        pos = _SEPARATOR.match(text, m.end()).end()

    if triangle_cap is not None:
        if result.get("topology") in ("quads", "keep"):
            set_field("max_triangles", triangle_cap)
        else:
            set_field("topology", "triangles")
            set_field("face_limit", triangle_cap)
    if not result or ("face_tolerance" in result and "faces" not in result):
        raise ValueError("Expected a mesh instruction. Tolerance requires a target.")
    if approximate:
        result.setdefault("face_tolerance", 5)
    if exact:
        set_field("face_tolerance", 0)
    if result.get("topology") == "keep" and result.get("reduce"):
        raise ValueError("Cannot reduce and keep the original topology.")
    lower = result.get("faces", 0) * (100 - result.get("face_tolerance", 0))
    factor = 2 if result.get("topology") == "quads" else 1
    if lower > 100 * min(result.get("face_limit", 10**9), result.get("max_triangles", 10**9) // factor):
        raise ValueError("Face target outside the hard budget.")
    return result
