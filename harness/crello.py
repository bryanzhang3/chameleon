"""Real-design tasks from the CyberAgent Crello dataset (Hugging Face `cyberagent/crello`, rev 5.0.0).

Each Crello template becomes a task in our schema: TextElement -> "text", every other element type
(SvgElement, ImageElement, ColoredBackground, SvgMaskElement) -> "image" whose pre-rendered element
PNG is written to harness/tasks/crello_assets/<task>_<i>.png. Designs with more than 25 elements or no
text are skipped. Targets come from the harness catalogue, seeded, never equal to the source size.

    python -m harness.crello --n 200 --out harness/tasks/crello --seed 1
    CHAMELEON_ASSETS_DIR=harness/tasks/crello_assets python -m harness.run \
        --tasks "harness/tasks/crello/*.json" --name crello1 --render

Rev 5.0.0 stores pixel coordinates and angles in degrees (clockwise about the element center),
which is exactly our convention. Data is read shard by shard (one ~300 MB parquet file at a time,
cached by huggingface_hub) rather than via `datasets.load_dataset(streaming=True)`, whose parquet
reader deadlocked in this environment.
"""

import argparse
import io
import json
import logging
import os
import random
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional

from PIL import Image

from engine.chameleon.parse import parse
from engine.chameleon.textfit import TextSpec, measure
from harness.generate import TARGETS

REPO, REVISION = "cyberagent/crello", "5.0.0"
SHARDS = {"validation": ["data/validation-00000-of-00002.parquet", "data/validation-00001-of-00002.parquet"],
          "test": ["data/test-00000-of-00002.parquet", "data/test-00001-of-00002.parquet"]}
ASSETS = Path("harness/tasks/crello_assets")
MAX_ELEMENTS = 25
KNOWN_IMAGE_TYPES = {"SvgElement", "ImageElement", "ColoredBackground", "SvgMaskElement"}
FILTER_COLS = ["length", "type", "text"]


def _rgba(s: Optional[str]) -> str:
    """'rgba(231, 53, 60, 1)' -> 'rgba(231,53,60,1)'."""
    return (s or "rgba(0,0,0,1)").replace(" ", "")


def _eligible(row: Dict, type_names: List[str]) -> bool:
    if row["length"] > MAX_ELEMENTS:
        return False
    return any(type_names[t] == "TextElement" and (txt or "").strip() for t, txt in zip(row["type"], row["text"]))


def _text_element(row: Dict, i: int, labels: Dict[str, List[str]]) -> Optional[Dict]:
    content = row["text"][i] or ""
    if not content.strip():
        return None
    if row["capitalize"][i]:
        content = content.upper()
    colors = row["text_color"][i] or []
    bold = row["font_bold"][i] or []
    italic = row["font_italic"][i] or []
    family = labels["font"][row["font"][i]] or "Solstice Sans"
    align = labels["text_align"][row["text_align"][i]] or "left"
    el = {"type": "text", "content": content, "font_family": family,
          "font_size": round(max(1.0, float(row["font_size"][i])), 2),
          "font_weight": "bold" if sum(bold) * 2 > len(bold) else "regular",
          "font_style": "italic" if sum(italic) * 2 > len(italic) else "normal",
          "color": _rgba(Counter(colors).most_common(1)[0][0] if colors else None),
          "text_align": align, "line_height": round(float(row["line_height"][i]), 3),
          "letter_spacing": round(float(row["letter_spacing"][i]), 3)}
    return el


def _fit_text_boxes(design: Dict) -> None:
    """Make every source text box at least as wide as its longest line and as tall as its wrapped text,
    measured exactly like the renderer (fonts missing from the brand kit fall back to Solstice Sans)."""
    texts = [e for e in design["elements"] if e["type"] == "text"]
    parsed = parse(design, str(ASSETS)).by_id()
    for e in texts:
        spec = TextSpec.of(parsed[e["id"]])
        m = measure(spec, e["font_size"], e["width"])
        for _ in range(10):   # wider than the box (long word, letter spacing): widen around the alignment anchor
            if m.max_line <= e["width"]:
                break
            dw = m.max_line + 1 - e["width"]
            e["x"] -= {"left": 0.0, "center": dw / 2, "right": dw}.get(e.get("text_align", "left"), 0.0)
            e["width"] += dw
            m = measure(spec, e["font_size"], e["width"])
        e["height"] = max(e["height"], m.height + 1)
        for k in ("x", "y", "width", "height"):
            e[k] = round(e[k], 1)


def convert(row: Dict, labels: Dict[str, List[str]], task_id: str, assets_dir: Path) -> Optional[Dict]:
    W, H = int(row["canvas_width"]), int(row["canvas_height"])
    els: List[Dict] = []
    for i in range(row["length"]):
        tname = labels["type"][row["type"][i]]
        x, y = float(row["left"][i]), float(row["top"][i])
        w, h = max(1.0, float(row["width"][i])), max(1.0, float(row["height"][i]))
        if tname == "TextElement":
            el = _text_element(row, i, labels)
            if el is None:
                continue
        else:
            img = row["image"][i]
            if not img or not img.get("bytes"):
                continue
            im = Image.open(io.BytesIO(img["bytes"])).convert("RGBA")
            name = f"{task_id}_{i}.png"
            im.save(assets_dir / name)
            if w * h >= 0.9 * W * H:
                fit = "cover"
            elif tname in KNOWN_IMAGE_TYPES and abs((im.width / im.height) / (w / h) - 1) <= 0.05:
                fit = "contain"
            else:
                fit = "fill"
            el = {"type": "image", "asset_id": name, "fit": fit, "_crello_type": tname}
        el = {"id": f"el{i:02d}", **el, "x": round(x, 1), "y": round(y, 1), "width": round(w, 1),
              "height": round(h, 1)}
        if abs(float(row["angle"][i])) > 1e-3:
            el["rotation"] = round(float(row["angle"][i]), 2)
        op = float(row["opacity"][i])
        if op < 1:
            el["opacity"] = round(op, 3)
        el["z_index"] = len(els)
        els.append(el)
    if not any(e["type"] == "text" for e in els):
        return None
    design = {"canvas": {"width": W, "height": H}, "elements": els}
    _fit_text_boxes(design)
    return design


def _labels(schema) -> Dict[str, List[str]]:
    import datasets
    feats = datasets.Features.from_arrow_schema(schema)
    return {k: list(feats[k].feature.names) for k in ("type", "font", "text_align")}


def generate(n: int, out: Path, seed: int, split: str) -> int:
    import pyarrow.parquet as pq
    from huggingface_hub import hf_hub_download

    out.mkdir(parents=True, exist_ok=True)
    ASSETS.mkdir(parents=True, exist_ok=True)
    # render_design_to_png(assets_dir=...) looks for fonts next to the assets dir: point it at the brand kit
    fonts = ASSETS.parent / "fonts"
    if not fonts.exists():
        os.symlink(Path("brand_kit/fonts").resolve(), fonts)
    rng = random.Random(seed)
    written = 0
    for shard in SHARDS[split]:
        pf = pq.ParquetFile(hf_hub_download(REPO, shard, repo_type="dataset", revision=REVISION))
        labels = _labels(pf.schema_arrow)
        rows = pf.read(columns=FILTER_COLS, use_threads=False).to_pylist()
        ok = [k for k, r in enumerate(rows) if _eligible(r, labels["type"])]
        rng.shuffle(ok)
        pick = sorted(ok[: n - written])
        starts = [0]
        for g in range(pf.metadata.num_row_groups):
            starts.append(starts[-1] + pf.metadata.row_group(g).num_rows)
        for g in range(pf.metadata.num_row_groups):
            mine = [k for k in pick if starts[g] <= k < starts[g + 1]]
            if not mine:
                continue
            table = pf.read_row_group(g, use_threads=False)
            for k in mine:
                row = table.slice(k - starts[g], 1).to_pylist()[0]
                task_id = f"crello_{row['id']}"
                src = convert(row, labels, task_id, ASSETS)
                if src is None:
                    continue
                W, H = src["canvas"]["width"], src["canvas"]["height"]
                trng = random.Random(f"{seed}:{row['id']}")
                tW, tH = trng.choice([t for t in TARGETS if t != (W, H)])
                task = {"task_id": task_id, "crello_title": row.get("title"), "source": src,
                        "target_canvas": {"width": tW, "height": tH}}
                (out / f"{task_id}.json").write_text(json.dumps(task, indent=1))
                written += 1
        if written >= n:
            break
    return written


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", default="harness/tasks/crello")
    ap.add_argument("--split", default="validation", choices=sorted(SHARDS))
    a = ap.parse_args()
    logging.getLogger("cr_renderer").setLevel(logging.ERROR)   # silence per-font fallback warnings
    k = generate(a.n, Path(a.out), a.seed, a.split)
    print(f"wrote {k} tasks to {a.out} (assets in {ASSETS})")


if __name__ == "__main__":
    main()
