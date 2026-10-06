"""Candidate layouts: aspect-ratio class -> parametric archetypes, plus the anchor baseline.

Archetypes
  stack   vertical stack in source reading order (tall / square / wide)
  split   hero image beside a text column (square / wide / ultra-wide)
  row     single row: logo | hero | text | badges | CTA (ultra-wide / banner)
  anchor  anchor-preserving baseline (every class)
Corner stickers, missing assets and demoted units are tucked into free space afterwards.
"""

import itertools
import os
import random
import zlib
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from . import config
from .analyze import Analysis, Unit
from .baseline import anchor_layout, canvas_scale, place_decoratives
from .solve import (Ctx, Flow, Layout, Node, Occupancy, Row, Stack, clamp_unit, fit, make_leaf,
                    place_root, tuck, unit_ink)


@dataclass
class Candidate:
    name: str
    params: Dict
    layout: Layout
    scale: float = 0.0
    demoted: List[str] = field(default_factory=list)


def aspect_class(W: float, H: float) -> str:
    r = W / H
    if r < 0.6:
        return "ultra-tall"
    if r < 0.9:
        return "tall"
    if r <= 1.15:
        return "square"
    if r <= 2.2:
        return "wide"
    if r <= 5:
        return "ultra-wide"
    return "banner"


PROTECTED = ("headline",)


class Builder:
    def __init__(self, an: Analysis, ctx: Ctx, W0: float, H0: float):
        self.an, self.ctx, self.W0, self.H0 = an, ctx, W0, H0
        self.k_canvas = canvas_scale(W0, H0, ctx.W, ctx.H)
        self.short = min(ctx.W, ctx.H)

    # -- shared pieces ------------------------------------------------------------------
    def margins(self, frac: float) -> Tuple[float, float]:
        W, H = self.ctx.W, self.ctx.H
        m = frac * self.short
        mx = max(m, 0.025 * W) if W > 2.2 * H else m
        my = max(m, 0.025 * H) if H > 2.2 * W else m
        return mx, my

    def leaves(self, units: List[Unit], align: str, k_img: float, widen: float, gap: float) -> List[Node]:
        nodes: List[Node] = []
        badges = [u for u in units if u.role == "badge"]
        flow_done = False
        for u in units:
            if u.role == "badge" and len(badges) > 1:
                if not flow_done:
                    nodes.append(Flow([make_leaf(b, self.ctx, k_img=k_img, align=align) for b in badges],
                                      gap * 0.6, align))
                    flow_done = True
                continue
            nodes.append(make_leaf(u, self.ctx, k_img=k_img, widen=widen, align=align))
        return nodes

    def finish(self, name: str, params: Dict, out: Layout, placed: List[Unit], rest: List[Unit],
               s: float, mx: float, my: float, pad: float, demoted: List[str]) -> Candidate:
        ctx = self.ctx
        for u in placed:
            clamp_unit(u, out, ctx)
        occ = Occupancy(ctx, mx, my)
        for u in placed:
            occ.mark(unit_ink(u, out), pad)
        s_hint = min(max(s, 0.6 * self.k_canvas), 1.2 * max(self.k_canvas, s))
        tuck(rest, out, occ, ctx, s_hint, self.W0, self.H0, pad)
        place_decoratives(self.an, ctx, out, self.W0, self.H0)
        return Candidate(name, params, out, s, demoted)

    def solve_tree(self, build: Callable[[List[Unit]], Node], units: List[Unit], region,
                   s_hi: float, extra_demote: Tuple[str, ...] = ()):
        inc = [u for u in units if u.role not in extra_demote or u.role in PROTECTED]
        # units that cannot fit the region even alone go first
        rw, rh = region[2] - region[0], region[3] - region[1]
        for u in list(inc):
            if u.role not in PROTECTED and not make_leaf(u, self.ctx).measure(0.02, rw, rh).ok:
                inc.remove(u)
        while inc:
            root = build(inc)
            r = fit(root, region, self.ctx, s_lo=0.02, s_hi=s_hi)
            if r is not None:
                return root, r[0], r[1], inc, r[2]
            droppable = [u for u in inc if u.role not in PROTECTED]
            if not droppable:
                return None
            inc.remove(min(droppable, key=lambda u: (u.importance, -u.order)))
        return None

    def s_hi(self) -> float:
        return min(3.0, max(self.ctx.W / self.W0, self.ctx.H / self.H0))

    # -- archetypes ---------------------------------------------------------------------
    def stack(self, align: str, k_img: float, justify: str, bands: bool, margin: float, gapf: float,
              widen: float = 1.0) -> Optional[Candidate]:
        ctx = self.ctx
        mx, my = self.margins(margin)
        gap = gapf * self.short
        corner = [u for u in self.an.units if u.corner or u.role in ("missing", "sticker")]
        main = [u for u in self.an.units if u not in corner]
        if not main:
            return None
        top, bot = my, ctx.H - my
        if bands:
            for u in corner:
                h = make_leaf(u, ctx).measure(self.k_canvas, ctx.W * 0.45, ctx.H * 0.2).h + gap
                if u.corner and u.corner[0] == "t":
                    top = max(top, my + h)
                elif u.corner and u.corner[0] == "b":
                    bot = min(bot, ctx.H - my - h)
        # fine print that sat at the bottom of the source gets its own bottom band
        out: Layout = {}
        footer = [u for u in main if u.role == "legal" and (u.ink[1] + u.ink[3]) / 2 > 0.75 * self.H0]
        for u in reversed(footer):
            leaf = make_leaf(u, ctx, widen=8.0, align=align)
            fm = leaf.measure(max(self.k_canvas, 0.5), ctx.W - 2 * mx, 0.2 * ctx.H)
            if not fm.ok:
                continue
            leaf.place(mx, bot - fm.h, ctx.W - 2 * mx, fm.h, fm, out)
            bot -= fm.h + gap
        footer = [u for u in footer if u.members[0].id in out]
        main = [u for u in main if u not in footer]
        if bot - top < 0.4 * ctx.H or not main:
            return None
        region = (mx, top, ctx.W - mx, bot)

        def build(inc):
            return Stack(self.leaves(inc, align, k_img, widen, gap), gap, align, justify,
                         max_gap=max(gap * 3, 0.15 * self.short))

        r = self.solve_tree(build, main, region, self.s_hi())
        if r is None:
            return None
        root, s, m, inc, region = r
        place_root(root, region, m, out)
        inc = inc + footer
        rest = [u for u in self.an.units if u not in inc]
        params = dict(align=align, k_img=k_img, justify=justify, bands=bands, margin=margin, gap=gapf, widen=widen)
        return self.finish("stack", params, out, inc, rest, s, mx, my, gap * 0.5, [u.id for u in main if u not in inc])

    def split(self, side: str, k_img: float, align: str, margin: float, gapf: float,
              logo_in_text: bool = True, demote: Tuple[str, ...] = ()) -> Optional[Candidate]:
        ctx = self.ctx
        heroes = self.an.role("hero")
        if not heroes:
            return None
        hero = heroes[0]
        mx, my = self.margins(margin)
        gap = gapf * self.short
        col_gap = max(gap * 1.5, 0.03 * ctx.W)
        corner = [u for u in self.an.units if u.corner or u.role in ("missing", "sticker")]
        text_units = [u for u in self.an.units if u not in corner and u is not hero
                      and (logo_in_text or u.role != "logo")]
        region = (mx, my, ctx.W - mx, ctx.H - my)

        def build(inc):
            col = Stack(self.leaves(inc, align, 1.0, 1.6, gap), gap, align, "center", max_gap=gap * 2)
            img = make_leaf(hero, ctx, k_img=k_img)
            kids = [img, col] if side == "L" else [col, img]
            return Row(kids, col_gap, "center")

        r = self.solve_tree(build, text_units, region, self.s_hi(), demote)
        if r is None:
            return None
        root, s, m, inc, region = r
        out: Layout = {}
        place_root(root, region, m, out)
        placed = inc + [hero]
        rest = [u for u in self.an.units if u not in placed]
        params = dict(side=side, k_img=k_img, align=align, margin=margin, gap=gapf, logo_in_text=logo_in_text,
                      demote=demote)
        return self.finish("split", params, out, placed, rest, s, mx, my, gap * 0.5,
                           [u.id for u in text_units if u not in inc])

    def row(self, justify: str, hero_pos: str, text_align: str, margin: float, demote: Tuple[str, ...],
            logo_h: float = 0.6, hero_h: float = 1.0, logo_pos: str = "edge") -> Optional[Candidate]:
        ctx = self.ctx
        mx, my = self.margins(margin)
        gap = 0.06 * ctx.H
        col_gap = max(0.025 * ctx.W, gap)
        units = [u for u in self.an.units if u.role not in ("missing", "sticker")]
        logo = next((u for u in units if u.role == "logo"), None)
        hero = next((u for u in units if u.role == "hero"), None)
        cta = next((u for u in units if u.role == "cta"), None)
        texts = [u for u in units if u not in (logo, hero, cta)]
        optional = [u for u in units if u.role not in PROTECTED]
        region = (mx, my, ctx.W - mx, ctx.H - my)

        def build(inc):
            kids: List[Node] = []
            if logo in inc and logo_pos == "edge":
                kids.append(make_leaf(logo, ctx, fill_h=logo_h))
            if hero in inc and hero_pos == "left":
                kids.append(make_leaf(hero, ctx, fill_h=hero_h))
            col_units = [u for u in texts if u in inc]
            if logo in inc and logo_pos == "col":
                col_units = [logo] + col_units
            if col_units:
                kids.append(Stack(self.leaves(col_units, text_align, 1.0, 10.0, gap), gap, text_align, "center"))
            if hero in inc and hero_pos == "right":
                kids.append(make_leaf(hero, ctx, fill_h=hero_h))
            if cta in inc:
                kids.append(make_leaf(cta, ctx))
            return Row(kids, col_gap, justify, max_gap=col_gap * 4)

        r = self.solve_tree(build, units, region, self.s_hi(), demote)
        if r is None:
            return None
        root, s, m, inc, region = r
        out: Layout = {}
        place_root(root, region, m, out)
        rest = [u for u in self.an.units if u not in inc]
        params = dict(justify=justify, hero_pos=hero_pos, text_align=text_align, margin=margin, demote=demote,
                      logo_h=logo_h, hero_h=hero_h, logo_pos=logo_pos)
        return self.finish("row", params, out, inc, rest, s, mx, my, col_gap * 0.3,
                           [u.id for u in optional if u not in inc])

    def anchor(self, uniform: bool = False) -> Candidate:
        return Candidate("uniform" if uniform else "anchor", {},
                         anchor_layout(self.an, self.ctx, self.W0, self.H0, uniform), self.k_canvas)


def generate(an: Analysis, ctx: Ctx, W0: float, H0: float, seed: int = config.SEED) -> List[Candidate]:
    b = Builder(an, ctx, W0, H0)
    cls = aspect_class(ctx.W, ctx.H)
    specs: List[Tuple[str, Dict]] = []
    left_ok = config.ALLOW_ALIGN_CHANGE
    has_corner = any(u.corner for u in an.units)
    if cls in ("ultra-tall", "tall", "square", "wide"):
        for k_img, justify, bands in itertools.product((0.8, 1.1, 1.5), ("center", "spread"),
                                                       (True, False) if has_corner else (False,)):
            specs.append(("stack", dict(align="center", k_img=k_img, justify=justify, bands=bands,
                                        margin=0.06, gapf=0.03)))
        if left_ok and cls in ("tall", "ultra-tall", "square"):
            for k_img in (0.9, 1.3):
                specs.append(("stack", dict(align="left", k_img=k_img, justify="spread", bands=has_corner,
                                            margin=0.07, gapf=0.03)))
    if cls in ("square", "wide", "ultra-wide"):
        for side, k_img in itertools.product(("L", "R"), (1.0, 1.5)):
            for align in (("left", "center") if left_ok else ("center",)):
                specs.append(("split", dict(side=side, k_img=k_img, align=align, margin=0.06, gapf=0.03)))
        if cls == "ultra-wide":
            for side in ("L", "R"):
                specs.append(("split", dict(side=side, k_img=1.5, align="left" if left_ok else "center",
                                            margin=0.06, gapf=0.03, demote=("legal", "body", "badge"))))
    if cls in ("ultra-wide", "banner"):
        demotes = [(), ("legal",), ("legal", "body"), ("legal", "body", "badge"),
                   ("legal", "body", "badge", "subhead")]
        ta = "left" if left_ok else "center"
        if cls == "banner":
            for hero_pos, demote, logo_h in itertools.product(("left", "right"), demotes, (0.5, 0.75)):
                specs.append(("row", dict(justify="between", hero_pos=hero_pos, text_align=ta, margin=0.08,
                                          demote=demote, logo_h=logo_h)))
            for demote in demotes[1:4]:
                specs.append(("row", dict(justify="center", hero_pos="left", text_align="center", margin=0.08,
                                          demote=demote, logo_h=0.6, hero_h=0.85)))
        else:
            for hero_pos, demote, logo_pos in itertools.product(("left", "right"), demotes[::2], ("edge", "col")):
                specs.append(("row", dict(justify="between", hero_pos=hero_pos, text_align=ta, margin=0.08,
                                          demote=demote, logo_h=0.45, logo_pos=logo_pos)))
    # seeded perturbations (margins 4-8%, gaps): deterministic per task content
    key = f"{ctx.W}x{ctx.H}|{W0}x{H0}|" + ",".join(sorted(e.id for e in an.design.els))
    rng = random.Random(seed ^ zlib.crc32(key.encode()))
    base = [sp for sp in specs if sp[0] in ("stack", "split")]
    for name, p in rng.sample(base, min(6, len(base))):
        q = dict(p, margin=round(rng.uniform(0.04, 0.08), 3))
        if "gapf" in q:
            q["gapf"] = round(rng.uniform(0.02, 0.045), 3)
        specs.append((name, q))
    if len(specs) > config.MAX_CANDIDATES - 1:
        specs = sorted(rng.sample(specs, config.MAX_CANDIDATES - 1), key=specs.index)
    out = [b.anchor(), b.anchor(uniform=True)]
    for name, p in specs:
        try:
            c = getattr(b, name)(**p)
        except Exception:  # a broken archetype must never take the task down
            if os.environ.get("CHAMELEON_DEBUG"):
                raise
            c = None
        if c is not None:
            out.append(c)
    return out
