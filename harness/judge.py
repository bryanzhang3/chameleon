"""Dev-time judge proxy (Claude API). Never used by the engine at run time.

    # per-task rubric scores for a rendered run
    python -m harness.judge score --name v2 [--n 200]
    # pairwise A/B between two rendered runs on the same tasks
    python -m harness.judge ab --a v1 --b v2 [--n 200]

Requires `pip install -r harness/requirements-dev.txt` and Anthropic credentials
(ANTHROPIC_API_KEY or an `ant auth login` profile). Runs must have been made with
`python -m harness.run ... --render`. Results go to harness/runs/<name>/judge.jsonl or
harness/runs/ab_<a>_vs_<b>.jsonl.
"""

import argparse
import base64
import json
import random
import statistics
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, List, Optional

RUNS = Path("harness/runs")
MODEL = "claude-opus-5-5"

RUBRIC = """You are judging an automatic design-resizing engine. Image 1 is the SOURCE design. Image 2 is the
same design re-laid-out by the engine for a new canvas size. The engine may move and resize elements and
change font sizes, but must not change text, fonts, colors or image pixels.

Score each item from 1 (bad) to 10 (excellent):
- collisions: no unwanted overlaps; text never sits on a busy image or collides with other elements
- readability: all text is legible (size, contrast, nothing cut off or overflowing)
- on_brand: colors, fonts and logo intact; logo in proportion and clearly visible
- intentional: looks deliberately designed - alignment, even spacing, hierarchy kept, images in proportion
- faithfulness: keeps the source's message, hierarchy and character
- overall: would a professional designer accept this resize?
Also list short failure tags for any problems you see (e.g. "overlap:text-image", "tiny-text",
"logo-too-small", "unbalanced", "empty-space", "cut-off", "hierarchy-lost"); empty list if none."""

SCORE_SCHEMA = {
    "type": "object",
    "properties": {
        **{k: {"type": "integer"} for k in ("collisions", "readability", "on_brand", "intentional",
                                             "faithfulness", "overall")},
        "tags": {"type": "array", "items": {"type": "string"}},
        "reason": {"type": "string"},
    },
    "required": ["collisions", "readability", "on_brand", "intentional", "faithfulness", "overall", "tags",
                 "reason"],
    "additionalProperties": False,
}

AB_PROMPT = """You are comparing two automatic resizes of the same SOURCE design (image 1). Images 2 and 3 are
candidate resizes for the same target canvas, labelled A and B in that order. Judge them on: no unwanted
collisions, readability, on-brand (logo intact and in proportion), looks intentional (alignment, spacing,
hierarchy), and faithfulness to the source. Pick the better one, or "tie" if they are genuinely equivalent."""

AB_SCHEMA = {
    "type": "object",
    "properties": {"winner": {"type": "string", "enum": ["A", "B", "tie"]}, "reason": {"type": "string"}},
    "required": ["winner", "reason"],
    "additionalProperties": False,
}


def _img(path: Path) -> Dict:
    data = base64.standard_b64encode(path.read_bytes()).decode("utf-8")
    return {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": data}}


def _ask(client, content: List[Dict], schema: Dict) -> Optional[Dict]:
    import anthropic
    try:
        resp = client.beta.messages.create(
            model=MODEL,
            max_tokens=16000,
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": schema}},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            messages=[{"role": "user", "content": content}],
        )
    except anthropic.RateLimitError as e:
        print("rate limited:", e.message)
        return None
    except anthropic.APIStatusError as e:
        print(f"API error {e.status_code}: {e.message}")
        return None
    except anthropic.APIConnectionError:
        print("network error")
        return None
    if resp.stop_reason == "refusal":
        return None
    text = next((b.text for b in resp.content if b.type == "text"), None)
    return json.loads(text) if text else None


def _tasks(name: str, n: int, seed: int) -> List[str]:
    recs = [json.loads(l) for l in (RUNS / name / "results.jsonl").read_text().splitlines() if l]
    tasks = sorted(r["task"] for r in recs if (RUNS / name / f"{r['task']}_output.png").exists())
    random.Random(seed).shuffle(tasks)
    return sorted(tasks[:n])


def cmd_score(a) -> None:
    import anthropic
    client = anthropic.Anthropic()
    d = RUNS / a.name
    tasks = _tasks(a.name, a.n, a.seed)

    def one(t: str):
        content = [_img(d / f"{t}_source.png"), _img(d / f"{t}_output.png"), {"type": "text", "text": RUBRIC}]
        r = _ask(client, content, SCORE_SCHEMA)
        return {"task": t, **(r or {"error": True})}

    with ThreadPoolExecutor(a.workers) as ex:
        res = list(ex.map(one, tasks))
    with open(d / "judge.jsonl", "w") as f:
        for r in res:
            f.write(json.dumps(r) + "\n")
    ok = [r for r in res if "overall" in r]
    print(json.dumps({k: round(statistics.mean(r[k] for r in ok), 2) for k in
                      ("collisions", "readability", "on_brand", "intentional", "faithfulness", "overall")}
                     if ok else {}, indent=1))
    tags: Dict[str, int] = {}
    for r in ok:
        for t in r["tags"]:
            tags[t] = tags.get(t, 0) + 1
    print("top failure tags:", sorted(tags.items(), key=lambda kv: -kv[1])[:15])


def cmd_ab(a) -> None:
    import anthropic
    client = anthropic.Anthropic()
    da, db = RUNS / a.a, RUNS / a.b
    tasks = [t for t in _tasks(a.a, a.n, a.seed) if (db / f"{t}_output.png").exists()]
    rng = random.Random(a.seed)
    flips = {t: rng.random() < 0.5 for t in tasks}   # randomize position to cancel order bias

    def one(t: str):
        first, second = (db, da) if flips[t] else (da, db)
        content = [_img(da / f"{t}_source.png"), _img(first / f"{t}_output.png"),
                   _img(second / f"{t}_output.png"), {"type": "text", "text": AB_PROMPT}]
        r = _ask(client, content, AB_SCHEMA)
        if r is None:
            return {"task": t, "error": True}
        w = r["winner"]
        if flips[t] and w in ("A", "B"):
            w = "B" if w == "A" else "A"
        return {"task": t, "winner": {"A": a.a, "B": a.b}.get(w, "tie"), "reason": r["reason"]}

    with ThreadPoolExecutor(a.workers) as ex:
        res = list(ex.map(one, tasks))
    out = RUNS / f"ab_{a.a}_vs_{a.b}.jsonl"
    with open(out, "w") as f:
        for r in res:
            f.write(json.dumps(r) + "\n")
    ok = [r for r in res if "winner" in r]
    wins_b = sum(r["winner"] == a.b for r in ok) + 0.5 * sum(r["winner"] == "tie" for r in ok)
    print(f"{a.b} win rate vs {a.a}: {wins_b / max(1, len(ok)):.3f} over {len(ok)} tasks -> {out}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("score")
    s.add_argument("--name", required=True)
    ab = sub.add_parser("ab")
    ab.add_argument("--a", required=True)
    ab.add_argument("--b", required=True)
    for p in (s, ab):
        p.add_argument("--n", type=int, default=200)
        p.add_argument("--seed", type=int, default=0)
        p.add_argument("--workers", type=int, default=8)
    a = ap.parse_args()
    cmd_score(a) if a.cmd == "score" else cmd_ab(a)


if __name__ == "__main__":
    main()
