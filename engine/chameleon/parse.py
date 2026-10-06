"""Validate and normalize a source design into `El` records.

The original element dict is kept verbatim in `El.raw`; normalized defaults live only on
the `El` attributes, so unknown fields pass through to the output untouched.
"""

import copy
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import config
from .geometry import Rect, footprint, rot_bbox

_BOLD = {"bold", "semibold", "extrabold", "black"}


@dataclass
class El:
    raw: Dict[str, Any]
    idx: int
    id: str
    type: str
    x: float
    y: float
    w: float
    h: float
    rot: float = 0.0
    opacity: float = 1.0
    z: float = 0.0
    group: Optional[str] = None
    # text
    content: str = ""
    family: str = ""
    weight: str = "regular"      # normalized like the converter does
    style_key: str = "regular"   # regular | bold | italic | bolditalic (font lookup style)
    size: float = 0.0
    lh: float = config.DEFAULT_LINE_HEIGHT
    ls: float = 0.0
    align: str = "left"
    runs: List[Dict[str, Any]] = field(default_factory=list)
    color_alpha: float = 1.0
    color_rgb: Tuple[int, int, int] = (0, 0, 0)
    # image
    asset_id: str = ""
    fit: str = "contain"
    missing: bool = False
    ink: Tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)  # visible bbox, box fractions
    # shape
    shape_type: str = ""
    fill_alpha: float = 1.0

    @property
    def box(self) -> Rect:
        return (self.x, self.y, self.x + self.w, self.y + self.h)

    @property
    def rbox(self) -> Rect:
        return footprint(self.x, self.y, self.w, self.h, self.rot)

    @property
    def ink_box(self) -> Rect:
        l, t, r, b = self.ink
        x0, y0 = self.x + l * self.w, self.y + t * self.h
        x1, y1 = self.x + r * self.w, self.y + b * self.h
        return rot_bbox(x0, y0, x1 - x0, y1 - y0, self.rot) if self.rot else (x0, y0, x1, y1)

    @property
    def eff_alpha(self) -> float:
        a = self.opacity
        if self.type == "shape":
            a *= self.fill_alpha
        elif self.type == "text":
            a *= self.color_alpha
        return a


@dataclass
class Design:
    W: float
    H: float
    els: List[El]

    def by_id(self) -> Dict[str, El]:
        return {e.id: e for e in self.els}


def parse_rgba(value: Any) -> Tuple[int, int, int, float]:
    from renderer.converter.colorutil import parse_rgba as _p
    try:
        return _p(value if isinstance(value, str) else None, default=(0, 0, 0, 1.0))
    except Exception:
        return (0, 0, 0, 1.0)


def _num(v: Any, default: float) -> float:
    try:
        f = float(v)
        return f if f == f and abs(f) != float("inf") else default
    except (TypeError, ValueError):
        return default


def _norm_weight(w: Any) -> str:
    from cr_renderer.fonts import FONT_WEIGHTS
    if not isinstance(w, str) or not w:
        return "regular"
    w = w.lower()
    return w if w in FONT_WEIGHTS else "regular"


def _style_key(weight: str, raw: Dict[str, Any]) -> str:
    st = raw.get("font_style") or raw.get("italic")
    italic = st if isinstance(st, bool) else st == "italic"
    bold = weight in _BOLD
    if bold and italic:
        return "bolditalic"
    if bold:
        return "bold"
    return "italic" if italic else "regular"


@lru_cache(maxsize=256)
def asset_info(asset_id: str, assets_dir: str) -> Optional[Tuple[int, int, Tuple[int, int, int, int]]]:
    """(width, height, alpha bbox) of an asset, or None if it is missing/unreadable."""
    if not asset_id:
        return None
    p = Path(assets_dir) / asset_id
    if not p.is_file():
        return None
    try:
        from PIL import Image
        with Image.open(p) as im:
            im = im.convert("RGBA")
            a = im.getchannel("A").point(lambda v: 255 if v > 16 else 0)
            bb = a.getbbox() or (0, 0, im.width, im.height)
            return im.width, im.height, bb
    except Exception:
        return None


def _ink_fractions(info, bw: float, bh: float, fit: str) -> Tuple[float, float, float, float]:
    """Visible-pixel bbox of an asset drawn into a bw*bh box, as box fractions."""
    if info is None or bw <= 0 or bh <= 0:
        return (0.0, 0.0, 1.0, 1.0)
    iw, ih, (ax0, ay0, ax1, ay1) = info
    if fit == "contain":
        c = min(bw / iw, bh / ih)
    elif fit == "cover":
        c = max(bw / iw, bh / ih)
    else:
        return (ax0 / iw, ay0 / ih, ax1 / iw, ay1 / ih)
    ox, oy = (bw - iw * c) / 2, (bh - ih * c) / 2
    l = max(0.0, (ox + ax0 * c) / bw)
    t = max(0.0, (oy + ay0 * c) / bh)
    r = min(1.0, (ox + ax1 * c) / bw)
    b = min(1.0, (oy + ay1 * c) / bh)
    if r <= l or b <= t:
        return (0.0, 0.0, 1.0, 1.0)
    return (l, t, r, b)


def parse(source: Dict[str, Any], assets_dir: str = config.ASSETS_DIR) -> Design:
    canvas = source.get("canvas") or {}
    W = max(1.0, _num(canvas.get("width"), 1.0))
    H = max(1.0, _num(canvas.get("height"), 1.0))
    els: List[El] = []
    for i, raw in enumerate(source.get("elements") or []):
        raw = copy.deepcopy(raw)
        t = raw.get("type")
        e = El(
            raw=raw, idx=i, id=str(raw.get("id")), type=t if t in ("text", "image", "shape") else "other",
            x=_num(raw.get("x"), 0.0), y=_num(raw.get("y"), 0.0),
            w=max(0.0, _num(raw.get("width"), 1.0)), h=max(0.0, _num(raw.get("height"), 1.0)),
            rot=_num(raw.get("rotation"), 0.0), opacity=_num(raw.get("opacity"), 1.0),
            z=_num(raw.get("z_index"), 0.0), group=raw.get("group_id") or None,
        )
        if e.type == "text":
            e.content = str(raw.get("content", ""))
            e.family = str(raw.get("font_family", ""))
            e.weight = _norm_weight(raw.get("font_weight"))
            e.style_key = _style_key(e.weight, raw)
            e.size = max(1.0, _num(raw.get("font_size"), 24.0))
            e.lh = _num(raw.get("line_height"), config.DEFAULT_LINE_HEIGHT) or config.DEFAULT_LINE_HEIGHT
            e.ls = _num(raw.get("letter_spacing"), 0.0)
            e.align = raw.get("text_align") if raw.get("text_align") in ("left", "center", "right") else "left"
            e.runs = [r for r in (raw.get("style_runs") or []) if isinstance(r, dict)]
            r, g, b, a = parse_rgba(raw.get("color"))
            e.color_rgb, e.color_alpha = (r, g, b), a
        elif e.type == "image":
            e.asset_id = str(raw.get("asset_id") or "")
            e.fit = raw.get("fit") if raw.get("fit") in ("contain", "cover", "fill") else "contain"
            info = asset_info(e.asset_id, assets_dir)
            e.missing = info is None
            e.ink = _ink_fractions(info, e.w, e.h, e.fit)
        elif e.type == "shape":
            e.shape_type = str(raw.get("shape_type") or "rectangle")
            r, g, b, a = parse_rgba(raw.get("fill_color"))
            e.fill_alpha = a
            e.color_rgb = (r, g, b)
        els.append(e)
    return Design(W, H, els)
