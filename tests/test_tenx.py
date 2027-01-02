"""EXP-055: which contracts are looked at and when a side is allowed. Fills, funding and liquidation are EXP-037's and tested there."""
import pytest

from argus.live import futures, tenx

START = futures._ms("2027-01-01")
D = futures.DAY_MS
NOW = START + 10 * 60_000
OLD, NEW = START - 400 * D, START - 30 * D


class Exchange:
    """The public endpoints the book reads, from plain dictionaries: symbol -> (mark, funding, turnover, launch)."""

    def __init__(self, rows):
        self.rows, self.calls = dict(rows), []

    def __call__(self, path, params):
        self.calls.append(path)
        s = params.get("symbol")
        if path == "instruments-info":
            return {"list": [{"symbol": k, "status": "Trading", "quoteCoin": "USDT", "contractType": "LinearPerpetual", "launchTime": str(v[3]),
                              "leverageFilter": {"maxLeverage": str(v[4] if len(v) > 4 else 75)}} for k, v in self.rows.items()]
                    + [{"symbol": "ZZZUSDC", "status": "Trading", "quoteCoin": "USDC", "contractType": "LinearPerpetual", "launchTime": "0"},
                       {"symbol": "HALTUSDT", "status": "Closed", "quoteCoin": "USDT", "contractType": "LinearPerpetual", "launchTime": "0"}], "nextPageCursor": ""}
        if path == "tickers":
            rows = [{"symbol": k, "markPrice": str(v[0]), "fundingRate": str(v[1]), "turnover24h": str(v[2])} for k, v in self.rows.items() if s in (None, k)]
            return {"list": rows + ([{"symbol": "NOFUND", "markPrice": "1", "fundingRate": "", "turnover24h": "1"}] if s is None else [])}
        if path == "orderbook":
            m = self.rows[s][0]
            return {"a": [[str(m), "100000000"]], "b": [[str(m), "100000000"]]}
        if path == "mark-price-kline" or path == "funding/history":
            return {"list": []}
        if path == "risk-limit":
            return {"list": [{"isLowestRisk": 1, "maintenanceMargin": "0.01"}]}
        raise AssertionError(path)


class Upbit:
    def __init__(self, day, z, top):
        self.surge = {"day": day, "names": len(z), "z": dict.fromkeys(z, 1.0), "top": list(top)}


def book(tmp_path, rows, z, top, scores, now=NOW, cfg=tenx.CONFIG):
    ex = Exchange(rows)
    led = tenx.TenxLedger(tmp_path, Upbit(futures._day(now), z, top), ex, cfg)
    signal(led, scores, now)
    return led, ex


def signal(led, scores, now):
    for s, x in scores.items():
        led.rule.signal[s] = {"day": futures._day(now - D), "score": x}
        led._bars_day[s] = futures._day(now)


def test_config_is_the_registered_one():
    c = tenx.CONFIG
    assert c["id"] == "EXP-055" and c["leverages"] == [1, 10] and c["slots"] == 50 and c["max_positions"] == 10 and c["universe"] == 30
    assert c["min_listed_days"] == 180 and c["start"] == "2027-01-01" and c["decide_on"] == "2027-12-31" and c["fee"] == futures.CONFIG["fee"]


def test_side_needs_the_score_and_its_condition():
    assert tenx.side_allowed(0.4, False, -0.01) == 1                    # a long does not look at funding
    assert tenx.side_allowed(0.4, True, 0.0) == 0                       # no long on the day after a volume jump
    assert tenx.side_allowed(-0.4, True, 0.0001) == -1 and tenx.side_allowed(-0.4, False, 0.0) == -1
    assert tenx.side_allowed(-0.4, True, -0.0001) == 0                  # no short while shorts pay funding
    assert tenx.side_allowed(0.0, False, 0.0) == 0


def test_universe_matches_by_name_drops_the_young_and_keeps_the_largest():
    ex = Exchange({"AAAUSDT": (10, 0.0, 5e6, OLD), "1000BBBUSDT": (1, 0.0, 9e6, OLD), "CCCUSDT": (1, 0.0, 7e6, NEW), "DDDUSDT": (1, 0.0, 1e6, OLD)})
    listed, quote = tenx.contracts(ex), tenx.quotes(ex)
    assert set(listed) == set(ex.rows) and "NOFUND" not in quote and quote["AAAUSDT"] == {"mark": 10.0, "funding": 0.0, "turnover": 5e6}
    table = {"z": {"KRW-AAA": 1.0, "KRW-BBB": 1.0, "KRW-CCC": 1.0, "KRW-DDD": 1.0, "KRW-EEE": 1.0}, "top": ["KRW-BBB"]}
    u = tenx.universe(table, listed, quote, START, {**tenx.CONFIG, "universe": 2})
    assert [(r["symbol"], r["market"], r["surge"]) for r in u] == [("1000BBBUSDT", "KRW-BBB", True), ("AAAUSDT", "KRW-AAA", False)]
    assert len(tenx.universe(table, listed, quote, START)) == 3          # CCC is 30 days old, EEE has no contract


def test_nothing_before_the_start(tmp_path):
    led, ex = book(tmp_path, {"AAAUSDT": (100, 0.0, 1e6, OLD)}, ["KRW-AAA"], [], {"AAAUSDT": 0.5}, START - 1)
    led.step(START - 1)
    assert not ex.calls and "시작 대기" in led.note and led.status(START - 1)["started"] is False


def test_each_side_opens_only_under_its_condition_and_a_position_takes_two_percent(tmp_path):
    rows = {"LONGUSDT": (100, 0.0, 9e6, OLD), "JUMPUSDT": (100, 0.0, 8e6, OLD), "SHORTUSDT": (100, 0.0001, 7e6, OLD),
            "PAYSUSDT": (100, -0.0001, 6e6, OLD), "FLATUSDT": (100, 0.0, 5e6, OLD)}
    z = ["KRW-LONG", "KRW-JUMP", "KRW-SHORT", "KRW-PAYS", "KRW-FLAT"]
    led, ex = book(tmp_path, rows, z, ["KRW-JUMP"], {"LONGUSDT": 0.5, "JUMPUSDT": 0.5, "SHORTUSDT": -0.3, "PAYSUSDT": -0.3, "FLATUSDT": 0.0})
    led.step(NOW)
    for lev, b in led.books.items():
        assert {s: p["side"] for s, p in b.pos.items()} == {"LONGUSDT": 1, "SHORTUSDT": -1}
        assert b.pos["LONGUSDT"]["margin"] == pytest.approx(200.0)                       # 2% of 10,000: the stronger score opens first
        assert b.pos["SHORTUSDT"]["margin"] == pytest.approx(200.0, rel=0.001) and b.pos["SHORTUSDT"]["margin"] < 200.0      # 2% of what the first fee left
        assert b.pos["LONGUSDT"]["qty"] * 100 == pytest.approx(b.pos["LONGUSDT"]["margin"] * lev)
    st = led.status(NOW)
    assert st["id"] == "EXP-055" and st["margin_share"] == 0.02 and st["max_positions"] == 10 and st["universe_day"] == "2027-01-01"
    by = {x["symbol"]: x for x in st["signals"]}
    assert by["JUMPUSDT"]["side"] == 0 and by["JUMPUSDT"]["surge"] is True and by["PAYSUSDT"]["side"] == 0 and by["SHORTUSDT"]["side"] == -1
    assert [b["leverage"] for b in st["books"]] == [1, 10] and st["note"] == ""


def test_places_go_first_to_shorts_after_a_volume_jump_then_to_the_strongest_score(tmp_path):
    rows = {f"S{i}USDT": (100, 0.0, 1e6 + i, OLD) for i in range(5)}
    z = [f"KRW-S{i}" for i in range(5)]
    scores = {"S0USDT": 0.9, "S1USDT": -0.1, "S2USDT": 0.5, "S3USDT": -0.7, "S4USDT": 0.2}
    led, _ = book(tmp_path, rows, z, ["KRW-S1"], scores, cfg={**tenx.CONFIG, "max_positions": 3})
    led.step(NOW)
    b = led.books[10]
    opened = [s for s, _ in sorted(b.pos.items(), key=lambda kv: kv[1]["margin"], reverse=True)]      # each margin is 2% of what is left
    assert opened == ["S1USDT", "S0USDT", "S3USDT"]                     # the jump short, then |0.9|, then |0.7|


def test_without_todays_volume_table_nothing_opens_and_what_is_held_stays(tmp_path):
    rows = {"AAAUSDT": (100, 0.0, 1e6, OLD)}
    led, ex = book(tmp_path, rows, ["KRW-AAA"], [], {"AAAUSDT": 0.5})
    led.step(NOW)
    assert "AAAUSDT" in led.books[10].pos
    tomorrow = NOW + D
    signal(led, {"AAAUSDT": -0.5}, tomorrow)                            # the score turned, but the table is still yesterday's
    led.step(tomorrow)
    assert led.books[10].pos["AAAUSDT"]["side"] == 1 and "거래량 표 대기" in led.note
    led.md.surge = {"day": futures._day(tomorrow), "names": 1, "z": {"KRW-AAA": 1.0}, "top": []}
    led.step(tomorrow + 600_000)
    assert led.books[10].pos["AAAUSDT"]["side"] == -1 and led.note == ""            # closed and reopened the other way


def test_a_position_is_closed_when_its_condition_ends_or_the_contract_leaves(tmp_path):
    rows = {"AAAUSDT": (100, 0.0001, 2e6, OLD), "BBBUSDT": (100, 0.0, 1e6, OLD)}
    led, ex = book(tmp_path, rows, ["KRW-AAA", "KRW-BBB"], [], {"AAAUSDT": -0.5, "BBBUSDT": 0.5})
    led.step(NOW)
    assert {s: p["side"] for s, p in led.books[10].pos.items()} == {"AAAUSDT": -1, "BBBUSDT": 1}
    tomorrow = NOW + D
    ex.rows["AAAUSDT"] = (100, -0.0002, 2e6, OLD)                       # shorts now pay
    led.md.surge = {"day": futures._day(tomorrow), "names": 1, "z": {"KRW-AAA": 1.0}, "top": []}      # BBB has no volume value today
    signal(led, {"AAAUSDT": -0.5, "BBBUSDT": 0.5}, tomorrow)
    led.step(tomorrow)
    assert not led.books[10].pos and not led.books[1].pos
    said = [e["text"] for e in led.events if e["kind"] == "EXIT"]
    assert any("대상에서 빠짐" in t for t in said) and any("펀딩비 -0.0200%" in t for t in said)


def test_tiers_config_is_the_registered_one():
    c, base = tenx.TIERS, tenx.CONFIG
    changed = {k for k in c if c[k] != base.get(k)}
    assert changed == {"id", "start", "leverages", "obey_max_leverage", "judged"}                     # everything else is EXP-055's rule
    assert c["id"] == "EXP-058" and c["start"] == "2027-01-02" and c["leverages"] == [1, 3, 5, 10, 20] and c["judged"] is False


def test_a_tier_above_the_contract_maximum_stays_out_and_its_place_goes_to_the_next(tmp_path):
    rows = {"LOWUSDT": (100, 0.0, 9e6, OLD, 10), "HIGHUSDT": (100, 0.0, 8e6, OLD, 20)}
    later = NOW + D
    led, _ = book(tmp_path, rows, ["KRW-LOW", "KRW-HIGH"], [], {"LOWUSDT": 0.9, "HIGHUSDT": 0.2}, later, {**tenx.TIERS, "max_positions": 1})
    led.step(later)
    assert {lev: set(b.pos) for lev, b in led.books.items()} == {1: {"LOWUSDT"}, 3: {"LOWUSDT"}, 5: {"LOWUSDT"}, 10: {"LOWUSDT"}, 20: {"HIGHUSDT"}}
    low = book(tmp_path / "old", rows, ["KRW-LOW", "KRW-HIGH"], [], {"LOWUSDT": 0.9, "HIGHUSDT": 0.2}, later, {**tenx.CONFIG, "leverages": [20], "max_positions": 1})[0]
    low.step(later)
    assert set(low.books[20].pos) == {"LOWUSDT"}                         # EXP-055 was registered without this condition and keeps its rule


def test_the_tiers_book_waits_for_its_own_day_and_is_never_judged(tmp_path):
    led, ex = book(tmp_path, {"AAAUSDT": (100, 0.0, 1e6, OLD)}, ["KRW-AAA"], [], {"AAAUSDT": 0.5}, NOW, tenx.TIERS)
    led.step(NOW)                                                        # 2027-01-01: EXP-055 runs, this one does not yet
    assert not ex.calls and led.note == "2027-01-02 00:00 UTC 시작 대기"
    end = futures._ms("2027-12-31") + 10 * 60_000
    assert led.verdict(end) is None and not (tmp_path / "verdict.json").exists()
    st = led.status(NOW + D)
    assert st["id"] == "EXP-058" and st["judged"] is False and st["rule_status"] == tenx.TIERS_STATUS


def test_a_comparison_closes_on_its_last_day_with_a_table_and_then_stands_still(tmp_path):
    rows, last = {"AAAUSDT": (100, 0.0, 1e6, OLD)}, futures._ms("2027-12-31") + 10 * 60_000
    led, ex = book(tmp_path, rows, ["KRW-AAA"], [], {"AAAUSDT": 0.5}, last - D, tenx.TIERS)
    led.step(last - D)
    assert led.closing() is None and led.status(last - D)["closing"] is None
    led.md.surge = {"day": "2027-12-31", "names": 1, "z": {"KRW-AAA": 1.0}, "top": []}
    signal(led, {"AAAUSDT": 0.5}, last)
    led.step(last)
    table = led.closing()
    assert [b["leverage"] for b in table["books"]] == [1, 3, 5, 10, 20]
    assert set(table["books"][0]) == {"leverage", "equity", "max_drawdown", "liquidations", "fees", "funding"}
    assert table["books"][4]["equity"] == pytest.approx(led.books[20].equity(led.marks)) and not (tmp_path / "verdict.json").exists()
    calls, before = len(ex.calls), (tmp_path / "x20" / "ledger.jsonl").read_text(encoding="utf-8")
    later = tenx.TenxLedger(tmp_path, led.md, ex, tenx.TIERS)           # a restart in 2028 shows the same figures and asks for nothing
    later.step(last + 3 * D)
    st = later.status(last + 3 * D)
    assert len(ex.calls) == calls and (tmp_path / "x20" / "ledger.jsonl").read_text(encoding="utf-8") == before and "마감" in later.note
    assert [b["equity"] for b in st["books"]] == pytest.approx([b["equity"] for b in table["books"]]) and st["closing"]["books"] == table["books"]
    assert st["marked_at"] == last                                       # the time of the closing marks, not "not valued yet"


def test_a_restart_keeps_the_days_contracts(tmp_path):
    rows = {"AAAUSDT": (100, 0.0, 9e6, OLD), "BBBUSDT": (100, 0.0, 1e6, OLD)}
    cfg, scores = {**tenx.CONFIG, "universe": 1}, {"AAAUSDT": 0.5, "BBBUSDT": 0.5}
    led, ex = book(tmp_path, rows, ["KRW-AAA", "KRW-BBB"], [], scores, cfg=cfg)
    led.step(NOW)
    ex.rows["BBBUSDT"] = (100, 0.0, 99e6, OLD)                          # the turnover changes places within the day
    again = tenx.TenxLedger(tmp_path, Upbit("2026-12-31", [], []), ex, cfg)      # and the volume table is not built yet
    signal(again, scores, NOW)
    again.step(NOW + 600_000)
    assert set(again.books[10].pos) == {"AAAUSDT"} and again.note == ""


def test_an_empty_table_or_a_lost_price_list_closes_nothing(tmp_path):
    led, ex = book(tmp_path, {"AAAUSDT": (100, 0.0, 1e6, OLD)}, ["KRW-AAA"], [], {"AAAUSDT": 0.5})
    led.step(NOW)
    tomorrow = NOW + D
    signal(led, {"AAAUSDT": 0.5}, tomorrow)
    led.md.surge = {"day": futures._day(tomorrow), "names": 0, "z": {}, "top": []}
    led.step(tomorrow)
    assert set(led.books[10].pos) == {"AAAUSDT"} and "거래량 표 대기" in led.note
    led.md.surge = {"day": futures._day(tomorrow), "names": 1, "z": {"KRW-AAA": 1.0}, "top": []}
    led._get = lambda path, params: (_ for _ in ()).throw(OSError()) if path == "tickers" and "symbol" not in params else ex(path, params)
    led.step(tomorrow + 600_000)
    assert set(led.books[10].pos) == {"AAAUSDT"} and led._picked_day != futures._day(tomorrow)
