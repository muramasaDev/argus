"""The paper account for perpetuals that takes typed orders: fills, isolated margin, funding and liquidation against a fake exchange."""
import asyncio
import json
import threading
from types import SimpleNamespace

import pytest
from aiohttp import web

from argus.live import carry, perp

M, H = perp.MINUTE_MS, perp.HOUR_MS
DAY = carry._ms("2027-02-01")
T0 = DAY + 10 * M + 30_000            # half a minute into 00:10 UTC
FEE, MMR = perp.CONFIG["fee"], 0.005


class Exchange:
    """Three contracts. The book holds one level on each side, half a spread away from the mark price."""

    def __init__(self):
        self.mark = {"BTCUSDT": 100.0, "ETHUSDT": 50.0, "NEWUSDT": 1.0}
        self.kind = {"NEWUSDT": "innovation"}
        self.max_leverage = {"BTCUSDT": "100", "ETHUSDT": "50", "NEWUSDT": "10"}
        self.step = {"BTCUSDT": "0.01", "ETHUSDT": "0.1", "NEWUSDT": "1"}
        self.min_qty = dict(self.step)
        self.status = {s: "Trading" for s in self.mark}
        self.depth = {s: 1e6 for s in self.mark}
        self.rate = {s: 0.0001 for s in self.mark}
        self.bars: dict[str, dict[int, tuple[float, float]]] = {}      # symbol -> bar start -> (high, low) that differ from the mark
        self.spread, self.down, self.calls = 0.0004, False, []

    def __call__(self, path, params):
        s = params.get("symbol")
        self.calls.append((path, s))
        if self.down:
            raise OSError("down")
        if path == "instruments-info":
            return {"list": [{"symbol": x, "status": self.status[x], "contractType": "LinearPerpetual", "quoteCoin": "USDT", "baseCoin": x[:-4],
                              "symbolType": self.kind.get(x, ""), "leverageFilter": {"maxLeverage": self.max_leverage[x]},
                              "lotSizeFilter": {"qtyStep": self.step[x], "minOrderQty": self.min_qty[x]}} for x in self.mark], "nextPageCursor": ""}
        if path == "tickers":
            m = self.mark[s]
            return {"list": [{"symbol": s, "markPrice": str(m), "bid1Price": str(m * (1 - self.spread / 2)), "ask1Price": str(m * (1 + self.spread / 2)),
                              "fundingRate": str(self.rate[s]), "nextFundingTime": "", "turnover24h": getattr(self, "turnover", {}).get(s, "")}]}
        if path == "orderbook":
            m = self.mark[s]
            return {"a": [[str(m * (1 + self.spread / 2)), str(self.depth[s])]], "b": [[str(m * (1 - self.spread / 2)), str(self.depth[s])]]}
        if path == "risk-limit":
            return {"list": [{"isLowestRisk": 1, "maintenanceMargin": str(MMR)}]}
        if path == "funding/history":
            first = -(-params["startTime"] // (8 * H)) * 8 * H
            return {"list": [{"fundingRateTimestamp": str(t), "fundingRate": str(self.rate[s])} for t in range(first, params["endTime"] + 1, 8 * H)][::-1]}
        if path == "mark-price-kline":
            size, m = (H if params["interval"] == "60" else M), self.mark[s]
            first = -(-params["start"] // size) * size
            rows = []
            for t in range(first, params["end"] + 1, size):
                hi, lo = self.bars.get(s, {}).get(t, (m, m))
                rows.append([str(t), str(m), str(hi), str(lo), str(m)])
            return {"list": rows[::-1][:params["limit"]]}
        raise AssertionError(path)


@pytest.fixture
def ex():
    return Exchange()


@pytest.fixture
def acct(tmp_path, ex):
    return perp.PerpAccount(tmp_path / "perp", get=ex)


def reopen(acct, ex):
    return perp.PerpAccount(acct.root, get=ex)


def balanced(a):
    """Everything the account gained or lost is in one of four sums."""
    st = a.status(0)
    return st["equity"] - st["open_pnl"] == pytest.approx(st["seed"] + st["realized"] - st["fees"] + st["funding"])


def test_liquidation_price_and_quantity_step():
    assert perp.liquidation_price(1, 100.0, 10.0, 100.0, 0.005) == pytest.approx(90.5)        # a long at 10x
    assert perp.liquidation_price(-1, 100.0, 10.0, 100.0, 0.005) == pytest.approx(109.5)      # a short at 10x
    assert perp.liquidation_price(-1, 100.0, 10.0, 1000.0, 0.005) == pytest.approx(199.5)     # 1x: the price has to double
    assert perp.round_down(99.98004, 0.01) == pytest.approx(99.98)
    assert perp.round_down(0.3, 0.1) == pytest.approx(0.3)                                    # a multiple stays where it is
    assert perp.round_down(5.5, 0) == 5.5


def test_long_order_posts_margin_and_pays_the_taker_fee(acct, ex):
    done, text = acct.order("BTCUSDT", "long", 1000, 10, T0)
    assert done and "롱 10배" in text
    p = acct.pos["BTCUSDT"]
    assert p["qty"] == pytest.approx(99.98) and p["entry"] == pytest.approx(100.02)          # 10,000 USDT at the ask, down to the step
    value = 99.98 * 100.02
    assert p["margin"] == pytest.approx(value / 10)
    assert acct.cash == pytest.approx(10_000 - value / 10 - value * FEE)
    st = acct.status(T0)
    row = st["positions"][0]
    assert row["side"] == "long" and row["liquidation"] == pytest.approx(100.02 * (1 - 0.1 + MMR))
    assert st["margin"] == pytest.approx(value / 10) and st["available"] == pytest.approx(acct.cash)
    assert st["last"] == {"ts": T0, "ok": True, "text": text}
    assert balanced(acct)


def test_short_order_is_liquidated_above_the_entry(acct):
    assert acct.order("BTCUSDT", "short", 500, 5, T0)[0]
    p = acct.pos["BTCUSDT"]
    assert p["side"] == -1 and p["entry"] == pytest.approx(99.98)                            # sold at the bid
    assert acct.status(T0)["positions"][0]["liquidation"] == pytest.approx(99.98 * (1 + 0.2 - MMR))


@pytest.mark.parametrize("args, why", [
    (("XYZUSDT", "long", 100, 5), "무기한 계약이 아닙니다"),
    (("btcusdt", "long", 100, 5), "무기한 계약이 아닙니다"),
    (("BTCUSDT", "up", 100, 5), "입력하세요"),
    (("BTCUSDT", "long", 0, 5), "입력하세요"),
    (("BTCUSDT", "long", "abc", 5), "입력하세요"),
    (("BTCUSDT", "long", float("nan"), 5), "입력하세요"),
    (("BTCUSDT", "long", 100, 101), "100배까지"),
    (("BTCUSDT", "long", 100, 0), "100배까지"),
    (("BTCUSDT", "long", 100, 2.5), "정수"),
    (("BTCUSDT", "long", 9_999, 10), "가용 증거금"),                # the margin fits, the fee on ten times that does not
    (("ETHUSDT", "long", 0.4, 10), "최소 주문 수량"),               # 4 USDT of a contract that trades in tenths
])
def test_order_refused_writes_nothing(acct, args, why):
    done, text = acct.order(*args, T0)
    assert not done and why in text
    assert not acct.path.exists() and acct.cash == 10_000 and acct.status(T0)["last"]["ok"] is False


def test_thin_book_and_closed_contract_are_refused(acct, ex):
    ex.depth["BTCUSDT"] = 1.0
    ex.status["ETHUSDT"] = "Closed"
    assert "호가 잔량" in acct.order("BTCUSDT", "long", 100, 10, T0)[1]
    assert "무기한 계약이 아닙니다" in acct.order("ETHUSDT", "long", 100, 10, T0)[1]
    assert not acct.pos


def test_same_side_adds_at_the_average_and_other_orders_are_refused(acct, ex):
    acct.order("BTCUSDT", "long", 1000, 10, T0)
    assert "반대 방향" in acct.order("BTCUSDT", "short", 100, 10, T0 + 1000)[1]
    assert "10배로 열려" in acct.order("BTCUSDT", "long", 100, 5, T0 + 1000)[1]
    ex.mark["BTCUSDT"] = 110.0
    assert acct.order("BTCUSDT", "long", 1100, 10, T0 + 2000)[0]
    p = acct.pos["BTCUSDT"]
    assert p["qty"] == pytest.approx(99.98 + 99.98)                                         # 11,000 USDT at 110.022 is 99.98 again
    assert p["entry"] == pytest.approx((100.02 + 110.022) / 2)
    assert p["margin"] == pytest.approx(99.98 * (100.02 + 110.022) / 10)
    assert len(acct.status(T0)["positions"]) == 1 and balanced(acct)


def test_no_more_positions_than_the_limit(tmp_path, ex):
    a = perp.PerpAccount(tmp_path / "p", get=ex, cfg={**perp.CONFIG, "max_positions": 1})
    assert a.order("BTCUSDT", "long", 100, 2, T0)[0]
    assert "1개까지" in a.order("ETHUSDT", "long", 100, 2, T0)[1]
    assert a.order("BTCUSDT", "long", 100, 2, T0 + 1000)[0]                                  # adding to the open one is not a new position


def test_close_returns_margin_and_price_gain_less_the_fee(acct, ex):
    acct.order("BTCUSDT", "long", 1000, 10, T0)
    opened = 99.98 * 100.02
    ex.mark["BTCUSDT"] = 110.0
    done, text = acct.close("BTCUSDT", 1, T0 + 2 * M)
    bid = 110.0 * 0.9998
    gain, fee = (bid - 100.02) * 99.98, 99.98 * bid * FEE
    assert done and "손익" in text and not acct.pos
    assert acct.cash == pytest.approx(10_000 - opened * FEE + gain - fee)
    assert acct.realized == pytest.approx(gain) and acct.fees == pytest.approx(opened * FEE + fee)
    assert balanced(acct)
    assert "청산할 포지션이 없습니다" in acct.close("BTCUSDT", 1, T0 + 3 * M)[1]


def test_partial_close_keeps_the_rest_at_the_same_entry(acct, ex):
    acct.order("BTCUSDT", "short", 1000, 10, T0)
    before = dict(acct.pos["BTCUSDT"])
    assert acct.close("BTCUSDT", 0.5, T0 + 2 * M)[0]
    p = acct.pos["BTCUSDT"]
    assert p["qty"] == pytest.approx(before["qty"] - perp.round_down(before["qty"] / 2, 0.01))
    assert p["entry"] == before["entry"] and p["margin"] == pytest.approx(before["margin"] * p["qty"] / before["qty"])
    assert acct.status(T0)["positions"][0]["liquidation"] == pytest.approx(before["entry"] * (1 + 0.1 - MMR))      # per unit nothing changed
    assert balanced(acct)


def test_close_never_takes_more_than_the_margin(acct, ex):
    acct.order("BTCUSDT", "long", 1000, 10, T0)
    margin, fee = acct.pos["BTCUSDT"]["margin"], acct.fees
    acct.pos["BTCUSDT"]["mmr"] = -1.0          # pretend the mark never reached the liquidation price while the book fell through it
    ex.mark["BTCUSDT"] = 50.0
    assert acct.close("BTCUSDT", 1, T0 + 2 * M)[0]
    assert acct.cash == pytest.approx(10_000 - margin - fee) and balanced(acct)


def test_mark_price_at_the_liquidation_price_takes_the_margin(acct, ex):
    acct.order("BTCUSDT", "long", 1000, 10, T0)
    margin, cash = acct.pos["BTCUSDT"]["margin"], acct.cash
    ex.mark["BTCUSDT"] = 91.0
    acct.step(T0 + 15_000)
    assert "BTCUSDT" in acct.pos                                                            # 90.52 not reached
    ex.mark["BTCUSDT"] = 90.5
    acct.step(T0 + 30_000)
    assert not acct.pos and acct.cash == cash and acct.realized == pytest.approx(-margin) and acct.liquidations == 1
    assert acct.status(0)["events"][-1]["kind"] == "LIQ" and balanced(acct)
    assert "청산할 포지션이 없습니다" in acct.close("BTCUSDT", 1, T0 + 60_000)[1]


def test_a_minute_bar_between_two_passes_liquidates_but_the_bar_of_the_order_does_not(acct, ex):
    acct.order("BTCUSDT", "short", 1000, 10, T0)
    ex.bars["BTCUSDT"] = {DAY + 10 * M: (120.0, 100.0)}          # the minute the order came in: its high may be from before the order
    acct.step(T0 + 2 * M)
    assert "BTCUSDT" in acct.pos
    ex.bars["BTCUSDT"][DAY + 13 * M] = (109.5, 100.0)            # liquidation price is 99.98 x 1.095 = 109.48
    acct.step(T0 + 4 * M)
    assert not acct.pos
    ev = [json.loads(x) for x in acct.path.read_text(encoding="utf-8").splitlines()][-1]
    assert ev["kind"] == "liquidation" and ev["ts"] == DAY + 14 * M and ev["price"] == pytest.approx(99.98 * 1.095)


def test_closing_a_position_the_mark_already_took_is_refused(acct, ex):
    acct.order("BTCUSDT", "long", 1000, 10, T0)
    ex.bars["BTCUSDT"] = {DAY + 12 * M: (100.0, 80.0)}
    done, text = acct.close("BTCUSDT", 1, T0 + 5 * M)
    assert not done and "강제 청산" in text and acct.liquidations == 1


def test_funding_moves_the_margin_once_and_with_it_the_liquidation_price(acct, ex):
    acct.order("BTCUSDT", "long", 1000, 10, T0)
    margin = acct.pos["BTCUSDT"]["margin"]
    acct.step(DAY + 8 * H + M)
    paid = -99.98 * 100.0 * 0.0001                                                          # a long pays a positive rate on its value at the mark
    p = acct.pos["BTCUSDT"]
    assert p["margin"] == pytest.approx(margin + paid) and p["funding"] == pytest.approx(paid) and acct.funding == pytest.approx(paid)
    assert acct.status(0)["positions"][0]["liquidation"] == pytest.approx(100.02 * (1 - 0.1 + MMR) - paid / 99.98)
    acct.step(DAY + 8 * H + 2 * M)
    acct.step(DAY + 9 * H)
    assert acct.funding == pytest.approx(paid) and balanced(acct)


def test_short_receives_a_positive_rate_and_a_long_gap_is_read_in_hours(acct, ex):
    acct.order("ETHUSDT", "short", 500, 5, T0)
    qty = acct.pos["ETHUSDT"]["qty"]
    ex.calls.clear()
    acct.step(DAY + 3 * 24 * H + M)
    assert acct.funding == pytest.approx(9 * qty * 50.0 * 0.0001)                           # nine settlements in three days
    assert ("mark-price-kline", "ETHUSDT") in ex.calls and "ETHUSDT" in acct.pos


def test_an_added_order_settles_what_came_before_it(acct, ex):
    acct.order("BTCUSDT", "long", 1000, 10, T0)
    first = acct.pos["BTCUSDT"]["qty"]
    assert acct.order("BTCUSDT", "long", 1000, 10, DAY + 8 * H + M)[0]
    assert acct.funding == pytest.approx(-first * 100.0 * 0.0001)                           # the settlement is charged on the quantity held then


def test_innovation_zone_contract_pays_its_own_rate(acct):
    acct.order("NEWUSDT", "long", 100, 10, T0)
    p = acct.pos["NEWUSDT"]
    assert p["zone"] == "innovation" and acct.fees == pytest.approx(p["qty"] * p["entry"] * perp.CONFIG["fee_innovation"])
    assert acct.quote("NEWUSDT")["fee"] == perp.CONFIG["fee_innovation"]


def test_board_is_read_once_a_second_and_shows_the_contracts_own_tick(ex, tmp_path, monkeypatch):
    def get(path, params):
        if path == "recent-trade":
            ex.calls.append((path, params["symbol"]))
            return {"list": [{"time": "2000", "price": "100.50", "size": "3", "side": "Sell"}, {"time": "1000", "price": "100.00", "size": "1", "side": "Buy"}]}      # newest first
        if path == "orderbook":
            ex.calls.append((path, params["symbol"]))
            return {"a": [["100.50", "2"], ["101.00", "1"]], "b": [["100.00", "4"]]}
        return ex(path, params)

    clock = [50.0]
    monkeypatch.setattr(perp.time, "monotonic", lambda: clock[0])
    a = perp.PerpAccount(tmp_path / "p", get=get)
    b = a.board("BTCUSDT")
    assert b["listed"] and b["decimals"] == 1 and b["a"][0] == [100.5, 2.0] and b["b"] == [[100.0, 4.0]]
    assert [(t["ts"], t["b"]) for t in b["trades"]] == [(1000, True), (2000, False)]
    a.board("BTCUSDT")
    assert ex.calls.count(("orderbook", "BTCUSDT")) == 1
    clock[0] += perp.BOARD_TTL_S + 0.1
    a.board("BTCUSDT")
    assert ex.calls.count(("orderbook", "BTCUSDT")) == 2
    assert a.board("XYZUSDT") == {"symbol": "XYZUSDT", "listed": False} and not (tmp_path / "p").exists()      # nothing is saved


def test_a_slow_contract_does_not_hold_up_another(ex, tmp_path):
    release, entered = threading.Event(), threading.Event()

    def get(path, params):
        if path == "orderbook" and params["symbol"] == "BTCUSDT":
            entered.set()
            assert release.wait(10)
        return {"list": []} if path == "recent-trade" else ex(path, params)

    a = perp.PerpAccount(tmp_path / "p", get=get)
    slow = threading.Thread(target=a.board, args=("BTCUSDT",))
    slow.start()
    try:
        assert entered.wait(10)
        other = threading.Thread(target=a.board, args=("ETHUSDT",))
        other.start()
        other.join(5)
        assert not other.is_alive()
    finally:
        release.set()
        slow.join()


def test_the_last_contract_list_stays_in_use_while_it_cannot_be_read(acct, ex, monkeypatch):
    clock = [1_000.0]
    monkeypatch.setattr(perp.time, "time", lambda: clock[0])
    assert acct._contract("BTCUSDT")
    ex.down, before = True, len(ex.calls)
    clock[0] += acct.cfg["instruments_s"] + 1
    assert acct._contract("BTCUSDT") and acct._contract("ETHUSDT") and len(ex.calls) == before + 1      # one try, then a pause
    ex.down = False
    clock[0] += acct.cfg["instruments_retry_s"] + 1
    assert acct._contract("BTCUSDT") and len(ex.calls) == before + 2


def test_quote_gives_what_the_form_needs(acct):
    q = acct.quote("BTCUSDT")
    assert q["listed"] and q["max_leverage"] == 100 and q["mmr"] == MMR and q["fee"] == FEE and q["step"] == 0.01 and q["min_qty"] == 0.01
    assert q["ask"] == pytest.approx(100.02) and q["bid"] == pytest.approx(99.98) and q["mark"] == 100.0
    assert acct.quote("XYZUSDT") == {"symbol": "XYZUSDT", "listed": False}
    assert q["past"] is None and q["turnover_24h"] is None             # no table loaded, and the exchange left the turnover empty


def test_quote_carries_the_past_liquidation_rates_of_the_contracts_group(acct, ex, tmp_path):
    import json

    import numpy as np

    from argus.experiments import exp030, liqrates

    cfg = {**liqrates.CONFIG, "first_day": "2024-01-01", "last_day": "2024-03-31", "first_entry": "2024-02-01"}
    days = exp030._days(cfg["first_day"], cfg["last_day"])
    flat = np.full((len(days), 2), 100.0)
    p = {"days": days, "symbols": ["BTCUSDT", "AAAUSDT"], "open": flat.copy(), "high": flat.copy(), "low": flat.copy(), "close": flat.copy(),
         "volume": np.tile(np.array([5e9, 5e7]), (len(days), 1))}
    p["low"][40, 1] = 80.0                                             # seven 5x longs of the mid group are liquidated
    table = {"config": cfg, "data": {"symbols": 2, "first_entry": cfg["first_entry"], "last_day": cfg["last_day"]}, **liqrates.compute(p, cfg)}
    path = tmp_path / "liquidation_rates.json"
    path.write_text(json.dumps(table), encoding="utf-8")
    acct.history = perp.load_history(path)
    ex.turnover = {"BTCUSDT": "9000000000", "ETHUSDT": "50000000", "NEWUSDT": "900000"}
    q = acct.quote("BTCUSDT")
    assert q["turnover_24h"] == 9e9 and q["past"]["group"] == "BTC" and q["past"]["mmr"] == 0.005 and (q["past"]["from"], q["past"]["to"]) == ("2024", "2024")
    assert set(q["past"]["long"]) == {"1", "3", "5", "10", "20"} and set(q["past"]["long"]["5"]) == {"1", "7", "30"} and q["past"]["long"]["5"]["7"] == 0.0
    mid = acct.quote("ETHUSDT")["past"]                               # named ETH: its own group, which this small table has no entries for
    assert mid["group"] == "ETH" and mid["short"]["10"]["7"] is None
    ex.turnover["BTCUSDT"] = ""                                        # the name decides for BTC even without a turnover
    assert acct.quote("BTCUSDT")["past"]["group"] == "BTC"
    assert acct.quote("NEWUSDT")["past"] is None                       # below the floor of the table: no group, nothing shown
    ex.turnover["NEWUSDT"] = "50000000"
    new = acct.quote("NEWUSDT")["past"]
    assert new["group"] == "mid" and new["mmr"] == 0.025 and new["long"]["5"]["7"] == pytest.approx(7 / 54) and new["short"]["5"]["7"] == 0.0
    done, _ = acct.order("NEWUSDT", "long", 100, 10, T0)               # the table is information: it refuses nothing
    assert done


def test_a_missing_or_foreign_file_gives_no_history(tmp_path):
    assert perp.load_history(tmp_path / "none.json") is None
    (tmp_path / "bad.json").write_text("{not json", encoding="utf-8")
    (tmp_path / "other.json").write_text('{"rates": {}}', encoding="utf-8")
    assert perp.load_history(tmp_path / "bad.json") is None and perp.load_history(tmp_path / "other.json") is None


def test_account_is_rebuilt_from_its_ledger(acct, ex):
    acct.order("BTCUSDT", "long", 1000, 10, T0)
    acct.order("ETHUSDT", "short", 500, 5, T0)
    acct.step(DAY + 8 * H + M)
    acct.close("ETHUSDT", 0.5, DAY + 9 * H)
    again = reopen(acct, ex)
    again.marks = dict(acct.marks)
    a, b = acct.status(0), again.status(0)
    for key in ("equity", "available", "margin", "realized", "fees", "funding", "liquidations"):
        assert b[key] == pytest.approx(a[key]), key
    assert [(r["symbol"], r["qty"], r["liquidation"]) for r in b["positions"]] == [(r["symbol"], r["qty"], r["liquidation"]) for r in a["positions"]]
    again.step(DAY + 9 * H + M)                                                             # the settlement of 08:00 is not charged again
    assert again.funding == pytest.approx(acct.funding)


def test_exchange_outage_is_reported_and_nothing_is_written(acct, ex):
    ex.down = True
    asyncio.run(acct.command({"cmd": "perp_order", "symbol": "BTCUSDT", "side": "long", "margin": 100, "leverage": 5}))
    st = acct.status(0)
    assert st["last"]["ok"] is False and "거래소 조회 실패" in st["last"]["text"] and not acct.path.exists()
    ex.down = False
    asyncio.run(acct.command({"cmd": "perp_order", "symbol": "BTCUSDT", "side": "long", "margin": 100, "leverage": 5}))
    asyncio.run(acct.command({"cmd": "perp_close", "symbol": "BTCUSDT"}))
    asyncio.run(acct.command({"cmd": "perp_other"}))
    assert acct.status(0)["last"]["ok"] is True and not acct.pos and len(acct.path.read_text(encoding="utf-8").splitlines()) == 2


def test_emergency_stop_refuses_new_exposure_and_still_closes(acct, ex):
    acct.order("BTCUSDT", "long", 1000, 10, T0)
    acct.halted = lambda: True
    for args in (("ETHUSDT", "short", 100, 5), ("BTCUSDT", "long", 100, 10)):          # a new position, and more of an open one
        done, text = acct.order(*args, T0 + 1000)
        assert not done and "비상 정지" in text
    assert acct.status(0)["halted"] is True and len(acct.pos) == 1
    assert acct.close("BTCUSDT", 1, T0 + 2 * M)[0] and not acct.pos


def test_idle_account_asks_the_exchange_nothing(acct, ex):
    acct.step(T0)
    assert ex.calls == []


def test_handlers_answer_status_and_refuse_a_malformed_symbol(acct):
    acct.order("BTCUSDT", "long", 1000, 10, T0)
    body = json.loads(asyncio.run(perp.handler(SimpleNamespace(app={"perp": acct}))).text)
    assert body["enabled"] and body["positions"][0]["symbol"] == "BTCUSDT" and body["leverages"] == [1, 3, 5, 10, 20]
    assert json.loads(asyncio.run(perp.handler(SimpleNamespace(app={}))).text)["enabled"] is False
    quote = json.loads(asyncio.run(perp.handler_quote(SimpleNamespace(app={"perp": acct}, query={"symbol": "ETHUSDT"}))).text)
    assert quote["listed"] and quote["max_leverage"] == 50
    with pytest.raises(web.HTTPBadRequest):
        asyncio.run(perp.handler_quote(SimpleNamespace(app={"perp": acct}, query={"symbol": "eth/usdt"})))


def test_terminal_emergency_stop_reaches_the_account(tmp_path):
    from argus.live.engine import Engine, make_app
    from argus.live.paper import PaperBroker

    engine = Engine(["KRW-X"], PaperBroker(1e7, 0.0005), None)
    app = make_app(engine, 8787, carry_dir=tmp_path / "carry")
    assert app["perp"].root == tmp_path / "perp" and app["perp"].halted() is False
    engine.command({"cmd": "kill", "on": True})
    assert app["perp"].halted() is True and "비상 정지" in app["perp"].order("BTCUSDT", "long", 100, 5, T0)[1]
    engine.command({"cmd": "kill", "on": False})
    assert app["perp"].halted() is False
    assert make_app(Engine(["KRW-X"], PaperBroker(1e7, 0.0005), None), 8787)["perp"] is None      # no ledger folder, no account


# ---- stop and target ----

def last_line(a):
    return json.loads(a.path.read_text(encoding="utf-8").splitlines()[-1])


@pytest.mark.parametrize("side, stop, target, why", [
    ("long", 101, None, "낮아야"), ("long", None, 99, "높아야"), ("short", 99, None, "높아야"), ("short", None, 101, "낮아야"),
    ("long", 90, None, "강제 청산가"), ("short", 110, None, "강제 청산가"), ("long", -1, None, "0보다 큰"), ("long", "x", None, "0보다 큰"), ("long", None, float("inf"), "0보다 큰"),
])
def test_a_level_on_the_wrong_side_refuses_the_order(acct, side, stop, target, why):
    done, text = acct.order("BTCUSDT", side, 1000, 10, T0, stop, target)
    assert not done and why in text and not acct.pos and not acct.path.exists()


def test_the_mark_reaching_the_stop_closes_everything_at_the_book(acct, ex):
    assert acct.order("BTCUSDT", "long", 1000, 10, T0, 97, 110)[0]
    row = acct.status(T0)["positions"][0]
    assert (row["stop"], row["target"]) == (97.0, 110.0)
    ex.mark["BTCUSDT"] = 97.01
    acct.step(T0 + 15_000)
    assert "BTCUSDT" in acct.pos
    ex.mark["BTCUSDT"] = 96.5
    acct.step(T0 + 30_000)
    ev = last_line(acct)
    assert not acct.pos and ev["kind"] == "close" and ev["why"] == "stop" and ev["price"] == pytest.approx(96.5 * 0.9998)      # the bid, not the level
    assert acct.liquidations == 0 and acct.status(0)["events"][-1]["kind"] == "STOP" and balanced(acct)
    assert acct.realized == pytest.approx(99.98 * (96.5 * 0.9998 - 100.02))


def test_a_short_takes_its_target_below_the_entry(acct, ex):
    acct.order("BTCUSDT", "short", 1000, 10, T0, None, 95)
    ex.mark["BTCUSDT"] = 95.0
    acct.step(T0 + 15_000)
    assert not acct.pos and last_line(acct)["why"] == "target" and acct.realized > 0 and balanced(acct)


def test_a_finished_bar_fills_at_the_level_less_slippage_and_both_touched_counts_as_stopped(acct, ex):
    acct.order("BTCUSDT", "long", 1000, 10, T0, 97, 103)
    ex.bars["BTCUSDT"] = {DAY + 10 * M: (104.0, 96.0), DAY + 12 * M: (104.0, 96.0)}      # the first is the minute of the order itself
    acct.step(T0 + 4 * M)
    ev = last_line(acct)
    assert ev["why"] == "stop" and ev["ts"] == DAY + 13 * M and ev["price"] == pytest.approx(97 * 0.9997) and balanced(acct)


def test_a_bar_that_opens_past_the_stop_fills_at_its_open(acct, ex):
    acct.order("BTCUSDT", "long", 1000, 10, T0, 97)
    ex.mark["BTCUSDT"] = 95.0                                                              # every bar of the fake opens at the mark
    acct.step(T0 + 4 * M)
    assert last_line(acct)["price"] == pytest.approx(95 * 0.9997)


def test_the_stop_comes_before_the_liquidation_price_unless_the_bar_opened_beyond_it(acct, ex):
    acct.order("BTCUSDT", "long", 1000, 10, T0, 97)
    ex.bars["BTCUSDT"] = {DAY + 12 * M: (100.0, 85.0)}                                     # opened at 100: passed 97 before 90.5
    acct.step(T0 + 4 * M)
    assert last_line(acct)["why"] == "stop" and acct.liquidations == 0
    acct.order("BTCUSDT", "long", 1000, 10, T0 + 5 * M, 97)
    ex.mark["BTCUSDT"] = 85.0
    acct.step(T0 + 9 * M)
    assert last_line(acct)["kind"] == "liquidation" and acct.liquidations == 1 and balanced(acct)


def test_levels_are_set_moved_and_cleared_one_at_a_time(acct, ex):
    acct.order("BTCUSDT", "long", 1000, 10, T0)
    assert "보유 포지션이 없습니다" in acct.protect("ETHUSDT", {"stop": 1}, T0)[1]
    assert acct.protect("BTCUSDT", {"stop": "96"}, T0 + M) == (True, "BTCUSDT 손절가 96, 목표가 없음")
    assert acct.protect("BTCUSDT", {"target": 108}, T0 + 2 * M)[0]
    assert "강제 청산가" in acct.protect("BTCUSDT", {"stop": 89}, T0 + 2 * M)[1]
    assert (acct.pos["BTCUSDT"]["stop"], acct.pos["BTCUSDT"]["target"]) == (96.0, 108.0)
    again = reopen(acct, ex)
    assert again.pos["BTCUSDT"]["stop"] == 96.0 and again.pos["BTCUSDT"]["armed_at"] == {"stop": T0 + M, "target": T0 + 2 * M}
    assert acct.protect("BTCUSDT", {"stop": None}, T0 + 3 * M)[0] and acct.pos["BTCUSDT"]["stop"] is None and acct.pos["BTCUSDT"]["target"] == 108.0


def test_a_bar_from_before_the_level_was_set_does_not_trigger_it(acct, ex):
    acct.order("BTCUSDT", "long", 1000, 10, T0)
    ex.bars["BTCUSDT"] = {DAY + 15 * M: (100.0, 94.0)}
    acct.protect("BTCUSDT", {"stop": 95}, T0 + 5 * M)                                      # half a minute into 00:15
    acct.step(T0 + 8 * M)
    assert "BTCUSDT" in acct.pos


def test_added_order_keeps_the_levels_and_a_partial_close_too(acct, ex):
    acct.order("BTCUSDT", "long", 1000, 10, T0, 96, 108)
    acct.order("BTCUSDT", "long", 1000, 10, T0 + M, None, 109)
    acct.close("BTCUSDT", 0.5, T0 + 2 * M)
    assert (acct.pos["BTCUSDT"]["stop"], acct.pos["BTCUSDT"]["target"]) == (96.0, 109.0)


def test_a_thin_book_leaves_the_position_for_the_next_pass(acct, ex):
    acct.order("BTCUSDT", "long", 1000, 10, T0, 97)
    ex.mark["BTCUSDT"], ex.depth["BTCUSDT"] = 96.0, 1.0
    acct.step(T0 + 15_000)
    assert "BTCUSDT" in acct.pos and "잔량 부족" in acct.note
    ex.depth["BTCUSDT"] = 1e6
    acct.step(T0 + 30_000)
    assert not acct.pos and acct.note == ""


def test_closing_what_the_stop_already_closed_says_so_and_the_socket_sets_levels(acct, ex):
    acct.order("BTCUSDT", "long", 1000, 10, T0, 97)
    ex.mark["BTCUSDT"] = 96.0
    done, text = acct.close("BTCUSDT", 1, T0 + 20_000)
    assert not done and "손절가에서 닫힌" in text
    seen = []
    acct.protect = lambda s, m, now: seen.append((s, m["stop"], "target" in m))
    asyncio.run(acct.command({"cmd": "perp_levels", "symbol": "BTCUSDT", "stop": None}))
    assert seen == [("BTCUSDT", None, False)]


# ---- order of events: what the bars, the settlements, a restart and a broken contract may not do ----

def stay_open_over_funding(acct, ex, low, rate):
    """A long at 10x bought before 08:00 whose minute 07:59 comes near the liquidation price of that time."""
    acct.order("BTCUSDT", "long", 1000, 10, DAY + 7 * H + 50 * M)
    ex.rate["BTCUSDT"] = rate
    ex.bars["BTCUSDT"] = {DAY + 8 * H - M: (100.0, low)}


def test_bars_before_a_settlement_are_judged_with_the_margin_of_their_time(acct, ex):
    stay_open_over_funding(acct, ex, 90.8, 0.005)                      # liquidation 90.52 before the settlement, about 91.02 after it
    acct.step(DAY + 8 * H - 10_000)
    acct.step(DAY + 8 * H + 5_000)                                     # less than a minute later: no bars are due, a settlement is
    acct.step(DAY + 8 * H + 65_000)
    assert "BTCUSDT" in acct.pos and acct.liquidations == 0 and acct.pos["BTCUSDT"]["funding"] < 0


def test_a_restart_does_not_judge_old_bars_with_the_margin_of_today(acct, ex):
    stay_open_over_funding(acct, ex, 90.8, 0.005)
    acct.step(DAY + 8 * H + 2 * M)
    assert "BTCUSDT" in acct.pos
    again = reopen(acct, ex)
    again.step(DAY + 8 * H + 4 * M)
    assert "BTCUSDT" in again.pos and again.liquidations == 0


def test_a_contract_that_cannot_be_read_does_not_stop_the_others(acct, ex):
    acct.order("BTCUSDT", "long", 1000, 10, T0)
    acct.order("ETHUSDT", "long", 1000, 5, T0, 48)
    del ex.mark["BTCUSDT"]
    ex.mark["ETHUSDT"] = 47.0
    acct.step(T0 + 15_000)
    assert list(acct.pos) == ["BTCUSDT"] and last_line(acct)["why"] == "stop" and "BTCUSDT" in acct.note and "KeyError" in acct.note


@pytest.mark.parametrize("at", [DAY + 40 * M, DAY + 5 * H + 20 * M, DAY + 20 * H + 10 * M])      # before the first full hour, between, after the last one
def test_a_long_gap_leaves_no_minute_out(acct, ex, at):
    ex.rate["BTCUSDT"] = 0.0
    acct.order("BTCUSDT", "long", 1000, 10, T0, 97)
    ex.bars["BTCUSDT"] = {at: (100.0, 96.0), at // H * H: (100.0, 96.0)} if DAY + H <= at < DAY + 20 * H else {at: (100.0, 96.0)}
    acct.step(DAY + 20 * H + 30 * M)
    assert not acct.pos and last_line(acct)["why"] == "stop"


def test_a_gap_of_months_is_read_to_its_start(acct, ex):
    ex.rate["BTCUSDT"] = 0.0
    acct.order("BTCUSDT", "long", 1000, 10, T0, 97)
    ex.bars["BTCUSDT"] = {DAY + 30 * H: (100.0, 96.0)}
    acct.step(DAY + 90 * 24 * H)
    assert last_line(acct)["why"] == "stop" and last_line(acct)["ts"] == DAY + 31 * H


def test_every_settlement_of_a_gap_is_charged(acct, ex):
    full = ex.__call__
    acct._get = lambda path, params: {"list": full(path, params)["list"][:200]} if path == "funding/history" else full(path, params)
    ex.rate["BTCUSDT"] = 0.000001
    acct.order("BTCUSDT", "long", 1000, 1, T0)
    acct.step(DAY + 250 * 8 * H)
    assert sum('"funding"' in line for line in acct.path.read_text(encoding="utf-8").splitlines()) == 250


def test_moving_the_target_leaves_the_stop_armed(acct, ex):
    acct.order("BTCUSDT", "long", 1000, 10, T0, 97)
    ex.bars["BTCUSDT"] = {DAY + 15 * M: (100.0, 96.0)}
    acct.protect("BTCUSDT", {"stop": 97, "target": 110}, T0 + 5 * M)      # half a minute into 00:15; the stop is the same
    acct.step(T0 + 8 * M)
    assert last_line(acct)["why"] == "stop"


def test_an_added_order_is_checked_with_the_levels_that_stay(acct, ex):
    acct.order("BTCUSDT", "long", 1000, 10, T0, 91)
    ex.mark["BTCUSDT"] = 110.0
    done, text = acct.order("BTCUSDT", "long", 2000, 10, T0 + 15_000)      # the average rises, and with it the liquidation price, past 91
    assert not done and "강제 청산가" in text and acct.pos["BTCUSDT"]["margin"] < 1001
    assert acct.order("BTCUSDT", "long", 2000, 10, T0 + 30_000, 105)[0] and acct.pos["BTCUSDT"]["stop"] == 105.0


def test_an_order_after_the_stop_was_reached_opens_nothing(acct, ex):
    acct.order("BTCUSDT", "long", 1000, 10, T0, 97)
    ex.mark["BTCUSDT"] = 96.0
    done, text = acct.order("BTCUSDT", "long", 1000, 10, T0 + 15_000)
    assert not done and "손절가에서 닫힌" in text and not acct.pos


def test_levels_of_an_order_are_checked_against_the_mark_too(acct, ex):
    full = ex.__call__

    def apart(path, params):      # the mark stands 1% under the book
        r = full(path, params)
        if path == "tickers":
            r["list"][0]["markPrice"] = "99.0"
        return r
    acct._get = apart
    done, text = acct.order("BTCUSDT", "long", 1000, 10, T0, 99.5)
    assert not done and "낮아야" in text and not acct.pos


def test_a_reopened_contract_is_not_valued_at_its_old_mark(acct, ex):
    acct.order("BTCUSDT", "long", 1000, 10, T0)
    acct.close("BTCUSDT", 1, T0 + 15_000)
    ex.mark["BTCUSDT"] = 120.0
    acct.order("BTCUSDT", "long", 1000, 10, T0 + 30_000)
    assert abs(acct.status(0)["positions"][0]["pnl"]) < 5
