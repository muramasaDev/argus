"""EXP-036: the altcoin observation ledger. Start lock, the universe rule, fills against the quoted book, restart and verdict."""
import json

from argus.live import shadow

START = shadow._ms("2027-01-01")
DAY = 86_400_000
CFG = {**shadow.CONFIG, "slots": 3}


class Tickers:
    def __init__(self, rows, young=(), unknown=()):
        self.tickers = [{"market": m, "value_24h": v, "warning": w} for m, v, w in rows]
        self._young, self._unknown = set(young), set(unknown)

    def listing_age(self, market):
        return market not in self._unknown, (30 if market in self._young else None)


class Rule:
    """Stands in for the combined score: a market is on when its name is in `on`, and has no signal when in `blank`."""
    name = "stub"

    def __init__(self, on, blank=()):
        self.on, self.blank, self.signal = set(on), set(blank), {}
        self.p = type("P", (), {"history_days": 1})()

    def update(self, market, rows, now_ms):
        if market not in self.blank:
            self.signal[market] = {"day": shadow._day(now_ms - DAY), "score": 0.5 if market in self.on else -0.5, "on": market in self.on}

    def fresh(self, market, now_ms):
        s = self.signal.get(market)
        return s if s and s["day"] == shadow._day(now_ms - DAY) else None

    @staticmethod
    def _reason(sig):
        return f"{sig['day']} 점수 {sig['score']:+.2f}"


def book(tmp_path, md, on, blank=(), prices=None, cfg=CFG):
    prices = prices if prices is not None else {}
    asked = []

    def get(path, params):
        asked.append((path, params))
        return [{"market": m, "orderbook_units": [{"ask_price": prices[m] * 1.001, "ask_size": 1e9, "bid_price": prices[m], "bid_size": 1e9}]}
                for m in params["markets"].split(",") if m in prices]

    b = shadow.ShadowBook(tmp_path, md, get=get, bars=lambda market, to: [], cfg=cfg)
    b._rule = lambda markets: Rule(on, blank)
    if b.universe:
        b.strategy = Rule(on, blank)
    return b, prices, asked


ROWS = [("KRW-BTC", 900, False), ("KRW-USDT", 800, False), ("KRW-AAA", 700, False), ("KRW-WARN", 600, True), ("KRW-NEW", 500, False),
        ("KRW-THIN", 400, False), ("KRW-BBB", 300, False), ("KRW-CCC", 200, False), ("KRW-DDD", 100, False)]
PX = {"KRW-AAA": 100.0, "KRW-BBB": 10.0, "KRW-CCC": 1000.0, "KRW-DDD": 5.0}


def test_nothing_happens_before_2027(tmp_path):
    b, _, asked = book(tmp_path, Tickers(ROWS), on={"KRW-AAA"}, prices=dict(PX))
    b.step(START - 1)
    assert b.universe is None and not asked and not (tmp_path / "universe.json").exists() and "시작 대기" in b.note
    assert b.status(START - 1) == {"id": "EXP-036", "rule": "결합 점수 v0", "rule_status": "확장 불가 (EXP-029)", "start": "2027-01-01",
                                   "decide_on": "2027-12-31", "note": b.note, "started": False}


def test_universe_takes_the_top_turnover_markets_that_pass_every_exclusion_and_is_kept(tmp_path):
    md = Tickers(ROWS, young={"KRW-NEW"})
    b, prices, _ = book(tmp_path, md, on={"KRW-AAA", "KRW-CCC"}, blank={"KRW-THIN"}, prices=dict(PX))
    b.step(START + 300_000)
    u = json.loads((tmp_path / "universe.json").read_text(encoding="utf-8"))
    assert u["markets"] == ["KRW-AAA", "KRW-BBB", "KRW-CCC"]                 # BTC and the dollar coin are never candidates
    assert u["skipped"] == [["KRW-WARN", "유의 종목"], ["KRW-NEW", "상장 180일 이하"], ["KRW-THIN", "일봉 부족"]]
    assert set(b.broker.pos) == {"KRW-AAA", "KRW-CCC"}                       # bought in the same pass, one slot each
    md.tickers.sort(key=lambda t: t["value_24h"])                            # the ranking changes; the universe does not
    b2, _, _ = book(tmp_path, md, on={"KRW-AAA"}, prices=prices)
    assert b2.universe["markets"] == u["markets"] and set(b2.broker.pos) == {"KRW-AAA", "KRW-CCC"}


def test_the_first_two_minutes_of_a_day_are_skipped(tmp_path):
    b, _, asked = book(tmp_path, Tickers(ROWS), on={"KRW-AAA"}, prices=dict(PX))
    b.step(START + 119_000)                                                  # yesterday's last bar may still change
    assert b.universe is None and not asked


def test_selection_waits_while_a_listing_age_is_unknown(tmp_path):
    b, _, _ = book(tmp_path, Tickers(ROWS, unknown={"KRW-AAA"}), on=set(), prices=dict(PX))
    b.step(START + 300_000)
    assert b.universe is None and "상장 경과일" in b.note


def test_fills_walk_the_quoted_book_pay_the_fee_and_follow_the_signal(tmp_path):
    md = Tickers([r for r in ROWS if r[0] in ("KRW-AAA", "KRW-BBB", "KRW-CCC")])
    b, prices, _ = book(tmp_path, md, on={"KRW-AAA"}, prices=dict(PX))
    b.step(START + 300_000)
    pos = b.broker.pos["KRW-AAA"]
    slot = CFG["seed"] / 3
    assert abs(pos["cost"] - slot) < 1 and abs(pos["qty"] - slot / (100.1 * 1.0005)) < 1e-4     # the ask, plus 0.05%
    assert len(b.days) == 1 and b.days[0]["held"] == 1
    b.step(START + 360_000)
    assert len(b.broker.fills) == 1 and len(b.days) == 1                     # the same day: no second buy, one day record

    prices["KRW-AAA"] = 120.0
    b.strategy.on = {"KRW-BBB"}                                              # the next day's scores: AAA off, BBB on
    b.step(START + DAY + 300_000)
    assert "KRW-AAA" not in b.broker.pos and "KRW-BBB" in b.broker.pos and len(b.days) == 2
    (trade,) = b.broker.closed
    assert abs(trade["ret"] - (120.0 * 0.9995 / (100.1 * 1.0005) - 1)) < 1e-9
    st = b.status(START + DAY + 300_000)
    assert st["closed"] == 1 and st["verdict"] is None and [m["market"] for m in st["markets"]] == ["KRW-AAA", "KRW-BBB", "KRW-CCC"]
    assert abs(st["benchmark"] - sum(slot / (PX[m] * 1.001 * 1.0005) * prices[m] for m in ("KRW-AAA", "KRW-BBB", "KRW-CCC"))) < 1e-6


def test_a_wide_spread_blocks_the_buy_and_a_market_without_quotes_is_worth_nothing(tmp_path):
    md = Tickers([r for r in ROWS if r[0] in ("KRW-AAA", "KRW-BBB", "KRW-CCC")])
    b, prices, _ = book(tmp_path, md, on={"KRW-AAA", "KRW-BBB"}, prices=dict(PX), cfg={**CFG, "max_spread": 0.0005})
    b.step(START + 300_000)
    assert not b.broker.pos                                                  # the quoted spread is 0.1%, above this limit
    b.cfg = CFG
    b.step(START + 360_000)
    assert set(b.broker.pos) == {"KRW-AAA", "KRW-BBB"}
    del prices["KRW-BBB"]                                                    # trading support ended: no book any more
    b.step(START + 420_000)
    row = next(m for m in b.status(START + 420_000)["markets"] if m["market"] == "KRW-BBB")
    assert row["value"] == 0.0 and not row["quoted"] and row["pnl"] < -3_000_000


def test_verdict_is_formed_once_on_the_decision_day(tmp_path):
    md = Tickers([r for r in ROWS if r[0] in ("KRW-AAA", "KRW-BBB", "KRW-CCC")])
    b, prices, _ = book(tmp_path, md, on={"KRW-AAA"}, prices=dict(PX))
    b.step(START + 300_000)
    assert b.verdict(shadow._ms("2027-12-30")) is None
    prices["KRW-AAA"] = 90.0
    b.step(shadow._ms("2027-12-31") + 300_000)
    v = b.verdict(shadow._ms("2027-12-31") + 300_000)
    assert v["verdict"] == "데이터 부족" and v["days_decided"] == 2 and v["days_elapsed"] == 365
    b.days = [{"day": "2027-06-01"}] * 365                                   # a full record with a losing book
    (tmp_path / "verdict.json").unlink()
    assert b.verdict(shadow._ms("2027-12-31") + 300_000)["verdict"] == "확장 불가 재확인"
    prices["KRW-AAA"] = 500.0
    b.books = b._quotes(b.universe["markets"])
    assert b.verdict(shadow._ms("2028-01-05"))["verdict"] == "확장 불가 재확인"   # kept as first formed
