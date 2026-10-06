"""Geometry solver.

A layout is a small tree of nodes (Stack / Row / Flow containers over unit leaves). Every
node can `measure(s, max_w, max_h)` at a global scale `s` and `place()` itself in a rect.
`fit()` binary-searches the largest `s` that fits a region. Sizes are measured on the
*ink* box (images exclude transparent margins); `Meas.ext` keeps how far the full element
box sticks out, so layouts space by what is visible while boxes still stay on canvas.

Units that do not make it into the tree (corner stickers, demoted elements) are placed by
`tuck()`, a free-space search on an occupancy grid.
"""

import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from . import config
from .analyze import Unit
from .geometry import Rect, footprint, rot_bbox, union
from .parse import El
from .textfit import (TextSpec, largest_size, longest_word, measure, optical_offset,
                      robust_width, settle)

EPS = 1e-4


@dataclass
class Geo:
    x: float
    y: float
    w: float
    h: float
    size: Optional[int] = None       # text font size
    align: Optional[str] = None      # text_align override (only if config allows)


Layout = Dict[str, Geo]


@dataclass
class Ctx:
    W: float
    H: float
    floor: int                       # legibility floor for this canvas (px)
    allow_align: bool = config.ALLOW_ALIGN_CHANGE


@dataclass
class Meas:
    w: float                          # ink width
    h: float                          # ink height
    ok: bool = True
    ext: Tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)   # full box beyond ink: l, t, r, b
    data: Any = None


def legibility_floor(W: float, H: float) -> int:
    f = config.FLOOR_FRAC * min(W, H)
    return int(round(min(config.FLOOR_MAX_PX, max(config.FLOOR_MIN_PX, f))))


def text_floor(e: El, ctx: Ctx) -> int:
    """Never shrink a text below the legibility floor, unless the source was already smaller."""
    return int(max(1, min(ctx.floor, math.floor(e.size))))


# --------------------------------------------------------------------------------------
# Leaves
# --------------------------------------------------------------------------------------

class Node:
    flex = False

    def pref_w(self, s: float) -> float:
        raise NotImplementedError

    def measure(self, s: float, max_w: float, max_h: float) -> Meas:
        raise NotImplementedError

    def place(self, x: float, y: float, rw: float, rh: float, m: Meas, out: Layout) -> None:
        raise NotImplementedError

    def units(self) -> List[Unit]:
        raise NotImplementedError


def _hpos(x: float, rw: float, w: float, align: str) -> float:
    if align == "left":
        return x
    if align == "right":
        return x + rw - w
    return x + (rw - w) / 2


class TextLeaf(Node):
    flex = True

    def __init__(self, unit: Unit, ctx: Ctx, k: float = 1.0, widen: float = 1.0, align: str = "center",
                 min_size: Optional[int] = None):
        self.unit, self.ctx, self.k, self.widen, self.align = unit, ctx, k, widen, align
        self.e: El = unit.members[0]
        self.spec = TextSpec.of(self.e)
        self.min_size = min_size if min_size is not None else text_floor(self.e, ctx)

    def units(self):
        return [self.unit]

    def _size(self, s: float) -> int:
        return max(self.min_size, int(round(self.e.size * s * self.k)))

    def pref_w(self, s: float) -> float:
        size = self._size(s)
        return self.e.w * size / self.e.size * self.widen

    def measure(self, s: float, max_w: float, max_h: float) -> Meas:
        size = self._size(s)
        hard_min = 1   # a word wider than the space shrinks as far as needed (legibility is scored)
        while True:
            lw = longest_word(self.spec, size) + 1.0
            if lw <= max_w + EPS or size <= hard_min:
                break
            # word width is ~linear in size: jump close, then step
            size = max(hard_min, min(size - 1, int(size * max_w / lw) + 1))
        # integer widths: identical results, far more measurement cache hits
        width = max(1, math.floor(min(max_w, max(self.e.w * size / self.e.size * self.widen, lw))))
        limit = max(1, math.floor(max_w))
        width, m = settle(self.spec, size, width, limit)
        while m.max_line > limit + EPS and size > 1:
            # letter spacing can make even the settled lines too wide: shrink like a long word
            size = max(1, min(size - 1, int(size * limit / m.max_line)))
            width, m = settle(self.spec, size, min(width, limit), limit)
        if m.height > max_h + EPS and width < limit:
            width, m = settle(self.spec, size, limit, limit)
        tw = max(1.0, robust_width(self.spec, size, m, width))
        ok = m.height <= max_h + EPS and m.max_line <= min(width, max_w) + EPS
        return Meas(tw, m.height, ok, data=(size, tw, m))

    def place(self, x, y, rw, rh, m, out):
        size, tw, tm = m.data
        bx = _hpos(x, rw, tw, self.align)
        by = y + (rh - m.h) / 2
        align = None
        if self.ctx.allow_align and self.align != self.e.align and tm.n > 1:
            align = self.align
        out[self.e.id] = Geo(bx, by, tw, tm.height, size, align)


class ImageLeaf(Node):
    """Contain image. `fill_h` (banner rows) sizes it to that share of the available height
    instead of the global scale."""

    def __init__(self, unit: Unit, ctx: Ctx, k: float = 1.0, align: str = "center",
                 fill_h: Optional[float] = None):
        self.unit, self.ctx, self.k, self.align, self.fill_h = unit, ctx, k, align, fill_h
        self.e: El = unit.members[0]

    def units(self):
        return [self.unit]

    def _full(self, s: float, max_w: float, max_h: float):
        e = self.e
        l, t, r, b = e.ink
        f = s * self.k
        if self.fill_h is not None:
            f = self.fill_h * max_h / max(EPS, e.h * (b - t))
        fw, fh = max(1e-3, e.w * f), max(1e-3, e.h * f)
        iw, ih = fw * (r - l), fh * (b - t)
        c = min(1.0, max_w / max(iw, EPS), max_h / max(ih, EPS), 0.998 * self.ctx.W / fw, 0.998 * self.ctx.H / fh)
        return fw * c, fh * c

    def pref_w(self, s):
        l, _, r, _ = self.e.ink
        return self.e.w * s * self.k * (r - l)

    def measure(self, s, max_w, max_h):
        fw, fh = self._full(s, max_w, max_h)
        l, t, r, b = self.e.ink
        return Meas(fw * (r - l), fh * (b - t), True, (l * fw, t * fh, (1 - r) * fw, (1 - b) * fh), (fw, fh))

    def place(self, x, y, rw, rh, m, out):
        fw, fh = m.data
        ix = _hpos(x, rw, m.w, self.align)
        iy = y + (rh - m.h) / 2
        out[self.e.id] = Geo(ix - m.ext[0], iy - m.ext[1], fw, fh)


class GroupLeaf(Node):
    """Rigid unit: one uniform scale + translate. Labels are re-centered in their buttons."""

    def __init__(self, unit: Unit, ctx: Ctx, k: float = 1.0, align: str = "center",
                 min_label: Optional[int] = None):
        self.unit, self.ctx, self.k, self.align = unit, ctx, k, align
        self.box = unit.box
        self.bw = max(1e-3, self.box[2] - self.box[0])
        self.bh = max(1e-3, self.box[3] - self.box[1])
        sizes = [t.size for t in unit.texts]
        floors = [min(min_label if min_label is not None else ctx.floor, t.size) / t.size for t in unit.texts]
        self.s_min = max(floors) if floors else 0.0
        self.min_text = min(sizes) if sizes else None

    def units(self):
        return [self.unit]

    def pref_w(self, s):
        return self.bw * max(s * self.k, self.s_min)

    def measure(self, s, max_w, max_h):
        sg = max(s * self.k, self.s_min)
        c = min(1.0, max_w / (self.bw * sg), max_h / (self.bh * sg), 0.998 * self.ctx.W / (self.bw * sg),
                0.998 * self.ctx.H / (self.bh * sg))
        sg2 = sg * c
        # too big even at the floor: shrink anyway, down to the tuck floor
        ok = sg2 >= self.s_min - 1e-9 or (self.min_text is not None and
                                          self.min_text * sg2 >= min(config.TUCK_FLOOR_PX, self.min_text) - 1e-9)
        return Meas(self.bw * sg2, self.bh * sg2, ok, data=sg2)

    def place(self, x, y, rw, rh, m, out):
        sg = m.data
        X = _hpos(x, rw, m.w, self.align)
        Y = y + (rh - m.h) / 2
        place_group(self.unit, X, Y, sg, out)


def place_group(unit: Unit, X: float, Y: float, sg: float, out: Layout) -> None:
    bx, by = unit.box[0], unit.box[1]
    for e in unit.members:
        g = Geo(X + (e.x - bx) * sg, Y + (e.y - by) * sg, e.w * sg, e.h * sg)
        if e.type == "text":
            g.size = max(1, int(round(e.size * sg)))
        out[e.id] = g
    _fix_labels(unit, out)


def _fix_labels(unit: Unit, out: Layout) -> None:
    """Refit each grouped text after scaling and center it optically inside its shape."""
    shapes = [e for e in unit.members if e.type == "shape" and e.shape_type in ("rectangle", "ellipse")]
    for t in unit.texts:
        g = out[t.id]
        spec = TextSpec.of(t)
        src_lines = measure(spec, max(1, int(t.size)), t.w).n
        def fits(size: int) -> bool:
            mm = measure(spec, size, g.w)
            return mm.n <= src_lines and mm.max_line <= g.w + EPS

        g.size = largest_size(fits, g.size)    # largest size that keeps the source line count
        m = measure(spec, g.size, g.w)
        # host shape: the one containing the label center
        tcx, tcy = t.x + t.w / 2, t.y + t.h / 2
        host = None
        for s in shapes:
            if s.x - 1 <= tcx <= s.x + s.w + 1 and s.y - 1 <= tcy <= s.y + s.h + 1 and abs(s.rot - t.rot) < 0.5:
                if host is None or s.w * s.h < host.w * host.h:
                    host = s
        old_cx, old_cy = g.x + g.w / 2, g.y + g.h / 2
        g.h = m.height
        if host is None:
            g.y = old_cy - g.h / 2
            continue
        hg = out[host.id]
        scx, scy = hg.x + hg.w / 2, hg.y + hg.h / 2
        d = optical_offset(m) - g.h / 2           # optical center sits d below the box center
        if abs((t.x + t.w / 2) - (host.x + host.w / 2)) <= 0.1 * host.w:
            th = math.radians(t.rot)               # both rotate about their own centers
            cx, cy = scx + d * math.sin(th), scy - d * math.cos(th)
        else:
            cx, cy = old_cx, scy - d
        g.x, g.y = cx - g.w / 2, cy - g.h / 2


def make_leaf(unit: Unit, ctx: Ctx, k_img: float = 1.0, k_text: float = 1.0, widen: float = 1.0,
              align: str = "center", min_text: Optional[int] = None, fill_h: Optional[float] = None) -> Node:
    if unit.kind == "text":
        return TextLeaf(unit, ctx, k_text, widen, align, min_text)
    if unit.kind == "image":
        return ImageLeaf(unit, ctx, k_img, align, fill_h)
    return GroupLeaf(unit, ctx, k_text, align, min_text)


# --------------------------------------------------------------------------------------
# Containers
# --------------------------------------------------------------------------------------

def _ext_of(children: Sequence[Tuple[float, float, Meas]], w: float, h: float):
    """Container full-box extension, given child ink offsets (x, y) inside a w*h ink box."""
    l = t = r = b = 0.0
    for x, y, m in children:
        l = max(l, m.ext[0] - x)
        t = max(t, m.ext[1] - y)
        r = max(r, x + m.w + m.ext[2] - w)
        b = max(b, y + m.h + m.ext[3] - h)
    return (l, t, r, b)


class Stack(Node):
    def __init__(self, children: List[Node], gap: float, align: str = "center", justify: str = "center",
                 max_gap: Optional[float] = None):
        self.children, self.gap, self.align, self.justify = children, gap, align, justify
        self.max_gap = max_gap if max_gap is not None else gap * 3
        self.flex = any(c.flex for c in children)

    def units(self):
        return [u for c in self.children for u in c.units()]

    def pref_w(self, s):
        return max((c.pref_w(s) for c in self.children), default=0.0)

    def measure(self, s, max_w, max_h):
        ms = [c.measure(s, max_w, max_h) for c in self.children]
        h = sum(m.h for m in ms) + self.gap * max(0, len(ms) - 1)
        w = max((m.w for m in ms), default=0.0)
        ok = all(m.ok for m in ms) and h <= max_h + EPS and w <= max_w + EPS
        pos, y = [], 0.0
        for m in ms:
            pos.append((_hpos(0, w, m.w, self.align), y, m))
            y += m.h + self.gap
        return Meas(w, h, ok, _ext_of(pos, w, h), ms)

    def place(self, x, y, rw, rh, m, out):
        ms = m.data
        n = len(ms)
        gap = self.gap
        if self.justify == "spread" and n > 1:
            gap = min(self.max_gap, max(self.gap, (rh - sum(c.h for c in ms)) / (n - 1)))
        total = sum(c.h for c in ms) + gap * max(0, n - 1)
        top = y + (rh - total) / 2
        for c, cm in zip(self.children, ms):
            c.place(x, top, rw, cm.h, cm, out)
            top += cm.h + gap


class Row(Node):
    def __init__(self, children: List[Node], gap: float, justify: str = "center", max_gap: Optional[float] = None):
        self.children, self.gap, self.justify = children, gap, justify
        self.max_gap = max_gap
        self.flex = any(c.flex for c in children)

    def units(self):
        return [u for c in self.children for u in c.units()]

    def pref_w(self, s):
        return sum(c.pref_w(s) for c in self.children) + self.gap * max(0, len(self.children) - 1)

    def measure(self, s, max_w, max_h):
        n = len(self.children)
        ms: List[Optional[Meas]] = [None] * n
        used = self.gap * max(0, n - 1)
        for i, c in enumerate(self.children):
            if not c.flex:
                ms[i] = c.measure(s, max_w, max_h)
                used += ms[i].w
        flex = [i for i, c in enumerate(self.children) if c.flex]
        rem = max_w - used
        if flex:
            prefs = [max(1.0, self.children[i].pref_w(s)) for i in flex]
            tot = sum(prefs)
            for i, p in zip(flex, prefs):
                ms[i] = self.children[i].measure(s, max(1.0, rem * p / tot), max_h)
        w = sum(m.w for m in ms) + self.gap * max(0, n - 1)
        h = max((m.h for m in ms), default=0.0)
        ok = all(m.ok for m in ms) and w <= max_w + EPS and h <= max_h + EPS and rem > 0
        pos, x = [], 0.0
        for m in ms:
            pos.append((x, (h - m.h) / 2, m))
            x += m.w + self.gap
        return Meas(w, h, ok, _ext_of(pos, w, h), ms)

    def place(self, x, y, rw, rh, m, out):
        ms = m.data
        n = len(ms)
        content = sum(c.w for c in ms)
        gap = self.gap
        if self.justify == "between" and n > 1:
            gap = max(self.gap, (rw - content) / (n - 1))
            if self.max_gap is not None:
                gap = min(gap, self.max_gap)
        total = content + gap * max(0, n - 1)
        left = x + (rw - total) / 2
        for c, cm in zip(self.children, ms):
            c.place(left, y, cm.w, rh, cm, out)
            left += cm.w + gap


class Flow(Node):
    """Wrapping row (badge lists): equal gaps, rows aligned per `align`."""

    def __init__(self, children: List[Node], gap: float, align: str = "center"):
        self.children, self.gap, self.align = children, gap, align

    def units(self):
        return [u for c in self.children for u in c.units()]

    def pref_w(self, s):
        return sum(c.pref_w(s) for c in self.children) + self.gap * max(0, len(self.children) - 1)

    def measure(self, s, max_w, max_h):
        ms = [c.measure(s, max_w, max_h) for c in self.children]
        rows: List[List[int]] = [[]]
        rw = 0.0
        for i, m in enumerate(ms):
            need = m.w + (self.gap if rows[-1] else 0.0)
            if rows[-1] and rw + need > max_w + EPS:
                rows.append([i])
                rw = m.w
            else:
                rows[-1].append(i)
                rw += need
        widths = [sum(ms[i].w for i in r) + self.gap * (len(r) - 1) for r in rows]
        heights = [max(ms[i].h for i in r) for r in rows]
        w = max(widths)
        h = sum(heights) + self.gap * (len(rows) - 1)
        ok = all(m.ok for m in ms) and w <= max_w + EPS and h <= max_h + EPS
        return Meas(w, h, ok, data=(ms, rows, widths, heights))

    def place(self, x, y, rw, rh, m, out):
        ms, rows, widths, heights = m.data
        top = y + (rh - m.h) / 2
        for r, rwid, rhgt in zip(rows, widths, heights):
            left = _hpos(x, rw, rwid, self.align)
            for i in r:
                self.children[i].place(left, top, ms[i].w, rhgt, ms[i], out)
                left += ms[i].w + self.gap
            top += rhgt + self.gap


# --------------------------------------------------------------------------------------
# Fitting a tree into a region
# --------------------------------------------------------------------------------------

def fit(root: Node, region: Rect, ctx: Ctx, s_lo: float = 0.02, s_hi: float = 3.0, iters: int = 18
        ) -> Optional[Tuple[float, Meas, Rect]]:
    """Largest scale whose ink fits `region` while full boxes (transparent image margins)
    stay on canvas. Returns (scale, measurement, region actually used)."""

    def check(s: float) -> Optional[Tuple[Meas, Rect]]:
        reg = region
        for _ in range(3):
            rw, rh = reg[2] - reg[0], reg[3] - reg[1]
            if rw <= 0 or rh <= 0:
                return None
            m = root.measure(s, rw, rh)
            if not m.ok or m.w > rw + EPS or m.h > rh + EPS:
                return None
            # where the full boxes would land if the ink fills the region from its edges
            adj = (max(region[0], m.ext[0]), max(region[1], m.ext[1]),
                   min(region[2], ctx.W - m.ext[2]), min(region[3], ctx.H - m.ext[3]))
            if adj == reg or (m.w <= adj[2] - adj[0] + EPS and m.h <= adj[3] - adj[1] + EPS
                              and all(abs(a - b) < 1e-3 for a, b in zip(adj, reg))):
                return m, reg
            reg = adj
        rw, rh = reg[2] - reg[0], reg[3] - reg[1]
        m = root.measure(s, rw, rh)
        if m.ok and m.w <= rw + EPS and m.h <= rh + EPS and m.ext[0] <= reg[0] + EPS and \
                m.ext[1] <= reg[1] + EPS and reg[2] + m.ext[2] <= ctx.W + EPS and reg[3] + m.ext[3] <= ctx.H + EPS:
            return m, reg
        return None

    best = check(s_lo)
    if best is None:
        return None
    top = check(s_hi)
    if top is not None:
        return s_hi, top[0], top[1]
    lo, hi = s_lo, s_hi
    for _ in range(iters):
        mid = (lo + hi) / 2
        r = check(mid)
        if r is not None:
            lo, best = mid, r
        else:
            hi = mid
    return lo, best[0], best[1]


def place_root(root: Node, region: Rect, m: Meas, out: Layout) -> None:
    root.place(region[0], region[1], region[2] - region[0], region[3] - region[1], m, out)


# --------------------------------------------------------------------------------------
# Element-level helpers
# --------------------------------------------------------------------------------------

def geo_rbox(e: El, g: Geo) -> Rect:
    return footprint(g.x, g.y, g.w, g.h, e.rot)


def geo_ink(e: El, g: Geo) -> Rect:
    l, t, r, b = e.ink if e.type == "image" else (0.0, 0.0, 1.0, 1.0)
    x0, y0 = g.x + l * g.w, g.y + t * g.h
    w, h = (r - l) * g.w, (b - t) * g.h
    return rot_bbox(x0, y0, w, h, e.rot)


def unit_ink(unit: Unit, out: Layout) -> Rect:
    return union(geo_ink(e, out[e.id]) for e in unit.members)


def unit_rbox(unit: Unit, out: Layout) -> Rect:
    return union(geo_rbox(e, out[e.id]) for e in unit.members)


def shift_unit(unit: Unit, out: Layout, dx: float, dy: float) -> None:
    for e in unit.members:
        out[e.id].x += dx
        out[e.id].y += dy


def clamp_unit(unit: Unit, out: Layout, ctx: Ctx) -> None:
    """Translate a unit so its full (rotated) boxes lie inside the canvas; shrink if larger.
    A lone text is refit (width capped, largest font that fits) since its height grows as it
    narrows; anything else scales uniformly."""
    for _ in range(6):
        b = unit_rbox(unit, out)
        bw, bh = b[2] - b[0], b[3] - b[1]
        if bw <= ctx.W + EPS and bh <= ctx.H + EPS:
            break
        e = unit.members[0]
        if len(unit.members) == 1 and e.type == "text":
            g = out[e.id]
            spec = TextSpec.of(e)
            g.w = min(g.w, ctx.W)

            def fits(z: int) -> bool:
                r = footprint(0, 0, g.w, measure(spec, z, g.w).height, e.rot)
                return r[2] - r[0] <= ctx.W + EPS and r[3] - r[1] <= ctx.H + EPS and longest_word(spec, z) <= g.w

            for _ in range(8):
                g.size = largest_size(fits, g.size or int(e.size))
                if fits(g.size):
                    break
                g.w *= 0.7          # rotated: a narrower box may be what fits
            cy = g.y + g.h / 2
            g.h = measure(spec, g.size, g.w).height
            g.y = cy - g.h / 2
            continue
        k = min(ctx.W / max(bw, 1e-9), ctx.H / max(bh, 1e-9)) * 0.999
        scale_unit(unit, out, k, (b[0] + b[2]) / 2, (b[1] + b[3]) / 2)
    b = unit_rbox(unit, out)
    dx = -b[0] if b[0] < 0 else (ctx.W - b[2] if b[2] > ctx.W else 0.0)
    dy = -b[1] if b[1] < 0 else (ctx.H - b[3] if b[3] > ctx.H else 0.0)
    shift_unit(unit, out, dx, dy)


def scale_unit(unit: Unit, out: Layout, k: float, cx: float, cy: float) -> None:
    for e in unit.members:
        g = out[e.id]
        ex, ey = g.x + g.w / 2, g.y + g.h / 2
        g.w *= k
        g.h *= k
        g.x = cx + (ex - cx) * k - g.w / 2
        g.y = cy + (ey - cy) * k - g.h / 2
        if g.size is not None:
            g.size = max(1, int(math.floor(g.size * k)))
            if len(unit.members) == 1:
                ey = g.y + g.h / 2
                g.h = measure(TextSpec.of(e), g.size, g.w).height
                g.y = ey - g.h / 2
    if len(unit.members) > 1:
        _fix_labels(unit, out)


# --------------------------------------------------------------------------------------
# Tuck: free-space placement on an occupancy grid
# --------------------------------------------------------------------------------------

class Occupancy:
    def __init__(self, ctx: Ctx, margin_x: float, margin_y: float):
        self.ctx = ctx
        self.cell = max(1.0, min(ctx.W, ctx.H) / 120.0, max(ctx.W, ctx.H) / 400.0)
        self.nx = int(math.ceil(ctx.W / self.cell))
        self.ny = int(math.ceil(ctx.H / self.cell))
        self.grid = np.zeros((self.ny, self.nx), dtype=np.int32)
        self.mx, self.my = margin_x, margin_y

    def mark(self, r: Rect, pad: float = 0.0) -> None:
        c = self.cell
        x0 = max(0, int(math.floor((r[0] - pad) / c)))
        y0 = max(0, int(math.floor((r[1] - pad) / c)))
        x1 = min(self.nx, int(math.ceil((r[2] + pad) / c)))
        y1 = min(self.ny, int(math.ceil((r[3] + pad) / c)))
        if x1 > x0 and y1 > y0:
            self.grid[y0:y1, x0:x1] = 1

    def _integral(self) -> np.ndarray:
        ii = np.zeros((self.ny + 1, self.nx + 1), dtype=np.int64)
        ii[1:, 1:] = self.grid.cumsum(0).cumsum(1)
        return ii

    def least_overlap(self, w: float, h: float, ext: Tuple[float, float, float, float],
                      anchor: Tuple[float, float]) -> Tuple[float, float]:
        """Top-left inside the margins with the fewest occupied cells, nearest the anchor."""
        ctx, c = self.ctx, self.cell
        lo_x, lo_y = max(self.mx, ext[0]), max(self.my, ext[1])
        hi_x = max(lo_x, min(ctx.W - self.mx, ctx.W - ext[2]) - w)
        hi_y = max(lo_y, min(ctx.H - self.my, ctx.H - ext[3]) - h)
        xs = np.linspace(lo_x, hi_x, max(2, int((hi_x - lo_x) / c) + 1))
        ys = np.linspace(lo_y, hi_y, max(2, int((hi_y - lo_y) / c) + 1))
        X, Y = np.meshgrid(xs, ys)
        ii = self._integral()
        gx0 = np.floor(X / c).astype(int).clip(0, self.nx)
        gy0 = np.floor(Y / c).astype(int).clip(0, self.ny)
        gx1 = np.ceil((X + w) / c).astype(int).clip(0, self.nx)
        gy1 = np.ceil((Y + h) / c).astype(int).clip(0, self.ny)
        occ = ii[gy1, gx1] - ii[gy0, gx1] - ii[gy1, gx0] + ii[gy0, gx0]
        d = ((X + w / 2 - anchor[0]) ** 2 + (Y + h / 2 - anchor[1]) ** 2) / (ctx.W ** 2 + ctx.H ** 2)
        i = int(np.argmin(occ + d))
        return float(X.flat[i]), float(Y.flat[i])

    def find(self, w: float, h: float, ext: Tuple[float, float, float, float], anchor: Tuple[float, float],
             pad: float) -> Optional[Tuple[float, float]]:
        """Top-left of a free w*h ink box nearest `anchor` (ink-center target), keeping the
        full box on canvas and the ink inside the margins. None if nothing is free."""
        c = self.cell
        ctx = self.ctx
        cw = int(math.ceil((w + 2 * pad) / c))
        chh = int(math.ceil((h + 2 * pad) / c))
        if cw > self.nx or chh > self.ny:
            return None
        ii = self._integral()
        sums = ii[chh:, cw:] - ii[:-chh, cw:] - ii[chh:, :-cw] + ii[:-chh, :-cw]
        free = sums == 0
        if not free.any():
            return None
        ys, xs = np.nonzero(free)
        x = xs * c + pad
        y = ys * c + pad
        lo_x = max(self.mx, ext[0])
        lo_y = max(self.my, ext[1])
        hi_x = min(ctx.W - self.mx, ctx.W - ext[2]) - w
        hi_y = min(ctx.H - self.my, ctx.H - ext[3]) - h
        if hi_x < lo_x - EPS or hi_y < lo_y - EPS:
            return None
        x = np.clip(x, lo_x, max(lo_x, hi_x))
        y = np.clip(y, lo_y, max(lo_y, hi_y))
        # clipping may move a box onto occupied cells: re-check
        gx0 = np.floor((x - pad) / c).astype(int).clip(0, self.nx)
        gy0 = np.floor((y - pad) / c).astype(int).clip(0, self.ny)
        gx1 = np.ceil((x + w + pad) / c).astype(int).clip(0, self.nx)
        gy1 = np.ceil((y + h + pad) / c).astype(int).clip(0, self.ny)
        occ = ii[gy1, gx1] - ii[gy0, gx1] - ii[gy1, gx0] + ii[gy0, gx0]
        okm = occ == 0
        if not okm.any():
            return None
        x, y = x[okm], y[okm]
        d = (x + w / 2 - anchor[0]) ** 2 + (y + h / 2 - anchor[1]) ** 2
        i = int(np.argmin(d))
        return float(x[i]), float(y[i])


def anchor_point(unit: Unit, W0: float, H0: float, W: float, H: float, w: float, h: float,
                 mx: float, my: float) -> Tuple[float, float]:
    """Where a unit's ink center should go to keep its source anchor (edge/corner/center)."""
    b = unit.ink
    cx, cy = (b[0] + b[2]) / 2 / W0, (b[1] + b[3]) / 2 / H0

    def axis(c: float, size: float, lo: float, total: float) -> float:
        if c < 1 / 3:
            return lo + size / 2
        if c > 2 / 3:
            return total - lo - size / 2
        return c * total

    return axis(cx, w, mx, W), axis(cy, h, my, H)


def tuck(units: List[Unit], out: Layout, occ: Occupancy, ctx: Ctx, s_hint: float, W0: float, H0: float,
         pad: float) -> None:
    """Place each unit as large as possible (<= s_hint) in free space near its source anchor.
    Badge lists travel together as one wrapping row. Text may go down to TUCK_FLOOR_PX (then a
    couple of px lower) before an overlapping spot is accepted."""
    limit = (ctx.W - 2 * occ.mx, ctx.H - 2 * occ.my)
    badges = [u for u in units if u.role == "badge"]
    items: List[List[Unit]] = [[u] for u in units if not (u.role == "badge" and len(badges) > 1)]
    if len(badges) > 1:
        items.append(sorted(badges, key=lambda u: (u.order, u.id)))
    items.sort(key=lambda us: (-max(u.importance for u in us), us[0].order, us[0].id))

    def variants(us: List[Unit], fl: int) -> List[Node]:
        if len(us) > 1:
            return [Flow([make_leaf(u, ctx, min_text=fl) for u in us], 0.3 * pad + 2)]
        u = us[0]
        if u.kind == "text":
            return [make_leaf(u, ctx, widen=wd, min_text=fl) for wd in (1.0, 2.0, 4.0, 8.0, 16.0)]
        return [make_leaf(u, ctx, min_text=fl)]

    for us in items:
        ref = us[0] if len(us) == 1 else Unit(id="tuck", members=[m for u in us for m in u.members])
        src_min = int(min((t.size for u in us for t in u.texts), default=99))
        has_text = any(u.texts for u in us)
        floors = [max(1, min(f, src_min)) for f in (config.TUCK_FLOOR_PX, config.TUCK_FLOOR_PX - 1,
                                                     config.TUCK_FLOOR_PX - 2)] if has_text else [1]
        best = None
        tries: List[Node] = []
        hint = s_hint * (0.5 if all(u.role == "missing" for u in us) else 1.0)   # placeholders stay small
        for fl in floors:
            tries = variants(us, fl)
            for s in [hint * (0.85 ** i) for i in range(18)]:
                for node in tries:
                    m = node.measure(s, *limit)
                    if not m.ok:
                        continue
                    anc = anchor_point(ref, W0, H0, ctx.W, ctx.H, m.w, m.h, occ.mx, occ.my)
                    pos = occ.find(m.w, m.h, m.ext, anc, pad)
                    if pos is None and pad > 0:
                        pos = occ.find(m.w, m.h, m.ext, anc, 0.0)
                    if pos is not None:
                        best = (node, m, pos)
                        break
                if best:
                    break
            if best:
                break
        if best is None:
            node = tries[-1]
            m = node.measure(hint * 0.85 ** 17, *limit)
            anc = anchor_point(ref, W0, H0, ctx.W, ctx.H, m.w, m.h, occ.mx, occ.my)
            best = (node, m, occ.least_overlap(m.w, m.h, m.ext, anc))
        node, m, (x, y) = best
        node.place(x, y, m.w, m.h, m, out)
        for u in us:
            clamp_unit(u, out, ctx)
            occ.mark(unit_ink(u, out), pad)
