"""CHAMELEON engine: parse -> analyze -> candidates -> solve -> constraints -> score -> finalize."""

import logging
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from . import config

log = logging.getLogger("chameleon")


@dataclass
class Result:
    output: Dict[str, Any]
    name: str
    score: float
    terms: Dict[str, float] = field(default_factory=dict)
    ranked: List[Any] = field(default_factory=list)   # (score, name, params) of all valid candidates


def run(source: Dict[str, Any], target: Dict[str, Any], pixel_scoring: Optional[bool] = None) -> Result:
    from .analyze import analyze
    from .candidates import generate
    from .constraints import check
    from .finalize import assemble
    from .parse import parse
    from .score import geometric, pixels
    from .solve import Ctx, legibility_floor

    W, H = int(target["width"]), int(target["height"])
    d = parse(source)
    an = analyze(d)
    ctx = Ctx(float(W), float(H), legibility_floor(W, H))
    cands = generate(an, ctx, d.W, d.H)

    scored = []
    rejected = []
    for c in cands:
        out = assemble(d, c.layout, W, H)
        probs = check(source, out)
        if probs:
            log.debug("reject %s %s: %s", c.name, c.params, probs[:3])
            rejected.append((len(probs), c.name, out))
            continue
        s, terms = geometric(an, c.layout, ctx, d.W, d.H, c.demoted)
        scored.append([s, terms, c, out])
    if not scored:
        # impossible inputs (e.g. a word wider than the canvas at 1px): least-violating output
        from .finalize import safe_fallback
        fb = safe_fallback(source, target)
        pool = rejected + [(len(check(source, fb)), "fallback", fb)]
        n, name, out = min(pool, key=lambda r: r[0])
        log.warning("no candidate passed the hard constraints; using %s with %d violation(s)", name, n)
        return Result(out, name, float("-inf"), {"violations": n})
    scored.sort(key=lambda r: -r[0])

    use_px = config.PIXEL_SCORING if pixel_scoring is None else pixel_scoring
    if use_px:
        for row in scored[:config.RENDER_TOP_K]:
            ps, pt = pixels(an, row[3], row[2].layout)
            row[0] += ps
            row[1] = {**row[1], **pt}
        top = sorted(scored[:config.RENDER_TOP_K], key=lambda r: -r[0])
        scored = top + scored[config.RENDER_TOP_K:]
    best = scored[0]
    return Result(best[3], best[2].name, best[0], best[1],
                  [(r[0], r[2].name, r[2].params) for r in scored])


def resize(source: Dict[str, Any], target: Dict[str, Any]) -> Dict[str, Any]:
    try:
        return run(source, target).output
    except Exception:
        if os.environ.get("CHAMELEON_DEBUG"):
            raise
        log.exception("engine failed; using safe fallback")
        from .finalize import safe_fallback
        return safe_fallback(source, target)
