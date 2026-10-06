"""Text measurement that matches the official renderer exactly.

Line breaks come from `renderer/converter/wrap.py::wrap_text` fed with the same skia glyph
advances the converter uses (`char_widths`, float font size). Rendered line widths use
`int(font_size)` because cr-renderer builds its skia.Font with `int(element.fontSize)`.
Lines are stacked at `i * size * line_height` and drawn top-aligned (baseline = top - ascent).
"""

import math
from dataclasses import dataclass
from functools import lru_cache
from typing import List, Optional, Tuple

import skia  # type: ignore

from renderer.converter.wrap import wrap_text

from . import config


@lru_cache(maxsize=1)
def font_manager():
    from renderer.converter.convert import _get_renderer
    return _get_renderer(config.FONTS_DIR).font_manager


@lru_cache(maxsize=64)
def _typeface(family: str, weight: str, style: str):
    return skia.Typeface.MakeFromData(font_manager().lookup(family, weight, style))


@lru_cache(maxsize=20000)
def _widths(family: str, weight: str, style: str, size: float, text: str) -> Tuple[float, ...]:
    if not text:
        return ()
    font = skia.Font(_typeface(family, weight, style), size)
    return tuple(font.getWidths(font.textToGlyphs(text)))


@lru_cache(maxsize=512)
def _metrics(family: str, weight: str, style: str, size: int) -> Tuple[float, float, float]:
    """(ascent>0, descent>0, cap_height) at an integer render size."""
    m = skia.Font(_typeface(family, weight, style), size).getMetrics()
    cap = m.fCapHeight or 0.7 * size
    return -m.fAscent, m.fDescent, cap


@dataclass(frozen=True)
class TextSpec:
    content: str
    family: str
    weight: str        # normalized weight used by the converter for wrap measurement
    style: str         # regular | bold | italic | bolditalic
    lh: float = config.DEFAULT_LINE_HEIGHT
    ls: float = 0.0
    runs: Tuple[Tuple[int, int, str], ...] = ()   # (start, end_inclusive, style) render overrides
    ls_ref: float = 0.0   # >0: `ls` is defined at this font size and scales with it (tracking)

    @staticmethod
    def of(el) -> "TextSpec":
        runs = []
        for r in el.runs:
            if "font_weight" not in r and "font_style" not in r and "italic" not in r:
                continue
            bold = el.style_key in ("bold", "bolditalic")
            italic = el.style_key in ("italic", "bolditalic")
            if "font_weight" in r:
                bold = str(r.get("font_weight") or "").lower() in ("bold", "semibold", "extrabold", "black")
            if "font_style" in r or "italic" in r:
                v = r.get("font_style") or r.get("italic")
                italic = v if isinstance(v, bool) else v == "italic"
            st = "bolditalic" if bold and italic else "bold" if bold else "italic" if italic else "regular"
            try:
                runs.append((int(r.get("start", 0)), int(r.get("end", 0)), st))
            except (TypeError, ValueError):
                continue
        ref = float(el.size) if config.SCALE_LETTER_SPACING else 0.0
        return TextSpec(el.content, el.family, el.weight, el.style_key, el.lh, el.ls, tuple(runs), ref)

    def ls_at(self, size: float) -> float:
        return self.ls * size / self.ls_ref if self.ls_ref > 0 else self.ls


@dataclass(frozen=True)
class TextMeasure:
    size: int
    width: float              # wrap width the measurement used
    lines: Tuple[str, ...]
    line_widths: Tuple[float, ...]
    max_line: float
    height: float             # box height needed: max(n * size * lh, glyph ink extent)
    ascent: float
    descent: float
    cap: float
    step: float               # line advance: size * line_height

    @property
    def n(self) -> int:
        return len(self.lines)


def _style_weight(style: str) -> str:
    return "bold" if style in ("bold", "bolditalic") else "regular"


def _render_widths(spec: TextSpec, size: int) -> List[float]:
    """Per-character advances as the renderer draws them (int size, style runs applied)."""
    base = list(_widths(spec.family, _style_weight(spec.style), spec.style, float(size), spec.content))
    if not spec.runs:
        return base
    n = len(spec.content)
    styles = [spec.style] * n
    for start, end, st in spec.runs:
        for i in range(max(0, start), min(n - 1, end) + 1):
            styles[i] = st
    cache = {}
    out = []
    for i, st in enumerate(styles):
        if st == spec.style:
            out.append(base[i] if i < len(base) else 0.0)
            continue
        if st not in cache:
            cache[st] = _widths(spec.family, _style_weight(st), st, float(size), spec.content)
        w = cache[st]
        out.append(w[i] if i < len(w) else 0.0)
    return out


@lru_cache(maxsize=50000)
def measure(spec: TextSpec, size: int, width: float) -> TextMeasure:
    size = max(1, int(size))
    wrap_w = _widths(spec.family, spec.weight, spec.style, float(size), spec.content)
    wrapped = wrap_text(spec.content, list(wrap_w), float(width))
    rw = _render_widths(spec, size)
    ls = spec.ls_at(size)
    lines: List[str] = []
    widths: List[float] = []
    start = 0
    for i in range(len(wrapped) + 1):
        if i == len(wrapped) or wrapped[i] == "\n":
            seg = wrapped[start:i]
            lines.append(seg)
            w = sum(rw[start:i]) + ls * max(0, len(seg) - 1)
            widths.append(max(0.0, w))      # negative letter spacing can't make a line narrower than 0
            start = i + 1
    asc, desc, cap = _metrics(spec.family, _style_weight(spec.style), spec.style, size)
    n = len(lines)
    step = size * spec.lh
    ink = (n - 1) * step + asc + desc
    return TextMeasure(size, float(width), tuple(lines), tuple(widths), max(widths) if widths else 0.0,
                       max(n * step, ink), asc, desc, cap, step)


SLACK = 0.03   # glyph advances differ across skia builds (hinted on Linux): keep breaks stable within +-3%


def robust_width(spec: TextSpec, size: int, m: TextMeasure, width: float) -> float:
    """Tightest box width <= `width` that renders `m`'s lines with SLACK headroom and whose line
    breaks do not change if advances shift by +-SLACK (tries a few widths, then settles for the
    SLACK headroom alone)."""
    lo = math.ceil(m.max_line * (1 + SLACK)) + 1.0
    if lo >= width:
        return width
    tw = lo
    for _ in range(6):                       # bounded: a few widths, else keep the slack width
        if tw >= width:
            break
        if measure(spec, size, tw).lines == m.lines and \
                measure(spec, size, tw * (1 - SLACK)).lines == m.lines and \
                measure(spec, size, tw * (1 + SLACK)).lines == m.lines:
            return tw
        tw = math.ceil(tw * (1 + SLACK / 2)) + 1.0
    return lo if measure(spec, size, lo).lines == m.lines else width


def largest_size(ok, hi: int) -> int:
    """Largest integer size in [1, hi] with ok(size) true (assumed monotone); 1 if none."""
    hi = max(1, int(hi))
    if ok(hi):
        return hi
    lo, hi = 1, hi - 1
    while lo < hi:
        mid = (lo + hi + 1) // 2
        lo, hi = (mid, hi) if ok(mid) else (lo, mid - 1)
    return lo


def settle(spec: TextSpec, size: int, width: float, limit: float) -> Tuple[float, TextMeasure]:
    """Box width whose rendered lines fit it. The renderer wraps ignoring letter spacing but draws
    with it, so a positive spacing can push lines past the wrap width; widen until stable."""
    m = measure(spec, size, width)
    for _ in range(8):
        if m.max_line <= width + 1e-6:
            break
        nw = math.ceil(m.max_line) + 1.0
        if nw > limit:
            break
        width = nw
        m = measure(spec, size, width)
    return width, m


@lru_cache(maxsize=50000)
def longest_word(spec: TextSpec, size: int) -> float:
    """Width of the widest unbreakable run (the renderer never breaks words)."""
    rw = _render_widths(spec, max(1, int(size)))
    ls = spec.ls_at(max(1, int(size)))
    best = cur = 0.0
    n = 0
    for c, w in zip(spec.content, rw):
        if c in (" ", "\n"):
            best = max(best, cur + ls * max(0, n - 1))
            cur, n = 0.0, 0
        else:
            cur += w
            n += 1
    return max(0.0, best, cur + ls * max(0, n - 1))


def optical_offset(m: TextMeasure) -> float:
    """Distance from the box top to the visual center of the text block
    (cap-height top of the first line to the baseline of the last line)."""
    return ((m.ascent - m.cap) + ((m.n - 1) * m.step + m.ascent)) / 2


def fit_font_size(spec: TextSpec, box_w: float, box_h: float, min_size: int, max_size: int) -> Optional[TextMeasure]:
    """Largest integer size in [min_size, max_size] whose wrapped text fits box_w x box_h
    (height and widest line). None if even min_size does not fit."""
    lo, hi = max(1, int(min_size)), max(1, int(max_size))
    if lo > hi:
        return None

    def ok(s: int) -> Optional[TextMeasure]:
        m = measure(spec, s, box_w)
        return m if m.height <= box_h + 1e-6 and m.max_line <= box_w + 1e-6 else None

    best = ok(lo)
    if best is None:
        return None
    while lo < hi:
        mid = (lo + hi + 1) // 2
        m = ok(mid)
        if m is not None:
            lo, best = mid, m
        else:
            hi = mid - 1
    return best


def fit_element(el, box_w: float, box_h: float, min_size: int, max_size: int) -> Optional[TextMeasure]:
    """`fit_font_size` for a parsed text element (plan M1 signature helper)."""
    return fit_font_size(TextSpec.of(el), box_w, box_h, min_size, max_size)
