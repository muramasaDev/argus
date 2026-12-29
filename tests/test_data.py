"""Offline tests with small hand-checked fixtures. No network."""
from datetime import datetime, timedelta, timezone

from argus.data import store, upbit
from argus.data.validate import validate_candles

UTC = timezone.utc
T0 = datetime(2024, 1, 1, 0, 0, tzinfo=UTC)


def raw(ts: datetime, o=100.0, h=110.0, l=90.0, c=105.0, vol=2.0, unit=15) -> dict:
    return {
        "market": "KRW-BTC",
        "candle_date_time_utc": ts.strftime("%Y-%m-%dT%H:%M:%S"),
        "candle_date_time_kst": (ts + timedelta(hours=9)).strftime("%Y-%m-%dT%H:%M:%S"),
        "opening_price": o, "high_price": h, "low_price": l, "trade_price": c,
        "timestamp": int((ts + timedelta(minutes=unit - 1)).timestamp() * 1000),
        "candle_acc_trade_price": vol * c, "candle_acc_trade_volume": vol, "unit": unit,
    }


def fake_exchange(candles: list[dict]):
    """Mimic Upbit: candles opened strictly before `to`, newest first, capped at count."""
    calls = []

    def fetch(market, unit, to, count):
        calls.append(to)
        older = [c for c in candles if datetime.fromisoformat(c["candle_date_time_utc"]).replace(tzinfo=UTC) < to]
        older.sort(key=lambda c: c["candle_date_time_utc"], reverse=True)
        return older[:count]

    return fetch, calls


def test_normalize_maps_fields_and_utc_open_time():
    r = upbit.normalize([raw(T0, o=1, h=4, l=0.5, c=3, vol=2)])[0]
    assert r["ts"] == T0 and r["ts"].tzinfo is not None
    assert (r["open"], r["high"], r["low"], r["close"]) == (1, 4, 0.5, 3)
    assert r["volume"] == 2 and r["value"] == 6  # value is quote currency: 2 * 3
    assert r["last_trade_ts"] == T0 + timedelta(minutes=14)


def test_backfill_paginates_and_returns_oldest_first(monkeypatch):
    monkeypatch.setattr(upbit, "MAX_COUNT", 3)
    candles = [raw(T0 + timedelta(minutes=15 * i)) for i in range(8)]
    fetch, calls = fake_exchange(candles)
    now = T0 + timedelta(days=1)
    rows = upbit.backfill("KRW-BTC", 15, None, now, now, fetch=fetch)
    assert [r["ts"] for r in rows] == [T0 + timedelta(minutes=15 * i) for i in range(8)]
    assert len(calls) == 4  # 3 + 3 + 2 candles, then one empty page


def test_backfill_drops_forming_candle_and_honours_start_end(monkeypatch):
    monkeypatch.setattr(upbit, "MAX_COUNT", 3)
    candles = [raw(T0 + timedelta(minutes=15 * i)) for i in range(8)]
    fetch, _ = fake_exchange(candles)
    # now is 10 minutes into bar 7 (opened 01:45), so bar 7 is still forming.
    now = T0 + timedelta(minutes=15 * 7 + 10)
    rows = upbit.backfill("KRW-BTC", 15, T0 + timedelta(minutes=30), now, now, fetch=fetch)
    assert [r["ts"] for r in rows] == [T0 + timedelta(minutes=15 * i) for i in range(2, 7)]
    rows = upbit.backfill("KRW-BTC", 15, None, T0 + timedelta(minutes=45), now, fetch=fetch)
    assert [r["ts"] for r in rows] == [T0 + timedelta(minutes=15 * i) for i in range(3)]  # end is exclusive


def test_validate_clean_series_is_ok():
    rows = upbit.normalize([raw(T0 + timedelta(minutes=15 * i)) for i in range(4)])
    rep = validate_candles(rows, 15)
    assert rep["ok"] and rep["missing_bars"] == 0 and rep["expected_bars"] == 4


def test_validate_reports_gap_without_failing():
    # bars 0, 1, 4 -> bars 2 and 3 missing: 2 of 5 expected
    rows = upbit.normalize([raw(T0 + timedelta(minutes=15 * i)) for i in (0, 1, 4)])
    rep = validate_candles(rows, 15)
    assert rep["ok"]
    assert rep["expected_bars"] == 5 and rep["missing_bars"] == 2 and rep["missing_ratio"] == 0.4
    assert rep["largest_gaps"] == [
        {"after": (T0 + timedelta(minutes=15)).isoformat(), "before": (T0 + timedelta(minutes=60)).isoformat(), "missing_bars": 2}
    ]


def test_validate_flags_duplicate_misaligned_bad_ohlc_negative():
    good = upbit.normalize([raw(T0)])[0]
    dup = dict(good)
    misaligned = upbit.normalize([raw(T0 + timedelta(minutes=20))])[0]  # 00:20 is not a 15m boundary
    bad_ohlc = upbit.normalize([raw(T0 + timedelta(minutes=30), h=95.0)])[0]  # high below open
    negative = upbit.normalize([raw(T0 + timedelta(minutes=45), vol=-1.0)])[0]
    rep = validate_candles([good, dup, misaligned, bad_ohlc, negative], 15)
    assert not rep["ok"]
    assert rep["counts"] == {"duplicate": 1, "misaligned": 1, "wrong_unit": 0, "bad_ohlc": 1, "negative": 1}


def test_store_roundtrip_and_merge_is_idempotent(tmp_path):
    rows = upbit.normalize([raw(T0 + timedelta(minutes=15 * i)) for i in range(3)])
    path = store.candle_path(tmp_path, "upbit", "KRW-BTC", 15)
    m1 = store.write_candles(path, rows)
    back = store.read_candles(path)
    assert back == rows and m1["rows"] == 3
    newer = upbit.normalize([raw(T0 + timedelta(minutes=15 * i), c=107.0) for i in (2, 3)])
    merged = store.merge(back, newer)
    assert [r["ts"] for r in merged] == [T0 + timedelta(minutes=15 * i) for i in range(4)]
    assert merged[2]["close"] == 107.0  # refetched bar replaces the stored one
    assert store.merge(merged, newer) == merged


def test_stream_writer_rotates_by_utc_hour_and_appends(tmp_path):
    import gzip, json
    from argus.data.stream import HourlyWriter

    w = HourlyWriter(tmp_path)
    w.write("trade", datetime(2024, 1, 1, 0, 59, 59, tzinfo=UTC), {"n": 1})
    w.write("trade", datetime(2024, 1, 1, 1, 0, 0, tzinfo=UTC), {"n": 2})
    w.close()
    w = HourlyWriter(tmp_path)  # restart appends to the same hour file
    w.write("trade", datetime(2024, 1, 1, 1, 30, 0, tzinfo=UTC), {"n": 3})
    w.close()

    def lines(rel):
        with gzip.open(tmp_path / rel, "rt", encoding="utf-8") as f:
            return [json.loads(x) for x in f]

    assert lines("trade/2024-01-01/00.jsonl.gz") == [{"n": 1}]
    assert lines("trade/2024-01-01/01.jsonl.gz") == [{"n": 2}, {"n": 3}]


def test_stream_book_dedup_ignores_timestamp_only_changes():
    from argus.data.stream import BookDedup

    book = {"code": "KRW-BTC", "timestamp": 1, "total_ask_size": 1.0, "total_bid_size": 2.0,
            "orderbook_units": [{"ask_price": 101, "bid_price": 100, "ask_size": 1.0, "bid_size": 2.0}]}
    d = BookDedup()
    assert d.is_new(book)
    assert not d.is_new({**book, "timestamp": 2})
    assert d.is_new({**book, "code": "KRW-ETH"})  # tracked per market
    assert d.is_new({**book, "total_bid_size": 3.0})


def test_normalize_accepts_null_last_tick_timestamp():
    c = raw(T0)
    c["timestamp"] = None  # seen on early Upbit candles
    assert upbit.normalize([c])[0]["last_trade_ts"] is None
