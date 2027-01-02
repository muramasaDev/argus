"""EXP-034: the round and placebo grids, freshness, the signed return and the verdict, on made-up prices."""
import numpy as np

from argus.experiments import exp034

CFG = {**exp034.CONFIG, "fresh_bars": 4, "bootstrap_n": 500, "min_events": 20}


def test_step_gives_two_significant_digits():
    assert exp034.step(95_300_000) == 1_000_000 and exp034.step(4_520_000) == 100_000 and exp034.step(10_000_000) == 1_000_000
    assert exp034.step(9_990_000) == 100_000


def test_round_and_placebo_crossings_with_their_direction():
    #                0      1      2      3      4       5      6      7       8
    c = np.array([94.2e6, 94.3e6, 94.3e6, 94.4e6, 94.6e6, 94.7e6, 94.8e6, 95.1e6, 94.9e6])
    kind, direction = exp034.crossings(c, CFG)
    assert kind[4] == 2 and direction[4] == 1             # through 94,500,000: a placebo level
    assert kind[7] == 1 and direction[7] == 1             # through 95,000,000: a round level
    assert kind[8] == 0                                   # back through 95,000,000, which was crossed inside the window
    assert kind[:4].sum() == 0


def test_a_recent_visit_a_double_crossing_and_a_missing_bar_are_no_event():
    c = np.array([94.2e6, 95.2e6, 94.8e6, 94.7e6, 94.6e6, 95.1e6])
    assert exp034.crossings(c, CFG)[0][5] == 0            # 95,000,000 was above a close four bars ago
    c = np.array([94.1e6, 94.2e6, 94.2e6, 94.3e6, 94.3e6, 95.2e6])
    assert exp034.crossings(c, CFG)[0][5] == 0            # jumps over a placebo and a round level at once
    c = np.array([94.1e6, 94.2e6, np.nan, 94.3e6, 94.6e6, 94.7e6])
    assert exp034.crossings(c, CFG)[0].sum() == 0         # a bar without a close inside the window
    c = np.array([95.4e6, 95.3e6, 95.3e6, 95.2e6, 95.1e6, 94.9e6])
    kind, direction = exp034.crossings(c, CFG)
    assert kind[5] == 1 and direction[5] == -1            # down through 95,000,000


def test_return_runs_from_the_next_open_and_takes_the_sign_of_the_crossing():
    o = np.array([100.0, 101.0, 102.0, 104.0, 103.0])
    r = exp034.signed_forward(o, np.array([1, -1, 1, 0, 0]), 2)
    assert np.isclose(r[0], 104.0 / 101.0 - 1) and np.isclose(r[1], -(103.0 / 102.0 - 1)) and np.isnan(r[2:]).all()


def _grid(push: float, seed: int = 1, n: int = 96 * 365 * 3):
    """A random walk near 50,000,000; after each fresh round crossing the next four bars drift `push` in its direction."""
    rng = np.random.default_rng(seed)
    close = np.empty(n)
    close[0], drift, left = 50.2e6, 0.0, 0
    for t in range(1, n):
        close[t] = close[t - 1] * (1 + rng.normal(0, 0.0012) + (drift if left > 0 else 0.0))
        left -= 1
        if np.floor(close[t] / 1e6) != np.floor(close[t - 1] / 1e6) and left <= 0:
            drift, left = push * np.sign(close[t] - close[t - 1]), 5
    open_ = np.concatenate(([close[0]], close[:-1]))
    return {"KRW-BTC": {"open": open_, "close": close}, "KRW-ETH": {"open": open_.copy(), "close": close.copy()}}


def test_a_planted_continuation_is_supported_and_a_plain_walk_is_not():
    cfg = {**exp034.CONFIG, "bootstrap_n": 500, "segments": {"dev": ["2018-01-01", "2019-07-01"], "val": ["2019-07-01", "2021-01-01"]}}
    cells = exp034.evaluate(_grid(0.002), cfg)
    one = next(c for c in cells if c["market"] == "KRW-BTC" and c["horizon_bars"] == 4)
    assert one["val"]["round"] >= 100 and one["val"]["diff"] > 0.002 and one["verdict"] == "패턴 지지"
    assert all(c["verdict"] != "패턴 지지" for c in exp034.evaluate(_grid(0.0), cfg))
    assert len(cells) == 4


def test_too_few_events_and_a_sign_flip_are_not_support():
    assert exp034.verdict({"round": 99, "diff": 0.01, "p_holm": 0.001}, {"diff": 0.01}) == "데이터 부족"
    assert exp034.verdict({"round": 500, "diff": 0.01, "p_holm": 0.001}, {"diff": -0.01}) == "근거 부족"
    assert exp034.verdict({"round": 500, "diff": 0.01, "p_holm": 0.001}, {"diff": 0.01}) == "패턴 지지"
    assert all(z <= "2026-01-01" for _, z in exp034.CONFIG["segments"].values())
