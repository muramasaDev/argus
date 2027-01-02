"""EXP-060: subscription-aware coverage, size-matched controls, the run lock, and what the comparison can and cannot see."""
import json

import numpy as np
import pytest

from argus import stats
from argus.experiments import exp060

BAR = 900_000
CFG = {**exp060.CONFIG, "end": "2027-03-14", "symbols": ["AUSDT", "BUSDT"], "baseline_bars": 96, "min_baseline": 40, "quiet_bars": 4,
       "bootstrap_n": 400, "horizons": [4], "min_events": 50, "min_blocks": 5}
T0 = exp060._ms(CFG["start"])
N = (exp060._ms(CFG["end"]) - T0) // BAR


def mark(kind, bar, symbols=None):
    return {"type": kind, "recv_ms": int(T0 + bar * BAR), **({"symbols": symbols} if symbols else {})}


def row(bar, symbol, usd, side="long"):
    ts = int(T0 + bar * BAR)
    return {"ts": ts, "recv_ms": ts + 300, "symbol": symbol, "side": side, "usd": usd}


def test_the_registered_list_is_fifty_altcoins_outside_the_first_study():
    s = exp060.CONFIG["symbols"]
    assert len(s) == len(set(s)) == 50 and not set(s) & set(exp060.exp035.CONFIG["symbols"])
    assert exp060.CONFIG["start"] >= "2027" and len(exp060.CONFIG["z_edges"]) == 12


def test_a_bar_counts_only_while_the_stream_had_asked_for_that_contract():
    g = exp060.grid([mark("connected", -1, ["AUSDT", "BUSDT"]), row(2.5, "AUSDT", 10), row(3.2, "CUSDT", 10), mark("connected", 6, ["AUSDT"]),
                     row(8.5, "AUSDT", 5), mark("disconnected", 10.5)], CFG)
    assert np.flatnonzero(g["valid"]["AUSDT"]).tolist() == [0, 1, 2, 6, 7, 8, 9]      # the process died at 3.2
    assert np.flatnonzero(g["valid"]["BUSDT"]).tolist() == [0, 1, 2]
    assert g["usd"]["AUSDT"]["long"][2] == 10 and g["usd"]["AUSDT"]["long"][8] == 5


def test_the_size_of_a_bar_uses_only_the_bars_before_it():
    o = 100 * np.cumprod(1 + np.random.default_rng(1).normal(0, 0.01, 400))
    z = exp060.zscore(o, CFG)
    r = o[1:] / o[:-1] - 1
    assert np.isnan(z[:40]).all() and z[200] == pytest.approx(r[200] / r[104:200].std(ddof=1))
    later = o.copy(); later[202:] *= 3
    assert exp060.zscore(later, CFG)[200] == z[200]


def test_the_t_tail_matches_the_printed_tables():
    assert stats.t_tail(2.228, 10) == pytest.approx(0.05, abs=1e-4) and stats.t_tail(4.587, 10) == pytest.approx(0.001, abs=1e-5)
    assert stats.t_quantile(0.05, 25) == pytest.approx(2.060, abs=1e-3) and stats.t_quantile(0.05, 11) == pytest.approx(2.201, abs=1e-3)


def test_controls_keep_away_from_bursts_and_gaps():
    valid, none = np.ones(30, bool), np.zeros(30, bool)
    valid[3] = False
    hit = none.copy(); hit[15] = True
    assert np.flatnonzero(exp060.quiet({"long": none, "short": hit}, valid, CFG)).tolist() == [*range(8, 15), *range(20, 30)]


def _world(give_back: float, after_bursts: float, seed: int = 5):
    """Fat-tailed bars. Every bar gives back a share of itself over the next four; the larger a fall, the more often it comes with
    liquidations, and those may add a rebound of their own."""
    rng = np.random.default_rng(seed)
    opens, valid, burst, events = {}, {}, {}, {}
    for s in CFG["symbols"]:
        r, hit = rng.standard_t(4, N) * 0.0015, np.zeros(N, bool)      # r[t] is the open-to-open return of bar t
        luck = rng.random(N)
        for t in range(N - 5):
            hit[t] = t > 120 and luck[t] < -r[t] / 0.02
            r[t + 1:t + 5] += (-give_back * r[t] + (after_bursts if hit[t] else 0)) / 4
        opens[s], valid[s] = 100 * np.cumprod(np.concatenate([[1.0], 1 + r[:-1]])), np.ones(N, bool)
        none = np.zeros(N, bool)
        burst[s] = {"long": hit, "short": none}
        events[s] = {"long": exp060.events(hit, valid[s], CFG), "short": none}
    return {"valid": valid, "burst": burst, "events": events}, opens


def test_a_rebound_that_follows_every_fall_is_not_credited_to_liquidations():
    cell = exp060.evaluate(*_world(0.6, 0.0), CFG)[0]
    assert cell["diff_all_bars"] > 0.0008                           # the plain comparison would have called it a pattern
    assert abs(cell["diff"]) < 0.0005 and cell["verdict"] == "근거 부족"


def test_a_rebound_only_after_liquidated_falls_is_found():
    cells = exp060.evaluate(*_world(0.0, 0.006), CFG)
    assert cells[0]["diff"] == pytest.approx(0.006, abs=0.001) and cells[0]["verdict"] == "패턴 지지" and cells[0]["beyond_cost"]
    assert cells[1]["side"] == "short" and cells[1]["events"] == 0 and cells[1]["verdict"] == "데이터 부족"


def test_events_without_enough_controls_of_their_size_are_dropped_and_counted():
    n = 400
    ret, block = np.zeros(n), np.arange(n) // 40
    z = np.where(np.arange(n) % 10 == 0, 7.0, 0.1)
    flag = np.arange(n) % 20 == 0
    flag[5::40] = True
    out = exp060.matched_boot(ret, flag, ~flag & (z < 1), z, block, CFG)
    assert out["dropped"] == 20 and out["events"] == 10


def test_counting_reads_no_price_the_run_is_locked_and_it_happens_once(tmp_path, monkeypatch):
    d = tmp_path / "raw" / "bybit" / "liquidations-alts"
    d.mkdir(parents=True)
    rows = [mark("connected", 0, CFG["symbols"]), *(row(b + 0.5, "AUSDT", 1000.0 if b % 40 == 0 and b > 60 else 2 - b * 1e-5) for b in range(96 * 8))]
    (d / "2027-01-03.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    now = T0 + 8 * 96 * BAR
    c = exp060.count(d, CFG, now_ms=now)
    assert c["events"]["long"] > 10 and c["events"]["short"] == 0 and c["blocks"]["long"] == 2 and not c["run_due"]

    def no_read(url):
        raise AssertionError("a price was asked for before the run was due")

    with pytest.raises(RuntimeError, match="runs once"):
        exp060.run(d, CFG, now_ms=now, read=no_read)
    res = exp060.run(d, CFG, now_ms=exp060._ms("2027-12-31"), read=lambda url: json.dumps({"retCode": 10001, "result": {}}).encode())
    assert res["no_price"] == CFG["symbols"] and all(x["verdict"] == "데이터 부족" for x in res["cells"])
    assert "AUSDT" in exp060.render(res) and "데이터 부족" in exp060.render(res)
    (tmp_path / "out").mkdir(); (tmp_path / "out" / "results.json").write_text("{}", encoding="utf-8")
    with pytest.raises(RuntimeError, match="has run"):
        exp060.main(tmp_path, tmp_path / "out")
