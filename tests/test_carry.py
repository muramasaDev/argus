"""EXP-040: the weekly formation, fills, measured cost, funding and verdict of the carry paper book, against a fake exchange."""
import json

import pytest

from argus.live import carry

START = carry._ms("2027-01-04")
H, D, W = carry.HOUR_MS, carry.DAY_MS, carry.WEEK_MS
CFG = carry.CONFIG
OLD = START - 400 * D


class Exchange:
    """Answers the five public endpoints. Symbol j pays (j - 20) hundred-thousandths every eight hours unless told otherwise."""

    def __init__(self, n=60, spread=0.0004):
        self.names = [f"S{j:02d}USDT" for j in range(n)]
        self.rate = {s: (j - 20) * 1e-5 for j, s in enumerate(self.names)}
        self.mark = {s: 100.0 for s in self.names}
        self.status = {s: "Trading" for s in self.names}
        self.launch = {s: OLD for s in self.names}
        self.turnover = {s: 5e6 for s in self.names}
        self.depth = {s: 1e6 for s in self.names}       # size at the one level of each side
        self.kind: dict[str, str] = {}                  # symbolType of a contract; absent means an ordinary crypto contract
        self.extra: list[dict] = []                     # other instruments, given whole
        self.no_funding: set[str] = set()
        self.broken: set[str] = set()                   # funding history raises
        self.spread, self.calls = spread, []

    def __call__(self, path, params):
        self.calls.append((path, params.get("symbol")))
        s = params.get("symbol")
        if path == "instruments-info":
            rows = [{"symbol": x, "status": self.status[x], "contractType": "LinearPerpetual", "quoteCoin": "USDT", "launchTime": str(self.launch[x]), "symbolType": self.kind.get(x, "")} for x in self.names] + self.extra
            half = len(rows) // 2                       # two pages, to exercise the cursor
            return {"list": rows[half:], "nextPageCursor": ""} if params.get("cursor") else {"list": rows[:half], "nextPageCursor": "next"}
        if path == "tickers":
            names = self.names + [x["symbol"] for x in self.extra]
            return {"list": [{"symbol": x, "markPrice": str(self.mark.get(x, 100.0)), "bid1Price": "", "ask1Price": "", "turnover24h": str(self.turnover.get(x, 5e6))} for x in names]}
        if path == "funding/history":
            if s in self.broken:
                raise OSError("down")
            if s in self.no_funding:
                return {"list": []}
            first = -(-(params["startTime"]) // (8 * H)) * 8 * H
            ts = [t for t in range(first, params["endTime"] + 1, 8 * H)]
            return {"list": [{"fundingRateTimestamp": str(t), "fundingRate": str(self.rate.get(s, 0.0))} for t in ts][::-1][:params["limit"]]}
        if path == "orderbook":
            m = self.mark[s]
            return {"a": [[str(m * (1 + self.spread / 2)), str(self.depth[s])]], "b": [[str(m * (1 - self.spread / 2)), str(self.depth[s])]]}
        if path == "mark-price-kline":
            m = self.mark[s]
            return {"list": [[str(t), str(m), str(m), str(m), str(m)] for t in range(params["start"], params["end"] + 1, H)][::-1][:1000]}
        raise AssertionError(path)


def events(tmp_path, kind=None):
    p = tmp_path / "ledger.jsonl"
    rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []
    return [r for r in rows if kind is None or r["kind"] == kind]


def test_week_starts_on_monday_and_the_registered_start_is_one():
    assert carry.week_start(START) == START and carry.week_start(START + 6 * D + 23 * H) == START and carry.week_start(START - 1) == START - W
    assert START == 1799020800000 and carry._day(START) == "2027-01-04"


def test_nothing_happens_and_nothing_is_written_before_the_start(tmp_path):
    ex = Exchange()
    led = carry.CarryLedger(tmp_path, ex, CFG)
    led.step(START - 1)
    assert ex.calls == [] and not any(tmp_path.iterdir()) and led.note == "2027-01-04 00:00 UTC 시작 대기"
    assert led.status(START - 1) == {"id": "EXP-040", "rule": carry.RULE, "equal_weight": False, "innovation": True, "start": "2027-01-04", "decide_on": "2027-12-31", "note": led.note,
                                     "seed": 10_000.0, "fee": 0.00055, "fee_innovation": 0.0011, "assumed_cost": 0.0015, "started": False}


def test_the_week_is_formed_once_and_only_after_five_past_midnight_on_monday(tmp_path):
    ex = Exchange()
    led = carry.CarryLedger(tmp_path, ex, CFG)
    led.step(START + 4 * 60_000)
    assert events(tmp_path) == []
    led.step(START + 5 * 60_000)
    form = events(tmp_path, "form")
    assert len(form) == 1 and form[0]["week"] == "2027-01-04" and form[0]["eligible"] == 60 and form[0]["k"] == 6 and form[0]["instruments"] == 60
    assert form[0]["longs"] == [f"S{j:02d}USDT" for j in range(6)] and form[0]["shorts"] == [f"S{j:02d}USDT" for j in range(54, 60)]
    assert {s: p["side"] for s, p in led.book.pos.items()} == {**{s: 1 for s in form[0]["longs"]}, **{s: -1 for s in form[0]["shorts"]}}
    n = len(events(tmp_path))
    led.step(START + 15 * 60_000)
    led.step(START + 3 * D + 10 * 60_000)
    assert len(events(tmp_path, "form")) == 1 and len(events(tmp_path, "open")) == 12 and len(events(tmp_path)) > n       # only funding was added
    late = carry.CarryLedger(tmp_path / "late", Exchange(), CFG)
    late.step(START + W + 2 * D)                         # the machine was off on Monday: the week is formed at the first pass
    assert [f["week"] for f in events(tmp_path / "late", "form")] == ["2027-01-11"]


def test_eligibility_needs_trading_status_age_turnover_an_allowed_base_and_funding(tmp_path):
    ex = Exchange(n=56)
    ex.status["S00USDT"] = "Closed"
    ex.launch["S01USDT"] = START - 179 * D
    ex.turnover["S02USDT"] = 999_999.0
    ex.no_funding.add("S03USDT")
    ex.extra = [{"symbol": "USDCUSDT", "status": "Trading", "contractType": "LinearPerpetual", "quoteCoin": "USDT", "launchTime": str(OLD)},
                {"symbol": "BTCPERP", "status": "Trading", "contractType": "LinearPerpetual", "quoteCoin": "USDC", "launchTime": str(OLD)},
                {"symbol": "BTCUSDT-26MAR27", "status": "Trading", "contractType": "LinearFutures", "quoteCoin": "USDT", "launchTime": str(OLD)}]
    now = START + 5 * 60_000
    names = carry.eligible(carry.instruments(ex), carry.tickers(ex), now, CFG)
    assert names == [f"S{j:02d}USDT" for j in range(3, 56)]                     # funding is asked for afterwards
    led = carry.CarryLedger(tmp_path, ex, CFG)
    led.step(now)
    form = events(tmp_path, "form")[0]
    assert (form["instruments"], form["candidates"], form["eligible"], form["k"]) == (59, 53, 52, 5) and form["longs"][0] == "S04USDT"


def test_under_fifty_closes_everything_and_opens_nothing(tmp_path):
    ex = Exchange()
    led = carry.CarryLedger(tmp_path, ex, CFG)
    led.step(START + 5 * 60_000)
    assert len(led.book.pos) == 12
    for s in ex.names[:11]:
        ex.turnover[s] = 0.0
    led.step(START + W + 5 * 60_000)
    assert led.book.pos == {} and len(events(tmp_path, "close")) == 12 and len(events(tmp_path, "open")) == 12
    skip = [e for e in events(tmp_path, "skip") if e["symbol"] is None]
    assert len(skip) == 1 and "49" in skip[0]["reason"]
    form = events(tmp_path, "form")[-1]
    assert (form["week"], form["k"], form["longs"], form["shorts"], form["closed"], form["opened"]) == ("2027-01-11", 0, [], [], 12, 0)


def test_an_outage_of_the_funding_history_postpones_the_week_instead_of_emptying_the_book(tmp_path):
    ex = Exchange()
    led = carry.CarryLedger(tmp_path, ex, CFG)
    led.step(START + 5 * 60_000)
    ex.broken = set(ex.names[10:40])
    with pytest.raises(RuntimeError):
        led.step(START + W + 5 * 60_000)
    assert len(led.book.pos) == 12 and len(events(tmp_path, "form")) == 1
    ex.broken = set()
    led.step(START + W + 15 * 60_000)
    assert len(events(tmp_path, "form")) == 2 and len(led.book.pos) == 12


def test_stayers_are_left_alone_leavers_are_closed_and_joiners_get_half_the_equity_over_k(tmp_path):
    ex = Exchange()
    led = carry.CarryLedger(tmp_path, ex, CFG)
    led.step(START + 5 * 60_000)
    first = {e["symbol"]: e for e in events(tmp_path, "open")}
    assert all(e["notional"] == pytest.approx(10_000 * 0.5 / 6) for e in first.values())
    ex.rate["S00USDT"], ex.rate["S30USDT"] = 0.0, -1e-3           # S00 leaves the long leg, S30 joins it
    ex.rate["S59USDT"] = -2e-3                                    # S59 crosses from the short leg to the long leg; S05 drops out, S53 joins the shorts
    led.step(START + W + 5 * 60_000)
    form = events(tmp_path, "form")[-1]
    assert sorted(form["longs"]) == ["S01USDT", "S02USDT", "S03USDT", "S04USDT", "S30USDT", "S59USDT"]
    assert sorted(form["shorts"]) == [f"S{j}USDT" for j in range(53, 59)]
    assert (form["kept"], form["opened"], form["closed"]) == (9, 3, 3)
    closed = {e["symbol"] for e in events(tmp_path, "close")}
    assert closed == {"S00USDT", "S05USDT", "S59USDT"}
    opened = [e for e in events(tmp_path, "open") if e["ts"] > START + W]
    assert {(e["symbol"], e["side"]) for e in opened} == {("S30USDT", 1), ("S59USDT", 1), ("S53USDT", -1)}
    assert len({e["notional"] for e in opened}) == 1
    assert led.book.pos["S01USDT"]["opened_at"] == START + 5 * 60_000 and led.book.pos["S01USDT"]["qty"] == first["S01USDT"]["qty"]
    assert led.book.pos["S59USDT"]["side"] == 1 and led.book.target["S59USDT"] == 1


def test_fill_fee_and_one_way_cost_come_from_the_book_that_was_walked(tmp_path):
    ex = Exchange(spread=0.002)
    led = carry.CarryLedger(tmp_path, ex, CFG)
    led.step(START + 5 * 60_000)
    n = 10_000 * 0.5 / 6
    long, short = [next(e for e in events(tmp_path, "open") if e["symbol"] == s) for s in ("S00USDT", "S59USDT")]
    assert (long["mid"], long["ask"], long["bid"]) == pytest.approx((100.0, 100.1, 99.9))
    assert long["price"] == pytest.approx(100.1) and long["qty"] == pytest.approx(n / 100.1) and long["fee"] == pytest.approx(n * 0.00055)
    assert short["price"] == pytest.approx(99.9) and short["qty"] == pytest.approx(n / 99.9)
    fills, cost = led.book.cost()
    assert fills == 12 and cost == pytest.approx(0.00055 + 0.001)             # the fee and half the spread
    assert led.book.fees == pytest.approx(12 * n * 0.00055) and led.book.cash == pytest.approx(10_000 - 12 * n * 0.00055)
    assert led.book.equity({s: 100.0 for s in ex.names}) == pytest.approx(10_000 - 12 * n * 0.00055 - 12 * n * 0.001, rel=1e-6)
    st = led.status(START + 6 * 60_000)
    assert st["started"] and st["fills"] == 12 and st["cost"] == pytest.approx(0.00155) and st["held"] == 12 and st["last_form"]["k"] == 6
    assert [p["side"] for p in st["positions"]] == [1] * 6 + [-1] * 6 and st["positions"][0]["signal"] == pytest.approx(21 * -20e-5)


def test_a_book_too_thin_is_skipped_and_written_down(tmp_path):
    ex = Exchange()
    ex.depth["S02USDT"] = 1.0                                     # 100 USDT a side: not enough for 833
    led = carry.CarryLedger(tmp_path, ex, CFG)
    led.step(START + 5 * 60_000)
    skip = events(tmp_path, "skip")
    assert [(e["symbol"], e["reason"], e["side"]) for e in skip] == [("S02USDT", "호가 부족", 1)] and "S02USDT" not in led.book.pos
    assert events(tmp_path, "form")[0]["opened"] == 11 and led.book.skips == 1
    ex.depth["S02USDT"], ex.depth["S00USDT"] = 1e6, 1.0
    ex.rate["S00USDT"] = 0.0                                      # S00 must go next week and cannot
    led.step(START + W + 5 * 60_000)
    led.step(START + W + 15 * 60_000)
    again = [e for e in events(tmp_path, "skip") if e["symbol"] == "S00USDT"]
    assert len(again) == 1 and again[0]["reason"] == "닫는 호가 부족" and "S00USDT" in led.book.pos      # tried twice, written once that day
    ex.depth["S00USDT"] = 1e6
    led.step(START + W + 25 * 60_000)
    assert "S00USDT" not in led.book.pos and events(tmp_path, "close")[-1]["symbol"] == "S00USDT"


def test_funding_is_paid_by_longs_received_by_shorts_once_and_only_after_the_open(tmp_path):
    ex = Exchange()
    ex.rate["S00USDT"], ex.rate["S59USDT"] = -3e-4, 5e-4
    led = carry.CarryLedger(tmp_path, ex, CFG)
    opened = START + 5 * 60_000
    led.step(opened)
    assert events(tmp_path, "funding") == []                      # the 00:00 settlement was before the open
    led.step(START + D + 5 * 60_000)                              # 08:00, 16:00 and 00:00 have settled
    rows = [e for e in events(tmp_path, "funding") if e["symbol"] == "S00USDT"]
    q = led.book.pos["S00USDT"]["qty"]
    assert [e["settled_at"] for e in rows] == [START + 8 * H, START + 16 * H, START + 24 * H] and all(e["mark"] == 100.0 for e in rows)
    assert rows[0]["paid"] == pytest.approx(q * 100.0 * -3e-4) and led.book.pos["S00USDT"]["funding"] == pytest.approx(3 * q * 100.0 * -3e-4)
    short = led.book.pos["S59USDT"]
    assert short["funding"] == pytest.approx(-3 * short["qty"] * 100.0 * 5e-4) and short["funding"] < 0       # a short is paid positive funding
    total, cash = led.book.funding, led.book.cash
    assert total == pytest.approx(sum(p["funding"] for p in led.book.pos.values())) and total < 0
    assert cash == pytest.approx(10_000 - led.book.fees - total)
    led.step(START + D + 15 * 60_000)
    again = carry.CarryLedger(tmp_path, ex, CFG)                  # a restart on the same day settles nothing twice
    again.step(START + D + 25 * 60_000)
    assert len([e for e in events(tmp_path, "funding") if e["symbol"] == "S00USDT"]) == 3 and again.book.funding == pytest.approx(total)
    assert led.status(START + D + 30 * 60_000)["funding_income"] == pytest.approx(-total)


def test_a_day_is_recorded_once_after_it_ends_and_never_for_a_day_before_the_start(tmp_path):
    ex = Exchange()
    led = carry.CarryLedger(tmp_path, ex, CFG)
    led.step(START + 5 * 60_000)
    assert not (tmp_path / "days.jsonl").exists()                 # the day before the start is not written
    led.step(START + D + 5 * 60_000)
    led.step(START + D + 15 * 60_000)
    led.step(START + 2 * D + 12 * H)                              # a first pass at noon is too late to stand for the close of the 5th
    days = [json.loads(x) for x in (tmp_path / "days.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [d["day"] for d in days] == ["2027-01-04"] and days[0]["held"] == 12 and days[0]["equity"] == pytest.approx(led.days[0]["equity"])


def test_restore_from_the_ledger_equals_the_live_state(tmp_path):
    ex = Exchange()
    led = carry.CarryLedger(tmp_path, ex, CFG)
    led.step(START + 5 * 60_000)
    led.step(START + D + 5 * 60_000)
    ex.rate["S00USDT"] = 0.0
    ex.mark["S01USDT"] = 104.0
    led.step(START + W + 5 * 60_000)
    again = carry.CarryLedger(tmp_path, ex, CFG)
    a, b = led.book, again.book
    assert (b.cash, b.fees, b.funding, b.closed, b.skips) == pytest.approx((a.cash, a.fees, a.funding, a.closed, a.skips))
    assert b.pos == a.pos and b.target == a.target and b.formed == a.formed and b.fills == a.fills and again.days == led.days
    calls = len(ex.calls)
    again.step(START + W + 15 * 60_000)                           # the week is already formed: one ticker request and no order book
    assert len(ex.calls) == calls + 1 + len(b.pos) and len(events(tmp_path, "form")) == 2       # plus one funding question a position, asked once a day and after a restart


def test_verdict_has_three_cases_and_is_kept(tmp_path):
    end = carry._ms("2027-12-31") + H

    def book(root, n, slip):
        led = carry.CarryLedger(root, Exchange(), {**CFG, "min_fills": 4})
        for i in range(n):
            led.book.write({"kind": "open", "symbol": f"X{i}", "ts": START + i, "side": 1, "qty": 1.0, "price": 100.0 * (1 + slip), "mid": 100.0,
                            "bid": 99.9, "ask": 100.1, "notional": 100.0 * (i + 1), "fee": 0.055 * (i + 1), "signal": 0.0})
        return led

    few = book(tmp_path / "few", 3, 0.0)
    assert few.verdict(end - D) is None
    assert few.verdict(end)["verdict"] == "데이터 부족"
    ok = book(tmp_path / "ok", 4, 0.00095)
    v = ok.verdict(end)
    assert v["verdict"] == "비용 가정 성립" and v["cost"] == pytest.approx(0.0015) and v["fills"] == 4
    bad = book(tmp_path / "bad", 4, 0.001)
    assert bad.verdict(end)["verdict"] == "비용 가정 불성립"
    bad.book.write({"kind": "open", "symbol": "LATE", "ts": carry._ms("2028-01-03"), "side": 1, "qty": 1.0, "price": 100.0, "mid": 100.0, "bid": 99.9,
                    "ask": 100.1, "notional": 1e9, "fee": 0.0, "signal": 0.0})
    assert bad.verdict(end + 30 * D)["verdict"] == "비용 가정 불성립" and json.loads((tmp_path / "bad" / "verdict.json").read_text(encoding="utf-8"))["fills"] == 4
    mixed = book(tmp_path / "mixed", 4, 0.0)                      # weighted by the notional: one large costly fill outweighs four cheap ones
    mixed.book.write({"kind": "open", "symbol": "BIG", "ts": START + 9, "side": 1, "qty": 1.0, "price": 101.0, "mid": 100.0, "bid": 99.0, "ask": 101.0,
                      "notional": 100_000.0, "fee": 55.0, "signal": 0.0})
    assert mixed.verdict(end)["cost"] == pytest.approx(0.00055 + 0.01 * 100_000 / 101_000) and mixed.verdict(end)["verdict"] == "비용 가정 불성립"


def test_funding_history_is_paged_past_two_hundred_rows():
    ex = Exchange()
    rows = carry.fundings(ex, "S00USDT", START, START + 250 * 8 * H)
    assert len(rows) == 250 and rows[0][0] == START + 8 * H and rows[-1][0] == START + 250 * 8 * H and len({t for t, _ in rows}) == 250


# ---- EXP-043: the same book traded back to equal weight at each formation ----

EW = carry.EW_CONFIG
FIRST, SECOND = START + 5 * 60_000, START + W + 5 * 60_000


def test_the_equal_weight_config_differs_in_two_keys_and_its_book_is_its_own(tmp_path):
    assert {k: v for k, v in EW.items() if k not in ("id", "equal_weight")} == {k: v for k, v in CFG.items() if k != "id"}
    assert EW["id"] == "EXP-043" and EW["equal_weight"] is True and "equal_weight" not in CFG
    a, b = carry.CarryLedger(tmp_path / "carry", Exchange(), CFG), carry.CarryLedger(tmp_path / "carry-ew", Exchange(), EW)
    a.step(FIRST), b.step(FIRST)
    first = [events(tmp_path / x) for x in ("carry", "carry-ew")]
    assert first[1][-1].pop("resized") == 0 and first[0] == first[1]      # with nothing held yet the first week is the same book
    assert a.status(FIRST)["equal_weight"] is False and b.status(FIRST)["equal_weight"] is True and "동일가중" in b.status(FIRST)["rule"]


def test_a_stayer_that_grew_is_cut_back_and_one_that_shrank_is_topped_up_by_the_difference_only(tmp_path):
    ex = Exchange()
    led = carry.CarryLedger(tmp_path, ex, EW)
    led.step(FIRST)
    q0 = {s: p["qty"] for s, p in led.book.pos.items()}
    ex.mark["S01USDT"], ex.mark["S02USDT"] = 150.0, 80.0          # two longs: one grew by half, one lost a fifth
    led.step(SECOND)
    form = events(tmp_path, "form")[-1]
    assert (form["kept"], form["opened"], form["closed"], form["resized"]) == (12, 0, 0, 12)
    size = {e["symbol"]: e for e in events(tmp_path, "resize")}
    target = size["S01USDT"]["target"]
    assert len({e["target"] for e in size.values()}) == 1
    for s, p in led.book.pos.items():
        assert p["qty"] * ex.mark[s] == pytest.approx(target, rel=1e-4)                      # this week's size; a top-up is bought at the ask
    cut, add = size["S01USDT"], size["S02USDT"]
    assert cut["dqty"] < 0 and cut["price"] == pytest.approx(150 * (1 - 0.0002)) and cut["notional"] == pytest.approx(q0["S01USDT"] * 150 - target, rel=1e-3)
    assert add["dqty"] > 0 and add["price"] == pytest.approx(80 * (1 + 0.0002)) and add["notional"] == pytest.approx(target - q0["S02USDT"] * 80, rel=1e-6)
    assert cut["fee"] == pytest.approx(cut["notional"] * 0.00055) and add["fee"] == pytest.approx(add["notional"] * 0.00055)
    assert led.book.pos["S01USDT"]["entry"] == pytest.approx(100 * 1.0002)                   # a cut keeps the entry and realises its share
    first = 100 * 1.0002
    assert led.book.pos["S02USDT"]["entry"] == pytest.approx((first * q0["S02USDT"] + add["price"] * add["dqty"]) / (q0["S02USDT"] + add["dqty"]))
    assert led.book.resized == 12 and led.book.resized_value == pytest.approx(sum(e["notional"] for e in size.values()))


def test_resizing_moves_the_equity_by_its_fee_and_its_distance_from_the_mid_only(tmp_path):
    ex = Exchange()
    a, b = carry.CarryLedger(tmp_path / "a", ex, CFG), carry.CarryLedger(tmp_path / "b", ex, EW)
    a.step(FIRST), b.step(FIRST)
    ex.mark["S01USDT"], ex.mark["S58USDT"] = 150.0, 60.0
    a.step(SECOND), b.step(SECOND)
    rows = [json.loads(x) for x in (tmp_path / "b" / "ledger.jsonl").read_text(encoding="utf-8").splitlines()]
    paid = sum(e["fee"] + e["notional"] * 0.0002 for e in rows if e["kind"] == "resize")
    assert a.book.equity(a.marks) - b.book.equity(b.marks) == pytest.approx(paid, rel=1e-3)
    assert not [e for e in events(tmp_path / "a") if e["kind"] == "resize"] and a.book.resized == 0


def test_a_resize_that_finds_no_depth_is_written_down_and_the_position_is_left(tmp_path):
    ex = Exchange()
    led = carry.CarryLedger(tmp_path, ex, EW)
    led.step(FIRST)
    before = led.book.pos["S02USDT"]["qty"]
    ex.mark["S02USDT"], ex.depth["S02USDT"] = 50.0, 0.001          # it must be topped up and the book cannot carry it
    led.step(SECOND)
    skip = [e for e in events(tmp_path, "skip") if e["symbol"] == "S02USDT"]
    assert len(skip) == 1 and skip[0]["reason"] == "크기 맞춤 호가 부족" and skip[0]["side"] == 1
    assert led.book.pos["S02USDT"]["qty"] == before and events(tmp_path, "form")[-1]["resized"] == 11


def test_the_equal_weight_book_restores_from_its_ledger_and_reports_what_it_resized(tmp_path):
    ex = Exchange()
    led = carry.CarryLedger(tmp_path, ex, EW)
    led.step(FIRST)
    ex.mark["S01USDT"], ex.mark["S57USDT"] = 130.0, 120.0
    led.step(SECOND)
    led.step(SECOND + D)                                           # the day record carries the largest weight
    again = carry.CarryLedger(tmp_path, ex, EW)
    assert again.book.cash == pytest.approx(led.book.cash) and again.book.resized == led.book.resized
    assert {s: (p["qty"], p["entry"]) for s, p in again.book.pos.items()} == {s: (p["qty"], p["entry"]) for s, p in led.book.pos.items()}
    st = led.status(SECOND + D)
    assert st["resized"] == 12 and st["resized_value"] > 0 and 0.07 < st["top_weight"] < 0.10
    assert led.days and 0.07 < led.days[-1]["top_weight"] < 0.10


# ---- corrections made before the record began: only crypto contracts, and the Innovation Zone's own fee ----

def test_perpetuals_on_stocks_funds_commodities_and_currencies_are_never_ranked(tmp_path):
    ex = Exchange()
    ex.kind.update({"S00USDT": "stock", "S01USDT": "ETF", "S59USDT": "commodity", "S58USDT": "forex", "S02USDT": "innovation"})
    led = carry.CarryLedger(tmp_path, ex, CFG)
    led.step(FIRST)
    form = events(tmp_path, "form")[-1]
    held = set(form["longs"]) | set(form["shorts"])
    assert form["eligible"] == 56 and not held & {"S00USDT", "S01USDT", "S59USDT", "S58USDT"}
    assert "S02USDT" in form["longs"]                              # a crypto contract in the Innovation Zone stays in the universe


def test_a_contract_in_the_innovation_zone_pays_its_own_fee_on_every_fill_and_the_cost_counts_it(tmp_path):
    ex = Exchange()
    ex.kind["S01USDT"] = "innovation"
    led = carry.CarryLedger(tmp_path, ex, EW)
    led.step(FIRST)
    opened = {e["symbol"]: e for e in events(tmp_path, "open")}
    assert opened["S01USDT"]["fee"] == pytest.approx(opened["S01USDT"]["notional"] * 0.0011) and opened["S01USDT"]["zone"] == "innovation"
    assert opened["S02USDT"]["fee"] == pytest.approx(opened["S02USDT"]["notional"] * 0.00055) and opened["S02USDT"]["zone"] == ""
    n, cost = led.book.cost()
    assert n == 12 and cost == pytest.approx((11 * 0.00055 + 0.0011) / 12 + 0.0002)
    ex.mark["S01USDT"] = 150.0
    ex.rate["S02USDT"] = 0.0                                       # S02 leaves
    led.step(SECOND)
    cut = next(e for e in events(tmp_path, "resize") if e["symbol"] == "S01USDT")
    assert cut["fee"] == pytest.approx(cut["notional"] * 0.0011)
    again = carry.CarryLedger(tmp_path, ex, EW)                    # after a restart the zone comes from the position
    assert again.kinds == {} and again._fee("S01USDT") == 0.0011 and again._fee("S03USDT") == 0.00055
    assert again.book.cost()[1] == pytest.approx(led.book.cost()[1])


def test_a_contract_moved_into_the_zone_pays_the_new_fee_from_the_next_formation(tmp_path):
    ex = Exchange()
    led = carry.CarryLedger(tmp_path, ex, CFG)
    led.step(FIRST)
    ex.kind["S00USDT"] = "innovation"
    ex.rate["S00USDT"] = 0.0                                       # it also leaves, so it is closed at the second formation
    led.step(SECOND)
    close = next(e for e in events(tmp_path, "close") if e["symbol"] == "S00USDT")
    assert close["fee"] == pytest.approx(close["notional"] * 0.0011)


# ---- EXP-047: the equal-weight book without the contracts of the Innovation Zone ----

CORE = carry.CORE_CONFIG


def test_the_core_book_is_the_equal_weight_book_with_one_difference():
    assert {k: v for k, v in CORE.items() if k not in ("id", "crypto_kinds")} == {k: v for k, v in EW.items() if k not in ("id", "crypto_kinds")}
    assert CORE["id"] == "EXP-047" and CORE["crypto_kinds"] == [""] and EW["crypto_kinds"] == ["", "innovation"]


def test_the_core_book_never_ranks_a_contract_of_the_innovation_zone_and_says_so(tmp_path):
    ex = Exchange()
    ex.kind.update({"S00USDT": "innovation", "S59USDT": "innovation", "S30USDT": "innovation"})
    led = carry.CarryLedger(tmp_path, ex, CORE)
    head = led.status(START - 1)
    assert head["id"] == "EXP-047" and head["innovation"] is False and head["equal_weight"] is True and head["rule"].endswith("혁신 구역 제외")
    led.step(FIRST)
    form = events(tmp_path, "form")[-1]
    held = set(form["longs"]) | set(form["shorts"])
    assert form["eligible"] == 57 and not held & {"S00USDT", "S59USDT", "S30USDT"}
    assert all(e["fee"] == pytest.approx(e["notional"] * 0.00055) for e in events(tmp_path, "open"))


def test_a_held_contract_moved_into_the_zone_is_closed_at_the_next_formation_at_the_zone_fee(tmp_path):
    ex = Exchange()
    led = carry.CarryLedger(tmp_path, ex, CORE)
    led.step(FIRST)
    assert "S00USDT" in events(tmp_path, "form")[-1]["longs"]
    ex.kind["S00USDT"] = "innovation"                              # its funding still ranks it lowest, but it may no longer be ranked
    led.step(SECOND)
    close = next(e for e in events(tmp_path, "close") if e["symbol"] == "S00USDT")
    assert close["fee"] == pytest.approx(close["notional"] * 0.0011)
    assert "S00USDT" not in led.book.pos and "S00USDT" not in events(tmp_path, "form")[-1]["longs"]

