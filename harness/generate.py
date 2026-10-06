"""Synthetic task generator built on the brand kit.

Each task is a plausible "designed" source (background, decoratives, logo, product, text tiers,
CTA, badge lists, a rotated ribbon, missing assets, run-on copy, translucent / off-canvas shapes)
paired with a target from the catalogue. Deterministic per seed.

    python -m harness.generate --n 500 --out harness/tasks/gen --seed 1
"""

import argparse
import json
import random
from pathlib import Path
from typing import Dict, List

from engine.chameleon.parse import parse
from engine.chameleon.textfit import TextSpec, measure

TARGETS = [(1080, 1080), (1080, 1350), (1080, 1920), (1280, 720), (1500, 500), (1584, 396), (1600, 400),
           (728, 90), (970, 250), (300, 250), (160, 600), (1000, 1500)]
SOURCES = [(1080, 1080), (1080, 1350), (1080, 1920), (1200, 628), (1280, 720), (1000, 1500), (1600, 900)]

ASSETS = {"bg": "solstice_bg_gradient.png", "logo": "solstice_logo_lockup.png", "product": "solstice_bottle.png"}
MISSING = ["solstice_holiday_badge_2025.png", "partner_logo_missing.png", "seasonal_sticker.png"]

WORDS = ("golden hour light chase summer botanical sparkling crafted honey citrus orange rosemary sunset "
         "fresh bright small-batch infusion collection limited edition taste linger wild bottle evening "
         "glow season celebrate gather friends naturally refreshing zero sugar award winning new flavor "
         "discover the a of for with and in your every").split()
HEADLINES = ["Chase the Light", "Golden Hour, Bottled", "Taste the Sunset", "Hello, Summer",
             "Sparkling by Nature", "Made for Long Evenings", "New Botanical Blends", "Glow Season Is Here"]
CTAS = ["Shop Now", "Shop the Summer Line", "Order Today", "Discover More", "Get 20% Off", "Learn More",
        "Find a Store", "Try It Free"]
BADGES = ["NEW", "LIMITED EDITION", "AWARD WINNING 2026", "SMALL BATCH", "ZERO SUGAR", "VEGAN",
          "ORGANIC", "BEST SELLER", "ONLY 4.99", "FREE SHIPPING"]
LEGAL = ["Please drink responsibly. Botanical Sparkling Co., 2026. Void where prohibited. See solstice.com/terms "
         "for full details.", "Offer valid while supplies last. Terms apply.",
         "© 2026 Solstice Botanical Sparkling Co. All rights reserved. Prices may vary by retailer and region."]
COLORS = {"white": "rgba(255,255,255,1)", "cream": "rgba(250,240,225,1)", "orange": "rgba(232,106,58,1)",
          "gold": "rgba(240,178,66,1)", "plum": "rgba(43,27,46,1)", "red": "rgba(220,60,50,1)",
          "dark": "rgba(30,20,35,1)", "teal": "rgba(40,120,120,1)"}


def _sentence(rng: random.Random, n: int) -> str:
    s = " ".join(rng.choice(WORDS) for _ in range(n))
    return s[0].upper() + s[1:] + "."


def _text_box(content: str, family: str, size: int, weight: str, width: float) -> float:
    el = {"id": "_", "type": "text", "x": 0, "y": 0, "width": width, "height": 1, "content": content,
          "font_family": family, "font_size": size, "font_weight": weight, "color": "rgba(0,0,0,1)"}
    e = parse({"canvas": {"width": 10, "height": 10}, "elements": [el]}).els[0]
    return measure(TextSpec.of(e), size, width).height


class Gen:
    def __init__(self, rng: random.Random, W: int, H: int):
        self.rng, self.W, self.H = rng, W, H
        self.els: List[Dict] = []
        self.z = 0

    def add(self, el: Dict) -> Dict:
        el["z_index"] = el.get("z_index", self.z)
        self.z += 1
        self.els.append(el)
        return el

    def text(self, id_: str, content: str, x, y, w, size, family="Solstice Sans", weight="regular",
             color="white", align="center", **kw) -> float:
        h = _text_box(content, family, size, weight, w)
        el = {"id": id_, "type": "text", "x": round(x, 1), "y": round(y, 1), "width": round(w, 1),
              "height": round(h + 2, 1), "content": content, "font_family": family, "font_size": size,
              "font_weight": weight, "color": COLORS.get(color, color), "text_align": align}
        el.update(kw)
        self.add(el)
        return h

    def button(self, gid: str, label: str, x, y, h, fill: str, size: int, radius=None, rot=0.0) -> float:
        tw = _text_box(label, "Solstice Sans", size, "bold", 99999)
        el0 = {"id": "_", "type": "text", "x": 0, "y": 0, "width": 9999, "height": 1, "content": label,
               "font_family": "Solstice Sans", "font_size": size, "font_weight": "bold", "color": "rgba(0,0,0,1)"}
        lw = measure(TextSpec.of(parse({"canvas": {"width": 1, "height": 1}, "elements": [el0]}).els[0]),
                     size, 99999).max_line
        w = lw + 2.2 * size + 20
        z = self.z
        shape = {"id": f"{gid}_bg", "type": "shape", "x": round(x, 1), "y": round(y, 1), "width": round(w, 1),
                 "height": round(h, 1), "shape_type": "rectangle", "fill_color": COLORS[fill],
                 "corner_radius": round(h / 2 if radius is None else radius, 1), "group_id": gid, "z_index": z}
        lab = {"id": f"{gid}_label", "type": "text", "x": round(x, 1), "y": round(y + (h - tw) / 2, 1),
               "width": round(w, 1), "height": round(tw + 1, 1), "content": label, "font_family": "Solstice Sans",
               "font_size": size, "font_weight": "bold", "color": COLORS["white"] if fill != "cream" else COLORS["plum"],
               "text_align": "center", "group_id": gid, "z_index": z + 1}
        if rot:
            shape["rotation"] = lab["rotation"] = rot
        self.els += [shape, lab]
        self.z += 2
        return w


def make_source(rng: random.Random, W: int, H: int) -> Dict:
    g = Gen(rng, W, H)
    S = min(W, H)
    m = 0.06 * S
    # background
    if rng.random() < 0.85:
        g.add({"id": "bg", "type": "image", "x": 0, "y": 0, "width": W, "height": H,
               "asset_id": ASSETS["bg"], "fit": "cover"})
    else:
        g.add({"id": "bg", "type": "shape", "x": 0, "y": 0, "width": W, "height": H, "shape_type": "rectangle",
               "fill_color": rng.choice([COLORS["plum"], COLORS["dark"], COLORS["teal"]])})
    # decoratives (translucent, sometimes bleeding off-canvas)
    for i in range(rng.choice([0, 0, 1, 2, 3, 4])):
        d = rng.uniform(0.15, 0.5) * S
        x = rng.uniform(-0.3 * d, W - 0.7 * d)
        y = rng.uniform(-0.3 * d, H - 0.7 * d)
        g.add({"id": f"deco_{i}", "type": "shape", "x": round(x, 1), "y": round(y, 1), "width": round(d, 1),
               "height": round(d * rng.choice([1, 1, 0.5]), 1), "shape_type": rng.choice(["ellipse", "ellipse", "rectangle"]),
               "fill_color": COLORS[rng.choice(["white", "gold", "orange"])], "opacity": round(rng.uniform(0.08, 0.3), 2)})
    align = rng.choice(["center", "center", "left"])
    col_x, col_w = (m, W - 2 * m) if align == "center" else (m, (W - 2 * m) * rng.uniform(0.55, 0.75))
    y = m
    # logo
    if rng.random() < 0.85:
        lw = rng.uniform(0.2, 0.35) * W
        lh = lw / 3.0
        pos = rng.choice(["center", "left", "right"]) if align == "center" else "left"
        lx = {"center": (W - lw) / 2, "left": m, "right": W - m - lw}[pos]
        if rng.random() < 0.8:
            g.add({"id": "logo", "type": "image", "x": round(lx, 1), "y": round(y, 1), "width": round(lw, 1),
                   "height": round(lh, 1), "asset_id": ASSETS["logo"], "fit": "contain"})
            y += lh + 0.03 * H
        else:   # logo at the bottom
            g.add({"id": "logo", "type": "image", "x": round(lx, 1), "y": round(H - m - lh, 1), "width": round(lw, 1),
                   "height": round(lh, 1), "asset_id": ASSETS["logo"], "fit": "contain"})
    # ribbon / corner badge
    if rng.random() < 0.25:
        rw = 0.28 * W
        g.button("ribbon", rng.choice(["SUNSET SALE", "NEW", "-30%"]), W - m - rw, 0.6 * m, 0.05 * H, "red",
                 max(12, int(0.018 * S)), radius=0, rot=rng.choice([-12, -8, 10, 0]))
    elif rng.random() < 0.2:
        g.button("corner_badge", rng.choice(BADGES), m * 0.6, m * 0.6, 0.05 * S, "orange", max(12, int(0.017 * S)))
    # product
    has_product = rng.random() < 0.7
    if has_product:
        ph = rng.uniform(0.25, 0.4) * H
        pw = ph
        px = (W - pw) / 2 if align == "center" else W - m - pw
        g.add({"id": "product", "type": "image", "x": round(px, 1), "y": round(y, 1), "width": round(pw, 1),
               "height": round(ph, 1), "asset_id": ASSETS["product"], "fit": "contain"})
        if align == "center":
            y += ph + 0.02 * H
    # headline
    kind = rng.random()
    if kind < 0.55:
        head = rng.choice(HEADLINES)
    elif kind < 0.85:
        head = _sentence(rng, rng.randint(6, 12))[:-1]
    else:
        head = _sentence(rng, rng.randint(22, 30))   # run-on 150+ chars
    hs = int(rng.uniform(0.045, 0.08) * S) if len(head) < 60 else int(rng.uniform(0.03, 0.045) * S)
    fam = rng.choice(["Solstice Serif", "Solstice Serif", "Solstice Sans"])
    runs = [{"start": 0, "end": min(len(head), 6), "color": COLORS["gold"]}] if rng.random() < 0.2 else None
    kw = {"style_runs": runs} if runs else {}
    y += g.text("headline", head, col_x, y, col_w, hs, fam, "bold", align=align, **kw) + 0.02 * H
    # subhead / body
    if rng.random() < 0.75:
        y += g.text("subhead", _sentence(rng, rng.randint(6, 30)), col_x, y, col_w * 0.9, int(hs * rng.uniform(0.38, 0.55)),
                    align=align, color=rng.choice(["white", "cream", "rgba(255,255,255,0.85)"])) + 0.02 * H
    if rng.random() < 0.3:
        y += g.text("body", _sentence(rng, rng.randint(15, 40)), col_x, y, col_w * 0.9, int(hs * 0.35), align=align) + 0.02 * H
    # badge list
    nb = rng.choice([0, 0, 0, 2, 3, 4])
    if nb:
        bh = 0.045 * S
        bs = max(10, int(0.016 * S))
        x = m
        for i, lb in enumerate(rng.sample(BADGES, nb)):
            w = g.button(f"badge{i + 1}", lb, x, y, bh, rng.choice(["orange", "plum", "gold"]), bs)
            x += w + 0.015 * W
        if align == "center":
            total = x - 0.015 * W - m
            dx = (W - total) / 2 - m
            for el in g.els[-2 * nb:]:
                el["x"] = round(el["x"] + dx, 1)
        y += bh + 0.03 * H
    # CTA
    if rng.random() < 0.75:
        ch = rng.uniform(0.06, 0.085) * S
        cs = int(ch * 0.32)
        label = rng.choice(CTAS)
        cx = m if align == "left" else W / 2
        w = g.button("cta", label, cx, min(y, H - m - ch - 0.05 * H), ch, rng.choice(["orange", "cream", "gold"]), cs)
        if align == "center":
            for el in g.els[-2:]:
                el["x"] = round(el["x"] - w / 2, 1)
    # missing asset watermark
    if rng.random() < 0.2:
        g.add({"id": "watermark", "type": "image", "x": round(W - m - 0.16 * W, 1), "y": round(H - m - 0.07 * H, 1),
               "width": round(0.16 * W, 1), "height": round(0.07 * H, 1), "asset_id": rng.choice(MISSING)})
    # legal
    if rng.random() < 0.45:
        g.text("legal", rng.choice(LEGAL), m, H - 0.6 * m - 0.03 * S, W - 2 * m, max(9, int(0.011 * S)),
               color="rgba(255,255,255,0.6)", align="center")
    # an occasional rotated sticker text
    if rng.random() < 0.08:
        g.text("sticker", "Limited!", W * 0.7, H * 0.4, 0.2 * W, int(0.035 * S), "Solstice Serif", "bold",
               color="gold", rotation=rng.choice([-15, 12]), _note="rotated free text")
    # keep the element count in the requested 4-25 range by padding with tiny dots
    while len(g.els) < 4:
        g.add({"id": f"dot_{len(g.els)}", "type": "shape", "x": rng.uniform(0, W - 20), "y": rng.uniform(0, H - 20),
               "width": 12, "height": 12, "shape_type": "ellipse", "fill_color": COLORS["gold"], "opacity": 0.5})
    return {"canvas": {"width": W, "height": H}, "elements": g.els}


def make_task(seed: int) -> Dict:
    rng = random.Random(seed)
    W, H = rng.choice(SOURCES)
    tW, tH = rng.choice([t for t in TARGETS if t != (W, H)])
    return {"task_id": f"gen_{seed:05d}", "source": make_source(rng, W, H), "target_canvas": {"width": tW, "height": tH}}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=500)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", default="harness/tasks/gen")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for i in range(a.n):
        t = make_task(a.seed * 100000 + i)
        (out / f"{t['task_id']}.json").write_text(json.dumps(t, indent=1))
    print(f"wrote {a.n} tasks to {out}")


if __name__ == "__main__":
    main()
