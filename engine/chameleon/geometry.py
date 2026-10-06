"""Small rectangle helpers. Rects are (x0, y0, x1, y1) tuples."""

import math
from typing import Iterable, Optional, Tuple

Rect = Tuple[float, float, float, float]


def rot_bbox(x: float, y: float, w: float, h: float, deg: float) -> Rect:
    """Axis-aligned bounding box of a w*h box at (x, y) rotated `deg` about its center."""
    if not deg:
        return (x, y, x + w, y + h)
    t = math.radians(deg)
    c, s = abs(math.cos(t)), abs(math.sin(t))
    bw, bh = w * c + h * s, w * s + h * c
    cx, cy = x + w / 2, y + h / 2
    return (cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2)


def footprint(x: float, y: float, w: float, h: float, deg: float) -> Rect:
    """Union of the unrotated box and its rotated bbox: what must stay on canvas (the official
    self-check tests the unrotated box, the render shows the rotated one)."""
    r = rot_bbox(x, y, w, h, deg)
    return (min(x, r[0]), min(y, r[1]), max(x + w, r[2]), max(y + h, r[3]))


def union(rects: Iterable[Rect]) -> Optional[Rect]:
    rects = list(rects)
    if not rects:
        return None
    return (min(r[0] for r in rects), min(r[1] for r in rects),
            max(r[2] for r in rects), max(r[3] for r in rects))


def area(r: Rect) -> float:
    return max(0.0, r[2] - r[0]) * max(0.0, r[3] - r[1])


def inter(a: Rect, b: Rect) -> float:
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))


def translate(r: Rect, dx: float, dy: float) -> Rect:
    return (r[0] + dx, r[1] + dy, r[2] + dx, r[3] + dy)


def inflate(r: Rect, d: float) -> Rect:
    return (r[0] - d, r[1] - d, r[2] + d, r[3] + d)


def width(r: Rect) -> float:
    return r[2] - r[0]


def height(r: Rect) -> float:
    return r[3] - r[1]


def center(r: Rect) -> Tuple[float, float]:
    return ((r[0] + r[2]) / 2, (r[1] + r[3]) / 2)
