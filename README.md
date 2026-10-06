# CHAMELEON engine

Adobe University Hackathon NA 2026 — Chameleon Challenge, stage one.

The engine takes a design (canvas + `text` / `image` / `shape` elements) and a target canvas, and
returns the same elements re-laid-out for the new size. It moves and resizes the elements; it
does not stretch the picture.

```
input/<task>.json  ──►  engine/resize.py::resize()  ──►  output/<task>_output.json
(source + target)        └► engine/chameleon/            output/<task>_output.png (official renderer)
```

## How to run

```bash
pip install -r requirements.txt          # Python 3.10+ (scoring image: python:3.11-slim)
python -m engine.main                    # every task in input/ -> output/<task>_output.{json,png}

docker build --platform linux/amd64 -t chameleon .
docker run --rm --network none -v $(pwd)/input:/app/input -v $(pwd)/output:/app/output chameleon
```

The engine needs no model, no GPU and no network. It takes about 1 s per task on a laptop
(most of that is rendering the top candidates to score their pixels).

## Approach

The engine is deterministic and uses no model. It works out what each element is doing,
generates many candidate layouts for the target's aspect ratio, solves each one's geometry with
text measurement that matches the renderer exactly, and drops any candidate that breaks a hard
rule. It then renders the best candidates with the official renderer and picks the winner with a
scorer that mirrors the judging rubric.

| Stage | Module | What it does |
|---|---|---|
| Parse | `parse.py` | Normalizes defaults, keeps unknown fields untouched, detects missing assets, and finds each image's visible bounding box (the bounding box of its non-transparent pixels) |
| Analyze | `analyze.py` | Infers roles: background, logo, hero/product, headline / subhead / body / legal, CTA, badges, stickers, decoratives, underlays. Builds rigid *units* (a `group_id` group, or a text with its pill) and scores their importance |
| Candidates | `candidates.py` | Picks the aspect class (ultra-tall … banner) and builds parametric archetypes: **stack**, **split** (hero beside a text column), **row** (logo · hero · text · CTA), plus the **anchor-preserving** baseline and seeded margin/gap variants (≤ 40 per task) |
| Solve | `solve.py` | A small layout tree (Stack / Row / Flow over unit leaves). Binary-searches the largest scale that fits, spacing by *visible* pixels while full boxes stay on canvas. Groups scale rigidly and button labels are re-centred optically. Units that don't fit are demoted and **tucked** into free space found on an occupancy grid |
| Text | `textfit.py` | Uses the renderer's own `wrap_text` with the same skia glyph advances. Integer render size, renderer line pitch, glyph ascent/descent and letter-spacing settling, so the line breaks it predicts are the ones that render (tested on 500 random cases) |
| Constraints | `constraints.py` | Every id exactly once, required and unknown fields unchanged, rotated boxes on canvas, non-cover image aspect within 5%, text fits its box, no word wider than its box |
| Score | `score.py` | Geometric terms: new collisions (overlap already present in the source is treated as intent), legibility floor, hierarchy, scale/space use, margins, balance, alignment, logo proportion, faithfulness. Pixel terms on the rendered top-K: WCAG contrast and busyness under each text box |
| Finalize | `finalize.py` | Rounding that never breaks a check (text boxes round up, images keep their exact aspect). Fallbacks: the least-violating candidate, then a uniform scale-to-fit |

Design decisions:
- **Groups are rigid.** A button, badge or ribbon scales and moves as one block, and its label is
  re-centred optically (between cap height and baseline) inside the shape, rotation included.
- **Every element stays on canvas.** That includes source bleed: decoratives are pulled inside and
  rotated backgrounds are sized so their rotated box fits.
- **Text never drops below a legibility floor** of 1.6% of the short side, clamped to 11–18 px,
  unless the source text was already smaller. Demoted text (only when space is truly exhausted,
  e.g. 17 elements in 728×90) may go down to 7 px, and a single word wider than the space shrinks
  further rather than overflow.
- **Faithfulness scales with the aspect change.** Near-identical aspect ratios keep the source
  layout; extreme changes get a new arrangement.

Deliberate non-choices:
- **No pixel regeneration of any kind.** Assets are only positioned and scaled; `fit` is never
  changed.
- **No copy or font changes.** `content` and `font_family` are never touched; `font_size` is.
- **No hiding elements.** Nothing is dropped by opacity or near-zero size
  (`ALLOW_HIDE_VIA_OPACITY = False`), and `z_index` and `fit` never change. The open organizer
  questions are policy flags in `engine/chameleon/config.py`.
- **No model in the scoring path.** A vision model would only ever be an optional tie-breaker
  (`USE_VLM`), and none is bundled.

## Repo layout

```
engine/main.py            orchestrator from the starter kit (unchanged)
engine/resize.py          entry point -> engine/chameleon
engine/chameleon/         the engine (modules above) + config.py policy flags
renderer/                 vendored official renderer (unchanged)
brand_kit/                fonts + assets (unchanged)
harness/                  dev-only: generate.py, crello.py, run.py, sheet.py, judge.py, fuzz.py
tests/                    pytest: renderer-exact text fitting, hard constraints, determinism
addon/                    Adobe Express viewer add-on (see addon/README.md)
docs/plan.md              implementation plan
```

## Development harness

```bash
python -m harness.generate --n 500 --out harness/tasks/gen            # synthetic brand-kit tasks
python -m harness.crello --n 200 --out harness/tasks/crello           # real Crello designs (downloads a shard)
python -m harness.run --tasks "harness/tasks/gen/*.json" --name v2 --render --compare v1
python -m harness.sheet --name v2 --worst 40                          # HTML contact sheet
node harness/shoot.mjs harness/runs/v2/sheet.html sheet.png 1300 1600 # Playwright screenshots
python -m harness.fuzz --n 10000                                      # adversarial inputs, crash count
python -m harness.judge ab --a v1 --b v2                              # Claude API judge (needs a key)
python -m pytest tests
```

Crello tasks need `CHAMELEON_ASSETS_DIR=harness/tasks/crello_assets` when you run them.

## Current numbers

See `docs/RESULTS.md` for the details. In short:
- **Structural pass:** 100% on 1,003 synthetic brand-kit tasks, on 200 real Crello designs, and
  on the dev set run inside the Docker image with `--network none`.
- **Fuzz:** 0 crashes across 10,000 adversarial inputs.
- **Determinism:** byte-identical outputs across runs on the same machine.

## Platform note

skia's glyph advances differ between macOS and the Linux image (Linux uses hinted advances).
Because the engine measures text with the same skia that renders it, run it in the environment
whose renderer produces the scored PNG; the Docker image is self-consistent. Text boxes also get
±3% slack so that line breaks survive small advance differences.

## Viewer add-on

`addon/` is the stage-one Adobe Express viewer. It loads an `*_output.json` plus the assets and
places the elements on a new Express page at the target size. See `addon/README.md` for loading
it in Express (not yet tested inside Express itself) and for its Playwright checks.
