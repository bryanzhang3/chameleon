"""HTML contact sheet of source vs. output renders, grouped by aspect class.

    python -m harness.sheet --name v2 [--worst 40] [--compare v1]

Needs a run made with --render. Writes harness/runs/<name>/sheet.html. With --compare, shows the
other run's output next to this one (renders must exist there too).
"""

import argparse
import html
import json
from pathlib import Path

RUNS = Path("harness/runs")
CLASS_ORDER = ["banner", "ultra-wide", "wide", "square", "tall", "ultra-tall"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--worst", type=int, default=0, help="only the N lowest-scoring tasks")
    ap.add_argument("--compare")
    ap.add_argument("--limit", type=int, default=400)
    ap.add_argument("--classes", nargs="*", help="only these aspect classes")
    ap.add_argument("--stride", type=int, default=1, help="every Nth task (quick visual sample)")
    ap.add_argument("--changed", action="store_true", help="with --compare: only tasks whose output JSON differs")
    a = ap.parse_args()
    d = RUNS / a.name
    recs = [json.loads(l) for l in (d / "results.jsonl").read_text().splitlines() if l]
    if a.worst:
        recs = sorted(recs, key=lambda r: r["score"])[:a.worst]
    if a.classes:
        recs = [r for r in recs if r["class"] in a.classes]
    recs = recs[::a.stride][:a.limit]
    other = {}
    if a.compare:
        other = {json.loads(l)["task"]: json.loads(l)
                 for l in (RUNS / a.compare / "results.jsonl").read_text().splitlines() if l}
    if a.changed and a.compare:
        def same(t):
            pa, pb = d / f"{t}_output.json", RUNS / a.compare / f"{t}_output.json"
            return pb.exists() and pa.read_text() == pb.read_text()
        recs = [r for r in recs if not same(r["task"])]
    groups = {}
    for r in recs:
        groups.setdefault(r["class"], []).append(r)
    parts = [f"""<!doctype html><html><head><meta charset="utf-8"><title>Contact sheet {html.escape(a.name)}</title>
<style>
:root {{ --bg:#f4f1ec; --fg:#1d1a22; --muted:#6b6470; --card:#fff; --bad:#b3261e; --ok:#1e6b3a; }}
body {{ margin:0; padding:16px; background:var(--bg); color:var(--fg); font:13px/1.4 system-ui,sans-serif; }}
h1 {{ font-size:18px; margin:0 0 12px; }} h2 {{ font-size:15px; margin:24px 0 8px; }}
.row {{ display:flex; gap:12px; align-items:flex-start; background:var(--card); border-radius:8px; padding:10px; margin-bottom:10px; flex-wrap:wrap; }}
.cell {{ display:flex; flex-direction:column; gap:4px; }}
.cell img {{ max-width:420px; max-height:320px; border:1px solid #ddd; background:#fff; }}
.meta {{ min-width:220px; max-width:320px; color:var(--muted); }}
.meta b {{ color:var(--fg); }} .fail {{ color:var(--bad); font-weight:600; }} .pass {{ color:var(--ok); }}
code {{ font-size:11px; word-break:break-all; }}
</style></head><body><h1>{html.escape(a.name)} — {len(recs)} tasks</h1>"""]
    for cls in CLASS_ORDER:
        if cls not in groups:
            continue
        rs = sorted(groups[cls], key=lambda r: r["score"])
        parts.append(f"<h2>{cls} ({len(rs)})</h2>")
        for r in rs:
            t = r["task"]
            terms = ", ".join(f"{k}={v:.2f}" for k, v in r["terms"].items() if abs(v) > 0.005)
            status = '<span class="pass">pass</span>' if r["pass"] else f'<span class="fail">FAIL {html.escape(str(r["problems"]))}</span>'
            cells = [f'<div class="cell"><img src="{t}_source.png"><span>source</span></div>',
                     f'<div class="cell"><img src="{t}_output.png"><span>output · {r["archetype"]}</span></div>']
            if t in other:
                rel = f"../{a.compare}/{t}_output.png"
                cells.append(f'<div class="cell"><img src="{rel}"><span>{html.escape(a.compare)} · '
                             f'{other[t]["score"]:.1f}</span></div>')
            parts.append(f'<div class="row">{"".join(cells)}<div class="meta"><b>{t}</b> → {r["target"]}<br>'
                         f'score <b>{r["score"]:.1f}</b> · {r["time"]:.2f}s · {r["n_el"]} el<br>{status}<br>'
                         f'<code>{html.escape(terms)}</code></div></div>')
    parts.append("</body></html>")
    (d / "sheet.html").write_text("\n".join(parts))
    print(d / "sheet.html")


if __name__ == "__main__":
    main()
