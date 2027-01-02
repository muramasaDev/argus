from datetime import datetime, timedelta

import pytest
from aiohttp import web

from argus.live import market_api as m


def _row(utc, o, c, vol=1.0):
    return {"candle_date_time_utc": utc, "opening_price": o, "high_price": max(o, c), "low_price": min(o, c),
            "trade_price": c, "candle_acc_trade_volume": vol, "candle_acc_trade_price": vol * c, "timestamp": 0}


def test_candles_come_back_oldest_first_with_bar_open_time_and_no_filled_gaps():
    raw = [_row("2025-01-01T00:30:00", 3, 4), _row("2025-01-01T00:00:00", 1, 2)]     # newest first, 00:15 had no trades
    out = m.normalize_candles(raw)
    assert [c["time"] for c in out] == [1735689600, 1735691400] and len(out) == 2
    assert out[0]["open"] == 1 and out[1]["close"] == 4 and out[1]["value"] == 4.0


def test_fetch_candles_pages_backwards_and_stops_when_history_ends():
    calls = []

    def get(path, params):
        calls.append((path, dict(params)))
        if "to" not in params:
            t0 = datetime(2025, 1, 2, 12, 0)
            return [_row((t0 - timedelta(minutes=i)).isoformat(), 1, 1) for i in range(params["count"])]
        return [_row("2025-01-01T23:59:00", 1, 1)]                                      # only one older candle exists

    out = m.fetch_candles("KRW-BTC", "1", 450, get)
    assert calls[0] == ("candles/minutes/1", {"market": "KRW-BTC", "count": 200})
    assert calls[1][1]["to"].endswith("Z") and calls[1][1]["count"] == 200 and len(calls) == 2
    assert [c["time"] for c in out] == sorted(c["time"] for c in out)


def test_candle_query_is_validated_before_anything_is_fetched():
    assert m.parse_candle_query({"market": "KRW-BTC", "unit": "D", "count": "5"}) == ("KRW-BTC", "D", 5)
    for bad in ({"market": "../etc"}, {"market": "BTC-KRW"}, {"market": "KRW-BTC", "unit": "7"},
                {"market": "KRW-BTC", "count": "0"}, {"market": "KRW-BTC", "count": "601"}, {"market": "KRW-BTC", "count": "x"}):
        with pytest.raises(web.HTTPBadRequest):
            m.parse_candle_query(bad)


def test_perpetual_candles_use_the_same_shape_and_only_where_allowed():
    asked = []

    def get(path, params):
        asked.append((path, params))
        return {"list": [["120000", "2", "4", "1", "3", "10", "30"], ["60000", "1", "2", "1", "2", "5", "8"]]}      # newest first

    md = m.MarketData(get=lambda *a: pytest.fail("the spot source was asked"))
    md.perp_get = get
    rows = md.candles("BTCUSDT", "1", 2)
    assert [r["time"] for r in rows] == [60, 120] and rows[1] == {"time": 120, "open": 2.0, "high": 4.0, "low": 1.0, "close": 3.0, "volume": 10.0, "value": 30.0}
    assert asked == [("kline", {"category": "linear", "symbol": "BTCUSDT", "interval": "1", "limit": 2})]
    for text, kind in (("Bybit kline: params error: Symbol Is Invalid", m.NoContract), ("Bybit kline: Too many visits", RuntimeError)):
        def refuse(path, params, text=text):
            raise RuntimeError(text)

        with pytest.raises(kind):
            m.fetch_perp_candles("XYZUSDT", "1", 2, refuse)
    assert m.parse_candle_query({"market": "BTCUSDT"}, perp=True) == ("BTCUSDT", "1", 300)
    for bad in ("BTCUSDT", "BTC-USDT", "btcusdt"):                     # only the routes that ask for it accept a perpetual
        with pytest.raises(web.HTTPBadRequest):
            m.parse_candle_query({"market": bad})


def test_market_data_caches_candles_briefly_and_keeps_the_last_tickers_on_failure():
    now, n = [0.0], [0]

    def get(path, params):
        n[0] += 1
        if path == "market/all":
            return [{"market": "KRW-BTC", "korean_name": "비트코인", "market_event": {"warning": True}}, {"market": "BTC-ETH"}]
        if path == "ticker":
            return [{"market": "KRW-BTC", "trade_price": 10.0, "signed_change_rate": 0.01, "acc_trade_price_24h": 5.0,
                     "high_price": 11.0, "low_price": 9.0, "prev_closing_price": 9.9}]
        return [_row("2025-01-01T00:00:00", 1, 2)]

    md = m.MarketData(get, clock=lambda: now[0])
    t = md.poll_tickers()
    assert t == [{"market": "KRW-BTC", "name": "비트코인", "warning": True, "price": 10.0, "change": 0.01, "value_24h": 5.0,
                  "high": 11.0, "low": 9.0, "prev_close": 9.9, "young_days": None, "vol_surge": None, "vol_z": None}] and md.error is None
    before = n[0]
    md.candles("KRW-BTC", "1", 10); md.candles("KRW-BTC", "1", 10)
    assert n[0] == before + 1                       # the second call within 2 s is served from the cache
    now[0] = 3.0
    md.candles("KRW-BTC", "1", 10)
    assert n[0] == before + 2


def test_trade_stats_use_realised_pnl_and_leave_undefined_ratios_empty():
    from argus.live.perf import trade_stats

    t = lambda pnl, a, b: {"pnl": pnl, "ret": pnl / 1000, "fees": 1.0, "entry_ts": a, "exit_ts": b}
    s = trade_stats([t(100, 0, 1000), t(-300, 2000, 5000), t(50, 6000, 7000), t(-50, 8000, 9000)], seed=1000)
    assert (s["trades"], s["wins"], s["losses"], s["win_rate"]) == (4, 2, 2, 0.5)
    assert s["total_pnl"] == -200 and s["total_ret"] == -0.2 and s["fees"] == 4.0
    assert s["profit_factor"] == pytest.approx(150 / 350)
    assert s["max_drawdown"] == 300 and s["max_drawdown_pct"] == pytest.approx(300 / 1100)   # peak 1100, trough 800
    assert s["avg_hold_s"] == pytest.approx(1.5)
    only_wins = trade_stats([t(10, 0, 1)], seed=1000)
    assert only_wins["profit_factor"] is None and only_wins["max_drawdown"] == 0
    empty = trade_stats([], seed=1000)
    assert empty["trades"] == 0 and empty["win_rate"] is None and empty["avg_ret"] is None and empty["first_ts"] is None


def test_analysis_runs_on_closed_candles_only_and_rejects_bad_parameters():
    from argus.analysis.indicators import BadInput

    rows = [{"time": i * 60, "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1} for i in range(5)]
    assert [c["time"] for c in m._closed(rows)] == [0, 60, 120, 180]          # the forming candle is dropped
    assert m._params({"market": "KRW-BTC", "n": "14", "k": "2.5"}, ("market",)) == {"n": 14, "k": 2.5}
    with pytest.raises(BadInput):
        m._params({"n": "abc"}, ())


def test_derivatives_parsing_keeps_sides_apart_and_series_oldest_first():
    from argus.live import derivs as d

    msg = {"topic": "allLiquidation.BTCUSDT", "data": [{"T": 5, "s": "BTCUSDT", "S": "Buy", "v": "0.5", "p": "100"},
                                                        {"T": 6, "s": "BTCUSDT", "S": "Sell", "v": "2", "p": "110"}]}
    rows = d.parse_liquidations(msg)
    assert [(r["side"], r["usd"]) for r in rows] == [("long", 50.0), ("short", 220.0)]      # S=Buy: a long was closed out
    assert d.parse_liquidations({"op": "subscribe", "success": True}) == []
    b = d.price_buckets(rows, bins=2)
    assert b["long_usd"] == [50.0, 0.0] and b["short_usd"] == [0.0, 220.0] and b["edges"] == [100.0, 105.0, 110.0]
    assert d.price_buckets([]) == {"edges": [], "long_usd": [], "short_usd": []}
    res = {"list": [{"openInterest": "2", "timestamp": "2000"}, {"openInterest": "1", "timestamp": "1000"}]}
    assert d.parse_series("oi", res) == [[1, 1.0], [2, 2.0]]
    s = d.parse_summary({"list": [{"symbol": "BTCUSDT", "lastPrice": "1", "markPrice": "1", "indexPrice": "", "price24hPcnt": "0.01",
                                   "fundingRate": "0.0001", "nextFundingTime": "9", "openInterest": "3", "openInterestValue": "3", "turnover24h": "4"}]})
    assert s["index"] is None and s["funding_rate"] == 0.0001 and s["next_funding_ms"] == 9


def test_derivatives_requests_are_cached_per_symbol_and_kind():
    from argus.live import derivs as d

    now, calls = [0.0], []

    def get(path, params):
        calls.append(path)
        return {"list": [{"buyRatio": "0.6", "timestamp": "1000"}]}

    x = d.Derivs(get=get, clock=lambda: now[0])
    x.series("BTCUSDT", "ratio"); x.series("BTCUSDT", "ratio"); x.series("ETHUSDT", "ratio")
    assert calls == ["account-ratio", "account-ratio"]
    now[0] = 61.0
    x.series("BTCUSDT", "ratio")
    assert len(calls) == 3


def test_liquidations_are_appended_to_a_file_per_utc_day_and_a_write_error_does_not_raise(tmp_path):
    import json

    from argus.live import derivs as d

    folder = tmp_path / "liq"
    dv = d.Derivs(record_dir=folder)
    late = 1_800_057_599_000                                   # 2027-01-15 23:59:59 UTC
    dv.record([{"type": "connected"}], now_ms=late)
    dv.record([{"symbol": "BTCUSDT", "side": "long", "price": 1.0, "size": 2.0, "ts": late}], now_ms=late)
    dv.record([{"type": "disconnected"}], now_ms=late + 2000)  # two seconds later is the next UTC day
    dv.record([], now_ms=late)
    assert sorted(p.name for p in folder.iterdir()) == ["2027-01-15.jsonl", "2027-01-16.jsonl"]
    rows = [json.loads(x) for x in (folder / "2027-01-15.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [r.get("type") for r in rows] == ["connected", None] and rows[1]["recv_ms"] == late and rows[1]["side"] == "long"
    d.Derivs().record([{"type": "connected"}])                 # no folder given: nothing is written
    blocked = tmp_path / "file"
    blocked.write_text("x")
    bad = d.Derivs(record_dir=blocked / "sub")                 # the folder cannot be created
    bad.record([{"type": "connected"}])
    assert bad.record_error and bad._dir is None


def _double_bottom_candles(tail=(94, 98, 101, 103, 102, 103)):
    """Closed 60-minute candles that fall from 110 to 90 twice around a 100 peak; the default tail then closes above 100."""
    path = [100, 105, 110, 104, 97, 90, 95, 100, 95, 90, *tail]
    return [{"time": 3600 * i, "open": c, "high": c + 0.2, "low": c - 0.2, "close": c, "volume": 1.0, "value": c} for i, c in enumerate(path)]


def test_a_pattern_says_which_level_was_touched_first():
    bar = lambda lo, hi: {"low": lo, "high": hi}  # noqa: E731
    f = m.level_reached
    assert f([bar(99, 104), bar(98, 106)], "bullish", 105, 95) == "target" and f([bar(94, 101), bar(98, 106)], "bullish", 105, 95) == "stop"
    assert f([bar(94, 106)], "bullish", 105, 95) == "stop"                                 # both in one bar
    assert f([bar(94, 101)], "bearish", 95, 105) == "target" and f([bar(99, 105)], "bearish", 95, 105) == "stop"
    assert f([bar(99, 101)], "bullish", 105, None) is None and f([bar(1, 999)], "neutral", 105, 95) is None and f([], "bullish", 1, 2) is None


def test_the_map_keeps_the_trades_of_its_half_hour():
    from collections import deque

    from argus.live import depth_api

    hist = deque(maxlen=depth_api.KEEP_TRADES)
    for ts in (0, 1_000, 1_800_000, 1_800_500):
        depth_api.keep_trade(hist, {"ts": ts})
    assert [t["ts"] for t in hist] == [1_000, 1_800_000, 1_800_500]


def test_pattern_watch_lists_standing_recent_patterns_and_skips_failed_markets():
    from argus.live import market_api as m

    rows = _double_bottom_candles()
    found = m.recent_patterns(rows, 0.02)
    db = [x for x in found if x["name"] == "double_bottom"]
    assert db and db[0]["status"] == "breakout" and db[0]["direction"] == "bullish"
    assert db[0]["bars_ago"] == len(rows) - 1 - db[0]["event_time"] // 3600 and db[0]["target"] > 100 > db[0]["stop"]
    assert not [x for x in m.recent_patterns(rows, 0.02, recent=0) if x["name"] == "double_bottom"]      # too old for the window
    waiting = [x for x in m.recent_patterns(_double_bottom_candles((94, 96)), 0.02) if x["name"] == "double_bottom"]
    assert waiting and waiting[0]["status"] == "confirmed"                                                # no close above the neckline yet
    assert not [x for x in m.recent_patterns(_double_bottom_candles((94, 85)), 0.02) if x["name"] == "double_bottom"]   # closed below both lows: invalidated

    class MD:
        tickers = [{"market": "KRW-A", "name": "가", "value_24h": 5.0}, {"market": "KRW-B", "name": "나", "value_24h": 9.0},
                   {"market": "KRW-C", "name": "다", "value_24h": 1.0}]
        asked = []
        outcomes = None

        def candles(self, market, unit, count):
            self.asked.append((market, unit, count))
            if market == "KRW-B":
                raise OSError("down")
            return rows + [{**rows[-1], "time": 3600 * len(rows)}]      # the forming candle, which the scan drops

    out = m.scan(MD(), "60", 2, 0.02)
    assert [a[0] for a in MD.asked] == ["KRW-B", "KRW-A"] and MD.asked[0][1:] == ("60", m.SCAN_BARS)      # top 2 by traded value only
    assert out["failed"] == ["KRW-B"] and out["scanned"] == 1
    assert {r["market"] for r in out["rows"]} == {"KRW-A"} and out["rows"][0]["last_close"] == 103
    assert all(r["past"] is None for r in out["rows"])                                                    # no result file loaded

    from argus.analysis import outcomes
    from pathlib import Path

    MD.outcomes = outcomes.load(Path("docs/experiments/EXP-015/results.json"))
    past = {r["name"]: r["past"] for r in m.scan(MD(), "60", 2, 0.02)["rows"]}
    assert past["double_bottom"]["cell"] == "D" and past["double_bottom"]["timeframe"] == "60m" and past["double_bottom"]["trades"] == 2446
    for unit, threshold in (("240", 0.02), ("60", 0.03)):                                                 # not measured on 4-hour bars, nor at another swing threshold
        other = m.scan(MD(), unit, 2, threshold)["rows"]
        assert [r["name"] for r in other] == ["double_bottom"] and other[0]["past"] is None
    assert past["double_bottom"] is not None and m.scan(MD(), "60", 2, 0.02)["rows"][0]["breakout_direction"] is None


def test_pattern_watch_query_is_validated():
    from aiohttp import web

    from argus.live import market_api as m

    assert m.parse_scan_query({}) == ("60", 20, 0.02)
    assert m.parse_scan_query({"unit": "D", "top": "30", "threshold": "0.03"}) == ("D", 30, 0.03)
    for bad in ({"unit": "1"}, {"top": "31"}, {"top": "x"}, {"threshold": "0.2"}):
        with pytest.raises(web.HTTPBadRequest):
            m.parse_scan_query(bad)


def test_depth_history_keeps_one_book_a_second_and_serves_only_newer_rows():
    from collections import deque

    from aiohttp import web

    from argus.live import depth_api as d

    hist = deque(maxlen=3)
    a1, b1 = [(101.0, 2.0), (102.0, 1.0)], [(100.0, 3.0), (99.0, 4.0)]
    assert d.sample(hist, 5_000, a1, b1) and not d.sample(hist, 5_900, [(1.0, 1.0)], [(1.0, 1.0)])   # same second: the first book stays
    assert not d.sample(hist, 4_000, a1, b1)                                                           # an older message is not inserted
    for sec in (6, 8, 9):                                                                              # second 7 had no message: no row is made for it
        d.sample(hist, sec * 1000 + 10, a1, b1)
    assert [r[0] for r in hist] == [6, 8, 9]                                                           # the oldest fell off the 3-row ring
    rows = d.rows_since(hist, 6, 10)
    assert [r[0] for r in rows] == [8, 9] and rows[0][1:] == [[101.0, 102.0], [2.0, 1.0], [100.0, 99.0], [3.0, 4.0]]
    assert [r[0] for r in d.rows_since(hist, 0, 1)] == [9]
    w = d.walls(a1, b1, n=2)
    assert [(x["side"], x["price"]) for x in w] == [("bid", 99.0), ("bid", 100.0)] and w[0]["krw"] == 396.0
    assert w[0]["gap"] == pytest.approx(99.0 / 100.5 - 1) and d.walls([], b1) == []
    assert d.parse_query({"market": "KRW-BTC"}) == ("KRW-BTC", 0, 900)
    for bad in ({}, {"market": "BTC"}, {"market": "KRW-BTC", "since": "x"}, {"market": "KRW-BTC", "limit": "0"}, {"market": "KRW-BTC", "limit": "99999"}):
        with pytest.raises(web.HTTPBadRequest):
            d.parse_query(bad)


def test_listing_age_marks_young_markets_and_rechecks_only_those():
    from argus.live import market_api as m

    now = [0.0]
    asked = []

    def get(path, params):
        if path == "market/all":
            return [{"market": "KRW-NEW", "korean_name": "새"}, {"market": "KRW-OLD", "korean_name": "옛"}, {"market": "BTC-X", "korean_name": "x"}]
        asked.append((path, params["market"], params["count"]))
        return [{}] * (21 if params["market"] == "KRW-NEW" else m.YOUNG_DAYS + 1)

    md = m.MarketData(get=get, clock=lambda: now[0])
    md.listing()
    assert md.young_days("KRW-NEW") is None and md.next_listing_check() == "KRW-NEW"          # nothing is known yet
    assert md.check_listing_age("KRW-NEW") == 21 and md.young_days("KRW-NEW") == 20
    assert md.next_listing_check() == "KRW-OLD"
    md.check_listing_age("KRW-OLD")
    assert md.young_days("KRW-OLD") is None and md.next_listing_check() is None
    assert asked == [("candles/days", "KRW-NEW", 181), ("candles/days", "KRW-OLD", 181)]
    now[0] = m.LISTING_RECHECK_S + 1
    assert md.next_listing_check() == "KRW-NEW"                                                # the young one is asked again; the old one never


def test_tether_gap_compares_upbit_with_the_index_price_in_won():
    from argus.live import derivs

    tickers = [{"market": "KRW-BTC", "price": 101_000_000.0}, {"market": "KRW-USDT", "price": 1_400.0}]
    g = derivs.tether_gap("BTCUSDT", {"index": 70_000.0, "last": 1.0}, tickers)
    assert g == {"krw": 101_000_000.0, "usdt_krw": 1_400.0, "gap": pytest.approx(101e6 / (70_000 * 1_400) - 1)}
    assert derivs.tether_gap("BTCUSDT", {"index": None, "last": 70_000.0}, tickers)["gap"] == pytest.approx(101e6 / 98e6 - 1)   # no index: last price
    assert derivs.tether_gap("XYZUSDT", {"index": 1.0}, tickers) is None            # Upbit does not list it
    assert derivs.tether_gap("BTCUSDT", {"index": 70_000.0}, tickers[:1]) is None   # no tether price


def test_estimated_liquidation_map_places_levels_and_drops_swept_ones():
    from argus.live import derivs

    H = 3600
    # hour 0 adds 100 contracts at 100; hour 1 removes some; hour 2 adds 50 at 110
    oi = [[0, 1000.0], [H, 1100.0], [2 * H, 1050.0], [3 * H, 1100.0]]
    bars = [[0, 100, 100, 100, 100], [H, 100, 104, 96, 100], [2 * H, 110, 110, 110, 110], [3 * H, 110, 112, 108, 110]]
    m = derivs.estimate_liq_map(oi, bars, last=110.0, leverages=(10, 25), bins=20, span=0.2)
    assert m["edges"][0] == pytest.approx(88.0) and m["edges"][-1] == pytest.approx(132.0) and len(m["long_usd"]) == 20
    at = lambda price: int((price - 88.0) / (44.0 / 20))
    # hour 0: 100 contracts x 100 = 10,000 usd, half long, two tiers -> 2,500 each
    assert m["long_usd"][at(90.0)] == pytest.approx(2500.0)             # 10x long from 100 liquidates at 90: not reached
    assert m["long_usd"][at(96.0)] == 0.0                               # 25x long at 96 was swept by the low of hour 1
    assert m["short_usd"][at(104.0)] == 0.0                             # 25x short at 104 was swept by the high of hour 1
    assert m["short_usd"][at(110.0)] == 0.0                             # 10x short at 110 was reached in hour 2
    # hour 2: 50 contracts x 110 = 5,500 usd -> 1,375 each; 25x short at 114.4 and 10x short at 121 survive
    assert m["short_usd"][at(114.4)] == pytest.approx(1375.0) and sum(m["short_usd"]) == pytest.approx(2 * 1375.0)   # 121.0 sits on a bin edge
    assert m["long_usd"][at(105.6)] == pytest.approx(1375.0) and m["long_usd"][at(99.0)] == pytest.approx(1375.0)
    assert sum(m["long_usd"]) + sum(m["short_usd"]) == pytest.approx(2500.0 + 4 * 1375.0)      # the hour that lost open interest adds nothing
    assert derivs.parse_bars({"list": [["7200000", "3", "4", "2", "3.5", "0", "0"], ["3600000", "1", "2", "0.5", "1.5", "0", "0"]]}) == \
        [[3600, 1.0, 2.0, 0.5, 1.5], [7200, 3.0, 4.0, 2.0, 3.5]]


def _daily(today, days=63, volume=5e6, price=1000.0, spike=None):
    """Exchange daily rows, newest first, ending at `today`; `spike` multiplies yesterday's volume."""
    from datetime import date, timedelta

    last = date.fromisoformat(today)
    rows = []
    for k in range(days):
        v = volume + (k % 2) * 1e4                                      # a sawtooth, so every market has a deviation
        if k == 1 and spike:
            v = volume * spike
        rows.append({"candle_date_time_utc": (last - timedelta(days=k)).isoformat() + "T00:00:00", "opening_price": price,
                     "trade_price": price, "candle_acc_trade_volume": v})
    return rows


def test_surge_table_marks_the_top_fifth_by_yesterdays_volume_and_leaves_out_what_the_experiment_leaves_out():
    from argus.experiments import exp051
    from argus.live import surge

    today = "2030-03-10"
    candles = {f"KRW-M{j:02d}": _daily(today, spike=3 if j < 6 else None) for j in range(30)}
    candles["KRW-NEW"] = _daily(today, days=40)                         # listed 39 days ago
    candles["KRW-THIN"] = _daily(today, volume=5e5)                     # 5e8 KRW a day
    candles["KRW-GAP"] = [r for k, r in enumerate(_daily(today)) if k != 10]
    t = surge.table(candles, today)
    assert t["day"] == today and t["names"] == 30 and t["top"] == [f"KRW-M{j:02d}" for j in range(6)]
    assert not {"KRW-NEW", "KRW-THIN", "KRW-GAP"} & set(t["z"]) and t["z"]["KRW-M00"] > 100 > t["z"]["KRW-M29"]
    p = surge.panel(candles, today)                                     # the same numbers as the experiment's own functions
    members, sig = exp051.signal(p, surge.DAYS - 1, exp051.universe(p, surge.DAYS - 1))
    assert len(members) == 30 and t["z"]["KRW-M07"] == round(float(sig[7]), 2)
    candles["KRW-M00"][0]["candle_acc_trade_volume"] = 9e12             # today's unfinished candle is not read
    assert surge.table(candles, today)["z"] == t["z"]
    few = {k: v for k, v in list(candles.items())[:19]}
    assert surge.table(few, today)["top"] == [] and surge.table(few, today)["names"] == 19


def test_market_data_builds_the_volume_marks_once_a_day_and_drops_them_when_the_day_turns():
    from datetime import datetime, timezone

    day = [datetime(2030, 3, 10, 0, 5, tzinfo=timezone.utc)]
    asked = []

    def get(path, params):
        if path == "market/all":
            return [{"market": f"KRW-M{j:02d}", "korean_name": "가"} for j in range(30)]
        if path == "ticker":
            return [{"market": mk, "trade_price": 1.0, "signed_change_rate": 0.0, "acc_trade_price_24h": 1.0, "high_price": 1.0,
                     "low_price": 1.0, "prev_closing_price": 1.0} for mk in params["markets"].split(",")]
        asked.append((path, params["market"], params["count"]))
        if params["market"] == "KRW-M29":
            raise OSError("no answer")
        return _daily("2030-03-10", spike=3 if params["market"] < "KRW-M06" else None)

    md = m.MarketData(get, clock=lambda: 0.0, now=lambda: day[0])
    assert md.volume_mark("KRW-M00") == {"vol_surge": None, "vol_z": None}          # nothing built yet
    t = md.build_surge(pause=lambda s: None)
    assert len(asked) == 31 and asked[0] == ("candles/days", "KRW-M00", 63) and asked[30][1] == "KRW-M29"      # the one that failed is asked once more
    # floor(29 / 5) = 5 of the six equal spikes: a tie keeps market order, as in the experiment; the market that failed has no mark
    assert t["names"] == 29 and t["top"] == [f"KRW-M{j:02d}" for j in range(1, 6)]
    rows = {r["market"]: r for r in md.poll_tickers()}
    assert rows["KRW-M01"]["vol_surge"] is True and rows["KRW-M10"]["vol_surge"] is False and rows["KRW-M29"]["vol_surge"] is None
    assert rows["KRW-M00"]["vol_surge"] is False and rows["KRW-M00"]["vol_z"] == rows["KRW-M01"]["vol_z"] > rows["KRW-M10"]["vol_z"]
    day[0] = datetime(2030, 3, 11, 0, 0, 30, tzinfo=timezone.utc)                    # the next day: yesterday's marks are not shown
    assert md.volume_mark("KRW-M01") == {"vol_surge": None, "vol_z": None}

    turns = iter([datetime(2030, 3, 10, 23, 59, 59, tzinfo=timezone.utc)] * 2 + [datetime(2030, 3, 11, 0, 0, 1, tzinfo=timezone.utc)] * 99)
    md2 = m.MarketData(get, clock=lambda: 0.0, now=lambda: next(turns))
    assert md2.build_surge(pause=lambda s: None) is None and md2.surge is None       # the day turned during the pass

    def outage(path, params):
        if path == "candles/days" and params["market"] >= "KRW-M10":
            raise OSError("HTTP 503")
        return get(path, params)

    md3 = m.MarketData(outage, clock=lambda: 0.0, now=lambda: datetime(2030, 3, 10, 0, 5, tzinfo=timezone.utc))
    assert md3.build_surge(pause=lambda s: None) is None and md3.surge is None       # a table with holes is not the day's table: the next round tries again


def _quarter(now_s, back, o=100.0, c=100.0, value=10.0):
    t = (now_s // 900 - back) * 900
    return {"time": t, "open": o, "high": max(o, c), "low": min(o, c), "close": c, "volume": 1.0, "value": value}


def test_lift_mark_reads_the_bar_that_closed_last_by_the_experiments_definition():
    from argus.experiments import exp056
    from argus.live import lift

    now = 1_900_000_000 + 400                                          # 400 s into a quarter hour
    rows = [_quarter(now, k) for k in range(150, 1, -1)] + [_quarter(now, 1, c=101.0, value=30.0), _quarter(now, 0, c=120.0, value=9e9)]
    m = lift.mark(rows, now)
    assert m == {"time": (now // 900 - 1) * 900, "ratio": 3.0, "ret": pytest.approx(0.01), "lift": True}      # the forming bar is not read
    rows[-2] = _quarter(now, 1, c=99.0, value=30.0)
    assert lift.mark(rows, now)["lift"] is False and lift.mark(rows, now)["ratio"] == 3.0                    # a lift on a falling bar is not the precursor
    rows[-2] = _quarter(now, 1, c=101.0, value=30.0)
    rows[60] = _quarter(now, 150 - 60, c=106.0)                         # a surge bar within the day before
    assert lift.mark(rows, now)["lift"] is False
    assert lift.mark(rows[:-2] + rows[-1:], now) == {"time": (now // 900 - 1) * 900, "ratio": None, "ret": None, "lift": False}      # no trade in that slot
    assert lift.mark([], now)["ratio"] is None and exp056.CONFIG["min_value_ratio"] == 2.4


def test_market_data_asks_for_the_lift_once_per_bar_and_market():
    from datetime import datetime, timezone

    clock = [datetime(2030, 3, 10, 0, 20, tzinfo=timezone.utc)]
    asked = []

    def get(path, params):
        asked.append((path, params["market"]))
        now_s = int(clock[0].timestamp())
        return [{"candle_date_time_utc": datetime.fromtimestamp((now_s // 900 - k) * 900, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"), "opening_price": 100.0,
                 "high_price": 101.0, "low_price": 100.0, "trade_price": 101.0 if k == 1 else 100.0, "candle_acc_trade_volume": 1.0,
                 "candle_acc_trade_price": 50.0 if k == 1 else 10.0} for k in range(150)]

    md = m.MarketData(get=get, now=lambda: clock[0])
    a = md.lift("KRW-AAA")
    assert a["lift"] is True and a["ratio"] == 5.0 and a["in_universe"] is None and a["market"] == "KRW-AAA"
    md.lift("KRW-AAA")
    assert asked == [("candles/minutes/15", "KRW-AAA")]
    md.surge = {"day": "2030-03-10", "z": {"KRW-AAA": 0.1}, "top": []}
    assert md.lift("KRW-AAA")["in_universe"] is True and md.lift("KRW-BBB")["in_universe"] is False
    clock[0] = datetime(2030, 3, 10, 0, 31, tzinfo=timezone.utc)        # the next quarter hour: asked again, the old slot dropped
    md.lift("KRW-AAA")
    assert len(asked) == 3 and all(k[1] == int(clock[0].timestamp()) // 900 for k in md._lift)



def _ticker(symbol, turnover, **more):
    return {"symbol": symbol, "lastPrice": "2", "price24hPcnt": "0.01", "fundingRate": "0.0001", "openInterestValue": "5", "turnover24h": str(turnover), **more}


def test_contract_list_holds_perpetuals_only_largest_first():
    from argus.live import derivs

    rows = derivs.parse_contracts({"list": [_ticker("HUSDT", 1), _ticker("BTCUSDT-26MAR27", 99), _ticker("BTCPERP", 99), _ticker("OLDUSDT", 99, deliveryTime="1800000000000"),
                                            _ticker("1000PEPEUSDT", 7, deliveryTime="0")]})
    assert [r["symbol"] for r in rows] == ["1000PEPEUSDT", "HUSDT"]
    assert rows[0] == {"symbol": "1000PEPEUSDT", "last": 2.0, "change_24h": 0.01, "funding_rate": 0.0001, "open_interest_usd": 5.0, "turnover_24h_usd": 7.0}


def test_the_altcoin_liquidation_stream_leaves_the_registered_one_alone(tmp_path):
    from argus.live import derivs

    names = [*derivs.SYMBOLS, *(f"C{i}USDT" for i in range(300))]
    main = derivs.Derivs(get=lambda path, params: {"list": [_ticker(s, 1000 - i) for i, s in enumerate(names)]}, record_dir=tmp_path / "liquidations")
    wide = derivs.wide_stream(main, tmp_path / "liquidations-alts")
    picked = wide._pick()
    assert len(picked) == derivs.WIDE and picked[0] == "C0USDT" and not set(picked) & set(derivs.SYMBOLS)
    assert main.symbols == derivs.SYMBOLS and main._pick is None
    wide.record([{"type": "connected"}], now_ms=1_800_000_000_000)
    assert not (tmp_path / "liquidations").exists() and len(list((tmp_path / "liquidations-alts").iterdir())) == 1


def test_tether_gap_counts_the_coins_in_a_by_the_thousand_contract():
    from argus.live import derivs

    t = [{"market": "KRW-PEPE", "price": 0.03}, {"market": "KRW-SHIB", "price": 0.03}, {"market": "KRW-USDT", "price": 1500.0}]
    for symbol in ("1000PEPEUSDT", "SHIB1000USDT"):
        assert derivs.tether_gap(symbol, {"index": 0.02}, t)["gap"] == pytest.approx(0.0)
    assert derivs.upbit_unit("1000PEPEUSDT", {"KRW-1000PEPE"}) == ("KRW-1000PEPE", 1)      # a coin really listed under that name
    assert derivs.upbit_unit("1INCHUSDT", {"KRW-1INCH"}) == ("KRW-1INCH", 1)


def test_an_unknown_contract_is_404_and_a_failed_request_502():
    from argus.live import derivs

    assert derivs._failed("XUSDT", RuntimeError("Bybit tickers: params error: symbol invalid")).status == 404
    assert derivs._failed("XUSDT", RuntimeError("Bybit tickers: too many visits")).status == derivs._failed("XUSDT", OSError("x")).status == 502


def test_each_market_is_shown_beside_its_own_past_outcome():
    import asyncio
    import json
    from types import SimpleNamespace

    from argus.live import market_api as m

    rows = _double_bottom_candles()
    md = m.MarketData(get=lambda *a: [], clock=lambda: 0.0)
    md.candles = lambda market, unit, count: rows
    md.outcomes = {"thresholds": {"60m": 0.02}, "cells": {}, "from": "x", "before": "y"}
    md.perp_outcomes = {**md.outcomes, "exp": "EXP-059"}
    seen = []
    from argus.analysis import outcomes
    real = outcomes.lookup
    outcomes.lookup = lambda table, *a: seen.append(table) or real(None, *a)
    try:
        for market in ("KRW-BTC", "BTCUSDT"):
            q = {"market": market, "unit": "60", "count": "100", "kinds": "classical", "threshold": "0.02"}
            body = json.loads(asyncio.run(m.patterns_handler(SimpleNamespace(query=q, app={"market_data": md}))).body)
            assert body["patterns"] and body["market"] == market
    finally:
        outcomes.lookup = real
    assert seen[0] is md.outcomes and seen[-1] is md.perp_outcomes


def test_the_chart_list_marks_a_pattern_whose_target_was_touched_as_over():
    import asyncio
    import json
    from types import SimpleNamespace

    from argus.live import market_api as m

    rows = _double_bottom_candles()
    md = m.MarketData(get=lambda *a: [], clock=lambda: 0.0)
    step = rows[1]["time"] - rows[0]["time"]

    def reached(high):
        last = rows[-1]
        md.candles = lambda *a: rows + [{**last, "time": last["time"] + step * (i + 1), "high": max(high, last["high"])} for i in range(3)]
        q = {"market": "KRW-BTC", "unit": "60", "count": "100", "kinds": "classical", "threshold": "0.02"}
        body = json.loads(asyncio.run(m.patterns_handler(SimpleNamespace(query=q, app={"market_data": md}))).body)
        return [(x["convention"]["target"], x["reached"]) for x in body["patterns"] if x["direction"] == "bullish" and x["convention"].get("target")]
    before = reached(0)
    assert before and before[0][1] is None
    assert reached(before[0][0] * 1.001)[0][1] == "target"
