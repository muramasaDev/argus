"""EXP-049: pairs of a coin bought and its perpetual sold, in four leverage tiers, against a fake exchange."""
import json

import pytest

from argus.live import carry, hedge

START = carry._ms("2027-01-04")
H, D, W = carry.HOUR_MS, carry.DAY_MS, carry.WEEK_MS
CFG = hedge.CONFIG
OLD = START - 400 * D
T0 = START + 6 * 60_000          # the first pass after five past midnight on the first Monday
LEVS = CFG["leverages"]


class Exchange:
    """Spot and perpetual of the same sixty names. Perpetual j pays (j - 20) hundred-thousandths every eight hours unless told otherwise."""

    def __init__(self, n=60, spread=0.0004):
        self.names = [f"S{j:02d}USDT" for j in range(n)]
        self.rate = {s: (j - 20) * 1e-5 for j, s in enumerate(self.names)}
        self.mark = {s: 100.0 for s in self.names}          # perpetual
        self.last = {s: 100.0 for s in self.names}          # spot
        self.launch = {s: OLD for s in self.names}
        self.turnover = {s: 5e6 for s in self.names}
        self.spot_turnover = {s: 5e6 for s in self.names}
        self.spot_since = {s: OLD for s in self.names}
        self.spot_names = set(self.names)
        self.depth = {s: 1e6 for s in self.names}
        self.spot_depth = {s: 1e6 for s in self.names}
        self.kind: dict[str, str] = {}
        self.adventure: set[str] = set()
        self.max_leverage: dict[str, str] = {}              # the exchange's limit on a contract; absent means none is given
        self.high: dict[str, dict[int, float]] = {}         # hourly highs of the mark price that differ from the mark
        self.broken: set[str] = set()                       # funding history raises
        self.spread, self.calls = spread, []

    def __call__(self, path, params):
        s, spot = params.get("symbol"), params.get("category") == "spot"
        self.calls.append((path, params.get("category"), s))
        if path == "instruments-info" and spot:
            return {"list": [{"symbol": x, "quoteCoin": "USDT", "status": "Trading", "innovation": "1" if x in self.adventure else "0"} for x in sorted(self.spot_names)], "nextPageCursor": ""}
        if path == "instruments-info":
            return {"list": [{"symbol": x, "status": "Trading", "contractType": "LinearPerpetual", "quoteCoin": "USDT", "launchTime": str(self.launch[x]),
                              "symbolType": self.kind.get(x, ""), **({"leverageFilter": {"maxLeverage": self.max_leverage[x]}} if x in self.max_leverage else {})}
                             for x in self.names], "nextPageCursor": ""}
        if path == "tickers" and spot:
            return {"list": [{"symbol": x, "lastPrice": str(self.last[x]), "bid1Price": str(self.last[x]), "ask1Price": str(self.last[x]), "turnover24h": str(self.spot_turnover[x])}
                             for x in sorted(self.spot_names)]}
        if path == "tickers":
            return {"list": [{"symbol": x, "markPrice": str(self.mark[x]), "bid1Price": "", "ask1Price": "", "turnover24h": str(self.turnover[x])} for x in self.names]}
        if path == "kline":
            return {"list": [["0"] * 7] if self.spot_since[s] <= params["end"] else []}
        if path == "funding/history":
            if s in self.broken:
                raise OSError("down")
            first = -(-(params["startTime"]) // (8 * H)) * 8 * H
            return {"list": [{"fundingRateTimestamp": str(t), "fundingRate": str(self.rate[s])} for t in range(first, params["endTime"] + 1, 8 * H)][::-1][:params["limit"]]}
        if path == "orderbook":
            m, size = (self.last[s], self.spot_depth[s]) if spot else (self.mark[s], self.depth[s])
            return {"a": [[str(m * (1 + self.spread / 2)), str(size)]], "b": [[str(m * (1 - self.spread / 2)), str(size)]]}
        if path == "mark-price-kline":
            m, hi = self.mark[s], self.high.get(s, {})
            return {"list": [[str(t), str(m), str(hi.get(t, m)), str(m), str(m)] for t in range(params["start"], params["end"] + 1, H)][::-1][:1000]}
        if path == "risk-limit":
            return {"list": [{"isLowestRisk": 1, "maintenanceMargin": "0.01"}]}
        raise AssertionError(path)


def book_of(tmp_path, ex, cfg=CFG):
    return hedge.HedgeLedger(tmp_path, get=ex, cfg=cfg)


def rows(tmp_path, lev, kind=None):
    p = tmp_path / f"x{lev}" / "ledger.jsonl"
    out = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []
    return [r for r in out if kind is None or r["kind"] == kind]


def size_of(lev, pairs=6, equity=CFG["seed"]):
    return equity * (1 - CFG["cash_buffer"]) / (pairs * (1 + 1 / lev))


def test_the_arithmetic_of_a_leg_and_of_the_liquidation_price():
    assert hedge.leg_size(10_000, 6, 1, 0.0) == pytest.approx(10_000 / 12)
    assert hedge.leg_size(10_000, 6, 10, 0.0) == pytest.approx(10_000 / 6.6)
    assert hedge.liquidation_price(100.0, 2.0, 20.0, 0.01) == pytest.approx(109.0)       # a short at ten times: one tenth above, less the maintenance margin
    assert hedge.liquidation_price(100.0, 2.0, 200.0, 0.01) == pytest.approx(199.0)      # at one times the price has to double


def test_nothing_happens_and_nothing_is_written_before_the_start(tmp_path):
    ex = Exchange()
    led = book_of(tmp_path, ex)
    led.step(START - 1)
    assert "시작 대기" in led.note and ex.calls == [] and not list(tmp_path.iterdir())
    assert led.status(START - 1) == {**{k: led.status(START - 1)[k] for k in ("id", "rule", "leverages", "start", "decide_on", "note", "seed", "fee", "fee_spot", "fee_innovation", "assumed_cost")}, "started": False}


def test_the_first_monday_opens_the_top_tenth_in_every_tier_at_that_tiers_size(tmp_path):
    led = book_of(tmp_path, Exchange())
    led.step(START + 60_000)                     # before five past: nothing yet
    assert all(not b.formed for b in led.books.values())
    led.step(T0)
    top = [f"S{j}USDT" for j in range(54, 60)]
    for lev, b in led.books.items():
        size, form = size_of(lev), rows(tmp_path, lev, "form")[0]
        assert sorted(b.pos) == top and (form["eligible"], form["k"], form["pairs"], form["opened"], form["closed"]) == (60, 6, 6, 6, 0)
        p = b.pos["S59USDT"]
        assert p["sqty"] == pytest.approx(size / 100.02) and p["pqty"] == pytest.approx(size / 99.98) and p["margin"] == pytest.approx(size / lev)
        spent = 6 * (size + size / lev + size * (CFG["fee_spot"] + CFG["fee"]))
        assert b.cash == pytest.approx(CFG["seed"] - spent) and 0 < b.cash < 0.01 * CFG["seed"]
        ev = rows(tmp_path, lev, "open")[0]["perp"]
        assert ev["liq"] == pytest.approx(99.98 * (1 + 1 / lev) - 0.01 * 99.98)
    led.step(T0 + 600_000)                       # the week is formed once
    assert all(len(rows(tmp_path, lev, "form")) == 1 for lev in LEVS)


def test_the_measured_cost_is_the_fee_and_half_the_spread_of_each_leg(tmp_path):
    led = book_of(tmp_path, Exchange(spread=0.0004))
    led.step(T0)
    n, cost = led.books[1].cost()
    assert n == 12 and cost == pytest.approx((CFG["fee_spot"] + 0.0002 + CFG["fee"] + 0.0002) / 2, rel=1e-3)


def test_a_pair_needs_a_spot_market_that_is_old_and_busy_enough_and_a_crypto_perpetual(tmp_path):
    ex = Exchange()
    ex.spot_names.discard("S59USDT")             # no spot market
    ex.spot_turnover["S58USDT"] = 5e5            # spot too thin
    ex.spot_since["S57USDT"] = START - 30 * D    # spot listed a month ago
    ex.kind["S56USDT"] = "stock"                 # not a crypto contract
    led = book_of(tmp_path, ex)
    led.step(T0)
    form = rows(tmp_path, 1, "form")[0]
    assert form["eligible"] == 56 and form["k"] == 5 and sorted(led.books[1].pos) == [f"S{j}USDT" for j in range(51, 56)]


def test_a_pair_is_opened_with_both_legs_or_not_at_all(tmp_path):
    ex = Exchange()
    ex.spot_depth["S59USDT"] = 0.001             # the spot book cannot take the order
    led = book_of(tmp_path, ex)
    led.step(T0)
    for lev, b in led.books.items():
        assert "S59USDT" not in b.pos and len(b.pos) == 5
        skip = [r for r in rows(tmp_path, lev, "skip") if r["symbol"] == "S59USDT"]
        assert len(skip) == 1 and skip[0]["reason"] == "호가 부족" and rows(tmp_path, lev, "form")[0]["opened"] == 5


def test_the_mark_reaching_the_liquidation_price_takes_the_margin_and_the_coin_is_sold_at_that_pass(tmp_path):
    ex = Exchange()
    led = book_of(tmp_path, ex)
    led.step(T0)
    cash = led.books[10].cash
    sqty, margin = led.books[10].pos["S59USDT"]["sqty"], led.books[10].pos["S59USDT"]["margin"]
    ex.mark["S59USDT"] = ex.last["S59USDT"] = 109.5          # above the ten-times price of about 108.98, below the five-times one
    led.step(T0 + 600_000)
    ten, five = led.books[10], led.books[5]
    assert ten.liquidations == 1 and ten.lost == pytest.approx(margin) and "S59USDT" not in ten.pos and len(ten.pos) == 5
    liq, close = rows(tmp_path, 10, "liquidation")[0], rows(tmp_path, 10, "close")[0]
    assert liq["margin"] == pytest.approx(margin) and close["perp"] is None and close["reason"] == "매도 다리 강제 청산"
    sold = 109.5 * (1 - 0.0002)
    assert ten.cash - cash == pytest.approx(sqty * sold * (1 - CFG["fee_spot"]))
    assert five.liquidations == 0 and five.pos["S59USDT"]["pqty"] > 0 and led.books[1].liquidations == 0
    assert any(e["kind"] == "LIQ" and "x10" in e["text"] for e in led.events)


def test_an_hourly_high_between_passes_liquidates_and_a_bar_that_began_before_the_open_does_not(tmp_path):
    ex = Exchange()
    led = book_of(tmp_path, ex)
    led.step(T0)
    lost5 = led.books[5].pos["S59USDT"]["margin"]
    ex.high["S59USDT"] = {START: 150.0, START + H: 120.0}    # the first bar began before the position; the second reaches 120
    led.step(START + 2 * H + 6 * 60_000)
    assert [led.books[lev].liquidations for lev in LEVS] == [0, 0, 1, 1]          # three times is liquidated near 132, five times near 119
    assert rows(tmp_path, 5, "liquidation")[0]["ts"] == START + 2 * H and led.books[5].lost == pytest.approx(lost5)
    eq = led.status(START + 2 * H + 6 * 60_000)["books"]
    assert eq[2]["return"] < -0.02 < eq[1]["return"]          # the five-times book lost a fifth of one pair of six


def test_funding_goes_to_the_margin_of_the_short_once_and_only_after_the_open(tmp_path):
    ex = Exchange()
    led = book_of(tmp_path, ex)
    led.step(T0)
    p = led.books[3].pos["S59USDT"]
    margin, qty = p["margin"], p["pqty"]
    led.step(START + D + 6 * 60_000)
    got = 3 * qty * 100.0 * 39e-5                 # 08:00, 16:00 and 24:00
    assert p["margin"] == pytest.approx(margin + got) and p["funding"] == pytest.approx(-got)
    assert led.books[3].funding < 0 and led.status(START + D + 6 * 60_000)["books"][1]["funding_income"] > 0
    led.step(START + D + 16 * 60_000)
    assert len([r for r in rows(tmp_path, 3, "funding") if r["symbol"] == "S59USDT"]) == 3
    assert [d["day"] for d in led.days] == ["2027-01-04"] and set(led.days[0]["equity"]) == {"1", "3", "5", "10"}


def test_a_pair_stays_while_its_funding_is_above_zero_and_the_rest_is_brought_to_the_new_size(tmp_path):
    ex = Exchange()
    led = book_of(tmp_path, ex)
    led.step(T0)
    ex.rate["S59USDT"] = 1e-7                    # out of the top tenth, still paying: it stays
    ex.rate["S58USDT"] = -1e-4                   # paying the other way: it leaves
    ex.rate["S30USDT"] = 0.01                    # jumps into the top tenth: it joins, and so does S53, which the top six now reach
    led.step(T0 + W)
    for lev, b in led.books.items():
        form = rows(tmp_path, lev, "form")[-1]
        assert sorted(b.pos) == [f"S{j}USDT" for j in (30, 53, 54, 55, 56, 57, 59)]
        assert (form["pairs"], form["kept"], form["opened"], form["closed"], form["resized"]) == (7, 5, 2, 1, 5)
        close = rows(tmp_path, lev, "close")[0]
        assert close["symbol"] == "S58USDT" and close["reason"] == "7일 펀딩비 0 이하" and close["perp"]["payout"] > 0
        sizes = {r["target"] for r in rows(tmp_path, lev, "resize")}
        assert len(sizes) == 1
        size = sizes.pop()
        assert rows(tmp_path, lev, "open")[-1]["spot"]["notional"] == pytest.approx(size)
        p = b.pos["S57USDT"]
        assert p["sqty"] * 100.0 == pytest.approx(size) and p["pqty"] * 100.0 == pytest.approx(size)
        assert 0 <= b.cash < 0.03 * CFG["seed"]
        assert hedge.liquidation_price(p["pentry"], p["pqty"], p["margin"], p["mmr"]) > 100.0 * (1 + 0.9 / lev)


def test_a_week_in_which_nothing_changes_trades_nothing(tmp_path):
    ex = Exchange()
    for s in ex.names:
        ex.rate[s] *= 0.01                       # funding so small that a week of it moves no leg by the smallest order
    led = book_of(tmp_path, ex)
    led.step(T0)
    led.step(T0 + W)
    form = rows(tmp_path, 1, "form")[-1]
    assert (form["kept"], form["opened"], form["closed"], form["resized"]) == (6, 0, 0, 0) and not rows(tmp_path, 1, "resize")


def test_fewer_than_fifty_pairs_adds_nothing_and_keeps_what_still_pays(tmp_path):
    ex = Exchange()
    led = book_of(tmp_path, ex)
    led.step(T0)
    for j in range(0, 20):
        ex.spot_turnover[f"S{j:02d}USDT"] = 1e5
    ex.rate["S30USDT"] = 0.01
    led.step(T0 + W)
    form = rows(tmp_path, 1, "form")[-1]
    assert form["eligible"] == 40 and form["k"] == 0 and form["opened"] == 0 and sorted(led.books[1].pos) == [f"S{j}USDT" for j in range(54, 60)]


def test_a_failed_request_for_a_held_pair_postpones_the_week_and_closes_nothing(tmp_path):
    ex = Exchange()
    led = book_of(tmp_path, ex)
    led.step(T0)
    ex.broken.add("S59USDT")
    with pytest.raises(RuntimeError):
        led.step(T0 + W)
    assert len(rows(tmp_path, 1, "form")) == 1 and len(led.books[1].pos) == 6
    ex.broken.clear()
    led.step(T0 + W + 600_000)
    assert len(rows(tmp_path, 1, "form")) == 2


def test_zone_fees_apply_to_each_leg(tmp_path):
    ex = Exchange()
    ex.kind["S59USDT"] = "innovation"
    ex.adventure.add("S58USDT")
    led = book_of(tmp_path, ex)
    led.step(T0)
    by = {r["symbol"]: r for r in rows(tmp_path, 1, "open")}
    size = size_of(1)
    assert by["S59USDT"]["perp"]["fee"] == pytest.approx(size * CFG["fee_innovation"]) and by["S59USDT"]["spot"]["fee"] == pytest.approx(size * CFG["fee_spot"])
    assert by["S58USDT"]["spot"]["fee"] == pytest.approx(size * CFG["fee_spot_adventure"]) and by["S58USDT"]["perp"]["fee"] == pytest.approx(size * CFG["fee"])


def test_a_tier_above_the_leverage_the_exchange_allows_on_a_contract_does_not_open_it(tmp_path):
    ex = Exchange()
    ex.max_leverage["S59USDT"] = "5.00"
    led = book_of(tmp_path, ex)
    led.step(T0)
    assert ["S59USDT" in led.books[lev].pos for lev in LEVS] == [True, True, True, False]
    assert [r["reason"] for r in rows(tmp_path, 10, "skip")] == ["배율 한도"]


def test_restore_from_the_ledgers_equals_the_live_state(tmp_path):
    ex = Exchange()
    led = book_of(tmp_path, ex)
    led.step(T0)
    ex.mark["S59USDT"] = ex.last["S59USDT"] = 109.5
    led.step(T0 + D)
    ex.rate["S58USDT"] = -1e-4
    led.step(T0 + W)
    again = book_of(tmp_path, ex)
    for lev in LEVS:
        a, b = led.books[lev], again.books[lev]
        assert b.cash == pytest.approx(a.cash) and b.pos == a.pos and b.fees == pytest.approx(a.fees) and b.funding == pytest.approx(a.funding)
        assert (b.liquidations, b.closed, b.resized, b.skips, len(b.fills)) == (a.liquidations, a.closed, a.resized, a.skips, len(a.fills))
    assert again.days == led.days


def test_the_verdict_is_about_the_cost_of_the_one_times_book_and_is_kept(tmp_path):
    end = carry._ms(CFG["decide_on"]) + 6 * 60_000
    led = book_of(tmp_path / "a", Exchange())
    led.step(T0)
    assert led.verdict(T0) is None
    led.step(end)
    v = led.verdict(end)
    assert v["verdict"] == "데이터 부족" and len(v["books"]) == 4 and (tmp_path / "a" / "verdict.json").exists()
    few = {**CFG, "min_fills": 1}
    ok = book_of(tmp_path / "b", Exchange(spread=0.0004), cfg=few)
    ok.step(T0)
    ok.step(end)
    assert ok.verdict(end)["verdict"] == "비용 가정 성립" and ok.verdict(end + D) == ok.verdict(end)
    wide = book_of(tmp_path / "c", Exchange(spread=0.004), cfg=few)
    wide.step(T0)
    wide.step(end)
    assert wide.verdict(end)["verdict"] == "비용 가정 불성립"


def test_the_status_lists_each_tier_with_its_pairs_and_liquidation_prices(tmp_path):
    led = book_of(tmp_path, Exchange())
    led.step(T0)
    st = led.status(T0)
    assert st["started"] and st["id"] == "EXP-049" and [b["leverage"] for b in st["books"]] == LEVS
    p = st["books"][3]["positions"][-1]
    assert p["symbol"] == "S59USDT" and p["hedged"] and p["liq"] == pytest.approx(99.98 * 1.1 - 0.9998) and p["margin"] == pytest.approx(size_of(10) / 10)
    assert st["books"][0]["last_form"]["pairs"] == 6 and st["books"][0]["cost"] is not None and st["verdict"] is None
    json.dumps(st)


def test_a_restart_does_not_judge_old_bars_with_the_margin_left_after_later_funding(tmp_path):
    ex = Exchange()
    led = book_of(tmp_path, ex)
    led.step(T0)
    ex.rate["S59USDT"] = -0.002                                        # the short pays: its margin shrinks and its liquidation price falls
    ex.high["S59USDT"] = {START + 5 * H: 108.8}                        # at ten times: short of 108.98 on Monday, past the price of Tuesday
    led.step(START + 7 * H)
    led.step(START + D + 6 * 60_000)
    p = led.books[10].pos["S59USDT"]
    assert p["pqty"] > 0 and hedge.liquidation_price(p["pentry"], p["pqty"], p["margin"], p["mmr"]) < 108.8
    again = book_of(tmp_path, ex)
    again.step(START + D + 2 * H)
    assert again.books[10].pos["S59USDT"]["pqty"] > 0 and again.books[10].liquidations == 0
    ex.high["S59USDT"][START + D + 3 * H] = 108.8                      # a bar after the last settlement is judged as before
    again.step(START + D + 5 * H)
    assert again.books[10].liquidations == 1
