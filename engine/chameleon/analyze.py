"""Role inference and unit grouping. No model: geometry, type, z-order and a few name hints.

A *unit* is what the layout moves as one rigid block: a `group_id` group, a text with the
translucent shape under it (underlay), or a single element.
"""

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .geometry import Rect, area, inter, union
from .parse import Design, El

ROLE_WEIGHT = {
    "headline": 1.0, "cta": 0.9, "logo": 0.85, "hero": 0.8, "subhead": 0.65, "badge": 0.5,
    "sticker": 0.45, "body": 0.45, "image": 0.4, "legal": 0.3, "missing": 0.05,
    "decorative": 0.1, "background": 0.0,
}
CONTENT_ROLES = {"headline", "subhead", "body", "legal", "cta", "badge", "sticker", "logo", "hero",
                 "image", "missing"}
_CTA_VERBS = re.compile(r"^\s*(shop|buy|order|get|try|learn|discover|explore|book|sign|join|start|"
                        r"download|subscribe|see|view|find|claim|save|register|reserve|call|visit)\b",
                        re.IGNORECASE)


@dataclass
class Unit:
    id: str
    members: List[El]
    role: str = "body"
    importance: float = 0.0
    corner: Optional[str] = None          # e.g. "tl", "br" when anchored to a source corner
    order: float = 0.0                    # source reading order key

    @property
    def box(self) -> Rect:
        """Source axis-aligned bbox (rotation included)."""
        return union(m.rbox for m in self.members)

    @property
    def ink(self) -> Rect:
        """Source visible bbox (transparent image margins excluded)."""
        return union(m.ink_box for m in self.members)

    @property
    def texts(self) -> List[El]:
        return [m for m in self.members if m.type == "text"]

    @property
    def main_text(self) -> Optional[El]:
        t = self.texts
        return max(t, key=lambda e: (e.size, len(e.content))) if t else None

    @property
    def rotated(self) -> bool:
        return any(abs(m.rot) > 0.5 for m in self.members)

    @property
    def kind(self) -> str:
        if len(self.members) > 1:
            return "group"
        return self.members[0].type


@dataclass
class Analysis:
    design: Design
    background: List[El] = field(default_factory=list)
    decorative: List[El] = field(default_factory=list)
    units: List[Unit] = field(default_factory=list)   # content units, reading order

    def role(self, role: str) -> List[Unit]:
        return [u for u in self.units if u.role == role]


def _covers_canvas(e: El, W: float, H: float) -> bool:
    b = e.box
    return area((max(0, b[0]), max(0, b[1]), min(W, b[2]), min(H, b[3]))) >= 0.9 * W * H


def _is_filled_box(e: El) -> bool:
    return e.type == "shape" and e.shape_type in ("rectangle", "ellipse") and e.eff_alpha > 0.05


def analyze(d: Design) -> Analysis:
    W, H = d.W, d.H
    a = Analysis(d)
    els = sorted(d.els, key=lambda e: (e.z, e.idx))
    used = set()

    # 1. background layers: anything covering >=90% of the canvas that is not text
    for e in els:
        if e.type in ("image", "shape") and not e.group and _covers_canvas(e, W, H):
            a.background.append(e)
            used.add(e.id)

    # 2. explicit groups
    groups: Dict[str, List[El]] = {}
    for e in d.els:
        if e.id not in used and e.group:
            groups.setdefault(e.group, []).append(e)
    units: List[Unit] = []
    for gid in sorted(groups, key=lambda g: min(m.idx for m in groups[g])):
        mem = groups[gid]
        units.append(Unit(id=f"group:{gid}", members=mem))
        used.update(m.id for m in mem)

    # 3. underlays: a filled shape (or panel image) snugly under one text, below it in z
    loose_texts = [e for e in d.els if e.type == "text" and e.id not in used]
    for s in [e for e in els if e.id not in used and (_is_filled_box(e) or (e.type == "image" and not e.missing))]:
        best, best_cov = None, 0.0
        for t in loose_texts:
            if t.z < s.z:
                continue
            # the shape must wrap the text closely (a pill / panel), not just pass behind it
            cov = inter(s.box, t.box) / max(1.0, area(t.box))
            snug = inter(s.box, t.box) / max(1.0, area(s.box))
            if cov >= 0.8 and snug >= 0.3 and s.w <= 1.6 * t.w + 2 * t.size and s.h <= 3 * t.h + 2 * t.size \
                    and s.eff_alpha >= 0.3:
                if cov > best_cov:
                    best, best_cov = t, cov
        if best is not None:
            u = next((u for u in units if best in u.members), None)
            if u is None:
                units.append(Unit(id=f"under:{best.id}", members=[s, best]))
                used.add(best.id)
            else:
                u.members.insert(0, s)
            used.add(s.id)

    # 4. remaining shapes are decorative; remaining texts/images are single units
    for e in d.els:
        if e.id in used:
            continue
        if e.type in ("shape", "other"):
            a.decorative.append(e)
        else:
            units.append(Unit(id=e.id, members=[e]))
        used.add(e.id)

    _assign_roles(a, units, W, H)
    for u in units:
        cx = (u.ink[0] + u.ink[2]) / 2
        cy = (u.ink[1] + u.ink[3]) / 2
        u.order = cy / H + 0.01 * cx / W
    a.units = sorted(units, key=lambda u: (u.order, u.id))
    return a


def _corner(r: Rect, W: float, H: float) -> Optional[str]:
    """Which source corner a small unit hugs, if any."""
    mx, my = 0.2 * W, 0.15 * H
    if (r[2] - r[0]) > 0.55 * W or (r[3] - r[1]) > 0.3 * H:
        return None
    v = "t" if r[1] < my else "b" if r[3] > H - my else None
    h = "l" if r[0] < mx else "r" if r[2] > W - mx else None
    if v and h:
        return v + h
    return None


def _assign_roles(a: Analysis, units: List[Unit], W: float, H: float) -> None:
    canvas_area = W * H
    images = [u for u in units if u.kind == "image"]
    texts = [u for u in units if u.kind == "text"]
    groups = [u for u in units if u.kind == "group"]

    # images: missing -> logo -> hero -> image
    rest = []
    for u in images:
        e = u.members[0]
        if e.missing:
            u.role = "missing"
        else:
            rest.append(u)
    logos = []
    for u in rest:
        e = u.members[0]
        ink = u.ink
        frac = area(ink) / canvas_area
        named = "logo" in e.asset_id.lower() or "logo" in e.id.lower()
        cy = (ink[1] + ink[3]) / 2
        edge = cy < 0.22 * H or cy > 0.78 * H
        if named or (frac < 0.06 and edge and (ink[2] - ink[0]) >= 1.2 * (ink[3] - ink[1])):
            logos.append(u)
    named_logos = [u for u in logos if "logo" in u.members[0].asset_id.lower()]
    for u in named_logos or logos[:1]:
        u.role = "logo"
    others = sorted([u for u in rest if u.role != "logo"], key=lambda u: -area(u.ink))
    for i, u in enumerate(others):
        u.role = "hero" if i == 0 else "image"

    # groups: button-like (shape + text) -> cta / badge; rotated -> sticker
    buttons = []
    for u in groups:
        has_text = bool(u.texts)
        has_box = any(_is_filled_box(m) for m in u.members)
        if u.rotated:
            u.role = "sticker"
        elif has_text and has_box:
            buttons.append(u)
        elif has_text:
            u.role = "body"
        elif any(m.type == "image" for m in u.members):
            u.role = "image"
        else:
            u.role = "image"
    buttons += [u for u in units if u.id.startswith("under:") and u not in buttons]
    if buttons:
        def cta_key(u: Unit):
            b = u.box
            verb = 1.0 if (u.main_text and _CTA_VERBS.match(u.main_text.content)) else 0.0
            return (verb, area(b) / canvas_area * 10 + (b[1] + b[3]) / 2 / H)
        cta = max(buttons, key=cta_key)
        cy = (cta.box[1] + cta.box[3]) / 2
        verb = bool(cta.main_text and _CTA_VERBS.match(cta.main_text.content))
        if verb or cy > 0.45 * H or len(buttons) == 1 and area(cta.box) > 0.02 * canvas_area:
            cta.role = "cta"
        for u in buttons:
            if u is not cta or u.role != "cta":
                u.role = "badge"

    # texts: tiers by font size / length
    if texts:
        sizes = sorted((u.main_text.size for u in texts), reverse=True)
        top = sizes[0]
        med = sizes[len(sizes) // 2]
        by_size = sorted(texts, key=lambda u: (-u.main_text.size, len(u.main_text.content), u.order))
        head = by_size[0]
        head.role = "headline"
        for u in by_size[1:]:
            t = u.main_text
            b = u.box
            bottom = b[1] > 0.85 * H
            if t.size <= 0.36 * top and (len(t.content) > 40 or bottom):
                u.role = "legal"
            elif t.size <= 0.6 * med and t.size <= 0.5 * top and bottom and len(t.content) > 40:
                u.role = "legal"
            elif _CTA_VERBS.match(t.content) and len(t.content.split()) <= 5 and \
                    not any(x.role == "cta" for x in units):
                u.role = "cta"
            elif t.size >= 0.4 * top and len(t.content) <= 260:
                u.role = "subhead"
            else:
                u.role = "body"
        subs = [u for u in texts if u.role == "subhead"]
        for u in sorted(subs, key=lambda u: -u.main_text.size)[1:]:
            u.role = "body"

    # corners + importance
    for u in units:
        if u.role in ("badge", "sticker", "missing", "logo", "image"):
            u.corner = _corner(u.ink, W, H)
        vis = area(u.ink) / canvas_area
        alpha = max((m.eff_alpha for m in u.members), default=1.0)
        u.importance = ROLE_WEIGHT.get(u.role, 0.3) * (0.7 + 0.3 * min(1.0, vis * 8)) * (0.5 + 0.5 * alpha)
