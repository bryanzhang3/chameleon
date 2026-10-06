"""Fuzz the engine with adversarial random designs: zero/huge sizes, off-canvas and rotated
elements, odd strings, unknown fonts/assets, random groups, missing optional fields, extreme targets.

    python -m harness.fuzz --n 10000 [--workers 8]

Counts engine crashes (run() raising -> safe fallback used) and hard-constraint failures of the
final output. Prints the first failures with their seeds; reproduce with --seed-one <seed>.
"""

import argparse
import json
import multiprocessing as mp
import random
import traceback
from pathlib import Path
from typing import Dict

STRINGS = ["", " ", "A", "Hello world", "x" * 300, "Supercalifragilisticexpialidocious" * 3, "line\nbreak\n\nmore",
           "emoji 🌞🍹 text", "  leading and trailing  ", "Ünïcödé ñ çà ✓", "a b c d e f g h i j k l m n o p " * 8,
           "—–‐ dashes", "TAB\tSEP", "12345 67890"]
FONTS = ["Solstice Sans", "Solstice Serif", "Comic Sans", "", "solstice sans"]
ASSETS = ["solstice_bg_gradient.png", "solstice_logo_lockup.png", "solstice_bottle.png", "nope.png", "", "../etc/passwd"]


def rand_el(rng: random.Random, i: int, W: int, H: int, groups) -> Dict:
    t = rng.choice(["text", "image", "shape", "text", "image"])
    w = rng.choice([0, 0.5, 1, rng.uniform(1, W), rng.uniform(W, 3 * W)])
    h = rng.choice([0, 0.5, 1, rng.uniform(1, H), rng.uniform(H, 3 * H)])
    el = {"id": f"e{i}", "type": t, "x": rng.uniform(-W, 2 * W) if rng.random() < 0.2 else rng.uniform(0, W),
          "y": rng.uniform(-H, 2 * H) if rng.random() < 0.2 else rng.uniform(0, H), "width": w, "height": h}
    if rng.random() < 0.7:
        el["z_index"] = rng.randint(-3, 10)
    if rng.random() < 0.2:
        el["rotation"] = rng.choice([0, 45, -12, 90, 180, 270, 359.9, -720])
    if rng.random() < 0.2:
        el["opacity"] = rng.choice([0, 0.01, 0.5, 1])
    if rng.random() < 0.3:
        el["group_id"] = rng.choice(groups)
    if t == "text":
        el.update(content=rng.choice(STRINGS), font_family=rng.choice(FONTS),
                  font_size=rng.choice([1, 2, 7.5, 12, 40, 200, 1000]),
                  color=rng.choice(["rgba(255,255,255,1)", "rgba(0,0,0,0)", "#fff", "red", "rgba(1,2,3)"]))
        if rng.random() < 0.5:
            el["font_weight"] = rng.choice(["regular", "bold", "black", "900"])
        if rng.random() < 0.3:
            el["font_style"] = rng.choice(["normal", "italic"])
        if rng.random() < 0.3:
            el["text_align"] = rng.choice(["left", "center", "right", "justify"])
        if rng.random() < 0.3:
            el["line_height"] = rng.choice([0.5, 1, 1.2, 3])
        if rng.random() < 0.2:
            el["letter_spacing"] = rng.choice([-2, 0, 5])
        if rng.random() < 0.2:
            n = len(el["content"])
            el["style_runs"] = [{"start": rng.randint(0, n + 3), "end": rng.randint(0, n + 3),
                                 "color": "rgba(240,178,66,1)", "font_weight": "bold"}]
    elif t == "image":
        el.update(asset_id=rng.choice(ASSETS))
        if rng.random() < 0.7:
            el["fit"] = rng.choice(["contain", "cover", "fill"])
    else:
        el.update(shape_type=rng.choice(["rectangle", "ellipse", "line", "star"]),
                  fill_color=rng.choice(["rgba(232,106,58,1)", "rgba(255,255,255,0.1)", "garbage"]))
        if rng.random() < 0.3:
            el["corner_radius"] = rng.choice([0, 5, 1e6])
    if rng.random() < 0.1:
        el["_unknown_field"] = {"keep": [1, 2, 3]}
    return el


def make(seed: int) -> Dict:
    rng = random.Random(seed)
    W, H = rng.choice([(1080, 1080), (1080, 1350), (300, 250), (50, 2000), (3000, 100), (1, 1), (7, 13)])
    groups = [f"g{k}" for k in range(rng.randint(1, 4))]
    n = rng.randint(1, 30)
    src = {"canvas": {"width": W, "height": H}, "elements": [rand_el(rng, i, W, H, groups) for i in range(n)]}
    tgt = {"width": rng.choice([1, 16, 90, 160, 250, 728, 1080, 1920, 4000]),
           "height": rng.choice([1, 16, 90, 160, 250, 728, 1080, 1920, 4000])}
    return {"seed": seed, "source": src, "target_canvas": tgt}


def one(seed: int) -> Dict:
    from engine.chameleon import run
    from engine.chameleon.constraints import check
    from engine.chameleon.finalize import safe_fallback
    import os
    import time
    t0 = time.time()
    Path("harness/runs/fuzz_running").mkdir(parents=True, exist_ok=True)
    Path(f"harness/runs/fuzz_running/{os.getpid()}").write_text(str(seed))
    t = make(seed)
    rec = {"seed": seed}
    try:
        out = run(t["source"], t["target_canvas"], pixel_scoring=False).output
        rec["crash"] = False
    except Exception:
        rec["crash"] = True
        rec["error"] = traceback.format_exc(limit=4)[-600:]
        try:
            out = safe_fallback(t["source"], t["target_canvas"])
        except Exception:
            rec["fallback_crash"] = True
            rec["error"] += "\nFALLBACK: " + traceback.format_exc(limit=4)[-600:]
            return rec
    probs = check(t["source"], out)
    rec["pass"] = not probs
    rec["problems"] = probs[:3]
    rec["time"] = round(time.time() - t0, 2)
    return rec


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=10000)
    ap.add_argument("--start", type=int, default=0)
    ap.add_argument("--workers", type=int, default=max(1, mp.cpu_count() - 2))
    ap.add_argument("--seed-one", type=int)
    a = ap.parse_args()
    if a.seed_one is not None:
        print(json.dumps(make(a.seed_one), indent=1))
        print(json.dumps(one(a.seed_one), indent=1))
        return
    recs = []
    with mp.get_context("spawn").Pool(a.workers) as pool:
        for r in pool.imap_unordered(one, range(a.start, a.start + a.n), chunksize=4):
            recs.append(r)
            if len(recs) % 500 == 0:
                print(f"... {len(recs)}/{a.n}", flush=True)
    crashes = [r for r in recs if r.get("crash")]
    fb = [r for r in recs if r.get("fallback_crash")]
    fails = [r for r in recs if not r.get("crash") and not r.get("pass")]
    print(json.dumps({"n": len(recs), "engine_crashes": len(crashes), "fallback_crashes": len(fb),
                      "constraint_failures": len(fails),
                      "mean_time": round(sum(r.get("time", 0) for r in recs) / max(1, len(recs)), 3),
                      "slowest": sorted(((r.get("time", 0), r["seed"]) for r in recs), reverse=True)[:5]},
                     indent=1))
    for r in (fb + crashes)[:5]:
        print("CRASH seed", r["seed"], r["error"])
    for r in fails[:8]:
        print("FAIL seed", r["seed"], r["problems"])


if __name__ == "__main__":
    main()
