"""EXP-015: returns after bullish chart patterns (harmonic, double bottom, inverse head and shoulders).

Registered in docs/research/EXPERIMENTS.md section 25 before any pattern outcome was computed.
Detection comes from argus.analysis.patterns and uses no bar after a pattern's confirmation.
"""
from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np

from argus import stats
from argus.analysis import patterns
from argus.experiments import exp009, exp013

CONFIG = {
    "id": "EXP-015",
    "always": ["KRW-BTC", "KRW-ETH"],
    "segments": {"dev": ["2018-01-01", "2024-01-01"], "val": ["2024-01-01", "2026-01-01"]},
    "timeframes": {"15m": {"group": 1, "threshold": 0.01, "limit": 96}, "60m": {"group": 4, "threshold": 0.02, "limit": 48}},
    "cells": ["H", "D", "I"],
    "fee": 0.0005,
    "min_slip": 0.0005,
    "bootstrap_n": 5000,
    "seed": 20261229,
    "control_seed": 20261230,
    "min_trades": 300,
    "alpha": 0.05,
}
CELL_KO = {"H": "하모닉 상승형", "D": "이중 바닥", "I": "역헤드앤숄더"}
HARMONIC = ("gartley", "bat", "butterfly", "crab", "deep_crab", "shark", "cypher")
BULL = {"double_bottom": "D", "inverse_head_and_shoulders": "I"}
BEAR = {"double_top": "D", "head_and_shoulders": "I"}
DAY0 = date(2018, 1, 1)


def bars(g: dict, group: int) -> dict:
    """Existing bars only, in order, with `slot` = position on the regular time grid of that bar size.

    group 1 keeps the 15-minute bars. group 4 builds hourly bars from four 15-minute bars on the UTC hour
    and makes no bar for an hour that lacks any of the four.
    """
    o, h, l, c = g["open"], g["high"], g["low"], g["close"]
    if group == 1:
        ok = ~np.isnan(c)
        return {"open": o[ok], "high": h[ok], "low": l[ok], "close": c[ok], "slot": np.flatnonzero(ok)}
    n = len(c) // group
    cut = lambda x: x[:n * group].reshape(n, group)
    ok = ~np.isnan(cut(c)).any(axis=1)
    return {"open": cut(o)[ok, 0], "high": cut(h)[ok].max(axis=1), "low": cut(l)[ok].min(axis=1), "close": cut(c)[ok, -1],
            "slot": np.flatnonzero(ok)}


def slot_day(slot: int, group: int) -> date:
    return DAY0 + timedelta(seconds=int(slot) * exp013.BAR * group)


def signals(found: list[dict]) -> tuple[list[dict], list[dict]]:
    """(bullish trade signals, bearish reference signals), each {cell, bar, target, stop, name}.

    bar is the bar whose close completes the signal: the confirmation bar for harmonics, the breakout bar
    for the two neckline patterns. A neckline pattern that never broke out gives no signal.
    """
    bull, bear = [], []
    for p in found:
        conv = p.get("convention") or {}
        if p["kind"] == "harmonic" and p["name"] in HARMONIC:
            row = {"cell": "H", "bar": p["confirmed_at"], "target": conv.get("target1"), "stop": conv.get("stop"), "name": p["name"]}
        elif p["name"] in BULL or p["name"] in BEAR:
            if p.get("breakout_at") is None:
                continue
            row = {"cell": (BULL | BEAR)[p["name"]], "bar": p["breakout_at"], "target": conv.get("target"), "stop": conv.get("stop"), "name": p["name"]}
        else:
            continue
        (bull if p["direction"] == "bullish" else bear).append(row)
    return bull, bear


def simulate(b: dict, i: int, target: float, stop: float, limit: int) -> dict | None:
    """Buy at the open of bar i; sell at the stop, the target or, once `limit` bar periods have passed, at that bar's open.

    The limit is counted on the time grid, so missing bars do not stretch it: the exit is the open of the first
    existing bar at or after entry + limit periods. A bar that touches both levels counts as stopped.
    None when the data ends first.
    """
    o, h, l, slot = b["open"], b["high"], b["low"], b["slot"]
    for j in range(i, len(o)):
        if j > i:
            if slot[j] - slot[i] >= limit:
                return {"exit_px": float(o[j]), "reason": "time", "bars": j - i, "exit_bar": j}
            if o[j] <= stop:
                return {"exit_px": float(o[j]), "reason": "stop", "bars": j - i, "exit_bar": j}
            if o[j] >= target:
                return {"exit_px": float(o[j]), "reason": "target", "bars": j - i, "exit_bar": j}
        if l[j] <= stop:
            return {"exit_px": float(stop), "reason": "stop", "bars": j - i, "exit_bar": j}
        if h[j] >= target:
            return {"exit_px": float(target), "reason": "target", "bars": j - i, "exit_bar": j}
    return None


def next_bar(b: dict, k: int) -> int | None:
    """Index of the bar right after bar k on the time grid, or None if that bar does not exist."""
    return k + 1 if k + 1 < len(b["slot"]) and b["slot"][k + 1] == b["slot"][k] + 1 else None


def market_trades(b: dict, group: int, limit: int, sigs: list[dict], allowed, rng, cfg: dict = CONFIG) -> tuple[list[dict], dict]:
    """Pattern trades of one market at one bar size, each with its matched control. Also the count of dropped signals by reason."""
    out, dropped = [], {"no_next_bar": 0, "not_in_pool": 0, "no_levels": 0, "already_past_level": 0, "position_open": 0, "data_ended": 0}
    days = [slot_day(s, group) for s in b["slot"]]
    month = np.array([d.year * 12 + d.month for d in days])
    day_ok = {d: allowed(d) for d in set(days)}
    # bars a control may enter on: the bar before it exists on the grid, and the day passes the same filter as a pattern entry
    can_enter = np.array([k > 0 and b["slot"][k] == b["slot"][k - 1] + 1 and day_ok[days[k]] for k in range(len(days))])
    busy_until = {}
    for s in sorted(sigs, key=lambda x: x["bar"]):
        i = next_bar(b, s["bar"])
        if i is None:
            dropped["no_next_bar"] += 1
            continue
        day = slot_day(b["slot"][i], group)
        if not allowed(day):
            dropped["not_in_pool"] += 1
            continue
        if s["target"] is None or s["stop"] is None:
            dropped["no_levels"] += 1
            continue
        entry = float(b["open"][i])
        if not s["stop"] < entry < s["target"]:
            dropped["already_past_level"] += 1
            continue
        if busy_until.get(s["cell"], -1) >= i:
            dropped["position_open"] += 1
            continue
        t = simulate(b, i, s["target"], s["stop"], limit)
        if t is None:
            dropped["data_ended"] += 1
            continue
        busy_until[s["cell"]] = t["exit_bar"]
        row = {"cell": s["cell"], "name": s["name"], "day": day, "entry_px": entry, **t,
               "net": exp013.net_return(entry, t["exit_px"], cfg), "net2": exp013.net_return(entry, t["exit_px"], cfg, 2.0), "control": None}
        # control: a random eligible entry bar of the same market and month, same level distances and time limit
        pick = np.flatnonzero(can_enter & (month == month[i]))
        if len(pick):
            ci = int(rng.choice(pick))
            ce = float(b["open"][ci])
            c = simulate(b, ci, ce * s["target"] / entry, ce * s["stop"] / entry, limit)
            if c is not None:
                row["control"] = exp013.net_return(ce, c["exit_px"], cfg)
        out.append(row)
    return out, dropped


def forward_returns(b: dict, group: int, limit: int, sigs: list[dict], allowed, rng) -> list[dict]:
    """Reference only: open-to-open return over `limit` bars after a bearish signal, and after a random bar of the same month."""
    out = []
    month = np.array([(d := slot_day(s, group)).year * 12 + d.month for s in b["slot"]])
    o = b["open"]
    for s in sigs:
        i = next_bar(b, s["bar"])
        if i is None or i + limit >= len(o) or not allowed(slot_day(b["slot"][i], group)):
            continue
        pick = [k for k in np.flatnonzero(month == month[i]) if k + limit < len(o)]
        if not pick:
            continue
        k = int(rng.choice(pick))
        out.append({"cell": s["cell"], "day": slot_day(b["slot"][i], group), "ret": float(o[i + limit] / o[i] - 1), "control": float(o[k + limit] / o[k] - 1)})
    return out


def summarise(trades: list[dict], cfg: dict = CONFIG) -> dict:
    n = len(trades)
    if not n:
        return {"trades": 0}
    net = np.array([t["net"] for t in trades])
    day = np.array([(t["day"] - DAY0).days for t in trades])
    paired = [(t["net"] - t["control"], (t["day"] - DAY0).days) for t in trades if t["control"] is not None]
    share = lambda r: sum(t["reason"] == r for t in trades) / n
    return {"trades": n, "net": exp013.day_boot(net, day, cfg), "net_2x_slip": float(np.mean([t["net2"] for t in trades])),
            "win_share": float((net > 0).mean()), "target_share": share("target"), "stop_share": share("stop"), "time_share": share("time"),
            "mean_bars": float(np.mean([t["bars"] for t in trades])),
            "control_mean": float(np.mean([t["control"] for t in trades if t["control"] is not None])) if paired else None,
            "vs_control": exp013.day_boot(np.array([p[0] for p in paired]), np.array([p[1] for p in paired]), cfg) if paired else None}


def verdict(val: dict, dev: dict, cfg: dict = CONFIG) -> str:
    if val["trades"] < cfg["min_trades"]:
        return "데이터 부족"
    n = val["net"]
    if n["mean"] <= 0:
        return "기각"
    vc = val["vs_control"]
    if (n.get("p_holm") is not None and n["p_holm"] < cfg["alpha"] and dev["trades"] and dev["net"]["mean"] > 0 and val["net_2x_slip"] > 0
            and vc is not None and vc["mean"] > 0 and vc["p"] is not None and vc["p"] < cfg["alpha"]):
        return "모의투자 후보"
    return "근거 부족"


def run(data: Path, log=print) -> dict:
    cfg = CONFIG
    panel = exp009.load_panel(Path(data) / "raw" / "upbit" / "daily")
    pool = exp013.pools(panel, exp013.CONFIG)
    seg = {k: (date.fromisoformat(a), date.fromisoformat(b)) for k, (a, b) in cfg["segments"].items()}
    lo, hi = seg["dev"][0], seg["val"][1]
    markets = cfg["always"] + sorted({m for d, ms in pool.items() if lo <= d < hi for m in ms})
    rng = np.random.default_rng(cfg["control_seed"])
    ref_rng = np.random.default_rng(cfg["control_seed"] + 1)      # reference draws must not shift the controls
    trades = {tf: [] for tf in cfg["timeframes"]}
    refs = {tf: [] for tf in cfg["timeframes"]}
    dropped = {tf: {} for tf in cfg["timeframes"]}
    names, missing = {}, []
    for m in markets:
        g = exp013.load_grid(data, m)
        if g is None:
            missing.append(m)
            continue
        allowed = (lambda d: lo <= d < hi) if m in cfg["always"] else (lambda d, m=m: lo <= d < hi and m in pool.get(d, ()))
        for tf, spec in cfg["timeframes"].items():
            b = bars(g, spec["group"])
            if len(b["close"]) < 100:
                continue
            found = patterns.detect(b["open"], b["high"], b["low"], b["close"], ("harmonic", "classical"), {"threshold": spec["threshold"]})
            bull, bear = signals(found)
            got, drop = market_trades(b, spec["group"], spec["limit"], bull, allowed, rng, cfg)
            trades[tf] += got
            for k, v in drop.items():
                dropped[tf][k] = dropped[tf].get(k, 0) + v
            refs[tf] += forward_returns(b, spec["group"], spec["limit"], bear, allowed, ref_rng)
            for t in got:
                if t["cell"] == "H":
                    names[t["name"]] = names.get(t["name"], 0) + 1
        log(f"{m}: " + ", ".join(f"{tf} {len(trades[tf])}" for tf in trades))
    res = {"config": cfg, "markets": len(markets), "missing_markets": missing, "cells": [], "dropped": dropped, "harmonic_names": names,
           "reference": [], "generated_at": datetime.now(UTC).isoformat(timespec="seconds")}
    for tf in cfg["timeframes"]:
        for cell in cfg["cells"]:
            row = {"timeframe": tf, "cell": cell}
            for k, (a, z) in seg.items():
                row[k] = summarise([t for t in trades[tf] if t["cell"] == cell and a <= t["day"] < z], cfg)
            res["cells"].append(row)
            r = [x for x in refs[tf] if x["cell"] == cell and seg["val"][0] <= x["day"] < seg["val"][1]]
            res["reference"].append({"timeframe": tf, "cell": cell, "n": len(r),
                                     "after_bearish": float(np.mean([x["ret"] for x in r])) if r else None,
                                     "random_bar": float(np.mean([x["control"] for x in r])) if r else None})
    # Holm over all six registered cells: a cell without a p-value counts as p = 1, so it cannot loosen the others
    nets = [c["val"].get("net") for c in res["cells"]]
    ps = [1.0 if n is None or n["p"] is None else n["p"] for n in nets]
    for n, adj in zip(nets, stats.holm(ps)):
        if n is not None and n["p"] is not None:
            n["p_holm"] = adj
    for c in res["cells"]:
        c["verdict"] = verdict(c["val"], c["dev"], cfg)
    return res


def _pc(x, d=3):
    return "–" if x is None else f"{x * 100:+.{d}f}%"


def render(res: dict) -> str:
    L = ["# EXP-015 차트 패턴 뒤의 손익", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 25절. 종목 {res['markets']}개(KRW-BTC, KRW-ETH와 기간 중 거래대금 상위 20에 든 종목). 2026년은 쓰지 않았다.",
         "상승형 패턴만 매수했다. 목표가와 손절가는 패턴의 관례적 수준이다. 지금 상장된 종목만 있어 생존 편향이 있다.", "",
         "| 봉 | 패턴 | 구간 | 거래 | 건당 평균 순수익 | 95% 구간 | p (Holm) | 미끄러짐 2배 | 대조군 평균 | 대조군과의 차이 (p) | 승률 | 목표 / 손절 / 시간 | 평균 보유 봉 | 판정 |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for c in res["cells"]:
        for k in ("dev", "val"):
            s = c[k]
            head = f"| {c['timeframe']} | {CELL_KO[c['cell']]} | {'개발' if k == 'dev' else '검증'} "
            if not s["trades"]:
                L.append(head + f"| 0 | – | – | – | – | – | – | – | – | – | {c['verdict'] if k == 'val' else ''} |")
                continue
            n, vc = s["net"], s["vs_control"]
            p = "–" if n["p"] is None else f"{n['p']:.3f}" + (f" ({n['p_holm']:.3f})" if "p_holm" in n else "")
            diff = "–" if vc is None else f"{_pc(vc['mean'])} ({'–' if vc['p'] is None else format(vc['p'], '.3f')})"
            L.append(head + f"| {s['trades']:,} | {_pc(n['mean'])} | {_pc(n['ci_low'])} ~ {_pc(n['ci_high'])} | {p} | {_pc(s['net_2x_slip'])} | {_pc(s['control_mean'])} | {diff} | "
                     f"{s['win_share']:.0%} | {s['target_share']:.0%} / {s['stop_share']:.0%} / {s['time_share']:.0%} | {s['mean_bars']:.1f} | {c['verdict'] if k == 'val' else ''} |")
    L += ["", "대조군은 같은 종목·같은 달의 무작위 봉에서, 진입가 대비 같은 비율의 목표가·손절가와 같은 시간 한도로 매수한 결과다.", "",
          "## 버린 신호", "", "| 봉 | 다음 봉 없음 | 풀 밖 | 수준 없음 | 시가가 이미 수준 밖 | 보유 중 | 자료 끝 |", "|---|---|---|---|---|---|---|"]
    for tf, d in res["dropped"].items():
        L.append(f"| {tf} | " + " | ".join(f"{d.get(k, 0):,}" for k in ("no_next_bar", "not_in_pool", "no_levels", "already_past_level", "position_open", "data_ended")) + " |")
    L += ["", "하모닉 거래의 패턴별 건수(두 봉 주기 합): " + (", ".join(f"{patterns.HARMONIC_NAMES_KO.get(k, k)} {v:,}" for k, v in sorted(res["harmonic_names"].items(), key=lambda x: -x[1])) or "없음") + ".", "",
          "## 참고: 하락형 패턴 뒤의 수익률 (검증 구간, 판정 없음)", "",
          "| 봉 | 패턴 | 건수 | 패턴 뒤 평균 | 같은 달 무작위 봉 평균 |", "|---|---|---|---|---|"]
    ko = {"H": "하모닉 하락형", "D": "이중 천장", "I": "헤드앤숄더"}
    for r in res["reference"]:
        L.append(f"| {r['timeframe']} | {ko[r['cell']]} | {r['n']:,} | {_pc(r['after_bearish'])} | {_pc(r['random_bar'])} |")
    L += ["", "시간 한도(15분 봉 96개, 60분 봉 48개) 동안 시가에서 시가까지의 수익률이며 비용은 넣지 않았다.",
          f"봉 파일이 없어 뺀 종목: {', '.join(res['missing_markets']) or '없음'}.", ""]
    return "\n".join(L)


def main(data: Path, out_dir: Path) -> dict:
    res = run(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
