# CHAMELEON engine — project context for Claude Code

Adobe University Hackathon NA 2026, "Chameleon Challenge". We build an engine that takes a design
(JSON elements) and a target canvas size and returns the same elements re-laid-out for the new
canvas. Stage-one submission deadline: **Oct 30, 2026** (we submit Oct 29). Full plan: `docs/PLAN.md`.

## Commands

```bash
pip install -r requirements.txt          # Python 3.10+; installs cr-renderer from GitHub
python -m engine.main                    # runs every task in input/, writes output/<task>_output.{json,png}
docker build --platform linux/amd64 -t chameleon .
docker run --rm --network none -v $(pwd)/input:/app/input -v $(pwd)/output:/app/output chameleon
```

The scoring image is **python:3.11-slim**. Don't use syntax or stdlib features newer than 3.11.

## Hard constraints (a violation is a failed or disqualified output)

- Return **every input element id exactly once**. Never add, drop or duplicate elements.
- **Nothing off-canvas.** Every element's box (and rotated bounding box) must lie within
  `[0, W] x [0, H]` (the self-check allows 0.5 px). This applies even if the source had bleed.
- **Never regenerate, redraw, or replace image pixels**, including with generative AI. Disqualifying.
- **Do not change `content` or `font_family`** of text. `font_size` may change.
- Non-`cover` image boxes keep their **source box aspect ratio within ~5%**.
- Required fields stay present (`id,type,x,y,width,height`; text: `content,font_family,font_size,color`;
  image: `asset_id`; shape: `shape_type,fill_color`). Preserve unknown fields untouched.
- Runtime is **offline** (`--network none`). Everything installs at build time via `requirements.txt`
  or the Dockerfile. No API calls, no downloads at run time.
- Output must be **deterministic**: fixed seeds, sorted iteration, cap search by count, never by wall-clock time.
- Don't hand-tailor to the 3 sample files. Hidden test designs and target sizes are unseen.

## How the renderer actually behaves (verified by reading `renderer/converter/` and running it)

- **Text wrap:** greedy word wrap at the element's `width` using skia glyph widths
  (`renderer/converter/wrap.py`: `char_widths()` + `wrap_text()`). Words are never broken; a word
  wider than the box overflows horizontally. **Measure text by calling these same functions** with the
  font manager from `renderer.converter.convert._get_renderer("brand_kit/fonts").font_manager`, and the
  weight/style mapping in `convert._normalize_weight` / `convert._weight_style_to_font_style`.
- **Text placement:** line i is drawn at `y + i * font_size * line_height` (default `line_height` 1.2).
  Text is **top-aligned**, **not vertically centered**, and **not clipped** to the box height.
  So: text height = `n_lines * font_size * line_height`; to center a button label, compute `y` yourself.
- **Images:** `fit` = `contain` (letterbox inside the box), `cover` (center-crop to the box, no focal
  point), `fill` (stretch; avoid). A background with `fit: cover` should get a box exactly equal to the
  target canvas.
- **Missing asset:** renders a grey "missing asset" placeholder box; must never crash our code.
- **Shapes:** rectangle (with `corner_radius`), ellipse, line; rasterized before rendering.
- **Opacity:** element `opacity` × the alpha in `fill_color`. **Z-order:** sorted by `z_index`.
- **Rotation:** degrees clockwise about the element center.
- **Groups:** elements sharing `group_id` are a designer unit (button shape + label, badge, ribbon).
  Move and scale them as one rigid block.
- Rendering one 1080×1350 design takes about 0.3 s, so rendering 10–20 candidates per task is fine.
  To render in-process, use `renderer.converter.convert.render_design_to_png(design, "brand_kit/assets", path)`.

## Architecture (see docs/PLAN.md for details)

`engine/resize.py::resize()` stays the entry point and delegates to our package `engine/chameleon/`:

1. `parse.py` — validate, normalize defaults, keep unknown fields, detect missing assets.
2. `analyze.py` — infer roles (background, logo, headline, subhead, body/legal, CTA, badge,
   decorative), group units, asset alpha bounds, importance scores. No model.
3. `candidates.py` — aspect-ratio class → layout archetypes + an anchor-preserving layout + seeded variants.
4. `solve.py` — geometry: text fitting via wrap.py, rigid groups, cover/contain images, overlap resolution.
5. `constraints.py` — hard-constraint filter (the list above).
6. `score.py` — render top-K candidates, score them (overlap, contrast on rendered pixels, legibility,
   hierarchy, alignment, spacing, logo proportion, space use, similarity to source).
7. `finalize.py` — pick the best, re-run all checks, round, return. Fallback: the anchor-preserving layout.

Policy switches for unresolved organizer questions live in `engine/chameleon/config.py`
(e.g. `ALLOW_HIDE_VIA_OPACITY = False`, `ALLOW_FIT_CHANGE = False`, `ALLOW_ZINDEX_CHANGE = False`).
Never hardcode a decision those questions control.

## Repo conventions

- Don't edit `engine/main.py`, `renderer/`, `brand_kit/`, or the sample `input/` files.
- Test harness lives in `harness/` (task generator, scorer, contact sheets, judge proxy). Generated
  tasks go in `harness/tasks/` (git-ignored), never in `input/`.
- Every PR or merge reports harness numbers: structural pass rate, mean score, worst-5% score,
  and win rate vs. the previous version.
- After changing layout logic, run the engine, open the output PNGs, and look at them.
  A structural pass is not enough: judge the render.
- Keep `README.md` (submission readme) current with the approach and run instructions.