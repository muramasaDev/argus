"""Paper broker, strategy gates and engine message handling. No network."""
from datetime import UTC, datetime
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


def test_recording_is_read_from_the_recorders_files(tmp_path):
    import os

    from argus.live.engine import recorded_within

    assert recorded_within(None, 120, 0) is False and recorded_within(tmp_path, 120, 0) is False
    old, new = tmp_path / "orderbook" / "2026-12-30", tmp_path / "orderbook" / "2026-12-31"
    for d in (old, new):
        d.mkdir(parents=True)
    (old / "00.jsonl.gz").write_bytes(b"")
    assert recorded_within(tmp_path, 120, 0) is False                  # the newest day has no file yet
    (new / "16.jsonl.gz").write_bytes(b"")
    os.utime(new / "16.jsonl.gz", (1000, 1000))
    assert recorded_within(tmp_path, 120, 1120) is True and recorded_within(tmp_path, 120, 1121) is False
    e = Engine(["KRW-X"], PaperBroker(1e7, 0.0005), None)
    assert e.recording(20_000) is False
    e.stream_dir = tmp_path
    assert e.recording(1_100_000) is True and e.recording(1_105_000) is True and e.recording(1_125_000) is False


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


def test_research_summary_reads_result_files(tmp_path):
    import json
    from pathlib import Path

    from argus.live import research

    d = tmp_path / "EXP-003"
    d.mkdir()
    run = {"ann_log": -0.04, "trades": 226}
    (d / "results.json").write_text(json.dumps({
        "config": {"id": "EXP-003"}, "segments_run": ["dev", "val"], "generated_at": "2026-12-29T00:00:00+00:00",
        "verdicts": [{"market": "KRW-BTC", "unit": 60, "variant": "B1", "verdict": "기각"}],
        "markets": {"KRW-BTC": {"units": {"60": {"val": {"runs": {"B1": run}}}}}},
    }), encoding="utf-8")
    (tmp_path / "EXP-009").mkdir()
    (tmp_path / "EXP-009" / "results.json").write_text("{broken", encoding="utf-8")
    (s,) = research.summary(tmp_path)
    assert s["id"] == "EXP-003" and s["counts"] == {"기각": 1} and s["final_run"] is False
    assert s["rows"] == [{"market": "KRW-BTC", "rule": "1시간 봉, B1", "kind": "연율 로그수익률", "val": -0.04, "trades": 226, "verdict": "기각"}]


def test_research_summary_parses_the_committed_results():
    from pathlib import Path

    from argus.live import research

    out = research.summary(Path(__file__).resolve().parents[1] / "docs" / "experiments")
    assert [x["id"] for x in out][:5] == ["EXP-001", "EXP-002", "EXP-003", "EXP-004", "EXP-005"]
    assert [len(x["rows"]) for x in out][:5] == [8, 4, 16, 13, 4]
    assert all(r["val"] is not None for x in out[:3] for r in x["rows"])
    assert all(r["verdict"] for x in out for r in x["rows"])
    assert all(x["rows"] and x["title"] for x in out)                      # no experiment is listed without its verdict rows
    by_id = {x["id"]: x for x in out}
    assert by_id["EXP-010"]["counts"] == {"기각": 4, "예측력 있음": 12} and len(by_id["EXP-014"]["rows"]) == 6
    assert by_id["EXP-016"]["counts"] == {"기각": 4} and all(r["val"] < 0 for r in by_id["EXP-016"]["rows"])


def test_research_summary_shows_the_liquidation_record_as_a_count_without_a_return(tmp_path):
    from argus.live import research

    (tmp_path / "liq").mkdir()
    (tmp_path / "liq" / "2027-01-01.jsonl").write_text(
        '{"type": "connected", "recv_ms": 1798761600000}\n{"ts": 1798761700000, "symbol": "BTCUSDT", "side": "long", "qty": 1, "price": 5, "usd": 5, "recv_ms": 1798765200000}\n', encoding="utf-8")
    (x,) = research.summary(tmp_path / "none", tmp_path / "liq")
    assert x["id"] == "EXP-035" and [r["trades"] for r in x["rows"]] == [0, 0]
    assert all(r["val"] is None and r["verdict"] == "데이터 부족" for r in x["rows"]) and not x["run_due"]
    assert research.summary(tmp_path / "none") == []


def test_restart_keeps_the_daily_loss_and_hourly_entry_counts(tmp_path):
    from datetime import datetime, timezone

    ledger = tmp_path / "ledger.jsonl"
    t0 = int(datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc).timestamp() * 1000)
    b = PaperBroker(10_000_000, 0.0005, ledger)
    b.buy("KRW-X", 1_000_000, [(100.0, 1e9)], t0, "in")
    b.sell("KRW-X", [(70.0, 1e9)], t0 + 1000, "out")  # about -30% on a tenth of the account: a -3% day
    again = PaperBroker.restore(ledger)
    e = Engine(["KRW-X"], again, None)
    e.restore_risk(t0 + 2000)
    equity = again.equity({})
    e._roll_day(datetime(2026, 12, 29, tzinfo=timezone.utc).date(), equity)
    assert abs(e.risk.day_pnl(equity) - (equity / 10_000_000 - 1)) < 1e-9
    ok, why = e.risk.check_entry(t0 + 2000, equity, 0.0001, 0)
    assert not ok and "일 손실 한도" in why
    assert e.risk.state(equity)["entries_hour"] == 1
    e._roll_day(datetime(2026, 12, 30, tzinfo=timezone.utc).date(), equity)  # next day starts clean
    assert e.risk.day_pnl(equity) == 0.0


def test_risk_blocks_entries_in_recently_listed_markets_and_when_the_age_is_unknown():
    from argus.live.strategy import Risk

    r = Risk()
    assert r.check_entry(0, 1e7, 0.0005, 10) == (True, "")                                   # no age given: an older market
    ok, why = r.check_entry(0, 1e7, 0.0005, 10, listed_days=40)
    assert not ok and "상장 40일째" in why and "180일" in why
    assert r.check_entry(0, 1e7, 0.0005, 10, listed_days=180) == (True, "")                  # the limit itself is allowed
    ok, why = r.check_entry(0, 1e7, 0.0005, 10, listing_known=False)
    assert not ok and why == "상장일 확인 전"
    assert r.state(1e7)["min_listed_days"] == 180


def test_market_data_reports_listing_age_and_looks_up_traded_markets_first():
    from argus.live import market_api as m

    def get(path, params):
        if path == "market/all":
            return [{"market": "KRW-AAA", "korean_name": "a"}, {"market": "KRW-ZZZ", "korean_name": "z"}]
        return [{}] * (31 if params["market"] == "KRW-ZZZ" else m.YOUNG_DAYS + 1)

    md = m.MarketData(get=get, clock=lambda: 0.0)
    md.listing()
    md.priority = ["KRW-ZZZ"]
    assert md.listing_age("KRW-ZZZ") == (False, None)                 # not looked up yet
    assert md.next_listing_check() == "KRW-ZZZ"                       # ahead of the alphabet
    md.check_listing_age("KRW-ZZZ")
    assert md.listing_age("KRW-ZZZ") == (True, 30)
    md.check_listing_age("KRW-AAA")
    assert md.listing_age("KRW-AAA") == (True, None)


def test_position_box_figures_when_holding():
    """The chart's status box, checked through node because the figures are computed in the browser."""
    import json
    from pathlib import Path
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    static = Path(__file__).resolve().parents[1] / "src" / "argus" / "live" / "static"
    script = ("const f = require('./position.js').positionItems;"
              "const p = {qty: 0.0002, avg_cost: 65032500, value: 13130, ret: 0.0095};"
              "console.log(JSON.stringify([f(p, 'KRW-BTC', 0.0005, {tp: 0.003, sl: 0.002}, true),"
              " f({...p, value: 12900, ret: -0.0082}, 'KRW-BTC', 0.0005, null, true), f(null, 'KRW-BTC', 0.0005, null, false)]))")
    out = subprocess.run([node, "-e", script], cwd=static, capture_output=True, text=True, encoding="utf-8", check=True).stdout
    gain, loss, flat = json.loads(out)
    assert gain[0] == ["보유", "0.0002 BTC", ""] and gain[1][1] == "65,032,500"
    assert gain[2] == ["평가손익", "+124원 (+0.95%)", "gain"]
    assert gain[3] == ["익절까지", "-0.69%", ""] and gain[4] == ["손절까지", "-1.19%", ""]   # price is already past the target
    assert loss[2] == ["평가손익", "-106원 (-0.82%)", "loss"] and len(loss) == 3              # no exits without parameters
    assert flat == [["보유", "없음", ""], ["자동 진입", "꺼짐", ""]]


# ---- paper limit orders ----

def test_limit_order_waits_behind_the_queue_then_fills_in_parts():
    from argus.live.limit import LimitBook

    bids, asks = [(100.0, 5.0), (99.0, 9.0)], [(101.0, 4.0)]
    lb = LimitBook()
    assert lb.place("KRW-X", "buy", 101.0, 1.0, 0, bids, asks) is None           # would cross: not a resting order
    assert lb.place("KRW-X", "sell", 100.0, 1.0, 0, bids, asks) is None
    o = lb.place("KRW-X", "buy", 100.0, 2.0, 0, bids, asks, ttl_ms=60_000)
    assert o.queue == 5.0 and lb.open("KRW-X") == [o]
    assert lb.on_trade("KRW-X", 1, 100.0, 3.0, taker_buys=True) == [] and o.queue == 5.0    # buys do not hit a resting buy
    assert lb.on_trade("KRW-X", 2, 100.0, 3.0, taker_buys=False) == [] and o.queue == 2.0
    assert lb.on_book("KRW-X", 3, [(100.0, 1.5), (99.0, 9.0)], asks) == [] and o.queue == 1.5   # cancellations ahead
    part = lb.on_trade("KRW-X", 4, 100.0, 2.0, taker_buys=False)
    assert [(f["qty"], f["done"], f["how"]) for f in part] == [(0.5, False, "queue used up")] and o.queue == 0.0
    rest = lb.on_trade("KRW-X", 5, 100.0, 9.0, taker_buys=False)
    assert rest[0]["qty"] == pytest.approx(1.5) and rest[0]["done"] and rest[0]["waited_ms"] == 5 and lb.open() == []


def test_limit_order_fills_at_once_when_the_market_comes_through_it_and_expires_otherwise():
    from argus.live.limit import LimitBook

    bids, asks = [(100.0, 5.0)], [(102.0, 4.0)]
    lb = LimitBook()
    sell = lb.place("KRW-X", "sell", 102.0, 1.0, 0, bids, asks)
    assert lb.on_trade("KRW-X", 1, 103.0, 0.1, taker_buys=True)[0]["how"] == "trade through the price"
    buy = lb.place("KRW-X", "buy", 100.0, 1.0, 2, bids, asks, ttl_ms=1000)
    assert lb.on_book("KRW-X", 3, [(99.0, 1.0)], [(100.0, 2.0)])[0]["how"] == "quote reached the price"
    inside = lb.place("KRW-X", "buy", 101.0, 1.0, 4, bids, asks, ttl_ms=1000)
    assert inside.queue == 0.0                                                   # nobody was quoting 101
    lb.on_book("KRW-X", 5, [(100.0, 5.0)], asks)
    assert lb.on_trade("KRW-X", 6, 101.0, 0.4, taker_buys=False)[0]["qty"] == pytest.approx(0.4)
    assert lb.expire(1003) == [] and [o.oid for o in lb.expire(1004)] == [inside.oid] and inside.filled == pytest.approx(0.4)
    other = lb.place("KRW-Y", "buy", 100.0, 1.0, 0, bids, asks)
    assert lb.on_trade("KRW-X", 7, 1.0, 9.0, taker_buys=False) == [] and lb.cancel(other.oid) is other and lb.cancel(other.oid) is None
    assert sell.filled == 1.0 and buy.filled == 1.0


def test_broker_books_limit_fills_at_the_order_price_and_survives_a_restart(tmp_path):
    ledger = tmp_path / "ledger.jsonl"
    b = PaperBroker(100_000, 0.0005, ledger)
    assert b.fill_at("KRW-X", "buy", 1000.0, 200.0, 1) is None                    # 200,000 plus fee: not enough cash
    assert b.fill_at("KRW-X", "sell", 1.0, 200.0, 1) is None                      # nothing held
    f1 = b.fill_at("KRW-X", "buy", 100.0, 200.0, 1, "지정가 매수")
    f2 = b.fill_at("KRW-X", "buy", 50.0, 200.0, 2, "지정가 매수")
    assert f1["avg_px"] == 200.0 and f1["limit"] and b.pos["KRW-X"]["qty"] == 150.0
    assert b.cash == pytest.approx(100_000 - 30_000 * 1.0005)
    out = b.fill_at("KRW-X", "sell", 999.0, 202.0, 3, "지정가 매도")               # capped at what is held
    assert out["qty"] == 150.0 and "KRW-X" not in b.pos
    assert out["trade"]["ret"] == pytest.approx(202 * 0.9995 / (200 * 1.0005) - 1)
    again = PaperBroker.restore(ledger)
    assert again.cash == pytest.approx(b.cash) and len(again.closed) == 1 and again.pos == {}


def passive_engine():
    from argus.live.strategy import PassiveRoundTrip

    return Engine(["KRW-X"], PaperBroker(10_000_000.0, 0.0005), None, strategy=PassiveRoundTrip())


def test_engine_runs_a_limit_round_trip_on_paper():
    e, t = passive_engine(), 1_000_000
    e.on_message(book_msg("KRW-X", 1005.0, 1000.0, 20.0, 50.0, t), t)
    (buy,) = e.limits.open()
    assert (buy.side, buy.price, buy.qty, buy.queue) == ("buy", 1000.0, 1000.0, 50.0) and e.logs[-1]["kind"] == "ORDER"
    assert e.account()["orders"][0]["price"] == 1000.0 and not e.broker.pos
    e.on_message(trade_msg("KRW-X", 1000.0, 50.0, "ASK", t + 100, 1), t + 100)       # eats the queue, nothing for us yet
    assert not e.broker.pos
    e.on_message(trade_msg("KRW-X", 1000.0, 400.0, "ASK", t + 200, 2), t + 200)      # part fill
    assert e.broker.pos["KRW-X"]["qty"] == 400.0 and e.logs[-1]["kind"] == "ENTRY" and len(e.risk._entries) == 1
    e.on_message(trade_msg("KRW-X", 999.0, 1.0, "ASK", t + 300, 3), t + 300)         # prints through: the rest fills
    assert e.broker.pos["KRW-X"]["qty"] == 1000.0 and e.limits.open() == [] and len(e.risk._entries) == 1
    e.on_message(book_msg("KRW-X", 1005.0, 1000.0, 20.0, 50.0, t + 400), t + 400)
    (sell,) = e.limits.open()
    assert (sell.side, sell.price, sell.qty, sell.queue) == ("sell", 1005.0, 1000.0, 20.0)
    assert sell.expires_ts == t + 200 + 300_000                                      # five minutes from the first fill
    e.on_message(trade_msg("KRW-X", 1005.0, 2000.0, "BID", t + 500, 4), t + 500)
    assert not e.broker.pos and e.limits.open() == [] and e.logs[-1]["kind"] == "EXIT"
    assert e.broker.closed[0]["ret"] == pytest.approx(1005 * 0.9995 / (1000 * 1.0005) - 1)
    e.on_message(book_msg("KRW-X", 1005.0, 1000.0, 20.0, 50.0, t + 600), t + 600)    # before the next grid time: no new order
    assert e.limits.open() == []
    e.on_message(book_msg("KRW-X", 1005.0, 1000.0, 20.0, 50.0, t + 10_000), t + 10_000)
    assert len(e.limits.open()) == 1


def test_engine_limit_orders_time_out_and_obey_the_switches():
    e, t = passive_engine(), 1_000_000
    e.on_message(book_msg("KRW-X", 1001.0, 1000.0, 20.0, 50.0, t), t)                # spread 0.1%: not above the fee plus margin
    assert e.limits.open() == []
    e.on_message(book_msg("KRW-X", 1005.0, 1000.0, 20.0, 50.0, t), t)
    e.on_message(trade_msg("KRW-X", 1000.0, 150.0, "ASK", t + 100, 1), t + 100)      # 100 of ours fills
    assert e.broker.pos["KRW-X"]["qty"] == 100.0
    e.on_message(book_msg("KRW-X", 1005.0, 1000.0, 20.0, 50.0, t + 60_000), t + 60_000)
    assert any(l["kind"] == "CANCEL" and "체결 10%" in l["text"] for l in e.logs)     # the unfilled part of the buy is pulled
    (sell,) = e.limits.open()
    assert sell.side == "sell" and sell.qty == 100.0
    late = t + 100 + 300_000
    e.on_message(book_msg("KRW-X", 1004.0, 999.0, 20.0, 500.0, late), late)          # never filled: sold at the bid
    assert not e.broker.pos and e.limits.open() == [] and "시장가 청산" in e.logs[-1]["text"]
    assert e.broker.closed[0]["exit_px"] == 999.0 and e.broker.closed[0]["ret"] < 0
    nxt = (late // 10_000 + 1) * 10_000
    e.on_message(book_msg("KRW-X", 1005.0, 1000.0, 20.0, 50.0, nxt), nxt)
    assert len(e.limits.open()) == 1
    e.command({"cmd": "auto", "on": False})
    e.on_message(book_msg("KRW-X", 1005.0, 1000.0, 20.0, 50.0, nxt + 100), nxt + 100)
    assert e.limits.open() == [] and e.logs[-1]["kind"] == "CANCEL"
    e.command({"cmd": "auto", "on": True})
    e.risk.kill = True
    e.on_message(book_msg("KRW-X", 1005.0, 1000.0, 20.0, 50.0, nxt + 10_000), nxt + 10_000)
    assert e.limits.open() == [] and not e.broker.pos


# ---- S-004 daily trend hold ----

def _bars(days: int, closes, start="2027-03-01"):
    """Six 4-hour bars a UTC day; the day's last bar carries the given close."""
    t0 = int(datetime.fromisoformat(start).replace(tzinfo=UTC).timestamp())
    return [(t0 + d * 86_400 + k * 14_400, closes[d] if k == 5 else closes[d] - 1) for d in range(days) for k in range(6)]


def test_trend_signal_uses_finished_consecutive_days_only():
    from argus.live.strategy import TrendHold, daily_closes, trend_signal

    closes = [100.0] * 19 + [110.0, 999.0]                       # day 20 closes above the mean; day 21 is still running
    days = daily_closes(_bars(21, closes), "2027-03-21")
    assert len(days) == 20 and days[-1] == ("2027-03-20", 110.0)
    sig = trend_signal(days, 20)
    assert sig == {"day": "2027-03-20", "close": 110.0, "ma": pytest.approx(100.5), "on": True}
    assert trend_signal(days[1:], 20) is None                    # 19 days: unknown, not off
    assert trend_signal(days[:10] + days[11:] + [("2027-03-21", 1.0)], 20) is None      # a missing day inside the window
    assert trend_signal([(d, 100.0) for d, _ in days], 20)["on"] is False               # equal to the mean is not above it
    s = TrendHold()
    now = int(datetime(2027, 3, 21, 0, 5, tzinfo=UTC).timestamp() * 1000)
    s.update("KRW-BTC", _bars(21, closes), now)
    book = ([(1001.0, 5.0)], [(1000.0, 5.0)])
    assert s.entry("KRW-BTC", *book, now, 0.0005)[0] and "2027-03-20 종가 110 > 20일 평균 100" in s.entry("KRW-BTC", *book, now, 0.0005)[1]
    assert not s.entry("KRW-ETH", *book, now, 0.0005)[0]         # no signal yet
    assert not s.entry("KRW-XRP", *book, now, 0.0005)[0] and s.exit("KRW-XRP", *book, now, {}) == (True, "이 전략의 대상 종목이 아님")
    late = now + 86_400_000                                      # a day later with no new bars: the signal is old
    assert not s.entry("KRW-BTC", *book, late, 0.0005)[0] and s.exit("KRW-BTC", *book, late, {}) == (False, "")
    assert s.signals(late)["KRW-BTC"]["fresh"] is False and s.signals(now)["KRW-BTC"]["fresh"] is True
    s.update("KRW-BTC", _bars(21, [100.0] * 19 + [90.0, 1.0]), now)
    out, why = s.exit("KRW-BTC", *book, now, {})
    assert out and "≤ 20일 평균" in why and not s.entry("KRW-BTC", *book, now, 0.0005)[0]


def test_engine_trend_rule_buys_half_and_sells_when_the_close_falls_under_the_mean():
    from argus.live.strategy import TrendHold

    e = Engine(["KRW-BTC"], PaperBroker(1_000_000, 0.0005), None, strategy=TrendHold())
    e.listing_age = None
    t = int(datetime(2027, 3, 21, 0, 5, tzinfo=UTC).timestamp() * 1000)
    e.on_message(book_msg("KRW-BTC", 1000.5, 1000.0, 5000.0, 5000.0, t), t)
    assert not e.broker.pos                                       # no daily bars yet: nothing happens
    e.strategy.update("KRW-BTC", _bars(21, [100.0] * 19 + [110.0, 1.0]), t)
    e.on_message(book_msg("KRW-BTC", 1000.5, 1000.0, 5000.0, 5000.0, t + 100), t + 100)
    pos = e.broker.pos["KRW-BTC"]
    assert pos["cost"] == pytest.approx(500_000, rel=1e-3) and e.logs[-1]["kind"] == "ENTRY" and "20일 평균" in e.logs[-1]["text"]
    e.on_message(book_msg("KRW-BTC", 1000.5, 1000.0, 5000.0, 5000.0, t + 200), t + 200)
    assert e.broker.pos["KRW-BTC"]["qty"] == pos["qty"]            # held, not bought again
    assert e.status()["trend"]["KRW-BTC"]["on"] is True and e.init_payload()["strategy"]["trend"] is True
    e.strategy.update("KRW-BTC", _bars(21, [100.0] * 19 + [90.0, 1.0]), t)
    e.on_message(book_msg("KRW-BTC", 1000.5, 1000.0, 5000.0, 5000.0, t + 300), t + 300)
    assert not e.broker.pos and "≤ 20일 평균" in e.broker.closed[-1]["exit_reason"]
    e.command({"cmd": "auto", "on": False})
    e.strategy.update("KRW-BTC", _bars(21, [100.0] * 19 + [110.0, 1.0]), t)
    e.on_message(book_msg("KRW-BTC", 1000.5, 1000.0, 5000.0, 5000.0, t + 400), t + 400)
    assert not e.broker.pos                                       # auto entry off: the signal alone buys nothing


# ---- manual paper orders ----

def test_manual_orders_buy_by_amount_sell_by_share_and_stay_out_of_the_rule():
    from argus.live import engine as eng
    from argus.live.strategy import TrendHold

    e = Engine(["KRW-BTC", "KRW-XRP"], PaperBroker(1_000_000, 0.0005), None, strategy=TrendHold())
    e.listing_age = None
    assert e.manual_order("KRW-XRP", "buy", krw=100_000) == (False, "이 종목의 호가가 아직 없습니다")
    t = eng.now_ms()
    e.on_message(book_msg("KRW-XRP", 1001.0, 1000.0, 5000.0, 5000.0, t), t)
    assert e.manual_order("KRW-XRP", "buy", krw=1000)[0] is False                 # under the 5,000 won minimum
    done, text = e.manual_order("KRW-XRP", "buy", krw=100_000)
    assert done and "매수" in text and e.broker.pos["KRW-XRP"]["reason"] == "수동 매수"
    e.on_message(book_msg("KRW-XRP", 1001.0, 1000.0, 5000.0, 5000.0, t + 10), t + 10)
    assert "KRW-XRP" in e.broker.pos                                             # the trend rule would sell a market it does not cover; a manual one is left alone
    qty = e.broker.pos["KRW-XRP"]["qty"]
    assert e.manual_order("KRW-XRP", "sell", share=0.5)[0] and e.broker.pos["KRW-XRP"]["qty"] == pytest.approx(qty / 2, rel=1e-6)
    assert e.manual_order("KRW-XRP", "sell", share=1.5)[0] is False
    assert e.manual_order("KRW-XRP", "sell")[0] and "KRW-XRP" not in e.broker.pos and e.broker.closed[-1]["exit_reason"] == "수동 매도"
    assert e.manual_order("KRW-XRP", "sell") == (False, "보유 수량이 없습니다")
    e.risk.kill = True
    assert e.manual_order("KRW-XRP", "buy", krw=100_000) == (False, "비상 정지 중에는 매수할 수 없습니다")
    e.risk.kill = False
    e.command({"cmd": "order", "market": "KRW-XRP", "side": "hold"})
    assert e.logs[-1]["kind"] == "WARN" and "수동 주문 거절" in e.logs[-1]["text"]

    # a rule position sold by hand is not bought back the same UTC day
    now = datetime.fromtimestamp(t / 1000, UTC)
    bars = _bars(21, [100.0] * 19 + [110.0, 1.0], start=(now.date() - __import__("datetime").timedelta(days=20)).isoformat())
    e.strategy.update("KRW-BTC", bars, t)
    e.on_message(book_msg("KRW-BTC", 1000.5, 1000.0, 5000.0, 5000.0, t + 20), t + 20)
    assert "KRW-BTC" in e.broker.pos and e.broker.pos["KRW-BTC"]["reason"] != "수동 매수"
    assert e.manual_order("KRW-BTC", "sell")[0]
    e.on_message(book_msg("KRW-BTC", 1000.5, 1000.0, 5000.0, 5000.0, t + 30), t + 30)
    assert "KRW-BTC" not in e.broker.pos


def test_manual_order_is_refused_on_a_real_order_session():
    class Live(PaperBroker):
        is_live = True

    from argus.live import engine as eng
    e = Engine(["KRW-X"], Live(1_000_000, 0.0005), None)
    t = eng.now_ms()
    e.on_message(book_msg("KRW-X", 1001.0, 1000.0, 5000.0, 5000.0, t), t)
    assert e.manual_order("KRW-X", "buy", krw=100_000) == (False, "실주문 세션에서는 수동 주문을 받지 않습니다") and not e.broker.pos


def test_risk_day_does_not_start_before_a_held_market_has_a_quote(tmp_path):
    """After a restart the ledger restores a position before its order book arrives. Equity is then
    cash alone; taking that as the day's base would switch the daily loss limit off."""
    from argus.live import engine as eng

    ledger = tmp_path / "ledger.jsonl"
    b = PaperBroker(1_000_000, 0.0005, ledger)
    assert b.buy("KRW-X", 900_000, [(1000.0, 5000.0)], 1, "rule")
    e = Engine(["KRW-X"], PaperBroker.restore(ledger), None)
    assert e.account()["risk"]["day_pnl"] == 0.0 and e.risk._day is None     # no quote yet: no base
    t = eng.now_ms()
    e.on_message(book_msg("KRW-X", 1001.0, 1000.0, 5000.0, 5000.0, t), t)
    a = e.account()
    assert e.risk._day is not None and abs(a["risk"]["day_pnl"]) < 0.01 and e.risk._day_start > 900_000


def test_price_alert_fires_once_when_the_price_crosses_from_its_side():
    """Watchlist and alerts live in the browser, so the module is run through node with a stand-in store."""
    import json
    from pathlib import Path
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    module = Path(__file__).resolve().parents[1] / "src" / "argus" / "live" / "static" / "views" / "watchlist.js"
    script = """
const store = {}; globalThis.localStorage = { getItem: (k) => store[k] ?? null, setItem: (k, v) => { store[k] = v; } };
globalThis.dispatchEvent = () => {}; globalThis.Event = class {};
const w = await import(process.argv[1]);
const px = (p) => [{ market: "KRW-BTC", price: p }];
w.toggleFav("KRW-ETH");
const out = { fav: w.favs(), same: w.addAlert("KRW-BTC", 100, 100), zero: w.addAlert("KRW-BTC", 0, 100),
  added: [w.addAlert("KRW-BTC", 110, 100), w.addAlert("KRW-BTC", 90, 100)] };
out.before = w.check(px(105)).length;
out.up = w.check(px(111)).map((a) => [a.price, a.up, a.at]);
out.again = w.check(px(120)).length;
out.down = w.check(px(89)).map((a) => [a.price, a.up, a.at]);
out.saved = JSON.parse(store["argus.watch.v1"]).alerts.filter((a) => a.hit).length;
w.removeAlert(w.alerts()[0].id); out.left = w.alerts().length;
console.log(JSON.stringify(out));
"""
    out = subprocess.run([node, "--input-type=module", "-e", script, module.as_uri()], capture_output=True, text=True,
                         encoding="utf-8", check=True).stdout
    got = json.loads(out)
    assert got["fav"] == ["KRW-ETH"] and got["same"] is False and got["zero"] is False and got["added"] == [True, True]
    assert got["before"] == 0 and got["up"] == [[110, True, 111]] and got["again"] == 0 and got["down"] == [[90, False, 89]]
    assert got["saved"] == 2 and got["left"] == 1


def test_watch_list_grows_and_shrinks_only_within_its_rules():
    import argus.live.engine as eng

    e = Engine(["KRW-BTC"], PaperBroker(1_000_000, 0.0005), None)
    e.is_listed = lambda code: code in {"KRW-BTC", "KRW-SOL", "KRW-ADA"}
    assert e.watch("KRW-SOL") == (True, "") and list(e.markets) == ["KRW-BTC", "KRW-SOL"] and e.added == {"KRW-SOL"}
    assert e.watch("KRW-SOL")[0] and len(e.markets) == 2                       # already on the list: nothing changes
    for bad in ("", "sol", "KRW-sol", "USDT-BTC", "KRW-SOL;x", "KRW-" + "A" * 13):
        assert not e.watch(bad)[0]
    assert not e.watch("KRW-NOPE")[0]                                          # not listed on the exchange
    e.is_listed = lambda code: None                                            # listing not loaded yet: the format check alone decides
    assert e.watch("KRW-NEW")[0]
    assert "KRW-SOL" in e._subscription() and "KRW-SOL.15" in e._subscription()
    assert e.init_payload()["added"] == ["KRW-NEW", "KRW-SOL"]

    assert not e.unwatch("KRW-BTC")[0]                                         # a market the terminal started with stays
    e.broker.pos["KRW-SOL"] = {"qty": 1.0}
    assert not e.unwatch("KRW-SOL")[0]                                         # held: sell first
    del e.broker.pos["KRW-SOL"]
    assert e.unwatch("KRW-SOL") == (True, "") and "KRW-SOL" not in e.markets and e.added == {"KRW-NEW"}

    e.is_listed = None
    for i in range(eng.MAX_MARKETS):
        e.watch(f"KRW-T{i}")
    assert len(e.markets) == eng.MAX_MARKETS and not e.watch("KRW-LAST")[0]    # the cap holds

    e.command({"cmd": "unwatch", "market": "KRW-NEW"})                         # through the command path, without an event loop
    assert "KRW-NEW" not in e.markets
    e.command({"cmd": "watch", "market": "<script>"})
    assert e.logs[-1]["market"] == "" and "거절" in e.logs[-1]["text"]         # a refused code is not echoed as a market


def test_a_restart_measures_the_same_day_from_the_same_start(tmp_path):
    from datetime import datetime, timezone

    ledger = tmp_path / "ledger.jsonl"
    d1, d2 = datetime(2026, 12, 29, tzinfo=timezone.utc), datetime(2026, 12, 30, tzinfo=timezone.utc)
    t1, t2 = int(d1.timestamp() * 1000) + 3_600_000, int(d2.timestamp() * 1000) + 3_600_000
    b = PaperBroker(10_000_000, 0.0005, ledger)
    b.buy("KRW-X", 5_000_000, [(100.0, 1e9)], t1, "in")                  # bought the day before
    e = Engine(["KRW-X"], b, None)
    e.markets["KRW-X"].bids = [(90.0, 1e9)]
    start = b.equity(e.bids())
    e._roll_day(d2.date(), start)                                         # the second day begins with the position already down
    b.sell("KRW-X", [(89.0, 1e9)], t2, "out")                             # sold a little lower on the second day
    now = b.equity({})
    assert abs(e.risk.day_pnl(now) - (now / start - 1)) < 1e-12 and -0.01 < e.risk.day_pnl(now) < 0

    again = Engine(["KRW-X"], PaperBroker.restore(ledger), None)          # restart on the second day, now all cash
    again._roll_day(d2.date(), now)
    assert abs(again.risk.day_pnl(now) - (now / start - 1)) < 1e-12       # the same day figure, not the whole trade's loss

    (tmp_path / "ledger.day.json").write_text("not json", encoding="utf-8")   # a damaged record falls back to the cautious estimate
    third = Engine(["KRW-X"], PaperBroker.restore(ledger), None)
    third._roll_day(d2.date(), now)
    assert third.risk.day_pnl(now) < -0.04


def test_api_table_names_every_route_once_and_errors_share_one_shape():
    import asyncio
    import json
    import re
    from pathlib import Path

    from aiohttp import web
    from aiohttp.test_utils import make_mocked_request

    from argus.live import api
    from argus.live.engine import make_app

    app = make_app(Engine(["KRW-X"], PaperBroker(1e7, 0.0005), None), 8787)
    index = app["api_index"]["routes"]
    paths = [r["path"] for r in index]
    assert len(paths) == len(set(paths)) == len(api.DOC) and all(r["method"] == "GET" for r in index)
    assert all(re.fullmatch(r"/api/v1(/[a-z]+){2,3}", p) for p in paths)            # lower-case nouns, a group first
    assert {p.split("/")[3] for p in paths} == {"market", "analysis", "derivs", "paper", "accounts", "research", "system"}
    registered = {r.resource.canonical for r in app.router.routes() if r.resource.canonical.startswith("/api/")}
    assert registered == set(paths) | {api.PREFIX}

    spec = Path("docs/process/03-API명세서.md").read_text(encoding="utf-8")       # the written interface lists the same paths
    assert set(re.findall(r"`(/api/v1/[a-z/]+)`", spec)) == set(paths)

    async def refuse(request):
        raise web.HTTPBadRequest(text="market은 KRW-BTC 형식이어야 합니다")

    async def call(path):
        return await api.json_errors(make_mocked_request("GET", path), refuse)

    r = asyncio.run(call("/api/v1/market/candles"))
    assert r.status == 400 and json.loads(r.body) == {"error": {"status": 400, "message": "market은 KRW-BTC 형식이어야 합니다"}}
    try:
        asyncio.run(call("/static/x.js"))                                           # outside the interface the refusal passes through
        raise AssertionError("expected the refusal to pass through")
    except web.HTTPBadRequest:
        pass
