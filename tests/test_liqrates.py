"""Liquidation base rates: every day an entry at the open, liquidated when a low or a high inside the window reaches the level."""
import io
import zipfile

import numpy as np
import pytest

from argus.data import binance
from argus.experiments import exp030, liqrates

CFG = {**liqrates.CONFIG, "first_day": "2024-01-01", "last_day": "2024-03-31", "first_entry": "2024-02-01"}
DAYS = exp030._days(CFG["first_day"], CFG["last_day"])
FEB1 = DAYS.index("2024-02-01")


def _panel(volumes=(5e9, 2e9, 3e8, 5e7, 5e6, 5e5), symbols=("BTCUSDT", "ETHUSDT", "AAAUSDT", "BBBUSDT", "CCCUSDT", "DDDUSDT")):
    m, n = len(DAYS), len(symbols)
    flat = np.full((m, n), 100.0)
    return {"days": DAYS, "symbols": list(symbols), "open": flat.copy(), "high": flat.copy(), "low": flat.copy(), "close": flat.copy(),
            "volume": np.tile(np.array(volumes, dtype=float), (m, 1))}


def _cell(res, group, side, lev, hold, mmr="0.025"):
    return res["rates"][mmr][group][side][str(lev)][str(hold)]


def test_the_definitions_are_the_registered_ones():
    c = liqrates.CONFIG
    assert c["leverages"] == [1, 3, 5, 10, 20] and c["holds"] == [1, 7, 30] and c["mmr"] == [0.005, 0.025]
    assert c["first_entry"] == "2021-01-01" and c["last_day"] == "2025-12-31" and c["volume_days"] == 30
    assert (c["min_volume"], c["mid_volume"], c["large_volume"]) == (1e6, 1e7, 1e8)
    assert c["shown_mmr"] == {"BTC": 0.005, "ETH": 0.005, "large": 0.025, "mid": 0.025, "small": 0.025} and c["detail_hold"] == 7
    assert c["excluded_bases"] == exp030.CONFIG["excluded_bases"]


def test_groups_come_from_the_thirty_days_before_the_entry_and_never_from_the_day_itself():
    p = _panel()
    g = liqrates.groups(p, CFG)
    assert (g[:30] == -1).all()                                            # thirty bars are needed first
    assert [liqrates.GROUPS[k] if k >= 0 else None for k in g[30]] == ["BTC", "ETH", "large", "mid", "small", None]
    p["volume"][40, 4] = 5e9                                               # one huge day does not move a median
    p["volume"][50:, 4] = 5e7
    g = liqrates.groups(p, CFG)
    assert g[41, 4] == liqrates.GROUPS.index("small")
    assert g[63, 4] == liqrates.GROUPS.index("small") and g[64, 4] == liqrates.GROUPS.index("mid")      # half of the thirty days before day 64 are high: the huge one and fourteen at the new level
    p["volume"][45, 3] = np.nan                                            # a missing bar: no group until thirty bars in a row again
    g = liqrates.groups(p, CFG)
    assert g[45, 3] >= 0 and (g[46:76, 3] == -1).all() and g[76, 3] >= 0
    p["volume"][:, 0] = 5e5                                                # even BTC is not counted below the floor
    assert (liqrates.groups(p, CFG)[:, 0] == -1).all()


def test_entries_are_every_day_from_the_first_entry_whose_window_ends_inside_the_data():
    res = liqrates.compute(_panel(), CFG)
    left = len(DAYS) - FEB1                                                # 60 days from 2024-02-01 to 2024-03-31
    assert _cell(res, "mid", "long", 5, 1)["n"] == left and _cell(res, "mid", "long", 5, 7)["n"] == left - 6
    assert _cell(res, "mid", "short", 5, 30)["n"] == left - 29
    assert _cell(res, "BTC", "long", 5, 7)["n"] == left - 6 and _cell(res, "small", "long", 5, 7)["n"] == left - 6
    assert all(_cell(res, g, s, lev, h)["liq"] == 0 for g in liqrates.GROUPS for s in ("long", "short") for lev in (1, 3, 5, 10, 20) for h in (1, 7, 30))
    assert res["years"] == ["2024"]


@pytest.mark.parametrize("lev, mmr, low, hits", [
    (5, "0.025", 82.5, True), (5, "0.025", 82.51, False),                  # 100 x (1 - 1/5 + 0.025)
    (5, "0.005", 80.5, True), (5, "0.005", 80.51, False),
    (10, "0.025", 92.5, True), (20, "0.025", 97.5, True), (20, "0.005", 95.5, True), (20, "0.005", 95.51, False),
    (3, "0.025", 69.16, True), (3, "0.025", 69.17, False),                 # 100 x (1 - 1/3 + 0.025) = 69.1667
    (1, "0.025", 2.5, True), (1, "0.025", 2.6, False),
])
def test_a_long_is_liquidated_when_a_low_in_the_window_reaches_its_level(lev, mmr, low, hits):
    p, d = _panel(), FEB1 + 10
    p["low"][d, 3] = low
    res = liqrates.compute(p, CFG)
    assert _cell(res, "mid", "long", lev, 1, mmr)["liq"] == (1 if hits else 0)          # only the entry of that day
    assert _cell(res, "mid", "long", lev, 7, mmr)["liq"] == (7 if hits else 0)          # the seven entries whose window holds that day
    assert _cell(res, "mid", "long", lev, 30, mmr)["liq"] == (11 if hits else 0)        # entries start on 02-01: eleven windows reach day 10
    assert _cell(res, "mid", "short", lev, 7, mmr)["liq"] == 0 and _cell(res, "large", "long", lev, 7, mmr)["liq"] == 0


@pytest.mark.parametrize("lev, mmr, high, hits", [
    (5, "0.025", 117.5, True), (5, "0.025", 117.49, False), (10, "0.005", 109.51, True), (10, "0.005", 109.49, False),
    (1, "0.025", 197.5, True), (1, "0.025", 197.4, False), (3, "0.025", 130.84, True), (3, "0.025", 130.83, False),
])
def test_a_short_is_liquidated_when_a_high_in_the_window_reaches_its_level(lev, mmr, high, hits):
    p, d = _panel(), FEB1 + 10
    p["high"][d, 4] = high
    res = liqrates.compute(p, CFG)
    cell = _cell(res, "small", "short", lev, 7, mmr)
    assert cell["liq"] == (7 if hits else 0) and cell["rate"] == pytest.approx((7 if hits else 0) / cell["n"])
    assert _cell(res, "small", "long", lev, 7, mmr)["liq"] == 0


def test_the_level_follows_the_open_of_the_entry_day_and_days_without_a_bar_are_skipped():
    p, d = _panel(), FEB1 + 10
    p["open"][d - 1, 3] = 120.0                           # this entry's 5x long level is 99: the flat lows of 100 do not reach it
    p["low"][d, 3] = 99.0                                 # ... but this low does, for that entry only
    res = liqrates.compute(p, CFG)
    assert _cell(res, "mid", "long", 5, 7)["liq"] == 1 and _cell(res, "mid", "long", 5, 1)["liq"] == 0
    q = _panel()
    for k in ("open", "high", "low", "close"):
        q[k][d, 2] = np.nan                               # no bar: no entry that day, and nothing to check inside other windows
    res = liqrates.compute(q, CFG)
    whole = len(DAYS) - FEB1 - 6
    assert _cell(res, "large", "long", 5, 7)["n"] == whole - 1 and _cell(res, "large", "long", 5, 7)["liq"] == 0


def test_by_year_and_the_share_that_ended_in_favour_cover_the_seven_day_hold():
    p, d = _panel(), FEB1 + 10
    p["low"][d, 3] = 80.0                                 # liquidates the 5x longs of seven entries
    p["close"][d + 1:, 3] = 110.0                         # ... and the price ends higher for the windows that reach past that day
    res = liqrates.compute(p, CFG)
    assert res["by_year"]["0.025"]["mid"]["long"]["5"]["2024"]["rate"] == pytest.approx(7 / (len(DAYS) - FEB1 - 6))
    fav = res["favourable"]["0.025"]["mid"]["long"]["5"]
    assert fav["liq"] == 7 and fav["share"] == pytest.approx(6 / 7)        # the window that ends on that day closes at 100, not above
    assert res["favourable"]["0.025"]["mid"]["short"]["5"] == {"liq": 0, "share": None}
    assert "2024" in res["by_year"]["0.005"]["BTC"]["short"]["20"]


def test_lookup_uses_the_rate_fixed_for_the_group_and_group_of_reads_name_then_turnover():
    p = _panel()
    p["low"][FEB1 + 10, 0] = 96.0                         # BTC 20x: liquidated at 2.5% (97.5), not at 0.5% (95.5)
    res = {"config": CFG, **liqrates.compute(p, CFG)}
    row = liqrates.lookup(res, "BTC", "long", 20)
    assert row["mmr"] == 0.005 and row["holds"]["7"]["liq"] == 0 and res["rates"]["0.025"]["BTC"]["long"]["20"]["7"]["liq"] == 7
    assert liqrates.lookup(res, "small", "short", 5)["mmr"] == 0.025 and liqrates.lookup(res, "small", "short", 7) is None
    assert liqrates.lookup(res, "none", "long", 5) is None
    assert liqrates.group_of("BTCUSDT", None) == "BTC" and liqrates.group_of("ETHUSDT", 1.0) == "ETH"
    assert [liqrates.group_of("XUSDT", v) for v in (None, 9e5, 1e6, 9.9e6, 1e7, 9.9e7, 1e8)] == [None, None, "small", "small", "mid", "mid", "large"]


def _zip(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(path.name[:-4] + ".csv", "open_time,open,high,low,close,volume,close_time,quote_volume\n" + "\n".join(rows))
    path.write_bytes(buf.getvalue())


def _row(day, o, h, l, c, v=5e6):
    ts = int(np.datetime64(day, "ms").astype("int64"))
    return f"{ts},{o},{h},{l},{c},1,{ts + 86_399_999},{v}"


def test_load_reads_the_files_on_disk_without_2026_and_run_and_render_write_the_tables(tmp_path, monkeypatch):
    _zip(binance.um_daily_path(tmp_path, "AAAUSDT", "2024-01"), [_row("2024-01-01", 100, 111, 95, 105), _row("2024-01-02", 105, 120, 101, 110)])
    _zip(binance.um_daily_path(tmp_path, "AAAUSDT", "2026-01"), [_row("2026-01-01", 110, 999, 1, 110)])
    _zip(binance.um_daily_path(tmp_path, "USDCUSDT", "2024-01"), [_row("2024-01-01", 1, 1, 1, 1)])      # excluded: a stable coin
    p = liqrates.load(tmp_path, CFG)
    assert p["symbols"] == ["AAAUSDT"] and p["days"] == DAYS and max(p["days"]) < "2026"
    assert (p["open"][0, 0], p["high"][0, 0], p["low"][0, 0], p["close"][0, 0], p["volume"][0, 0]) == (100.0, 111.0, 95.0, 105.0, 5e6)
    assert p["high"][1, 0] == 120.0 and np.isnan(p["open"][2:, 0]).all()
    q = _panel()
    q["low"][FEB1 + 10, 4] = 80.0
    monkeypatch.setattr(liqrates, "load", lambda data, cfg: q)
    out = tmp_path / "docs" / "LIQUIDATION_RATES.md"
    res = liqrates.main(tmp_path, out)
    assert res["data"]["symbols"] == 6 and out.with_name("liquidation_rates.json").exists()
    text = out.read_text(encoding="utf-8")
    assert "64절" in text and "유지증거금률 0.5%" in text and "유지증거금률 2.5%" in text and "| 소형 (100만~1,000만) | 매수 |" in text
    assert "20배 30일" in text and "| BTC | 매도 | 20배 |" in text and "방향은 맞았는데" in text
    monkeypatch.setattr(liqrates, "load", lambda data, cfg: {**q, "days": q["days"][:-1] + ["2026-01-01"]})
    with pytest.raises(ValueError, match="2026"):
        liqrates.run(tmp_path)
