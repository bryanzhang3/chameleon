"""Hard-constraint checks on a finished output design. Any violation = candidate rejected."""

import math
from typing import Any, Dict, List

from . import config
from .geometry import footprint
from .parse import parse
from .textfit import TextSpec, longest_word, measure

REQUIRED_COMMON = ("id", "type", "x", "y", "width", "height")
REQUIRED_BY_TYPE = {
    "text": ("content", "font_family", "font_size", "color"),
    "image": ("asset_id",),
    "shape": ("shape_type", "fill_color"),
}
# fields the engine may change; everything else must be byte-identical to the source
MUTABLE = {"x", "y", "width", "height", "font_size"}
if config.ALLOW_ALIGN_CHANGE:
    MUTABLE.add("text_align")
if config.SCALE_LETTER_SPACING:
    MUTABLE.add("letter_spacing")
if config.ALLOW_FIT_CHANGE:
    MUTABLE.add("fit")
if config.ALLOW_ZINDEX_CHANGE:
    MUTABLE.add("z_index")
if config.ALLOW_HIDE_VIA_OPACITY:
    MUTABLE.add("opacity")


def _finite(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def check(source: Dict[str, Any], output: Dict[str, Any], text_fit: bool = True) -> List[str]:
    problems: List[str] = []
    if "canvas" not in output or "elements" not in output:
        return ["missing canvas/elements"]
    W, H = output["canvas"].get("width"), output["canvas"].get("height")
    tol = config.CANVAS_TOL

    src_ids = [e.get("id") for e in source["elements"]]
    out_ids = [e.get("id") for e in output["elements"]]
    if sorted(map(str, src_ids)) != sorted(map(str, out_ids)) or len(set(map(str, out_ids))) != len(out_ids):
        problems.append(f"id mismatch: missing {set(src_ids) - set(out_ids)}, extra {set(out_ids) - set(src_ids)}")
        return problems
    src_by_id = {e.get("id"): e for e in source["elements"]}

    for el in output["elements"]:
        eid = el.get("id")
        src = src_by_id[eid]
        for f in REQUIRED_COMMON + REQUIRED_BY_TYPE.get(el.get("type"), ()):
            if f in src and f not in el:
                problems.append(f"{eid}: missing {f}")
        for k, v in src.items():
            if k not in MUTABLE and el.get(k, object()) != v:
                problems.append(f"{eid}: field {k} changed")
        if not all(_finite(el.get(k)) for k in ("x", "y", "width", "height")):
            problems.append(f"{eid}: non-finite geometry")
            continue
        if el["width"] < 0 or el["height"] < 0:
            problems.append(f"{eid}: negative size")
        t = el.get("type")
        rot = el.get("rotation", 0) if _finite(el.get("rotation", 0)) else 0
        x0, y0, x1, y1 = footprint(el["x"], el["y"], el["width"], el["height"], rot)
        sw, sh = source.get("canvas", {}).get("width", W), source.get("canvas", {}).get("height", H)
        s_rot = src.get("rotation", 0) if _finite(src.get("rotation", 0)) else 0
        sb = footprint(src.get("x", 0), src.get("y", 0), src.get("width", 0), src.get("height", 0), s_rot) \
            if all(_finite(src.get(k)) for k in ("x", "y", "width", "height")) else (0, 0, 0, 0)
        bled = sb[0] < -tol or sb[1] < -tol or sb[2] > sw + tol or sb[3] > sh + tol
        offcanvas = x0 < -tol or y0 < -tol or x1 > W + tol or y1 > H + tol
        if offcanvas and not (bled and t == "shape" and not config.PULL_OFFCANVAS_INSIDE):
            problems.append(f"{eid}: off-canvas ({x0:.1f},{y0:.1f},{x1:.1f},{y1:.1f}) vs {W}x{H}")
        if t == "image" and el.get("fit", "contain") != "cover" and src.get("height") and src.get("width"):
            a0 = src["width"] / src["height"]
            a1 = el["width"] / el["height"] if el["height"] else float("inf")
            if abs(a1 / a0 - 1) > config.ASPECT_TOL:
                problems.append(f"{eid}: image aspect {a1:.3f} vs source {a0:.3f}")
        if t == "text":
            fs = el.get("font_size")
            if not _finite(fs) or fs < 1:
                problems.append(f"{eid}: bad font_size {fs}")
                continue
            if text_fit:
                e = parse({"canvas": output["canvas"], "elements": [el]}).els[0]
                spec = TextSpec.of(e)
                m = measure(spec, int(fs), el["width"])
                if m.height > el["height"] + tol:
                    problems.append(f"{eid}: text height {m.height:.1f} > box {el['height']:.1f}")
                if m.max_line > el["width"] + tol and longest_word(spec, int(fs)) <= el["width"]:
                    problems.append(f"{eid}: line {m.max_line:.1f} wider than box {el['width']:.1f}")
                elif longest_word(spec, int(fs)) > el["width"] + tol:
                    problems.append(f"{eid}: word wider than box")
    return problems
