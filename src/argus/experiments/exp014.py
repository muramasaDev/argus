"""EXP-014: does the Binance price lead Upbit at second scale, and does acting on it survive Upbit's costs?

Every value in CONFIG and the decision rule were fixed in docs/research/EXPERIMENTS.md section 24
before any Binance file was fetched. Upbit quotes come from the Tardis free days (see EXP-010).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from argus import stats
from argus.data import binance, tardis
from argus.experiments import exp004
from argus.experiments.exp013 import day_boot

UTC = timezone.utc
DAY_S = 86_400

CONFIG = {
    "id": "EXP-014",
    "pairs": {"KRW-BTC": "BTCUSDT", "KRW-ETH": "ETHUSDT", "KRW-ZRX": "ZRXUSDT"},
    "dev": [(2021, 4), (2023, 12)],
    "val": [(2024, 1), (2025, 12)],
    "delay_s": 1,
    "lookback_s": 5,
    "threshold": 0.0015,
    "sensitivity": [0.0010, 0.0025],
    "holds_s": [10, 60],
    "ic_horizons_s": [1, 5, 10, 30, 60],
    "exit_wait_s": 30,
    "fee": 0.0005,
    "bootstrap_n": 5000,
    "seed": 20261229,
    "min_trades": 300,
    "min_days": 12,
    "alpha": 0.05,
}


def quotes_by_second(s: dict, day: str) -> tuple[np.ndarray, np.ndarray]:
    """Upbit best bid and ask for each second of the UTC day; NaN where exp004.samples had no fresh book."""
    day0 = int(datetime.fromisoformat(day).replace(tzinfo=UTC).timestamp())
    bid, ask = np.full(DAY_S, np.nan), np.full(DAY_S, np.nan)
    i = s["t"] // 1000 - day0
    ok = (i >= 0) & (i < DAY_S)
    bid[i[ok]], ask[i[ok]] = s["bid"][ok], s["ask"][ok]
    return bid, ask


def _shift(x: np.ndarray, k: int) -> np.ndarray:
    """x[t - k] at position t; NaN where that reaches outside the day."""
    out = np.full(len(x), np.nan)
    if k >= 0:
        out[k:] = x[: len(x) - k] if k else x
    else:
        out[:k] = x[-k:]
    return out


def gap(bid: np.ndarray, ask: np.ndarray, b_close: np.ndarray, cfg: dict = CONFIG) -> np.ndarray:
    """How much more Binance moved than Upbit over the last 5 s, using only Binance bars that ended >= 1 s ago."""
    mid = (bid + ask) / 2
    lag = cfg["delay_s"] + 1                      # the bar that starts at t - lag ends at t - delay
    b_now, b_then = _shift(b_close, lag), _shift(b_close, lag + cfg["lookback_s"])
    with np.errstate(invalid="ignore", divide="ignore"):
        return (np.log(b_now) - np.log(b_then)) - (np.log(mid) - np.log(_shift(mid, cfg["lookback_s"])))


def trades(g: np.ndarray, bid: np.ndarray, ask: np.ndarray, threshold: float, hold: int, cfg: dict = CONFIG) -> tuple[list[float], int]:
    """Net return of each entry (buy at the ask, sell at the bid `hold` s later), never two at once. Also how many were dropped."""
    out, dropped, free_at = [], 0, 0
    with np.errstate(invalid="ignore"):
        hits = np.flatnonzero(g >= threshold)
    for t in hits:
        if t < free_at or np.isnan(ask[t]):
            continue
        j = next((k for k in range(t + hold, min(t + hold + cfg["exit_wait_s"] + 1, DAY_S)) if not np.isnan(bid[k])), None)
        if j is None:
            dropped += 1
            free_at = t + hold
            continue
        out.append(float(bid[j] * (1 - cfg["fee"]) / (ask[t] * (1 + cfg["fee"])) - 1))
        free_at = j
    return out, dropped


def _ic(g: np.ndarray, fwd: np.ndarray) -> float | None:
    ok = np.isfinite(g) & np.isfinite(fwd)
    if ok.sum() < 1000:
        return None
    a, b = exp004._ranks(g[ok]), exp004._ranks(fwd[ok])
    return float(np.corrcoef(a, b)[0, 1])


def run(root: Path, log=print) -> dict:
    cfg = CONFIG
    seg_days = {k: tardis.first_days(*cfg[k]) for k in ("dev", "val")}
    thresholds = [cfg["threshold"], *cfg["sensitivity"]]
    res = {"config": {**cfg, "dev": [list(x) for x in cfg["dev"]], "val": [list(x) for x in cfg["val"]]},
           "generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "markets": {}, "missing": []}
    for market, sym in cfg["pairs"].items():
        m = {}
        for seg, days in seg_days.items():
            acc = {(th, h): {"net": [], "day": [], "dropped": 0} for th in thresholds for h in cfg["holds_s"]}
            gs, fw = [], {h: [] for h in cfg["ic_horizons_s"]}
            used = signal_seconds = 0
            for di, day in enumerate(days):
                d = tardis.load_day(root, market, day)
                b = binance.closes(root, sym, day)
                if d is None or b is None:
                    res["missing"].append(f"{market} {day}: {'업비트' if d is None else '바이낸스'} 파일 없음")
                    continue
                bid, ask = quotes_by_second(exp004.samples(d), day)
                g = gap(bid, ask, b, cfg)
                used += 1
                signal_seconds += int(np.isfinite(g).sum())
                mid = (bid + ask) / 2
                gs.append(g)
                for h in cfg["ic_horizons_s"]:
                    with np.errstate(invalid="ignore", divide="ignore"):
                        fw[h].append(np.log(_shift(mid, -h)) - np.log(mid))
                for (th, h), a in acc.items():
                    net, dropped = trades(g, bid, ask, th, h, cfg)
                    a["net"] += net
                    a["day"] += [di] * len(net)
                    a["dropped"] += dropped
                log(f"{market} {day}: {int(np.isfinite(g).sum())} seconds with a signal value")
            G = np.concatenate(gs) if gs else np.array([])
            cell = {"days": used, "signal_seconds": signal_seconds,
                    "gap_abs_p99_bp": float(np.nanpercentile(np.abs(G), 99) * 1e4) if len(G) and np.isfinite(G).any() else None,
                    "ic": {str(h): _ic(G, np.concatenate(fw[h])) if gs else None for h in cfg["ic_horizons_s"]}, "rules": {}}
            for (th, h), a in acc.items():
                net = np.array(a["net"])
                cell["rules"][f"{th:.4f}|{h}"] = {"threshold": th, "hold_s": h, "trades": len(net), "dropped": a["dropped"],
                                                 "trade_days": len(set(a["day"])), "win_share": float((net > 0).mean()) if len(net) else None,
                                                 "net": day_boot(net, np.array(a["day"]), cfg)}
            m[seg] = cell
        res["markets"][market] = m
    main_cells = [res["markets"][mk]["val"]["rules"][f"{cfg['threshold']:.4f}|{h}"] for mk in cfg["pairs"] for h in cfg["holds_s"]]
    with_p = [c for c in main_cells if c["net"]["p"] is not None]
    for c, adj in zip(with_p, stats.holm([c["net"]["p"] for c in with_p])):
        c["p_holm"] = adj
    for mk in cfg["pairs"]:
        for h in cfg["holds_s"]:
            key = f"{cfg['threshold']:.4f}|{h}"
            v, d = res["markets"][mk]["val"]["rules"][key], res["markets"][mk]["dev"]["rules"][key]
            if v["trades"] < cfg["min_trades"] or v["trade_days"] < cfg["min_days"]:
                v["verdict"] = "데이터 부족"
            elif v["net"]["mean"] <= 0:
                v["verdict"] = "기각"
            elif v.get("p_holm") is not None and v["p_holm"] < cfg["alpha"] and d["net"]["mean"] is not None and d["net"]["mean"] > 0:
                v["verdict"] = "모의투자 후보"
            else:
                v["verdict"] = "근거 부족"
    return res


def _bp(x, d=1):
    return "–" if x is None else f"{x * 1e4:+.{d}f}bp"


def render(res: dict) -> str:
    cfg = res["config"]
    L = ["# EXP-014 바이낸스 가격이 업비트를 앞서는가 (초 단위)", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 24절. 업비트는 Tardis 무료일(매월 1일 UTC), 바이낸스는 공개 1초 봉. 2026년은 쓰지 않았다.", "",
         "바이낸스 가격은 1초 이상 전에 끝난 봉만 썼다. 두 거래소 시각의 어긋남은 확인하지 못했다(미확인).", "",
         "## 진입 규칙 (격차가 임계값 이상이면 매도호가에 사고 h초 뒤 매수호가에 판다)", "",
         "| 종목 | 구간 | 임계값 | 보유 | 거래 | 거래일 | 평균 순수익 | 95% 구간 | p (Holm) | 승률 | 버린 거래 | 판정 |", "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for mk, m in res["markets"].items():
        for seg in ("dev", "val"):
            for r in m[seg]["rules"].values():
                n = r["net"]
                main = abs(r["threshold"] - cfg["threshold"]) < 1e-12
                p = "–" if n["p"] is None else f"{n['p']:.3f}" + (f" ({r['p_holm']:.3f})" if "p_holm" in r else "")
                ci = "–" if n["ci_low"] is None else f"{_bp(n['ci_low'])} ~ {_bp(n['ci_high'])}"
                win = "–" if r["win_share"] is None else f"{r['win_share']:.0%}"
                L.append(f"| {mk} | {'개발' if seg == 'dev' else '검증'} | {r['threshold'] * 1e4:.0f}bp{'' if main else ' (민감도)'} | {r['hold_s']}초 | {r['trades']:,} | {r['trade_days']} | "
                         f"{_bp(n['mean'])} | {ci} | {p} | {win} | {r['dropped']} | {r.get('verdict', '')} |")
    L += ["", "판정은 임계값 15bp의 검증 구간 칸에만 붙는다.", "", "## 격차의 예측력 (순위 상관, 판정에 쓰지 않음)", "",
          "| 종목 | 구간 | 날 | 신호 값이 있는 초 | 격차 절대값 상위 1% | " + " | ".join(f"{h}초" for h in cfg["ic_horizons_s"]) + " |",
          "|---|---|---|---|---|" + "---|" * len(cfg["ic_horizons_s"])]
    for mk, m in res["markets"].items():
        for seg in ("dev", "val"):
            c = m[seg]
            ics = " | ".join("–" if c["ic"][str(h)] is None else f"{c['ic'][str(h)]:+.3f}" for h in cfg["ic_horizons_s"])
            p99 = "–" if c["gap_abs_p99_bp"] is None else f"{c['gap_abs_p99_bp']:.1f}bp"
            L.append(f"| {mk} | {'개발' if seg == 'dev' else '검증'} | {c['days']} | {c['signal_seconds']:,} | {p99} | {ics} |")
    L += ["", "## 빠진 날", "", *([f"- {x}" for x in res["missing"]] or ["없음."]), ""]
    return "\n".join(L)


def main(root: Path, out_dir: Path, fetch: bool = False) -> dict:
    if fetch:
        days = tardis.first_days(CONFIG["dev"][0], CONFIG["val"][1])
        print(binance.fetch(root, list(CONFIG["pairs"].values()), days))
    res = run(root)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
