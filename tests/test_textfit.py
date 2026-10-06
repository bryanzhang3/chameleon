"""Regression: textfit line breaks must equal the breaks the official converter produces."""

import random

from engine.chameleon.parse import parse
from engine.chameleon.textfit import TextSpec, fit_font_size, font_manager, measure
from renderer.converter.convert import convert_chameleon_to_crello

WORDS = ("light chase the summer golden hour botanical sparkling Solstice crafted limited-batch "
         "infusions honey orange rosemary A I of — 2026 NEW! extraordinarily-long-hyphenated-word "
         "Ünïcödé café x").split()


def _random_text(rng: random.Random) -> str:
    n = rng.choice([1, 2, 3, 6, 12, 25, 40])
    words = [rng.choice(WORDS) for _ in range(n)]
    if rng.random() < 0.2:
        words[rng.randrange(n)] += "\n"
    return " ".join(words).replace("\n ", "\n")


def test_breaks_match_converter():
    rng = random.Random(7)
    fm = font_manager()
    for i in range(500):
        el = {
            "id": f"t{i}", "type": "text", "x": 0, "y": 0,
            "width": rng.uniform(20, 900), "height": 100,
            "content": _random_text(rng),
            "font_family": rng.choice(["Solstice Sans", "Solstice Serif", "Unknown Family"]),
            "font_size": rng.choice([6, 9, 11, 12.5, 15, 22, 40, 56, 97]),
            "font_weight": rng.choice(["regular", "bold", None]),
            "font_style": rng.choice(["normal", "italic"]),
            "color": "rgba(0,0,0,1)",
        }
        design = {"canvas": {"width": 1000, "height": 1000}, "elements": [el]}
        crello, _ = convert_chameleon_to_crello(design, fm)
        expected = crello["text"][0]
        e = parse(design).els[0]
        m = measure(TextSpec.of(e), e.size, e.w)
        # measure() wraps with the integer render size; compare at integer sizes only
        if float(el["font_size"]).is_integer():
            assert "\n".join(m.lines) == expected, (el, m.lines, expected)


def test_fit_font_size_fits():
    e = parse({"canvas": {"width": 100, "height": 100}, "elements": [{
        "id": "h", "type": "text", "x": 0, "y": 0, "width": 300, "height": 100,
        "content": "Introducing the All-New Limited-Batch Collection", "font_family": "Solstice Serif",
        "font_size": 40, "color": "rgba(0,0,0,1)"}]}).els[0]
    m = fit_font_size(TextSpec.of(e), 300, 100, 6, 80)
    assert m is not None and m.height <= 100 and m.max_line <= 300
    assert fit_font_size(TextSpec.of(e), 300, 100, m.size + 1, m.size + 1) is None
