"""Tests for path optimization: segment deduplication and bounded 2-opt sorting."""
import math
import random
import time

import optimize as O


def test_dedupe_removes_exact_and_reversed():
    a = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0)]
    b = [(10.0, 10.0), (10.0, 0.0), (0.0, 0.0)]
    out = O.dedupe([a, a, b])
    assert len(out) == 1
    assert math.isclose(O.path_length(out[0]), 20.0, rel_tol=1e-6)


def test_dedupe_removes_shared_edge_between_adjacent_squares():
    sq1 = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0), (0.0, 0.0)]
    sq2 = [(10.0, 0.0), (20.0, 0.0), (20.0, 10.0), (10.0, 10.0), (10.0, 0.0)]
    out = O.dedupe([sq1, sq2])
    total = sum(O.path_length(p) for p in out)
    # 40 + 40 - 10 (shared edge) = 70 mm
    assert math.isclose(total, 70.0, rel_tol=1e-6)


def test_sort_paths_two_opt_and_indices():
    rng = random.Random(42)
    paths = []
    for _ in range(60):
        x, y = rng.uniform(0, 200), rng.uniform(0, 200)
        dx, dy = rng.uniform(-15, 15), rng.uniform(-15, 15)
        paths.append([(x, y), (x + dx, y + dy)])

    sorted_p, order = O.sort_paths(paths, start=(0.0, 0.0), with_index=True)
    assert sorted(order) == list(range(len(paths)))
    for p, idx in zip(sorted_p, order):
        orig = paths[idx]
        assert p == orig or p == orig[::-1]

    assert O.stats(sorted_p)["travel_len"] < O.stats(paths)["travel_len"] * 0.5


def test_sort_paths_large_budget():
    rng = random.Random(7)
    paths = [[(rng.uniform(0, 300), rng.uniform(0, 200)),
              (rng.uniform(0, 300), rng.uniform(0, 200))] for _ in range(3000)]
    t0 = time.monotonic()
    out = O.sort_paths(paths)
    dt = time.monotonic() - t0
    assert len(out) == 3000
    assert dt < 1.5


def test_optimize_tagged_preserves_sublayers_after_split_and_two_opt():
    sq1 = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0), (0.0, 0.0)]
    sq2 = [(10.0, 0.0), (20.0, 0.0), (20.0, 10.0), (10.0, 10.0), (10.0, 0.0)]
    far = [(100.0, 100.0), (110.0, 100.0)]
    opts = {"simplify": 0.0, "min_len": 0.0, "dedupe": True, "sort": True, "merge": True, "merge_tol": 0.1}
    res = O.optimize_tagged([sq1, sq2, far], ["A", "A", "B"], opts)
    tags = {t for t, _ in res}
    assert tags == {"A", "B"}
    total_a = sum(O.path_length(p) for t, p in res if t == "A")
    total_b = sum(O.path_length(p) for t, p in res if t == "B")
    assert math.isclose(total_a, 70.0, rel_tol=1e-6)
    assert math.isclose(total_b, 10.0, rel_tol=1e-6)
