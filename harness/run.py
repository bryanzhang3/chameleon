"""Run the engine over many tasks and report harness numbers.

    python -m harness.run --tasks "harness/tasks/gen/*.json" input/*.json --name v2 [--render] [--compare v1]

Writes harness/runs/<name>/{<task>_output.json, [<task>_{source,output}.png], results.jsonl, summary.json}
and prints: structural pass rate, crashes, mean score, worst-5% score, runtime, per-class means,
and win rate vs. a previous run.
"""

import argparse
import glob
import json
import multiprocessing as mp
import statistics
import sys
import time
import traceback
from pathlib import Path
from typing import Dict, List

RUNS = Path("harness/runs")


def _one(args) -> Dict:
    path, out_dir, render, pixels = args
    from engine.chameleon import run as engine_run
    from engine.chameleon.candidates import aspect_class
    from engine.chameleon.constraints import check
    from engine.chameleon.finalize import safe_fallback
    from engine.chameleon.score import score_output
    from engine.main import self_check

    task = json.loads(Path(path).read_text())
    src, tgt = task["source"], task["target_canvas"]
    stem = Path(path).stem
    rec = {"task": stem, "path": path, "class": aspect_class(tgt["width"], tgt["height"]),
           "target": f"{tgt['width']}x{tgt['height']}", "n_el": len(src["elements"])}
    t0 = time.time()
    try:
        res = engine_run(src, tgt)
        out, rec["archetype"] = res.output, res.name
        rec["crash"] = False
    except Exception:
        rec["crash"] = True
        rec["error"] = traceback.format_exc(limit=3)
        out = safe_fallback(src, tgt)
        rec["archetype"] = "fallback"
    rec["time"] = round(time.time() - t0, 3)
    probs = check(src, out) + self_check(src, out)
    rec["pass"] = not probs
    rec["problems"] = probs[:5]
    s, terms = score_output(src, out, use_pixels=pixels)
    rec["score"] = round(s, 3)
    rec["terms"] = {k: round(float(v), 4) for k, v in terms.items()}
    (out_dir / f"{stem}_output.json").write_text(json.dumps(out, indent=1))
    if render:
        from renderer.converter.convert import render_design_to_png
        from engine.chameleon import config
        render_design_to_png(out, config.ASSETS_DIR, str(out_dir / f"{stem}_output.png"), config.FONTS_DIR)
        render_design_to_png(src, config.ASSETS_DIR, str(out_dir / f"{stem}_source.png"), config.FONTS_DIR)
    return rec


def summarize(recs: List[Dict], compare: Dict[str, float] = None) -> Dict:
    scores = sorted(r["score"] for r in recs)
    k = max(1, len(scores) // 20)
    summ = {
        "n": len(recs),
        "structural_pass_rate": sum(r["pass"] for r in recs) / max(1, len(recs)),
        "crashes": sum(r["crash"] for r in recs),
        "mean_score": statistics.mean(scores) if scores else 0.0,
        "worst5_score": statistics.mean(scores[:k]) if scores else 0.0,
        "mean_time": statistics.mean(r["time"] for r in recs) if recs else 0.0,
        "max_time": max((r["time"] for r in recs), default=0.0),
        "by_class": {},
        "archetypes": {},
    }
    for r in recs:
        summ["by_class"].setdefault(r["class"], []).append(r["score"])
        summ["archetypes"][r["archetype"]] = summ["archetypes"].get(r["archetype"], 0) + 1
    summ["by_class"] = {c: round(statistics.mean(v), 2) for c, v in sorted(summ["by_class"].items())}
    if compare:
        both = [r for r in recs if r["task"] in compare]
        wins = sum(r["score"] > compare[r["task"]] + 1e-6 for r in both)
        ties = sum(abs(r["score"] - compare[r["task"]]) <= 1e-6 for r in both)
        summ["win_rate_vs_compare"] = (wins + 0.5 * ties) / max(1, len(both))
        summ["compared"] = len(both)
    return summ


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", nargs="+", required=True, help="task files or globs")
    ap.add_argument("--name", required=True)
    ap.add_argument("--workers", type=int, default=max(1, mp.cpu_count() - 2))
    ap.add_argument("--render", action="store_true")
    ap.add_argument("--no-pixels", action="store_true", help="score without rendering (faster)")
    ap.add_argument("--compare", help="previous run name for win rate")
    a = ap.parse_args()
    paths = sorted({p for g in a.tasks for p in (glob.glob(g) or [g])})
    out_dir = RUNS / a.name
    out_dir.mkdir(parents=True, exist_ok=True)
    jobs = [(p, out_dir, a.render, not a.no_pixels) for p in paths]
    t0 = time.time()
    with mp.get_context("spawn").Pool(a.workers) as pool:
        recs = pool.map(_one, jobs, chunksize=1)
    with open(out_dir / "results.jsonl", "w") as f:
        for r in recs:
            f.write(json.dumps(r) + "\n")
    compare = None
    if a.compare:
        cp = RUNS / a.compare / "results.jsonl"
        compare = {json.loads(l)["task"]: json.loads(l)["score"] for l in cp.read_text().splitlines() if l}
    summ = summarize(recs, compare)
    summ["wall_time"] = round(time.time() - t0, 1)
    (out_dir / "summary.json").write_text(json.dumps(summ, indent=1))
    print(json.dumps(summ, indent=1))
    bad = [r for r in recs if not r["pass"] or r["crash"]]
    for r in bad[:10]:
        print("FAIL", r["task"], r["problems"], r.get("error", "")[-300:], file=sys.stderr)


if __name__ == "__main__":
    main()
