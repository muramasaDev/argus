"""The daily market record: what it writes, when, and how a close is read from it. No network."""
import json

from argus.live import census

D2 = 1798848000000          # 2027-01-02 00:00 UTC
LISTING = [{"market": "KRW-AAA", "korean_name": "에이", "market_event": {"warning": False, "caution": {"PRICE_FLUCTUATIONS": True}}},
           {"market": "KRW-BBB", "korean_name": "비", "market_event": {"warning": True, "caution": {}}},
           {"market": "KRW-CCC", "korean_name": "씨"}, {"market": "BTC-AAA", "korean_name": "x"}]
TICKS = {"KRW-AAA": {"market": "KRW-AAA", "trade_date": "20270102", "trade_price": 105.0, "prev_closing_price": 100.0, "extra": 1},
         "KRW-BBB": {"market": "KRW-BBB", "trade_date": "20270101", "trade_price": 50.0, "prev_closing_price": 48.0}}


class Api:
    def __init__(self, listing=LISTING):
        self.listing, self.calls = listing, []

    def __call__(self, path, params):
        self.calls.append(path)
        if path == "market/all":
            return self.listing
        return [TICKS[m] for m in params["markets"].split(",") if m in TICKS]


def test_one_file_a_day_after_the_day_has_settled_and_never_for_2026(tmp_path):
    api = Api()
    c = census.Census(tmp_path, api)
    assert not c.step(D2 + 299_000) and not api.calls                       # too soon after the roll
    assert not c.step(D2 - 86_400_000 + 600_000) and not api.calls          # the finished day would be 2026-12-31
    assert c.step(D2 + 600_000)
    assert not c.step(D2 + 1_200_000) and api.calls == ["market/all", "ticker"]
    rec = json.loads((tmp_path / "2027-01-01.json").read_text(encoding="utf-8"))
    assert rec["day"] == "2027-01-01" and [m["market"] for m in rec["markets"]] == ["KRW-AAA", "KRW-BBB", "KRW-CCC"]
    a, b, cc = rec["markets"]
    assert a["caution"] == {"PRICE_FLUCTUATIONS": True} and not a["warning"] and b["warning"]
    assert "extra" not in a["ticker"] and a["ticker"]["prev_closing_price"] == 100.0
    assert cc["ticker"] is None and cc["caution"] == {}


def test_close_is_the_previous_close_after_a_trade_and_the_last_trade_without_one():
    api = Api()
    rows = {r["market"]: r for r in census.snapshot(api)}
    assert census.close_of(rows["KRW-AAA"], "2027-01-01") == 100.0           # traded since the roll
    assert census.close_of(rows["KRW-BBB"], "2027-01-01") == 50.0            # no trade yet today: the last trade is the close
    assert census.close_of(rows["KRW-CCC"], "2027-01-01") is None
    assert census.close_of(rows["KRW-AAA"], "2026-12-30") is None            # a row from some other day says nothing


def test_a_market_that_left_is_found_between_two_records_and_a_gap_is_not_guessed(tmp_path):
    c = census.Census(tmp_path, Api())
    c.step(D2 + 600_000)
    c._get = Api([r for r in LISTING if r["market"] != "KRW-BBB"])
    c.step(D2 + 86_400_000 + 600_000)
    assert census.gone(tmp_path, "2027-01-01", "2027-01-02") == ["KRW-BBB"]
    assert census.gone(tmp_path, "2027-01-02", "2027-01-03") is None


def test_a_failed_request_writes_nothing(tmp_path):
    def broken(path, params):
        raise ConnectionError

    c = census.Census(tmp_path, broken)
    try:
        c.step(D2 + 600_000)
    except ConnectionError:
        pass
    assert not list(tmp_path.glob("*"))
