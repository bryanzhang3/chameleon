"""Candidate scoring that mirrors the judging rubric.

geometric(): collisions, legibility floor, hierarchy, size/space use, margins, balance,
             alignment, logo proportion, similarity to source.
pixels():    renders the candidate without its text and measures, under every text box,
             WCAG contrast against the text color and background busyness.
Higher is better. `terms` are kept for debugging and the harness reports.
"""

import io
import math
from itertools import combinations
from typing import Dict, List, Optional, Tuple

import numpy as np

from . import config
from .analyze import Analysis, Unit
from .geometry import area, inter, union
from .solve import Ctx, Layout, text_floor, unit_ink

WEIGHTS = {
    "overlap": 40.0,
    "legibility": 30.0,
    "tiny_text": 25.0,
    "hierarchy": 8.0,
    "scale": 45.0,
    "space": 8.0,
    "margin": 30.0,
    "balance": 6.0,
    "align": 4.0,
    "logo": 6.0,
    "similarity": 4.0,
    "demoted": 6.0,
    "contrast": 25.0,
    "busy": 6.0,
}

_PAIR_W = {("text", "text"): 1.5, ("text", "image"): 1.0, ("group", "text"): 1.2, ("group", "group"): 1.0,
           ("group", "image"): 0.8, ("image", "image"): 0.3}


def _kind(u: Unit) -> str:
    return u.kind if u.kind in ("text", "image") else "group"


def geometric(an: Analysis, layout: Layout, ctx: Ctx, W0: float, H0: float,
              demoted: Optional[List[str]] = None) -> Tuple[float, Dict[str, float]]:
    W, H = ctx.W, ctx.H
    units = [u for u in an.units if all(m.id in layout for m in u.members)]
    inks = {u.id: unit_ink(u, layout) for u in units}
    t: Dict[str, float] = {}

    # collisions between content units (ink boxes); overlap the source already had is intent
    ov = 0.0
    for a, b in combinations(units, 2):
        ia = inter(inks[a.id], inks[b.id])
        if ia <= 0:
            continue
        frac = ia / max(1.0, min(area(inks[a.id]), area(inks[b.id])))
        frac -= inter(a.ink, b.ink) / max(1.0, min(area(a.ink), area(b.ink))) + 0.1
        if frac <= 0:
            continue
        w = _PAIR_W.get(tuple(sorted((_kind(a), _kind(b)))), 1.0)
        ov += w * frac * (0.5 + max(a.importance, b.importance))
    t["overlap"] = ov

    # legibility
    leg = tiny = 0.0
    for u in units:
        for e in u.texts:
            size = layout[e.id].size or e.size
            fl = text_floor(e, ctx)
            if size < fl:
                leg += u.importance * (fl - size) / fl
            if size < 9:
                tiny += (0.3 + u.importance) * (9 - size) / 9
    t["legibility"] = leg
    t["tiny_text"] = tiny

    # hierarchy: loose texts keep their size order
    loose = [u.members[0] for u in units if u.kind == "text"]
    inv = 0.0
    for a, b in combinations(loose, 2):
        if a.size > 1.1 * b.size and (layout[a.id].size or 0) < (layout[b.id].size or 0):
            inv += 1.0
        elif b.size > 1.1 * a.size and (layout[b.id].size or 0) < (layout[a.id].size or 0):
            inv += 1.0
    t["hierarchy"] = inv / max(1, len(loose) - 1)

    # scale retention vs. the area-preserving scale (rewards using the space)
    k_ref = math.sqrt(W * H / (W0 * H0))
    k_fit = min(W / W0, H / H0)
    k_goal = math.sqrt(k_ref * k_fit)
    num = den = 0.0
    for u in units:
        if u.role in ("missing",):
            continue
        a0 = max(1.0, area(u.ink))
        lin = math.sqrt(area(inks[u.id]) / a0)
        num += u.importance * min(1.0, lin / k_goal)
        den += u.importance
    t["scale"] = 1.0 - (num / den if den else 1.0)

    # space use: union bbox of main content vs canvas
    main = [inks[u.id] for u in units if u.role not in ("missing", "legal")]
    bb = union(main) if main else (0, 0, W, H)
    cover = area(bb) / (W * H)
    t["space"] = max(0.0, 0.55 - cover)
    cx, cy = (bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2
    t["balance"] = abs(cx / W - 0.5) + abs(cy / H - 0.5)

    # margins: content newly hugging the canvas edge (edge-to-edge in the source is intent)
    m = 0.02 * min(W, H)
    m0 = 0.02 * min(W0, H0)
    mpen = 0.0
    for u in units:
        r, s0 = inks[u.id], u.ink
        for d, d0 in ((r[0], s0[0]), (r[1], s0[1]), (W - r[2], W0 - s0[2]), (H - r[3], H0 - s0[3])):
            if d < m and d0 >= m0:
                mpen += (m - d) / m * (0.3 + u.importance)
    t["margin"] = mpen / max(1, len(units))

    # alignment: share of units sharing a left/center/right line with another unit
    xs = []
    for u in units:
        r = inks[u.id]
        xs.append((r[0], (r[0] + r[2]) / 2, r[2]))
    tol = 0.004 * W + 1
    aligned = 0
    for i, a in enumerate(xs):
        if any(abs(a[k] - b[k]) <= tol for j, b in enumerate(xs) if j != i for k in range(3)):
            aligned += 1
    t["align"] = 1.0 - aligned / max(1, len(xs))

    # logo proportion: ink height vs. the short side; banners want a taller share
    S = min(W, H)
    tb = min(1.0, max(0.0, (max(W, H) / S - 2.0) / 4.0))
    lo, hi = (0.05 + 0.25 * tb) * S, (0.2 + 0.55 * tb) * S
    lp = 0.0
    for u in units:
        if u.role == "logo":
            r = inks[u.id]
            lh = max(r[3] - r[1], 1e-6)
            lp += max(0.0, lo - lh) / lo + max(0.0, lh - hi) / hi
    t["logo"] = lp

    # similarity to source positions
    sim = 0.0
    for u in units:
        s0 = u.ink
        r = inks[u.id]
        dx = abs((s0[0] + s0[2]) / 2 / W0 - (r[0] + r[2]) / 2 / W)
        dy = abs((s0[1] + s0[3]) / 2 / H0 - (r[1] + r[3]) / 2 / H)
        sim += u.importance * (dx + dy)
    t["similarity"] = sim / max(1e-6, sum(u.importance for u in units))

    t["demoted"] = sum(u.importance for u in units if demoted and u.id in demoted)

    score = 100.0 - sum(WEIGHTS[k] * v for k, v in t.items() if k in WEIGHTS)
    # small aspect changes should look like the source: faithfulness weighs more
    d = abs(math.log((W / H) / (W0 / H0)))
    score -= 40.0 * max(0.0, 1.0 - d / 0.5) * t["similarity"]
    return score, t


# --------------------------------------------------------------------------------------
# Pixel terms
# --------------------------------------------------------------------------------------

def _lum(rgb: np.ndarray) -> np.ndarray:
    c = rgb / 255.0
    c = np.where(c <= 0.03928, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * c[..., 0] + 0.7152 * c[..., 1] + 0.0722 * c[..., 2]


def render_textless(design: Dict, max_size: int = config.RENDER_MAX_SIZE):
    """Render `design` with all text removed; returns (np.uint8 HxWx3 array, scale)."""
    from PIL import Image
    from renderer.converter.convert import _get_renderer, convert_chameleon_to_crello
    d = {"canvas": design["canvas"], "elements": [e for e in design["elements"] if e.get("type") != "text"]}
    if not d["elements"]:
        W, H = design["canvas"]["width"], design["canvas"]["height"]
        s = min(1.0, max_size / max(W, H))
        return np.full((max(1, round(H * s)), max(1, round(W * s)), 3), 255, np.uint8), s
    r = _get_renderer(config.FONTS_DIR)
    ex, _ = convert_chameleon_to_crello(d, r.font_manager, config.ASSETS_DIR)
    png = r.render(ex, max_size=max_size, format="png")
    img = Image.open(io.BytesIO(png)).convert("RGB")
    W = design["canvas"]["width"]
    return np.asarray(img), img.width / W


def pixels(an: Analysis, design: Dict, layout: Layout) -> Tuple[float, Dict[str, float]]:
    img, s = render_textless(design)
    lum = _lum(img.astype(np.float64))
    h, w = lum.shape
    contrast_pen = busy_pen = 0.0
    n = 0
    for u in an.units:
        for e in u.texts:
            g = layout.get(e.id)
            if g is None:
                continue
            x0, y0 = max(0, int(g.x * s)), max(0, int(g.y * s))
            x1, y1 = min(w, int(math.ceil((g.x + g.w) * s))), min(h, int(math.ceil((g.y + g.h) * s)))
            if x1 <= x0 or y1 <= y0:
                continue
            patch = lum[y0:y1, x0:x1]
            bg = float(np.median(patch))
            a = e.color_alpha * e.opacity
            tl_full = float(_lum(np.array(e.color_rgb, dtype=np.float64)))
            tl = a * tl_full + (1 - a) * bg          # approximate alpha blend in linear light
            hi, lo = max(tl, bg), min(tl, bg)
            cr = (hi + 0.05) / (lo + 0.05)
            # worst-case pixels: 10th/90th percentile background
            p10, p90 = np.percentile(patch, [10, 90])
            worst = min((max(tl, p) + 0.05) / (min(tl, p) + 0.05) for p in (p10, p90))
            imp = 0.5 + u.importance
            contrast_pen += imp * (max(0.0, 4.5 - cr) / 4.5 + 0.5 * max(0.0, 3.0 - worst) / 3.0)
            busy_pen += imp * min(1.0, float(np.std(patch)) / 0.15)
            n += 1
    t = {"contrast": float(contrast_pen) / max(1, n), "busy": float(busy_pen) / max(1, n)}
    return -sum(WEIGHTS[k] * v for k, v in t.items()), t


def score_output(source: Dict, output: Dict, use_pixels: bool = True) -> Tuple[float, Dict[str, float]]:
    """Score a finished output design (harness use): rebuild the layout from its elements."""
    from .analyze import analyze
    from .parse import parse
    from .solve import Geo, legibility_floor
    d = parse(source)
    an = analyze(d)
    W, H = output["canvas"]["width"], output["canvas"]["height"]
    ctx = Ctx(float(W), float(H), legibility_floor(W, H))
    layout = {e["id"]: Geo(e["x"], e["y"], e["width"], e["height"],
                           int(e["font_size"]) if e.get("type") == "text" else None)
              for e in output["elements"]}
    s, t = geometric(an, layout, ctx, d.W, d.H)
    if use_pixels:
        ps, pt = pixels(an, output, layout)
        s += ps
        t = {**t, **pt}
    return s, t
