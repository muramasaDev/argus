"""EXP-044: Bybit history into a panel, the midnight settlement of a rebalancing Monday, and the fetch that never asks for 2026."""
import csv
import json

import numpy as np
import pytest

from argus.data import bybit
from argus.experiments import exp030, exp041, exp042, exp044

D = 86_400_000
CFG = {**exp044.CONFIG, "first_day": "2024-01-01", "last_day": "2024-12-31", "min_listed_days": 30,
       "segments": {"oos": ["2024-01-01", "2024-07-18"], "first": ["2024-01-01", "2024-04-09"], "second": ["2024-04-10", "2024-07-18"]}}
MON = 35      # 2024-02-05, the first Monday whose Sunday is thirty days after the first bar


def _panel(n_sym=60, n_days=200):
    """Flat prices; symbol j pays (j - 20) hundredths of a percent a day, a third of it at midnight."""
    days = exp030._days(CFG["first_day"], CFG["last_day"])[:n_days]
    c = np.full((n_days, n_sym), 100.0)
    f = np.tile(0.0001 * (np.arange(n_sym) - 20), (n_days, 1))
    return {"days": days, "symbols": [f"S{j:02d}USDT" for j in range(n_sym)], "open": c.copy(), "close": c.copy(),
            "volume": np.full((n_days, n_sym), 5e6), "funding": f, "funding_midnight": f / 3, "first": np.zeros(n_sym, dtype=int)}


def test_the_config_is_the_equal_weight_rule_plus_the_midnight_line():
    same = {k: v for k, v in exp044.CONFIG.items() if k not in ("id", "midnight_to_holder", "fetch_first", "fetch_last", "latest_launch", "trials")}
    assert same == {k: v for k, v in exp042.CONFIG.items() if k != "id"}
    assert exp044.CONFIG["midnight_to_holder"] is True and exp044.CONFIG["fetch_last"] == "2025-12-31" and exp044.CONFIG["trials"] == 43


def test_the_first_book_does_not_receive_the_midnight_settlement_of_its_first_monday():
    p = _panel()
    old = exp041.simulate(p, {k: v for k, v in CFG.items() if k != "midnight_to_holder"}, cost=0.0)
    new = exp041.simulate(p, CFG, cost=0.0)
    assert np.allclose(old["funding"][:MON], 0) and np.allclose(new["funding"][:MON], 0)
    assert new["funding"][MON] == pytest.approx(old["funding"][MON] * 2 / 3)          # nothing was held at 00:00: a third of the day is lost
    assert new["funding"][MON + 1] == pytest.approx(old["funding"][MON + 1], rel=1e-3)


def test_on_a_later_monday_the_midnight_settlement_goes_to_what_was_held_before():
    p = _panel()
    p["funding"][MON:, 0] = p["funding_midnight"][MON:, 0] = 0.0                       # a week of no funding: S00 leaves the long leg on the second Monday
    p["funding"][MON + 7, 0], p["funding_midnight"][MON + 7, 0] = -0.003, -0.003      # all of its Monday funding settles at midnight
    old = exp041.simulate(p, {k: v for k, v in CFG.items() if k != "midnight_to_holder"}, cost=0.0)
    new = exp041.simulate(p, CFG, cost=0.0)
    second = lambda run: next(w for w in run["weeks"] if w["day"] == p["days"][MON + 7])      # noqa: E731
    assert second(old)["left"] == second(new)["left"] == 1
    gain = new["funding"][MON + 7] - old["funding"][MON + 7]
    held = 1 / 12                                                                    # S00 was a twelfth of the book
    assert 0.003 * held * 0.7 < gain < 0.003 * held                                  # the leaver's midnight settlement, less the third its successor no longer gets
    without = exp041.simulate(_panel(), CFG, cost=0.0)["funding"][MON + 7]           # no change of names: stayers get the whole day either way,
    plain = exp041.simulate(_panel(), {k: v for k, v in CFG.items() if k != "midnight_to_holder"}, cost=0.0)["funding"][MON + 7]
    assert without == pytest.approx(plain, rel=1e-2) and without < plain             # the midnight third on the size held before the weekly reset


def test_a_panel_without_the_midnight_array_or_a_config_without_the_flag_is_the_registered_book():
    p = _panel()
    plain = {k: v for k, v in p.items() if k != "funding_midnight"}
    a = exp041.simulate(plain, CFG)["net"]
    b = exp041.simulate(p, {k: v for k, v in CFG.items() if k != "midnight_to_holder"})["net"]
    assert np.array_equal(a, b)


def _write(root, symbol, bars, rates):
    for kind, head, rows in (("daily", ("day", "open", "close", "turnover"), bars), ("funding", ("ts", "rate"), rates)):
        path = bybit.perp_path(root, kind, symbol)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(head)
            w.writerows(rows)


def test_files_become_a_panel_with_gaps_left_as_gaps_and_the_midnight_part_apart(tmp_path):
    t0 = bybit._ms("2024-01-02")
    _write(tmp_path, "AAAUSDT", [("2024-01-02", 10, 11, 2e6), ("2024-01-04", 12, 13, 3e6)],
           [(t0, 0.0001), (t0 + 8 * 3_600_000, 0.0002), (t0 + 16 * 3_600_000, 0.0003), (t0 + 2 * D + 1500, -0.0005)])
    _write(tmp_path, "USDCUSDT", [("2024-01-02", 1, 1, 9e9)], [(t0, 0.0)])            # a stablecoin is not in the universe
    p = exp044.load(tmp_path, CFG)
    assert p["symbols"] == ["AAAUSDT"]
    i = p["days"].index("2024-01-02")
    assert (p["open"][i, 0], p["close"][i, 0], p["volume"][i, 0]) == (10, 11, 2e6) and p["first"][0] == i
    assert np.isnan(p["close"][i + 1, 0]) and np.isnan(p["funding"][i + 1, 0])       # no bar and no settlement: not filled
    assert p["funding"][i, 0] == pytest.approx(0.0006) and p["funding_midnight"][i, 0] == pytest.approx(0.0001)
    assert p["funding"][i + 2, 0] == pytest.approx(-0.0005) and p["funding_midnight"][i + 2, 0] == pytest.approx(-0.0005)


def test_a_row_from_2026_on_disk_is_refused(tmp_path):
    _write(tmp_path, "AAAUSDT", [("2025-12-31", 1, 1, 1), ("2026-01-01", 1, 1, 1)], [(bybit._ms("2025-12-31"), 0.0)])
    with pytest.raises(ValueError, match="2026"):
        exp044.read_symbol(tmp_path, "AAAUSDT")
    _write(tmp_path, "BBBUSDT", [("2025-12-31", 1, 1, 1)], [(bybit._ms("2026-01-01"), 0.0)])
    with pytest.raises(ValueError, match="2026"):
        exp044.read_symbol(tmp_path, "BBBUSDT")


def test_history_is_paged_newest_first_and_never_asked_or_kept_past_2025(monkeypatch):
    first, last = bybit._ms("2020-01-01"), bybit._ms("2025-12-31")
    bar_days = list(range(first, last + D + 3 * D, D))                                # the fake exchange also holds three days of 2026
    settle = list(range(first, last + D + 3 * D, 8 * 3_600_000))
    asked = []

    def fake(url, *a, **k):
        q = dict(x.split("=") for x in url.split("?")[1].split("&"))
        asked.append(q)
        if "/kline" in url:
            rows = [t for t in bar_days if int(q["start"]) <= t <= int(q["end"])][::-1][:1000]
            return json.dumps({"result": {"list": [[str(t), "1", "2", "0.5", "1.5", "10", "100"] for t in rows]}}).encode()
        rows = [t for t in settle if int(q["startTime"]) <= t <= int(q["endTime"])][::-1][:200]
        return json.dumps({"result": {"list": [{"fundingRateTimestamp": str(t), "fundingRate": "0.0001"} for t in rows]}}).encode()

    monkeypatch.setattr(bybit, "_read", fake)
    bars = bybit.daily_bars("XUSDT", "2020-01-01")
    assert len(bars) == 2192 and min(bars) == "2020-01-01" and max(bars) == "2025-12-31" and bars["2025-12-31"] == (1.0, 1.5, 100.0)
    rates = bybit.funding_history("XUSDT", "2020-01-01")
    assert len(rates) == 2192 * 3 and rates[0][0] == first and rates[-1][0] == last + 16 * 3_600_000
    assert all(int(q.get("end", q.get("endTime"))) < bybit._ms("2026-01-01") for q in asked)
    with pytest.raises(ValueError, match="2026"):
        bybit.daily_bars("XUSDT", "2020-01-01", "2026-01-01")
    with pytest.raises(ValueError, match="2026"):
        bybit.funding_history("XUSDT", "2020-01-01", "2026-01-02")


def test_fetch_keeps_the_universe_writes_one_file_each_and_skips_what_is_on_disk(tmp_path, monkeypatch):
    late = bybit._ms("2025-08-01")
    monkeypatch.setattr(bybit, "perpetuals", lambda: [{"symbol": "AAAUSDT", "status": "Closed", "launch": 1}, {"symbol": "USDCUSDT", "status": "Trading", "launch": 1},
                                                      {"symbol": "NEWUSDT", "status": "Trading", "launch": late}, {"symbol": "BBBUSDT", "status": "Trading", "launch": 1}])
    calls = []
    monkeypatch.setattr(bybit, "daily_bars", lambda s, a, b: calls.append(s) or {"2025-01-01": (1.0, 2.0, 3.0)})
    monkeypatch.setattr(bybit, "funding_history", lambda s, a, b: [(bybit._ms("2025-01-01"), 0.0001)])
    out = exp044.fetch(tmp_path, pause=0, log=lambda *_: None)
    assert out == {"symbols": 2, "fetched": 2, "failed": 0} and calls == ["AAAUSDT", "BBBUSDT"]
    assert exp044.read_symbol(tmp_path, "AAAUSDT") == ({"2025-01-01": (1.0, 2.0, 3.0)}, [(bybit._ms("2025-01-01"), 0.0001)])
    assert exp044.fetch(tmp_path, pause=0, log=lambda *_: None)["fetched"] == 0 and len(calls) == 2
