"""Engine-level guarantees on the sample tasks and a few generated ones."""

import copy
import glob
import json

import pytest

from engine.chameleon import resize, run
from engine.chameleon.constraints import check
from harness.generate import make_task

SAMPLES = sorted(glob.glob("input/*.json"))


@pytest.mark.parametrize("path", SAMPLES)
def test_samples_pass_hard_constraints(path):
    task = json.load(open(path))
    out = resize(task["source"], task["target_canvas"])
    assert check(task["source"], out) == []
    assert out["canvas"] == {"width": task["target_canvas"]["width"], "height": task["target_canvas"]["height"]}


@pytest.mark.parametrize("path", SAMPLES)
def test_deterministic(path):
    task = json.load(open(path))
    a = resize(copy.deepcopy(task["source"]), task["target_canvas"])
    b = resize(copy.deepcopy(task["source"]), task["target_canvas"])
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def test_input_not_mutated_and_unknown_fields_kept():
    task = json.load(open("input/chameleon_sample_level2_core.json"))
    before = json.dumps(task, sort_keys=True)
    out = resize(task["source"], task["target_canvas"])
    assert json.dumps(task, sort_keys=True) == before
    deco = next(e for e in out["elements"] if e["id"] == "deco_circle_1")
    assert deco["_note"].startswith("Decorative")


def test_missing_asset_does_not_crash():
    task = json.load(open("input/chameleon_sample_level3_advanced.json"))
    r = run(task["source"], task["target_canvas"])
    assert any(e["id"] == "holiday_watermark" for e in r.output["elements"])


@pytest.mark.parametrize("seed", [11, 42, 77, 123, 999])
def test_generated_tasks_pass(seed):
    task = make_task(seed)
    out = resize(task["source"], task["target_canvas"])
    assert check(task["source"], out) == []
