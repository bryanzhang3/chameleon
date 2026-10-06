"""Turn a Layout into the output design dict, and the last-resort safe fallback."""

import copy
import math
from typing import Any, Dict

from . import config
from .parse import Design
from .solve import Geo, Layout
from .textfit import TextSpec, largest_size, longest_word, measure, settle


def _r(v: float) -> float:
    return round(float(v), 2)


def assemble(d: Design, layout: Layout, W: int, H: int) -> Dict[str, Any]:
    els = []
    for e in d.els:
        el = copy.deepcopy(e.raw)
        g = layout.get(e.id)
        if g is not None:
            x, y, w, h = g.x, g.y, g.w, g.h
            if e.type == "text":
                # round text boxes up: a wider box never adds lines, a taller one never clips
                w, h = math.ceil(w * 100) / 100, math.ceil(h * 100) / 100
            else:
                w, h = round(float(w), 4), round(float(h), 4)
                if e.type == "image" and e.fit != "cover" and e.w > 0 and e.h > 0:
                    h = w * e.h / e.w          # exact source aspect, whatever the rounding
            el["x"], el["y"], el["width"], el["height"] = _r(x), _r(y), w, h
            if e.type == "text" and g.size is not None:
                el["font_size"] = int(g.size)
                if config.SCALE_LETTER_SPACING and e.ls and "letter_spacing" in el:
                    el["letter_spacing"] = e.ls * int(g.size) / e.size
                if g.align is not None:
                    el["text_align"] = g.align
        els.append(el)
    return {"canvas": {"width": W, "height": H}, "elements": els}


def safe_fallback(source: Dict[str, Any], target: Dict[str, Any]) -> Dict[str, Any]:
    """Uniform scale-to-fit, centered, every element clamped. Used only if everything else fails."""
    W, H = int(target["width"]), int(target["height"])
    W0 = float(source.get("canvas", {}).get("width") or W)
    H0 = float(source.get("canvas", {}).get("height") or H)
    k = min(W / W0, H / H0)
    ox, oy = (W - W0 * k) / 2, (H - H0 * k) / 2
    from .parse import parse
    d = parse(source)
    layout: Layout = {}
    for e in d.els:
        if e.type == "image" and e.fit == "cover" and e.w * e.h >= 0.9 * W0 * H0:
            from .baseline import place_background
            layout[e.id] = place_background(e, W, H)
            continue
        w, h = min(e.w * k, W), min(e.h * k, H)
        if e.type == "image" and e.w > 0 and e.h > 0:
            c = min(W / (e.w * k), H / (e.h * k), 1.0)
            w, h = e.w * k * c, e.h * k * c
        g = Geo(e.x * k + ox, e.y * k + oy, w, h)
        if e.type == "text":
            spec = TextSpec.of(e)
            g.size = largest_size(lambda z: longest_word(spec, z) <= W, max(1, int(e.size * k)))
            g.w = min(W, max(g.w, longest_word(spec, g.size) + 1))
            g.w, m = settle(spec, g.size, g.w, W)
            g.size = largest_size(lambda z: measure(spec, z, g.w).height <= H, g.size)
            g.h = measure(spec, g.size, g.w).height
        # clamp, accounting for rotation
        from .geometry import footprint
        b = footprint(g.x, g.y, g.w, g.h, e.rot)
        if b[2] - b[0] > W or b[3] - b[1] > H:
            s = min(W / max(b[2] - b[0], 1e-9), H / max(b[3] - b[1], 1e-9)) * 0.999
            cx, cy = g.x + g.w / 2, g.y + g.h / 2
            g.w *= s
            g.h *= s
            g.x, g.y = cx - g.w / 2, cy - g.h / 2
            b = footprint(g.x, g.y, g.w, g.h, e.rot)
        g.x += -b[0] if b[0] < 0 else (W - b[2] if b[2] > W else 0)
        g.y += -b[1] if b[1] < 0 else (H - b[3] if b[3] > H else 0)
        layout[e.id] = g
    return assemble(d, layout, W, H)
