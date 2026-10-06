# Harness results

Measured on 2026-10-06 with the engine at the end of the first implementation pass. "Score" is our
own rubric proxy (`engine/chameleon/score.py::score_output`, geometry plus rendered-pixel terms).
It is not the official evaluator. Scores are only comparable between runs made with the same
scorer version.

## Structural validity (hard constraints + the starter's self-check)

| Suite | Tasks | Structural pass | Engine crashes | Mean score | Worst-5% score | Mean / max time |
|---|---|---|---|---|---|---|
| Samples (`input/`) | 3 | 100% | 0 | — | — | 1.5 / 4.7 s |
| Synthetic brand-kit (`harness/tasks/gen1000`) | 1,003 | **100%** | 0 | 88.4 | 41.8 | 1.5 / 11.2 s |
| Synthetic dev set, local macOS | 203 | 100% | 0 | 88.1 | 46.2 | 1.5 / 8.0 s |
| Same dev set in the Docker image, `--network none` | 203 | **100%** | 0 | 88.1 | 46.1 | 1.7 / 6.8 s |
| Real Crello designs (`harness/crello.py`) | 200 | **100%** | 0 | 76.8 | 22.6 | 1.4 / 9.1 s |
| Fuzz (`harness/fuzz.py`, adversarial inputs) | 10,000 | n/a | **0** | — | — | 0.5 s mean |

Fuzz detail:
- **What it generates:** zero/huge boxes, 1×1 and 4000×1 canvases, 1000 px fonts, negative
  letter spacing, unknown fonts, shapes and assets, and random groups.
- **No crashes:** `resize()` never failed, and the engine never had to use its safe fallback
  because of an exception.
- **Remaining violations:** about 40% of fuzz outputs still violate a constraint, almost all
  because the input is impossible. Examples: a word wider than the canvas even at 1 px, or text
  on a 1 px-tall canvas. A 300-seed sample confirmed this; the few feasible violations come from
  tasks that also contain an impossible element, where the engine returns the least-violating
  output.

## Determinism

- **Local reruns:** two separate runs of the 203-task dev set gave byte-identical output JSON
  (203/203).
- **macOS vs Docker:** outputs are not identical across machines. skia's glyph advances differ:
  Linux uses hinted integer advances, up to 25% wider at 7 px and within about 1% at 40 px and up.
  The engine measures text with the same skia that renders it, so each environment is
  self-consistent.
- **Cross-platform slack:** text boxes get ±3% width slack and line breaks that stay stable
  across that band. With the slack, 71% of outputs made on macOS still pass every text check
  when re-measured with Linux skia (`harness/xcheck.py`), up from 39% without it. Run the engine
  in the image it will be scored in.

## Render-and-rank vs. geometry-only (M3)

- **Setup:** dev set rendered both ways (`CHAMELEON_PIXEL_SCORING=0` for geometry-only).
  Pixel re-ranking changes the pick on 45 of 203 tasks.
- **Self-judged result:** I compared 24 of those 45 by eye. Render-and-rank won 6 decisive
  pairs, geometry-only won 2, and the other 16 were near-identical ties. That is 75% of the
  decisive pairs; counting each tie as half a win for both sides, it is about 58%.
- **Not yet verified with the Claude API judge (`harness/judge.py ab`):** no Anthropic credentials
  were available in this environment. Run
  `python -m harness.judge ab --a dev6_geo --b dev6` to get the real number.

## How to reproduce

```bash
python -m harness.generate --n 1000 --out harness/tasks/gen1000 --seed 7
python -m harness.run --tasks "harness/tasks/gen1000/*.json" input/*.json --name final_1000
python -m harness.crello --n 200 --out harness/tasks/crello --seed 1
CHAMELEON_ASSETS_DIR=harness/tasks/crello_assets python -m harness.run --tasks "harness/tasks/crello/*.json" --name final_crello --render
python -m harness.fuzz --n 10000
docker run --rm --network none -v $(pwd):/repo -w /repo --entrypoint python chameleon -m harness.run --tasks "harness/tasks/dev/*.json" --name dev_docker
```

## Known weaknesses (next steps)

- **Banners (728×90) score lowest (mean 65).** With 15+ elements, secondary items are tucked at
  5–7 px, which is legible only in the loosest sense.
- **Real Crello designs with many large overlapping images** (photo collages, blob shapes) fall
  back to the anchor or uniform layouts. These keep the design but use the new space less well.
- **300×250 ads:** pills and CTAs at the 11 px floor look large relative to the canvas.
- **Scorer weights** were tuned by eye on the worst cases, not fitted to judge labels.
