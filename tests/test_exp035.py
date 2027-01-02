"""EXP-035: coverage of the record, bursts, events, the run lock and the pooled comparison, on a made-up record."""
import json

import numpy as np
import pytest

from argus.experiments import exp035

CFG = {**exp035.CONFIG, "end": "2027-01-15", "baseline_bars": 96, "min_baseline": 40, "quiet_bars": 4, "bootstrap_n": 300,
       "symbols": ["BTCUSDT", "XRPUSDT"]}
T0 = exp035._ms("2027-01-01")
BAR = 900_000


def row(bar: float, usd: float, side: str = "long", symbol: str = "BTCUSDT") -> dict:
    ts = int(T0 + bar * BAR)
    return {"ts": ts, "recv_ms": ts + 300, "symbol": symbol, "side": side, "qty": 1.0, "price": usd, "usd": usd}


def mark(kind: str, bar: float) -> dict:
    return {"type": kind, "recv_ms": int(T0 + bar * BAR)}


def test_coverage_ends_at_a_disconnect_or_at_the_last_line_before_a_silent_restart():
    lines = [mark("connected", 0), row(3, 10), mark("disconnected", 8), mark("connected", 10), row(14.5, 10), mark("connected", 20), row(22, 10)]
    cov = exp035.coverage(lines)
    assert cov[0] == (T0, T0 + 8 * BAR)
    assert cov[1] == (T0 + 10 * BAR, int(T0 + 14.5 * BAR) + 300)          # the process died: only up to the last line it wrote
    assert cov[2][0] == T0 + 20 * BAR and len(cov) == 3


def test_only_bars_wholly_inside_a_stretch_count_and_prints_before_the_start_are_dropped():
    lines = [mark("connected", -50), row(-10, 999), row(2, 30), row(2.5, 20, "short"), mark("disconnected", 8.5), mark("connected", 10.2), row(15.5, 5)]
    g = exp035.grid(lines, CFG)
    assert g["valid"][:8].all() and not g["valid"][8:11].any() and g["valid"][11:15].all() and not g["valid"][15:].any()
    assert g["usd"]["BTCUSDT"]["long"][2] == 30 and g["usd"]["BTCUSDT"]["short"][2] == 20
    assert g["usd"]["BTCUSDT"]["long"].sum() == 35                        # the print from before 2027 is not in the grid


def test_a_burst_needs_enough_covered_history_and_an_event_needs_covered_quiet():
    n = 300
    x, valid = 2 - np.arange(n) * 1e-4, np.ones(n, bool)                   # falling slowly, so an ordinary bar never ties the top of its past
    x[[20, 150, 152, 200, 260]] = 1000.0
    valid[190:198] = False
    b = exp035.bursts(x, valid, CFG)
    assert not b[20] and b[150] and b[152] and b[200] and b[260]           # bar 20 has fewer than 40 covered bars behind it
    e = exp035.events(b, valid, CFG)
    assert e[150] and not e[152]                                           # the second bar of the same burst
    assert not e[200] and e[260]                                           # bar 200: the four bars before were not all covered
    assert not exp035.bursts(np.zeros(n), valid, CFG).any()                # nothing liquidated is never a burst


def _record(tmp_path, days: int = 14, every: int = 40):
    lines = [mark("connected", 0)]
    for b in range(days * 96):
        lines.append(row(b + 0.5, 1000.0 if b % every == 0 and b > 60 else 2 - b * 1e-5))
    by_day = {}
    for r in lines:
        day = np.datetime64(int(r["recv_ms"]), "ms").astype("datetime64[D]").astype(str)
        by_day.setdefault(day, []).append(r)
    for day, rows in by_day.items():
        (tmp_path / f"{day}.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return tmp_path


def test_counting_reads_no_price_and_the_run_is_locked_until_due(tmp_path):
    d = _record(tmp_path)
    c = exp035.count(d, CFG, now_ms=T0 + 14 * 96 * BAR)
    assert c["events"]["long"] > 20 and c["events"]["short"] == 0 and not c["run_due"] and c["covered_share"] > 0.99

    def no_read(url):
        raise AssertionError("a price was asked for before the run was due")

    with pytest.raises(RuntimeError):
        exp035.run(d, CFG, now_ms=T0 + 14 * 96 * BAR, read=no_read)
    assert exp035.count(d, CFG, now_ms=exp035._ms("2027-12-31"))["run_due"]


def test_prices_are_asked_only_inside_the_window_and_missing_bars_stay_missing():
    asked = []

    def read(url):
        asked.append(url)
        start = int(url.split("start=")[1].split("&")[0])
        return json.dumps({"result": {"list": [[str(start), "100", "0", "0", "0"], [str(start + 2 * BAR), "102", "0", "0", "0"]]}}).encode()

    o = exp035.fetch_opens("BTCUSDT", CFG, read)
    assert o[0] == 100 and np.isnan(o[1]) and o[2] == 102 and len(o) == 14 * 96
    assert all(int(u.split("start=")[1].split("&")[0]) >= T0 for u in asked)
    with pytest.raises(ValueError):
        exp035.fetch_opens("BTCUSDT", {**CFG, "start": "2026-12-01"}, read)


def test_a_planted_rebound_after_long_liquidations_is_found_and_the_other_side_lacks_data(tmp_path):
    cfg = {**CFG, "min_events": 20, "horizons": [4]}
    found = exp035.find(exp035.read_record(_record(tmp_path), cfg), cfg)
    n = len(found["valid"])
    rng = np.random.default_rng(3)
    step = rng.normal(0, 0.001, n)
    for t in np.flatnonzero(found["events"]["BTCUSDT"]["long"]):
        step[t + 2:t + 6] += 0.003                                         # the open-to-open moves inside the four bars after entry
    opens = {"BTCUSDT": 100 * np.cumprod(1 + step), "XRPUSDT": 100 * np.cumprod(1 + rng.normal(0, 0.001, n))}
    cells = {c["side"]: c for c in exp035.evaluate(found, opens, cfg)}
    assert cells["long"]["diff"] > 0.008 and cells["long"]["verdict"] == "패턴 지지"
    assert cells["short"]["events"] == 0 and cells["short"]["verdict"] == "데이터 부족"
    assert cells["long"]["event_blocks"] == 2 and cells["long"]["p_t"] > cells["long"]["p"]      # two weeks: the resampled p claims too much
    rec = {"covered_bars": n, "covered_share": 1.0}
    text = exp035.render({"generated_at": "x", "record": rec, "config": cfg, "cells": list(cells.values())})
    rows = [line for line in text.splitlines() if line.startswith("| ") and "시간" in line][:2]
    assert all(r.count("|") == 11 for r in rows) and "(2) |" in rows[0]
