"""Anchor-preserving baseline and shared placement for background/decorative layers.

Each unit keeps its nearest source anchor (left/center/right x top/center/bottom), is scaled
uniformly by min(W/w, H/h), text is refit, and everything is clamped inside the canvas.
It is both a candidate and the fallback when every other candidate fails the hard checks.
"""

import math
from typing import List, Tuple

from . import config
from .analyze import Analysis, Unit
from .geometry import inter
from .parse import El
from .solve import Ctx, Geo, Layout, clamp_unit, make_leaf, shift_unit, unit_ink


def canvas_scale(W0: float, H0: float, W: float, H: float) -> float:
    return min(W / W0, H / H0)


def _anchored(c0: float, c1: float, size0: float, size1: float, k: float, w: float) -> float:
    """New start coordinate on one axis, keeping the nearest anchor (start/center/end)."""
    mid = (c0 + c1) / 2 / size0
    if mid < 1 / 3:
        return c0 * k
    if mid > 2 / 3:
        return size1 - (size0 - c1) * k - w
    return mid * size1 - w / 2


def _inside(e: El, W0: float, H0: float) -> bool:
    b = e.rbox
    return b[0] >= -0.5 and b[1] >= -0.5 and b[2] <= W0 + 0.5 and b[3] <= H0 + 0.5


def place_background(e: El, W: float, H: float) -> Geo:
    """Full-canvas layer. Cover/shape boxes take the canvas aspect, others keep theirs. A rotated
    layer gets the largest box whose unrotated box and rotated bbox both fit the canvas."""
    t = math.radians(e.rot)
    c, s = abs(math.cos(t)), abs(math.sin(t))
    ar = e.w / max(e.h, 1e-6) if (e.type == "image" and e.fit != "cover") else W / H
    if s < 1e-9:
        k = min(W / ar, H)
    else:
        k = min(W / (ar * c + s), H / (ar * s + c), W / ar, H)
    w, h = ar * k, k
    return Geo((W - w) / 2, (H - h) / 2, w, h)


def place_decoratives(an: Analysis, ctx: Ctx, out: Layout, W0: float, H0: float) -> None:
    W, H = ctx.W, ctx.H
    k = canvas_scale(W0, H0, W, H)
    for e in an.background:
        out[e.id] = place_background(e, W, H)
    for e in an.decorative:
        w, h = e.w * k, e.h * k
        x = _anchored(e.x, e.x + e.w, W0, W, k, w)
        y = _anchored(e.y, e.y + e.h, H0, H, k, h)
        out[e.id] = Geo(x, y, w, h)
        if config.PULL_OFFCANVAS_INSIDE or _inside(e, W0, H0):
            clamp_unit(Unit(id=e.id, members=[e]), out, ctx)


def anchor_layout(an: Analysis, ctx: Ctx, W0: float, H0: float, uniform: bool = False) -> Layout:
    """Anchor-preserving layout. `uniform` instead scales the whole composition about the canvas
    center (relative placement and layering exactly as in the source, letterboxed)."""
    W, H = ctx.W, ctx.H
    k = canvas_scale(W0, H0, W, H)
    out: Layout = {}
    place_decoratives(an, ctx, out, W0, H0)
    for u in an.units:
        leaf = make_leaf(u, ctx)
        m = leaf.measure(k, W, H)
        ink = u.ink
        if uniform:
            x = ((ink[0] + ink[2]) / 2 - W0 / 2) * k + W / 2 - m.w / 2
            y = ((ink[1] + ink[3]) / 2 - H0 / 2) * k + H / 2 - m.h / 2
        else:
            x = _anchored(ink[0], ink[2], W0, W, k, m.w)
            y = _anchored(ink[1], ink[3], H0, H, k, m.h)
        leaf.place(x, y, m.w, m.h, m, out)
        clamp_unit(u, out, ctx)
    if not uniform:
        separate(an.units, out, ctx)
    return out


def separate(units: List[Unit], out: Layout, ctx: Ctx, iters: int = 40) -> None:
    """Iteratively push newly overlapping units apart (less important one moves), staying on canvas.
    Pairs that already overlapped in the source are left alone."""
    order = sorted(units, key=lambda u: (-u.importance, u.order, u.id))
    for _ in range(iters):
        moved = False
        for i, a in enumerate(order):
            ra = unit_ink(a, out)
            for b in order[i + 1:]:
                if inter(a.ink, b.ink) > 1.0:
                    continue                      # layered in the source: intentional
                rb = unit_ink(b, out)
                if inter(ra, rb) <= 1.0:
                    continue
                dx, dy = _push(ra, rb, ctx)
                shift_unit(b, out, dx, dy)
                clamp_unit(b, out, ctx)
                moved = True
        if not moved:
            return


def _push(a, b, ctx: Ctx) -> Tuple[float, float]:
    """Smallest translation moving b off a, preferring directions with room on canvas."""
    opts = [
        (a[2] - b[0] + 1, 0.0, ctx.W - b[2]),     # right
        (a[0] - b[2] - 1, 0.0, b[0]),             # left
        (0.0, a[3] - b[1] + 1, ctx.H - b[3]),     # down
        (0.0, a[1] - b[3] - 1, b[1]),             # up
    ]
    feasible = [(abs(dx) + abs(dy), dx, dy) for dx, dy, room in opts if room >= abs(dx) + abs(dy)]
    pool = feasible or [(abs(dx) + abs(dy), dx, dy) for dx, dy, _ in opts]
    _, dx, dy = min(pool)
    return dx, dy
