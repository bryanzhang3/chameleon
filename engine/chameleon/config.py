"""Policy switches and tunables.

The ALLOW_* flags encode answers to open questions for the organizers (see docs/plan.md).
Code must read these flags rather than hardcoding the decision.
"""

import os
from pathlib import Path

# --- Policy (open organizer questions; defaults until answered) -------------------------
ALLOW_HIDE_VIA_OPACITY = False   # may an element be dropped by setting opacity 0?
ALLOW_FIT_CHANGE = False         # may an image's `fit` change?
ALLOW_ZINDEX_CHANGE = False      # may `z_index` change?
ALLOW_ALIGN_CHANGE = True        # may `text_align` change (e.g. left-aligned split layouts)?
PULL_OFFCANVAS_INSIDE = True     # source bleed (off-canvas decoratives) is pulled inside
USE_VLM = False                  # optional local vision-model tie-breaker (not implemented)

# --- Paths (resolved against the repo root, falling back to the working directory) -----
_ROOT = Path(__file__).resolve().parents[2]


def _resolve(rel: str) -> str:
    p = _ROOT / rel
    return str(p if p.exists() else Path(rel))


# CHAMELEON_ASSETS_DIR lets the dev harness point at other asset sets (e.g. Crello-derived tasks)
ASSETS_DIR = os.environ.get("CHAMELEON_ASSETS_DIR") or _resolve("brand_kit/assets")
FONTS_DIR = _resolve("brand_kit/fonts")

# --- Search ---------------------------------------------------------------------------
SEED = 20261029
MAX_CANDIDATES = 40       # cap on generated candidates per task (count, never wall-clock)
RENDER_TOP_K = 10         # candidates re-scored on rendered pixels
RENDER_MAX_SIZE = 512     # render resolution for pixel scoring
PIXEL_SCORING = os.environ.get("CHAMELEON_PIXEL_SCORING", "1") != "0"   # harness A/B switch

# --- Typography -----------------------------------------------------------------------
FLOOR_FRAC = 0.016        # legibility floor = this fraction of the canvas short side ...
FLOOR_MIN_PX = 11         # ... but never below this (banners) ...
FLOOR_MAX_PX = 18         # ... nor above this
TUCK_FLOOR_PX = 7         # absolute minimum for demoted ("tucked") text
DEFAULT_LINE_HEIGHT = 1.2
SCALE_LETTER_SPACING = True   # letter_spacing (px) scales with font_size, keeping the tracking

# --- Geometry tolerances (mirror the official self-check) -----------------------------
CANVAS_TOL = 0.5          # px
ASPECT_TOL = 0.05         # non-cover image box aspect drift
