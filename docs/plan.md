# CHAMELEON — Implementation Plan

Build a deterministic engine that needs no model: infer element roles, generate many candidate
layouts per aspect ratio, render each with the official renderer, and pick the best with a scorer
that mirrors the judging rubric. A small local vision model is an optional tie-breaker only.

Judging rubric (both the output JSON and the rendered PNG are scored):
no unwanted collisions (and text never on a busy image), everything readable (size, contrast,
nothing cut off), on brand (colors, fonts, logo intact and in proportion), looks intentional
(alignment, even spacing, hierarchy kept, images in proportion), holds up across many designs
and shapes, plus speed and reliability.

Work through the milestones in order. Each has acceptance criteria; don't move on until they pass.

---

## Milestone 1 — Harness and baseline (target Oct 9)

> **Status (Oct 6):** done. 100% structural pass on 1,003 generated tasks plus the 3 samples; zero crashes; textfit matches the converter on 500 random cases.

**Tasks**
- [x] `engine/chameleon/` package skeleton; `resize()` delegates to it. `config.py` with policy flags.
- [x] `parse.py`: normalize every element (defaults: rotation 0, opacity 1, z_index by input order,
      line_height 1.2, letter_spacing 0, fit "contain"); keep unknown fields; flag missing assets.
- [x] `textfit.py`: wrapper around `renderer/converter/wrap.py` returning line count, line widths
      and height for (content, family, weight, style, size, box width). Includes
      `fit_font_size(element, box_w, box_h, min_size, max_size)` by binary search.
- [x] Regression test: for 500 random strings/sizes/widths, `textfit` line breaks equal the breaks
      the renderer produces (`convert_chameleon_to_crello` output `text`).
- [x] `constraints.py`: hard checks (ids, required fields, off-canvas incl. rotated boxes,
      image aspect within 5%, text height fits box, content/font_family unchanged).
- [x] Anchor-preserving baseline: keep each element's relative anchor (nearest edge/corner/center),
      scale uniformly by `min(W/w, H/h)` per element or group, refit text, clamp inside canvas,
      background = cover box of exactly W×H.
- [x] `harness/generate.py`: synthetic tasks from the Solstice brand kit. Randomize element count
      (4–25), text lengths (incl. 150+ char run-ons), badge/group counts, rotation, translucent
      shapes, off-canvas decoratives, missing assets. Pair each with targets from the catalogue below.
- [x] `harness/run.py`: run the engine over N tasks, write outputs, report structural pass rate.
- [x] `harness/sheet.py`: HTML contact sheet of source vs. output renders, grouped by aspect class.

**Acceptance:** 100% structural pass on 500 generated tasks and the 3 samples; zero crashes;
baseline outputs visibly better than the stretch baseline on the contact sheet.

**Target catalogue:** 1080×1080, 1080×1350, 1080×1920, 1280×720, 1500×500, 1584×396, 1600×400,
728×90, 970×250, 300×250, 160×600, 1000×1500.

---

## Milestone 2 — Roles, archetypes, v1 engine (target Oct 13)

> **Status (Oct 6):** done. The samples render as designed layouts; 100% structural pass on 1,003 generated tasks; banners use the single-row archetype.

**Tasks**
- [x] `analyze.py` role inference, no model:
  - background: image covering ≥90% of canvas at lowest z (usually fit cover)
  - logo: small image near an edge or top center, with transparency, wide aspect
  - text tiers: rank by font size and length → headline (largest short text), subhead,
    body, legal (long + small)
  - CTA / badges: text grouped (`group_id`) with a filled rounded rectangle; the largest,
    lowest such group is the CTA; repeated similar groups are a badge list
  - decorative: shapes not grouped with text, often translucent or off-canvas
  - underlay: translucent shape mostly under a text → travels with that text
  - importance = role weight × visible area × contrast
  - asset alpha bounds: the visible bbox of each image asset's non-transparent pixels
- [x] Aspect classes by W/H: ultra-tall <0.6, tall 0.6–0.9, square 0.9–1.15, wide 1.15–2.2,
      ultra-wide 2.2–5, banner >5.
- [x] `candidates.py`: 4–8 parametric archetypes per class (stacked center, split left/right,
      hero with text panel, single-row banner: logo | headline | CTA). Map roles to slots.
- [x] `solve.py`: place groups rigidly (one uniform scale + translate), images contain/cover,
      text fit with `textfit`, center labels vertically inside their button shapes.

**Acceptance:** all 3 samples produce outputs a human would call "designed"; 100% structural pass
on 1,000 generated tasks; banner class produces a single-row layout.

---

## Milestone 3 — Render-and-rank (target Oct 18)

> **Status (Oct 6):** implemented. `harness/judge.py` is written but has not been run: no Anthropic credentials were available. Self-judged proxy: render-and-rank won 6 of 8 decisive A/B pairs (the rest were ties). Runtime is logged per task (about 1.5 s mean). See docs/RESULTS.md.

**Tasks**
- [x] Seeded perturbations per archetype (slot splits, left/center alignment, margins 4–8%,
      which secondary elements are demoted). 20–40 candidates per task.
- [x] Overlap resolution in `solve.py` (simple iterative push or scipy optimization within slots).
- [x] `score.py` geometric terms: unwanted overlap (text–text, text–logo, text–image without
      underlay), legibility floor, hierarchy preserved (rank correlation of text sizes vs. source),
      alignment, spacing evenness, logo proportion and placement, empty-space balance,
      similarity to source positions.
- [x] `score.py` pixel terms on the rendered PNG: text contrast against pixels under each text box
      (target ≥ 4.5:1), busyness under text.
- [x] Render top 8–16 by geometric score, rescore with pixel terms, pick best.
- [x] `harness/judge.py` (dev-time only, uses the Claude API): send source + output renders and the
      rubric, get 1–10 per rubric item + failure tags; pairwise A/B between engine versions on a
      fixed set of 200 tasks.

**Acceptance:** render-and-rank beats the M2 engine in ≥65% of pairwise judge comparisons; total
runtime per task measured and logged.

---

## Milestone 4 — Hard cases (target Oct 22)

> **Status (Oct 6):** done except the optional VLM (no approved model list yet). 0 crashes on a 10,000-task fuzz; 100% structural pass on 200 Crello-derived tasks.

- [x] Extreme banners: one row; low-importance elements shrink to the legibility floor and tuck
      out of collision, or fade to opacity 0 **only if** `config.ALLOW_HIDE_VIA_OPACITY`.
- [x] Legibility floor ≈ 11–12 px for banners, ≈ 1.5–2% of the short side elsewhere (tune).
- [x] Long text: widen first, then shrink to the floor, then steal space from decoratives/images.
      Box width ≥ longest single word at the chosen size.
- [x] Badge lists laid out as a row/column/grid with equal gaps.
- [x] Rotated elements: rotated-bbox collision and canvas checks.
- [x] Missing assets: lowest importance, small and tucked.
- [x] Crello-derived tasks (`harness/crello.py`) for layout diversity; fuzz 10,000 random tasks,
      zero crashes.
- [ ] Optional: small vision model plug-in behind `config.USE_VLM` with a hard timeout and silent
      fallback (only once the organizers publish the approved list).

---

## Milestone 5 — Freeze and ship (Oct 23–29)

> **Status (Oct 6):** Docker `linux/amd64` builds and runs with `--network none` on Apple Silicon. Outputs are deterministic per platform, but not byte-identical between macOS and Linux (skia glyph advances differ; see docs/RESULTS.md). The readme is written. Weight tuning on the worst 5% is partly done. Freeze and submission are still ahead.

- [ ] Tune scorer weights on the worst 5% of harness tasks.
- [ ] Feature freeze **Oct 25**. After that: bug fixes, determinism audit, readme only.
- [ ] Docker build `linux/amd64`, run with `--network none` on an Apple Silicon Mac; outputs
      identical to local runs; full-suite runtime recorded.
- [x] Submission readme: approach, how to run, design decisions, deliberate non-choices
      (no pixel regeneration, no copy changes).
- [ ] Submit **Oct 29**.

---

## Parallel track — Express viewer add-on (P3, minimal by Oct 16)

> **Status (Oct 6):** minimal viewer in `addon/`; Playwright-verified with mocks; not yet loaded in real Express.

Stage one requires a viewer add-on (unscored). Minimal version: load an engine output JSON and
place its elements on an Express page at the target size. It later grows into the finale add-on:
one-click fan-out to every platform format, a variant picker with reasons, lock/steer elements,
a "what got demoted" panel, live morph when dragging the canvas edge.

---

## Open questions for the organizers (defaults until answered)

| Question | Default |
|---|---|
| May opacity 0 / near-zero size be used to drop elements? | No (`ALLOW_HIDE_VIA_OPACITY=False`) |
| May the engine change `fit` or `z_index`? | No |
| Must source off-canvas decoratives be pulled inside? | Yes |
| Hidden designs use only this brand kit? | Load whatever is in `brand_kit/`, never hardcode |
| What must the viewer add-on do? | Render an output JSON on an Express page |
| Model list, size cap, M5 Pro limits? | No model in the default path |