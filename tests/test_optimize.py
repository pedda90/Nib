"""Optimization mode "off": lines stay exactly as in the file.

Run with:  python -m pytest tests
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import optimize as O  # noqa: E402

# far apart and in a "bad" order, one duplicate, one tiny line, one with a removable point
PATHS = [
    [(100.0, 100.0), (110.0, 100.0)],
    [(0.0, 0.0), (5.0, 0.001), (10.0, 0.0)],
    [(100.0, 100.0), (110.0, 100.0)],
    [(50.0, 50.0), (50.01, 50.0)],
    [(7.0, 7.0)],                                   # a single point can't be drawn
]
STANDARD = {"preset": "standard", "simplify": 0.02, "min_len": 0.05, "dedupe": True,
            "sort": True, "merge": True, "merge_tol": 0.1}


def test_off_keeps_lines_and_order():
    out = O.optimize(PATHS, {**STANDARD, "preset": "off"})
    assert out == [list(p) for p in PATHS[:4]]


def test_off_tagged_keeps_tags_and_order():
    tags = ["a", "b", "a", "b", "a"]
    out = O.optimize_tagged(PATHS, tags, {**STANDARD, "preset": "off"})
    assert out == [(t, list(p)) for p, t in zip(PATHS[:4], tags)]


def test_standard_still_optimizes():
    out = O.optimize(PATHS, STANDARD)
    assert len(out) == 2                            # duplicate and tiny line gone
    assert out[0][0] == (0.0, 0.0)                  # nearest line first
    assert len(out[0]) == 2                         # middle point simplified away


def test_missing_preset_means_standard():
    opts = {k: v for k, v in STANDARD.items() if k != "preset"}
    assert O.optimize(PATHS, opts) == O.optimize(PATHS, STANDARD)
