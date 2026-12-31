"""EXP-008 reads the recording an hour at a time: the order, the duplicates and the hour borders must come out as if it were read whole."""
import gzip
import json
from array import array

import pytest

from argus.experiments import exp008

H = exp008.HOUR_MS


def book(code, ts, bid):
    return {"code": code, "timestamp": ts, "orderbook_units": [{"bid_price": bid, "bid_size": 1.5, "ask_price": bid + 1, "ask_size": 2.0}]}


def trade(code, ts, seq, price):
    return {"code": code, "trade_timestamp": ts, "sequential_id": seq, "trade_price": price, "trade_volume": 0.5, "ask_bid": "BID" if seq % 2 else "ASK"}


@pytest.mark.parametrize("spill_at", [1, 3, 1000])
def test_events_come_back_sorted_and_once(tmp_path, monkeypatch, spill_at):
    monkeypatch.setattr(exp008, "SPILL_AT", spill_at)
    books = [book("KRW-A", 5, 100.0), book("KRW-B", 7, 50.0), book("KRW-A", H + 1, 102.0), book("KRW-A", H - 1, 101.0), book("KRW-A", 5, 99.0),
             {"code": "KRW-A", "timestamp": 6}]                         # late, repeated with another value, and one without levels
    trades = [trade("KRW-A", H + 1, 4, 102.0), trade("KRW-A", 5, 2, 100.0), trade("KRW-A", 5, 1, 100.0), trade("KRW-A", H + 1, 4, 102.0)]
    for kind, rows in (("orderbook", books), ("trade", trades)):
        (tmp_path / "rec" / kind / "2027-01-01").mkdir(parents=True)
        with gzip.open(tmp_path / "rec" / kind / "2027-01-01" / "00.jsonl.gz", "wt", encoding="utf-8") as fh:
            fh.writelines(json.dumps(r) + "\n" for r in rows)
    (tmp_path / "tmp").mkdir()
    files = exp008.spill(tmp_path / "rec", tmp_path / "tmp")
    assert list(files) == ["KRW-A", "KRW-B"] and len(files["KRW-A"]) == 2
    seen = array("q")
    got = list(exp008.read_events(files["KRW-A"], seen))
    assert got == [(5, 0, [(99.0, 1.5)], [(100.0, 2.0)]), (5, 1, 100.0, 0.5, True), (5, 1, 100.0, 0.5, False),
                   (H - 1, 0, [(101.0, 1.5)], [(102.0, 2.0)]), (H + 1, 0, [(102.0, 1.5)], [(103.0, 2.0)]), (H + 1, 1, 102.0, 0.5, False)]
    assert list(seen) == [5, 5, 5, H - 1, H + 1, H + 1]
