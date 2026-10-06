"""
Entry point called by engine/main.py. The approach lives in engine/chameleon/ (see README.md):
infer element roles, generate candidate layouts per aspect-ratio class, solve geometry with
renderer-exact text fitting, filter by hard constraints, score (geometry + rendered pixels),
and return the best. No model, no network, deterministic.
"""

from typing import Any

from engine.chameleon import resize as _resize


def resize(source: dict[str, Any], target_canvas: dict[str, Any]) -> dict[str, Any]:
    return _resize(source, target_canvas)
