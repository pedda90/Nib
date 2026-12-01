"""Path optimization: mode "off" keeps lines as in the file; deterministic 2-opt sorting.

Run with:  python -m pytest tests
"""
import os
import random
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




def _random_paths(seed, count):
    rng = random.Random(seed)
    paths = []
    for _ in range(count):
        x, y = rng.uniform(0, 200), rng.uniform(0, 200)
        dx, dy = rng.uniform(-15, 15), rng.uniform(-15, 15)
        paths.append([(x, y), (x + dx, y + dy)])
    return paths


def test_sort_paths_two_opt_preserves_indices_and_shortens_travel():
    paths = _random_paths(seed=42, count=80)
    sorted_p, order = O.sort_paths(paths, start=(0.0, 0.0), with_index=True)

    assert sorted(order) == list(range(len(paths)))
    for p, idx in zip(sorted_p, order):
        orig = paths[idx]
        assert p == orig or p == orig[::-1]

    assert O.stats(sorted_p)["travel_len"] < O.stats(paths)["travel_len"] * 0.5


def test_two_opt_improves_on_greedy_order():
    # A crafted order with a crossing: (0,0)->(10,10)->(0,10)->(10,0)
    paths = [
        [(0.0, 0.0), (1.0, 0.0)],
        [(10.0, 10.0), (11.0, 10.0)],
        [(1.0, 10.0), (0.0, 10.0)],
        [(11.0, 0.0), (10.0, 0.0)],
    ]
    before = O.stats(paths)["travel_len"]
    out = [list(p) for p in paths]
    order = list(range(len(out)))
    O._two_opt(out, order, start=(0.0, 0.0))
    assert O.stats(out)["travel_len"] < before
    assert sorted(order) == [0, 1, 2, 3]


def test_sort_paths_is_deterministic_across_runs():
    for count in (60, 600):
        paths = _random_paths(seed=7, count=count)
        first_p, first_order = O.sort_paths(paths, start=(5.0, 10.0), with_index=True)
        second_p, second_order = O.sort_paths(paths, start=(5.0, 10.0), with_index=True)
        assert first_p == second_p
        assert first_order == second_order


def test_sort_paths_small_and_empty_inputs():
    assert O.sort_paths([]) == []
    assert O.sort_paths([], with_index=True) == ([], [])
    one = [[(1.0, 2.0), (3.0, 4.0)]]
    assert O.sort_paths(one) == one
    assert O.sort_paths(one, with_index=True) == (one, [0])
