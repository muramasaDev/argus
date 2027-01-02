"""EXP-031: the signal, the universe, the day count and the book's arithmetic, on made-up data."""
import numpy as np
import pytest

from argus.data import binance
from argus.experiments import exp030, exp031

CFG = {**exp031.CONFIG, "test_days": 40}
HEAD = "create_time,symbol,sum_open_interest,sum_open_interest_value,count_toptrader_long_short_ratio,sum_toptrader_long_short_ratio,count_long_short_ratio,sum_taker_long_short_vol_ratio"


def _panel(n_sym=30, n_days=80, edge=0.001, funding=0.0):
    """Symbol j has signal j every day and gains edge * (j - mean) from open to close. Volume falls with j."""
    days = exp030._days(exp031.START, "2027-12-31")[:n_days]
    drift = edge * (np.arange(n_sym) - (n_sym - 1) / 2)
    c = 100.0 * np.cumprod(np.tile(1 + drift, (n_days, 1)), axis=0)
    o = np.vstack([np.full(n_sym, 100.0), c[:-1]])
    return {"days": days, "symbols": [f"S{j:02d}USDT" for j in range(n_sym)], "open": o, "close": c,
            "volume": np.tile(1e6 * (n_sym - np.arange(n_sym)), (n_days, 1)).astype(float),
            "funding": np.full((n_days, n_sym), funding), "signal": np.tile(np.arange(n_sym, dtype=float), (n_days, 1))}


def test_signal_is_the_log_of_the_last_ratio_before_2355_of_that_day():
    text = "\n".join([HEAD, "2027-03-02 23:55:00,X,1,1,1,9.0,1,1", "2027-03-02 23:50:00,X,1,1,1,2.0,1,1",
                      "2027-03-02 00:00:00,X,1,1,1,4.0,1,1", "2027-03-03 00:00:00,X,1,1,1,7.0,1,1", "2027-03-02 12:00:00,X,1,1,1,,1,1"])
    rows = binance.parse_metrics(text, CFG["column"])                      # the file's rows are not in time order
    assert [t[11:16] for t, _ in rows] == ["00:00", "23:50", "23:55", "00:00"]
    assert exp031.signal_of(rows, "2027-03-02") == pytest.approx(np.log(2.0))
    assert exp031.signal_of(rows, "2027-03-04") is None
    assert exp031.signal_of([("2027-03-02 10:00:00", 0.0)], "2027-03-02") is None


def test_the_column_is_found_by_name_and_a_file_without_it_is_refused():
    with pytest.raises(ValueError):
        binance.parse_metrics("create_time,symbol,ratio\n2027-03-02 00:00:00,X,1.5", CFG["column"])
    swapped = "sum_toptrader_long_short_ratio,create_time\n1.5,2027-03-02 00:00:00"
    assert binance.parse_metrics(swapped, CFG["column"]) == [("2027-03-02 00:00:00", 1.5)]


def test_nothing_before_2027_is_fetched(tmp_path):
    with pytest.raises(ValueError):
        binance.fetch_metrics(tmp_path, "BTCUSDT", ["2026-12-31"])
    with pytest.raises(ValueError):
        exp031.fetch(tmp_path, "2026-12-31")
    assert not any(tmp_path.iterdir())


def test_universe_is_the_top_by_thirty_day_volume_and_a_missing_value_drops_the_symbol():
    p, cfg = _panel(), {**CFG, "universe_size": 25}
    assert len(exp031.universe(p, 29, cfg)) == 0
    assert sorted(exp031.universe(p, 30, cfg)) == list(range(25))          # the five thinnest are out
    p["volume"][40, 0] = 1e12                                              # the day itself does not count
    p["signal"][39, 3], p["close"][40, 4], p["funding"][40, 5] = np.nan, np.nan, np.nan
    assert sorted(exp031.eligible(p, 40, cfg)) == [0, 1, 2] + list(range(6, 25))
    p["volume"][:, 7] = np.nan                                             # never traded: not in the universe
    assert 7 not in exp031.universe(p, 40, cfg)


def test_before_five_hundred_days_only_the_count_is_reported():
    p = _panel(n_days=60)
    c = exp031.count(p, CFG)
    assert c == {"test_days": 30, "needed": 40, "last_day_with_bars": "2027-03-01", "last_test_day": "2027-03-01", "run_due": False}
    res = exp031.evaluate(p, CFG)
    assert res["verdict"] == "진행 중" and "ic" not in res and "book" not in res
    thin = _panel(n_sym=19, n_days=60)
    assert exp031.count(thin, CFG)["test_days"] == 0


def test_run_is_refused_until_due(tmp_path):
    with pytest.raises(RuntimeError):
        exp031.run(tmp_path)


def test_rank_correlation_handles_ties_and_a_flat_side():
    assert exp031.spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1.0)
    assert exp031.spearman([1, 2, 3, 4], [4, 3, 2, 1]) == pytest.approx(-1.0)
    assert exp031.spearman([1, 1, 2, 2], [1, 2, 3, 4]) == pytest.approx(0.8944, abs=1e-4)
    assert exp031.spearman([1, 1, 1], [1, 2, 3]) == 0.0


def test_book_earns_the_spread_between_the_tails_and_pays_for_what_changes_hands():
    p = _panel()
    days = exp031.test_days(p, CFG)
    assert days[0] == 30 and len(days) == 40
    book = exp031.simulate(p, days, CFG)
    spread = 0.001 * ((27 + 28 + 29) / 3 - (0 + 1 + 2) / 3)                # three names a side out of thirty
    assert book["price"] == pytest.approx(np.full(40, spread / 2))
    assert book["turnover"][0] == pytest.approx(1.0)                       # the book is opened
    assert 0 < book["turnover"][5] < 0.02                                  # then only the drift is traded back
    assert book["turnover"][-1] > 1.0                                      # and it is closed at the end
    assert book["net"] == pytest.approx(book["price"] + book["funding"] - book["turnover"] * CFG["cost"])
    assert exp031.simulate(p, days, CFG, cost=0.0)["net"] == pytest.approx(book["price"])
    assert exp031.information(p, days, CFG) == pytest.approx(np.ones(40))


def test_longs_pay_positive_funding_and_a_gap_day_closes_the_book():
    p = _panel(funding=0.0)
    p["funding"][:, 27:] = 0.0003                                          # only the long tail is charged
    days = exp031.test_days(p, CFG)
    assert exp031.simulate(p, days, CFG)["funding"] == pytest.approx(np.full(40, -0.5 * 0.0003))
    q = _panel()
    q["signal"][39, :] = np.nan                                            # day 40 cannot be ranked
    days = exp031.test_days(q, CFG)
    assert 40 not in days and days[10] == 41
    turn = exp031.simulate(q, days, CFG)["turnover"]
    assert turn[10] > 1.99                                                 # yesterday's book closed, a new one opened


def test_verdict_follows_the_registered_table():
    ok = {"mean": 0.001, "p": 0.01}
    book = {"net": ok, "net_double_cost": ok, "first_half": ok, "second_half": ok, "without_funding": ok}
    base = {"test_days": 500, "ic": {"mean": 0.013, "p": 0.01}, "book": book}
    assert exp031.verdict({"test_days": 499}) == "진행 중"
    assert exp031.verdict(base) == "모의투자 후보"
    assert exp031.verdict({**base, "ic": {"mean": 0.013, "p": 0.05}}) == "예측력 없음"
    assert exp031.verdict({**base, "ic": {"mean": -0.013, "p": 0.01}}) == "예측력 없음"
    for key in book:
        assert exp031.verdict({**base, "book": {**book, key: {"mean": -0.001, "p": 0.01}}}) == "예측력 지지"
    assert exp031.verdict({**base, "book": {**book, "net": {"mean": 0.001, "p": 0.2}}}) == "예측력 지지"


def test_full_evaluation_on_a_signal_that_works_by_construction():
    p = _panel(n_days=80)
    res = exp031.evaluate(p, CFG)
    assert res["test_days"] == 40 and res["ic"]["mean"] == pytest.approx(1.0)
    assert res["book"]["net"]["mean"] > 0 and res["book"]["without_funding"]["mean"] > 0
    assert res["symbols_per_day"] == {"min": 30, "median": 30.0}
    assert "판정" in exp031.render({**res, "generated_at": "x"})
