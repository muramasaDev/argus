"""Paper broker, strategy gates and engine message handling. No network."""
import pytest

from argus.live.engine import Engine
from argus.live.paper import PaperBroker
from argus.live.strategy import ObiParams, ObiScalp, Risk, RiskLimits

ASKS = [(100.0, 1.0), (101.0, 2.0), (102.0, 5.0)]
BIDS = [(99.0, 1.0), (98.0, 2.0), (97.0, 5.0)]


def broker(tmp_path=None, seed=1_000_000.0, fee=0.001):
    return PaperBroker(seed, fee, tmp_path / "ledger.jsonl" if tmp_path else None, min_order=50.0)


def test_buy_walks_the_asks_and_charges_fee():
    b = broker()
    # budget 302: level 1 takes 1 @100 (cost 100.1); level 2 affords floor8(201.9 / 101.101) = 1.99701288
    f = b.buy("KRW-X", 302.0, ASKS, ts=1)
    assert f["qty"] == pytest.approx(1 + 1.99701288)
    assert f["value"] == pytest.approx(100 + 1.99701288 * 101)
    assert f["fee"] == pytest.approx(f["value"] * 0.001)
    assert b.cash == pytest.approx(1_000_000 - f["value"] * 1.001)
    assert f["value"] * 1.001 <= 302.0
    assert f["avg_px"] > 100  # paid more than the best ask


def test_sell_walks_the_bids_and_records_round_trip_net_of_fees():
    b = broker()
    b.buy("KRW-X", 100.1, ASKS, ts=1, reason="in")  # exactly 1 @ 100, cost 100.1
    assert b.pos["KRW-X"]["qty"] == 1.0 and b.pos["KRW-X"]["cost"] == pytest.approx(100.1)
    f = b.sell("KRW-X", BIDS, ts=61_000, reason="out")
    tr = f["trade"]
    assert tr["proceeds"] == pytest.approx(99 * 0.999)  # 98.901
    assert tr["pnl"] == pytest.approx(98.901 - 100.1)
    assert tr["ret"] == pytest.approx(98.901 / 100.1 - 1)  # -1.198%: spread plus two fees
    assert tr["fees"] == pytest.approx(0.1 + 0.099)
    assert tr["entry_px"] == pytest.approx(100.0) and tr["exit_px"] == 99.0
    assert "KRW-X" not in b.pos and b.realized == pytest.approx(tr["pnl"])
    assert b.cash == pytest.approx(1_000_000 + tr["pnl"])


def test_thin_book_sells_only_what_is_quoted():
    b = broker()
    b.buy("KRW-X", 1000.0, [(100.0, 9.0)], ts=1)  # 9 units
    b.sell("KRW-X", [(99.0, 1.0), (98.0, 2.0)], ts=2)  # only 3 units of bids
    assert b.pos["KRW-X"]["qty"] == pytest.approx(6.0)
    assert len(b.closed) == 1 and b.closed[0]["qty"] == pytest.approx(3.0)


def test_orders_below_minimum_or_without_position_are_rejected():
    b = broker()
    assert b.buy("KRW-X", 40.0, ASKS, ts=1) is None and b.cash == 1_000_000
    assert b.sell("KRW-X", BIDS, ts=1) is None


def test_ledger_replay_restores_cash_and_positions(tmp_path):
    b = broker(tmp_path)
    b.buy("KRW-X", 302.0, ASKS, ts=1, reason="a")
    b.sell("KRW-X", BIDS, ts=2, reason="b")
    b.buy("KRW-Y", 500.0, ASKS, ts=3, reason="c")
    r = PaperBroker.restore(tmp_path / "ledger.jsonl", min_order=50.0)
    assert r.cash == pytest.approx(b.cash) and r.fees_paid == pytest.approx(b.fees_paid)
    assert r.pos.keys() == b.pos.keys() and r.pos["KRW-Y"]["qty"] == pytest.approx(b.pos["KRW-Y"]["qty"])
    assert len(r.closed) == 1 and r.realized == pytest.approx(b.realized)
    lines = (tmp_path / "ledger.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 4  # seed + 3 fills; replay wrote nothing
    r.sell("KRW-Y", BIDS, ts=4)  # and the restored broker keeps appending
    assert len((tmp_path / "ledger.jsonl").read_text(encoding="utf-8").splitlines()) == 5


def test_equity_marks_positions_at_best_bid():
    b = broker()
    b.buy("KRW-X", 100.1, ASKS, ts=1)
    s = b.summary({"KRW-X": 99.0})
    assert s["position_value"] == 99.0 and s["equity"] == pytest.approx(1_000_000 - 100.1 + 99.0)
    assert s["unrealized"] == pytest.approx(99.0 - 100.1)


# ---- strategy ----

BOOK_BID_HEAVY = ([(100.0, 1.0)] * 5, [(99.99, 9.0)] * 5)  # imbalance +0.8, spread 0.01%


def strat(**kw):
    s = ObiScalp(ObiParams(min_flow_krw=100.0, **kw))
    s.on_trade("KRW-X", 9_000, True, 900.0)
    s.on_trade("KRW-X", 9_500, False, 100.0)  # flow = (900-100)/1000 = +0.8
    return s


def test_features_and_entry_signal():
    s = strat()
    f = s.features("KRW-X", *BOOK_BID_HEAVY, now_ms=10_000)
    assert f["imb"] == pytest.approx(0.8) and f["flow"] == pytest.approx(0.8) and f["flow_krw"] == 1000
    go, why, _ = s.entry("KRW-X", *BOOK_BID_HEAVY, now_ms=10_000, fee=0.0005)
    assert go and "호가 불균형" in why


def test_entry_is_refused_when_target_cannot_cover_costs():
    # tp 0.10% vs round trip 2 x 0.05% + spread 0.01% + margin 0.05% = 0.16%
    go, why, _ = strat(tp=0.0010).entry("KRW-X", *BOOK_BID_HEAVY, now_ms=10_000, fee=0.0005)
    assert not go and "왕복 비용" in why


def test_old_trades_leave_the_flow_window_and_cooldown_blocks():
    s = strat()
    assert not s.entry("KRW-X", *BOOK_BID_HEAVY, now_ms=25_000, fee=0.0005)[0]  # trades older than 10 s
    s = strat()
    s.note_exit("KRW-X", 5_000)
    go, why, _ = s.entry("KRW-X", *BOOK_BID_HEAVY, now_ms=10_000, fee=0.0005)
    assert not go and "대기" in why


def test_exit_rules():
    s = ObiScalp()
    pos = {"qty": 1.0, "cost": 100.05, "fees": 0.05, "entry_ts": 0}  # entry price 100
    flat = [(100.0, 5.0)] * 5
    assert s.exit("KRW-X", flat, [(100.31, 5.0)] * 5, 1_000, pos)[1].startswith("익절")
    assert s.exit("KRW-X", flat, [(99.79, 5.0)] * 5, 1_000, pos)[1].startswith("손절")
    assert s.exit("KRW-X", flat, [(100.0, 5.0)] * 5, 181_000, pos)[1].startswith("보유 시간")
    assert s.exit("KRW-X", [(100.1, 9.0)] * 5, [(100.0, 1.0)] * 5, 1_000, pos)[1].startswith("호가 불균형 반전")
    assert s.exit("KRW-X", flat, [(100.0, 5.0)] * 5, 1_000, pos) == (False, "")


def test_risk_gate_blocks_new_entries_only_for_stated_reasons():
    r = Risk(RiskLimits(max_trades_per_hour=2))
    r.roll_day("d1", 1000.0)
    assert r.check_entry(0, 1000.0, 0.0005, 10) == (True, "")
    assert "지연" in r.check_entry(0, 1000.0, 0.0005, 5000)[1]
    assert "스프레드" in r.check_entry(0, 1000.0, 0.01, 10)[1]
    assert "일 손실" in r.check_entry(0, 979.0, 0.0005, 10)[1]  # -2.1% on the day
    r.note_entry(0); r.note_entry(1)
    assert "시간당" in r.check_entry(2, 1000.0, 0.0005, 10)[1]
    assert r.check_entry(3_600_002, 1000.0, 0.0005, 10)[0]  # an hour later the count has rolled off
    r.kill = True
    assert "비상 정지" in r.check_entry(3_600_002, 1000.0, 0.0005, 10)[1]


# ---- engine ----

def book_msg(code, ask, bid, ask_size, bid_size, ts):
    return {"type": "orderbook", "code": code, "timestamp": ts, "total_ask_size": 0, "total_bid_size": 0,
            "orderbook_units": [{"ask_price": ask + i, "bid_price": bid - i, "ask_size": ask_size, "bid_size": bid_size} for i in range(5)]}


def trade_msg(code, price, vol, side, ts, seq):
    return {"type": "trade", "code": code, "trade_price": price, "trade_volume": vol, "ask_bid": side,
            "trade_timestamp": ts, "sequential_id": seq}


def test_engine_enters_exits_and_respects_kill_switch():
    e = Engine(["KRW-X"], PaperBroker(10_000_000.0, 0.0005), None)
    e.strategy = ObiScalp(ObiParams(min_flow_krw=100.0))
    t = 1_000_000
    e.on_message(trade_msg("KRW-X", 100_000.0, 1.0, "BID", t, 1), t)
    e.on_message(trade_msg("KRW-X", 100_000.0, 1.0, "BID", t, 1), t)  # duplicate id is ignored
    assert len(e.markets["KRW-X"].trades) == 1
    e.risk.kill = True
    e.on_message(book_msg("KRW-X", 100_010.0, 100_000.0, 1.0, 9.0, t), t)
    assert not e.broker.pos and any("비상 정지" in l["text"] for l in e.logs)
    e.risk.kill = False
    e.on_message(book_msg("KRW-X", 100_010.0, 100_000.0, 1.0, 9.0, t + 100), t + 100)
    pos = e.broker.pos["KRW-X"]
    assert pos["cost"] <= 1_000_000 + 1e-6  # 10% of equity, fee included
    assert e.logs[-1]["kind"] == "ENTRY"
    e.risk.kill = True  # exits still work with the kill switch on
    e.on_message(book_msg("KRW-X", 100_500.0, 100_400.0, 5.0, 5.0, t + 200), t + 200)
    assert not e.broker.pos and e.logs[-1]["kind"] == "EXIT" and e.logs[-1]["text"].startswith("익절")
    tr = e.broker.closed[0]
    assert tr["ret"] == pytest.approx(tr["proceeds"] / tr["cost"] - 1) and 0 < tr["ret"] < 0.004


def test_engine_builds_minute_candles_from_trades():
    e = Engine(["KRW-X"], PaperBroker(1e7, 0.0005), None)
    for i, (px, ts) in enumerate([(100.0, 60_000), (105.0, 61_000), (95.0, 119_000), (101.0, 120_000)]):
        e.on_message(trade_msg("KRW-X", px, 2.0, "ASK", ts, i), ts)
    c = e.markets["KRW-X"].candles
    assert c[0] == {"time": 60, "open": 100.0, "high": 105.0, "low": 95.0, "close": 95.0, "volume": 6.0}
    assert c[1]["time"] == 120 and c[1]["open"] == 101.0


def test_websocket_rejects_foreign_origins():
    import asyncio

    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer

    from argus.live.engine import ws_handler

    async def run():
        app = web.Application()
        app["engine"] = Engine(["KRW-X"], PaperBroker(1e7, 0.0005), None)
        app["allowed_origins"] = {"http://127.0.0.1:8787"}
        app.router.add_get("/ws", ws_handler)
        async with TestClient(TestServer(app)) as c:
            for origin in ({"Origin": "https://evil.example"}, {}):  # foreign page, and no Origin at all
                r = await c.get("/ws", headers={"Upgrade": "websocket", "Connection": "Upgrade", **origin})
                assert r.status == 403
            ws = await c.ws_connect("/ws", headers={"Origin": "http://127.0.0.1:8787"})
            assert (await ws.receive_json())["t"] == "init"
            await ws.send_str("not json")  # ignored, connection stays usable
            await ws.send_json({"cmd": "kill", "on": True})
            await asyncio.sleep(0.05)
            assert app["engine"].risk.kill is True
            await ws.close()

    asyncio.run(run())
