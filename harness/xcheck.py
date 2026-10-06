"""Cross-platform check: re-run the hard constraints on a run's outputs with *this* machine's skia.

Glyph advances differ between skia builds (macOS vs. the Linux scoring image), so an output made on
one machine can wrap differently when rendered on another. Run inside the container against outputs
made on a Mac (or vice versa):

    docker run --rm --network none -v $(pwd):/repo -w /repo --entrypoint python chameleon \\
        -m harness.xcheck --name v2
"""

import argparse
import json
from pathlib import Path

from engine.chameleon.constraints import check

RUNS = Path("harness/runs")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    a = ap.parse_args()
    d = RUNS / a.name
    recs = [json.loads(l) for l in (d / "results.jsonl").read_text().splitlines() if l]
    n = bad = 0
    kinds = {}
    for r in recs:
        task = json.loads(Path(r["path"]).read_text())
        out = json.loads((d / f"{r['task']}_output.json").read_text())
        probs = check(task["source"], out)
        n += 1
        if probs:
            bad += 1
            for p in probs:
                k = p.split(": ", 1)[1].split(" ")[0] if ": " in p else p
                kinds[k] = kinds.get(k, 0) + 1
    print(json.dumps({"run": a.name, "n": n, "pass_rate_here": round(1 - bad / max(1, n), 4),
                      "problem_kinds": kinds}, indent=1))


if __name__ == "__main__":
    main()
