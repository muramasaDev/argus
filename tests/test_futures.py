"""EXP-037: fills, funding, liquidation and the verdict of the futures paper books, against a fake exchange."""
import json

import pytest

from argus.live import futures

START = futures._ms("2027-01-01")
H, D = futures.HOUR_MS, futures.DAY_MS
CFG = {**futures.CONFIG, "symbols": ["AAAUSDT", "BBBUSDT"], "leverages": [1, 10]}


class Exchange:
    """Answers the six public endpoints from plain dictionaries."""

    def __init__(self, marks, spread=0.0002, mmr=0.005):
        self.marks, self.spread, self.mmr = dict(marks), spread, mmr
        self.hours: dict[str, list] = {}        # symbol -> [(start, open, high, low)]
        self.funding: dict[str, list] = {}      # symbol -> [(ts, rate)]
        self.calls: list[str] = []

    def __call__(self, path, params):
        self.calls.append(path)
        s = params["symbol"]
        if path == "tickers":
            return {"list": [{"markPrice": str(self.marks[s])}]}
        if path == "orderbook":
            m = self.marks[s]
            return {"a": [[str(m * (1 + self.spread / 2)), "1000000"]], "b": [[str(m * (1 - self.spread / 2)), "1000000"]]}
        if path == "mark-price-kline":
            return {"list": [[str(t), str(o), str(hi), str(lo), str(o)] for t, o, hi, lo in self.hours.get(s, []) if params["start"] <= t <= params["end"]][::-1]}
        if path == "funding/history":
            return {"list": [{"fundingRateTimestamp": str(t), "fundingRate": str(r)} for t, r in self.funding.get(s, [])][::-1]}
        if path == "risk-limit":
            return {"list": [{"isLowestRisk": 1, "maintenanceMargin": str(self.mmr)}, {"isLowestRisk": 0, "maintenanceMargin": "0.5"}]}
        raise AssertionError(path)


def ledger(tmp_path, ex, scores, now):
    """A ledger whose signals are given directly, as if computed from yesterday's close."""
    led = futures.FuturesLedger(tmp_path, ex, CFG)
    signal(led, scores, now)
    return led


def signal(led, scores, now):
    for s, x in scores.items():
        led.rule.signal[s] = {"day": futures._day(now - D), "score": x}
        led._bars_day[s] = futures._day(now)


def test_walking_the_book_and_the_liquidation_price():
    assert futures.take_value([(100.0, 1.0), (110.0, 5.0)], 210.0) == pytest.approx((2.0, 105.0))
    assert futures.take_value([(100.0, 1.0)], 500.0) is None
    assert futures.take_qty([(100.0, 1.0), (110.0, 5.0)], 2.0) == pytest.approx(105.0)
    assert futures.take_qty([(100.0, 1.0)], 2.0) is None
    assert futures.liquidation_price(1, 100.0, 10, 0.005) == pytest.approx(90.5)
    assert futures.liquidation_price(-1, 100.0, 10, 0.005) == pytest.approx(109.5)
    assert futures.liquidation_price(1, 100.0, 1, 0.005) == pytest.approx(0.5)      # a 1x long is all but out of reach


def test_nothing_happens_before_the_start_or_in_the_first_two_minutes(tmp_path):
    ex = Exchange({"AAAUSDT": 100.0, "BBBUSDT": 50.0})
    led = ledger(tmp_path, ex, {"AAAUSDT": 0.5}, START - 1)
    led.step(START - 1)
    led.step(START + 60_000)
    assert not ex.calls and "시작 대기" in led.note and led.status(START - 1)["started"] is False


def test_score_sign_sets_the_side_and_leverage_multiplies_the_notional(tmp_path):
    now = START + 10 * 60_000
    ex = Exchange({"AAAUSDT": 100.0, "BBBUSDT": 50.0}, spread=0.0)
    led = ledger(tmp_path, ex, {"AAAUSDT": 0.5, "BBBUSDT": -0.2}, now)
    led.step(now)
    for lev, book in led.books.items():
        a, b = book.pos["AAAUSDT"], book.pos["BBBUSDT"]
        assert (a["side"], b["side"]) == (1, -1)
        assert a["margin"] == pytest.approx(2000.0) and a["qty"] * a["entry"] == pytest.approx(2000.0 * lev)
        assert b["margin"] == pytest.approx((10_000 - 2000.0 * lev * 0.00055) / 5)                 # a fifth of what the book is worth by then
        assert book.fees == pytest.approx((a["margin"] + b["margin"]) * lev * 0.00055)
        assert a["liq"] == pytest.approx(futures.liquidation_price(1, 100.0, lev, 0.005)) and a["mmr"] == 0.005
    assert json.loads((tmp_path / "days.jsonl").read_text(encoding="utf-8").splitlines()[0])["day"] == "2027-01-01"
    assert led.status(now + 5_000)["marked_at"] == now                         # the time the marks were read, not the time of the question
    led.step(now + 600_000)                                                   # same signal: nothing is resized
    assert len((tmp_path / "x1" / "ledger.jsonl").read_text(encoding="utf-8").splitlines()) == 2


def test_a_book_counts_as_valued_only_when_every_held_contract_has_a_mark(tmp_path):
    now = START + 10 * 60_000
    ex = Exchange({"AAAUSDT": 100.0, "BBBUSDT": 50.0}, spread=0.0)
    ledger(tmp_path, ex, {"AAAUSDT": 0.5, "BBBUSDT": -0.2}, now).step(now)
    later = now + 600_000
    led = ledger(tmp_path, ex, {"AAAUSDT": 0.5, "BBBUSDT": -0.2}, later)      # a restart: no mark is known yet
    assert led.marked_at is None
    get, down = led._get, {"BBBUSDT"}

    def partly(path, params):
        if path == "tickers" and params.get("symbol") in down:
            raise OSError("down")
        return get(path, params)

    led._get = partly
    led.step(later)
    assert led.marks.keys() == {"AAAUSDT"} and led.marked_at is None          # one is missing: its value would be the entry price
    down.clear()
    led.step(later + 600_000)
    assert led.marked_at == later + 600_000
    down.add("BBBUSDT")
    led.step(later + 1_200_000)
    assert led.marked_at == later + 600_000                                   # the oldest mark in use


def test_a_flat_score_closes_and_a_flip_reverses_with_the_loss_capped_at_the_margin(tmp_path):
    now = START + 10 * 60_000
    ex = Exchange({"AAAUSDT": 100.0, "BBBUSDT": 50.0}, spread=0.0)
    led = ledger(tmp_path, ex, {"AAAUSDT": 0.5, "BBBUSDT": 0.5}, now)
    led.step(now)
    ex.marks.update(AAAUSDT=103.0, BBBUSDT=49.0)
    signal(led, {"AAAUSDT": 0.0, "BBBUSDT": -0.3}, now + D)
    led.step(now + D)
    one, ten = led.books[1], led.books[10]
    assert "AAAUSDT" not in one.pos and one.pos["BBBUSDT"]["side"] == -1
    gain = [c for c in ten.closed if c["symbol"] == "AAAUSDT"][0]
    assert gain["pnl"] == pytest.approx(2000 * 10 * 0.03 - 20000 * 0.00055 - 20600 * 0.00055)
    m = (10_000 - 2000 * 0.00055) / 5                                         # the second position's margin in the 1x book
    assert [c for c in one.closed if c["symbol"] == "BBBUSDT"][0]["pnl"] == pytest.approx(-m * 0.02 - m * 0.00055 - m * 0.98 * 0.00055)
    lost = futures.Book(tmp_path / "cap.jsonl", 10, 1000.0)                   # a close far beyond the liquidation price still returns nothing
    lost.write({"kind": "open", "symbol": "X", "ts": 0, "side": 1, "qty": 10.0, "entry": 100.0, "margin": 100.0, "mmr": 0.005, "liq": 90.5, "fee": 0.0})
    led._close(lost, "X", [(50.0, 1e9)], [(50.0, 1e9)], now, "t")
    assert lost.cash == pytest.approx(900.0) and lost.closed[0]["pnl"] == pytest.approx(-100.0)      # nothing came back, so no fee could be taken


def test_a_wide_spread_blocks_the_open(tmp_path):
    now = START + 10 * 60_000
    led = ledger(tmp_path, Exchange({"AAAUSDT": 100.0, "BBBUSDT": 50.0}, spread=0.02), {"AAAUSDT": 0.5}, now)
    led.step(now)
    assert not led.books[1].pos and not led.books[10].pos


def test_the_mark_price_liquidates_the_high_leverage_book_only_and_it_stays_out_that_day(tmp_path):
    now = START + 10 * 60_000
    ex = Exchange({"AAAUSDT": 100.0, "BBBUSDT": 50.0}, spread=0.0)
    led = ledger(tmp_path, ex, {"AAAUSDT": 0.5}, now)
    led.step(now)
    ex.marks["AAAUSDT"] = 90.0                                                # the 10x long dies at 90.5
    led.step(now + 600_000)
    one, ten = led.books[1], led.books[10]
    assert "AAAUSDT" in one.pos and "AAAUSDT" not in ten.pos and ten.liquidations == 1
    assert ten.cash == pytest.approx(10_000 - 2000 - 20000 * 0.00055)         # the whole margin is gone
    ex.marks["AAAUSDT"] = 95.0
    led.step(now + 1_200_000)
    assert "AAAUSDT" not in ten.pos                                           # no new position on the day of the liquidation
    signal(led, {"AAAUSDT": 0.5}, now + D)
    led.step(now + D)
    assert ten.pos["AAAUSDT"]["margin"] == pytest.approx((10_000 - 2000 - 11.0) / 5)


def test_an_hourly_low_while_the_terminal_was_off_liquidates_and_earlier_bars_do_not_count(tmp_path):
    now = START + 30 * 60_000                                                 # opened 00:30
    ex = Exchange({"AAAUSDT": 100.0, "BBBUSDT": 50.0}, spread=0.0)
    led = ledger(tmp_path, ex, {"AAAUSDT": -0.5}, now)
    ex.hours["AAAUSDT"] = [(START, 100.0, 120.0, 99.0)]                       # the spike came before the position existed
    led.step(now)
    led.step(START + 2 * H)
    assert "AAAUSDT" in led.books[10].pos
    ex.hours["AAAUSDT"] += [(START + 3 * H, 100.0, 110.0, 100.0)]             # a 10x short dies at 109.5
    back = futures.FuturesLedger(tmp_path, ex, CFG)                           # restarted later with the mark back at 100
    signal(back, {"AAAUSDT": -0.5}, START + 6 * H)
    back.step(START + 6 * H)
    assert back.books[10].liquidations == 1 and back.books[1].liquidations == 0
    assert back.books[10].closed[0]["closed_at"] == START + 4 * H


def test_a_liquidation_in_the_last_hour_keeps_the_contract_out_of_that_day_only(tmp_path):
    now = START + 22 * H + 30 * 60_000
    ex = Exchange({"AAAUSDT": 100.0, "BBBUSDT": 50.0}, spread=0.0)
    led = ledger(tmp_path, ex, {"AAAUSDT": 0.5}, now)
    led.step(now)
    ex.hours["AAAUSDT"] = [(START + 23 * H, 100.0, 100.0, 85.0)]              # between two passes the low went through the 10x price
    signal(led, {"AAAUSDT": 0.5}, START + D)
    led.step(START + D + 600_000)
    ten = led.books[10]
    assert ten.liquidations == 1 and ten.closed[0]["closed_at"] == START + D
    assert "AAAUSDT" in ten.pos                                               # the new day's signal may open it again


def test_funding_is_paid_by_longs_once_and_only_after_the_open(tmp_path):
    now = START + 10 * 60_000
    ex = Exchange({"AAAUSDT": 100.0, "BBBUSDT": 50.0}, spread=0.0)
    ex.funding["AAAUSDT"] = [(START, 0.01), (START + 8 * H, 0.0001)]          # the first one settled before the open
    ex.hours["AAAUSDT"] = [(START + 8 * H, 102.0, 102.0, 102.0)]
    led = ledger(tmp_path, ex, {"AAAUSDT": 0.5, "BBBUSDT": -0.5}, now)
    led.step(now)
    ex.funding["BBBUSDT"] = [(START + 8 * H, 0.0002)]
    led.step(START + 9 * H)
    led.step(START + 9 * H + 600_000)
    ten = led.books[10]
    assert ten.pos["AAAUSDT"]["funding"] == pytest.approx(200.0 * 102.0 * 0.0001)      # at the mark of the settlement hour
    short = ten.pos["BBBUSDT"]
    assert short["funding"] == pytest.approx(-short["qty"] * 50.0 * 0.0002) and short["funding"] < 0   # a short receives it; no bar, so the entry price
    assert ten.funding == pytest.approx(2.04 + short["funding"])
    assert ten.pos["AAAUSDT"]["margin"] == pytest.approx(ten.pos["AAAUSDT"]["posted"] - 2.04)       # settled against the position, not the free cash
    assert short["margin"] == pytest.approx(short["posted"] - short["funding"]) and short["margin"] > short["posted"]
    again = futures.FuturesLedger(tmp_path, ex, CFG)
    assert again.books[10].cash == pytest.approx(ten.cash) and again.books[10].pos["AAAUSDT"]["funded_to"] == START + 8 * H


def test_books_are_rebuilt_from_their_ledgers(tmp_path):
    now = START + 10 * 60_000
    ex = Exchange({"AAAUSDT": 100.0, "BBBUSDT": 50.0})
    led = ledger(tmp_path, ex, {"AAAUSDT": 0.5, "BBBUSDT": -0.5}, now)
    led.step(now)
    back = futures.FuturesLedger(tmp_path, ex, CFG)
    for lev in CFG["leverages"]:
        assert back.books[lev].cash == pytest.approx(led.books[lev].cash) and back.books[lev].pos == led.books[lev].pos
    assert len(back.days) == 1
    st = led.status(now)
    assert st["started"] and [b["leverage"] for b in st["books"]] == [1, 10] and st["signals"][0]["side"] == 1
    assert st["books"][1]["positions"][0]["liq"] == pytest.approx(led.books[10].pos["AAAUSDT"]["liq"])


def test_verdict_is_formed_once_from_the_1x_book(tmp_path):
    cfg = {**CFG, "start": "2027-01-01", "decide_on": "2027-01-10"}
    led = futures.FuturesLedger(tmp_path, Exchange({}), cfg)
    assert led.verdict(futures._ms("2027-01-09")) is None
    led.days = [{"day": f"2027-01-{d:02d}", "ts": 0, "equity": {"1": 10_000 - 10 * d, "10": 10_000 - 100 * d}, "held": {}} for d in range(1, 11)]
    v = led.verdict(futures._ms("2027-01-10") + 1)
    assert v["verdict"] == "기각" and v["mean"] < 0 and v["books"][1]["max_drawdown"] == pytest.approx(0.1)
    led.days = []
    assert led.verdict(futures._ms("2027-01-11"))["verdict"] == "기각"       # kept, not formed again
    thin = futures.FuturesLedger(tmp_path / "thin", Exchange({}), cfg)
    thin.days = [{"day": "2027-01-01", "ts": 0, "equity": {"1": 10_100, "10": 11_000}, "held": {}}]
    assert thin.verdict(futures._ms("2027-01-10"))["verdict"] == "데이터 부족"
