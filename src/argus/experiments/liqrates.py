"""How often a leveraged position was liquidated, by size of the contract, side, leverage and holding time.

A measurement, not a strategy: every day of 2021 to 2025 is an entry at that day's open, long and short, and the
position counts as liquidated when a daily low (long) or high (short) inside the holding window reaches the
liquidation price of an isolated position with no margin added. Definitions were fixed in
docs/research/EXPERIMENTS.md section 64 before this was computed. Daily bars of Binance USDT perpetuals on disk;
nothing from 2026 is read.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from argus.data import binance
from argus.experiments import exp030 as base, exp050

CONFIG = {
    "first_day": "2020-11-01", "last_day": "2025-12-31",      # bars from here; entries from `first_entry`
    "first_entry": "2021-01-01",
    "leverages": [1, 3, 5, 10, 20], "holds": [1, 7, 30], "mmr": [0.005, 0.025],
    "volume_days": 30, "min_volume": 1_000_000.0, "mid_volume": 10_000_000.0, "large_volume": 100_000_000.0,
    "named": {"BTCUSDT": "BTC", "ETHUSDT": "ETH"},
    "shown_mmr": {"BTC": 0.005, "ETH": 0.005, "large": 0.025, "mid": 0.025, "small": 0.025},
    "detail_hold": 7,
    "excluded_bases": base.CONFIG["excluded_bases"],
}
GROUPS = ["BTC", "ETH", "large", "mid", "small"]
GROUP_KO = {"BTC": "BTC", "ETH": "ETH", "large": "대형 (1억 USDT 이상)", "mid": "중형 (1,000만~1억)", "small": "소형 (100만~1,000만)"}
SIDE_KO = {"long": "매수", "short": "매도"}


def load(data: Path, cfg: dict = CONFIG) -> dict:
    """Arrays of shape (days, symbols): open, high, low, close, quote volume. A day without a bar is NaN."""
    folder = binance.um_daily_path(data, "X", "2020-01").parent.parent
    symbols = sorted(d.name for d in folder.iterdir() if d.is_dir() and base.in_universe(d.name, cfg)) if folder.exists() else []
    days = base._days(cfg["first_day"], cfg["last_day"])
    idx = {d: i for i, d in enumerate(days)}
    kept, cols = [], []
    for s in symbols:
        bars, rng = base.read_bars(data, s, first=cfg["first_day"]), exp050.read_range(data, s)
        col = np.full((len(days), 5), np.nan)
        for d, (o, c, v) in bars.items():
            hl = rng.get(d)
            if d in idx and hl and o > 0 and c > 0 and hl[0] > 0 and hl[1] > 0:
                col[idx[d]] = (o, hl[0], hl[1], c, v)
        if not np.isnan(col[:, 0]).all():
            kept.append(s)
            cols.append(col)
    a = np.stack(cols, axis=1) if cols else np.zeros((len(days), 0, 5))
    return {"days": days, "symbols": kept, "open": a[:, :, 0], "high": a[:, :, 1], "low": a[:, :, 2], "close": a[:, :, 3], "volume": a[:, :, 4]}


def groups(p: dict, cfg: dict = CONFIG) -> np.ndarray:
    """Index into GROUPS for every (day, symbol), -1 where the entry is not counted. Only bars before the day are used."""
    v, n = p["volume"], cfg["volume_days"]
    out = np.full(v.shape, -1)
    named = {j: GROUPS.index(cfg["named"][s]) for j, s in enumerate(p["symbols"]) if s in cfg["named"]}
    for t in range(n, v.shape[0]):
        w = v[t - n:t]
        full = ~np.isnan(w).any(axis=0)
        med = np.where(full, np.median(np.where(np.isnan(w), 0.0, w), axis=0), np.nan)
        g = np.full(v.shape[1], -1)
        with np.errstate(invalid="ignore"):
            g[med >= cfg["min_volume"]] = GROUPS.index("small")
            g[med >= cfg["mid_volume"]] = GROUPS.index("mid")
            g[med >= cfg["large_volume"]] = GROUPS.index("large")
        for j, k in named.items():
            if g[j] >= 0:
                g[j] = k
        out[t] = g
    return out


def _window(p: dict, hold: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per (day, symbol): lowest low, highest high and last close of the `hold` days that start there. Days without a bar are skipped."""
    lo, hi, c = p["low"], p["high"], p["close"]
    m = lo.shape[0]
    low, high, last = lo.copy(), hi.copy(), c.copy()
    for k in range(1, hold):
        pad = np.full((k, lo.shape[1]), np.nan)
        low = np.fmin(low, np.vstack([lo[k:], pad]))
        high = np.fmax(high, np.vstack([hi[k:], pad]))
        nxt = np.vstack([c[k:], pad])
        last = np.where(np.isnan(nxt), last, nxt)
    return low[:m], high[:m], last[:m]


def compute(p: dict, cfg: dict = CONFIG) -> dict:
    """Counts by maintenance rate, group, side, leverage and holding time; by year and the share that ended in favour for `detail_hold`."""
    days, o = p["days"], p["open"]
    g = groups(p, cfg)
    first = next((i for i, d in enumerate(days) if d >= cfg["first_entry"]), len(days))
    years = sorted({d[:4] for d in days[first:]})
    year_of = np.array([int(d[:4]) for d in days])
    rates = {f"{r:g}": {k: {s: {} for s in SIDE_KO} for k in GROUPS} for r in cfg["mmr"]}
    by_year = {f"{r:g}": {k: {s: {} for s in SIDE_KO} for k in GROUPS} for r in cfg["mmr"]}
    favour = {f"{r:g}": {k: {s: {} for s in SIDE_KO} for k in GROUPS} for r in cfg["mmr"]}
    for hold in cfg["holds"]:
        low, high, last = _window(p, hold)
        entry = np.zeros(o.shape, dtype=bool)
        entry[first:len(days) - hold + 1] = True              # the window must end on or before the last day
        entry &= ~np.isnan(o) & (g >= 0)
        for r in cfg["mmr"]:
            for lev in cfg["leverages"]:
                with np.errstate(invalid="ignore"):
                    hit = {"long": entry & (low <= o * (1 - 1 / lev + r)), "short": entry & (high >= o * (1 + 1 / lev - r))}
                    good = {"long": last > o, "short": last < o}
                for k, name in enumerate(GROUPS):
                    in_group = entry & (g == k)
                    n = int(in_group.sum())
                    for side in SIDE_KO:
                        h = hit[side] & in_group
                        liq = int(h.sum())
                        rates[f"{r:g}"][name][side].setdefault(str(lev), {})[str(hold)] = {"n": n, "liq": liq, "rate": liq / n if n else None}
                        if hold == cfg["detail_hold"]:
                            per = {}
                            for y in years:
                                rows = year_of == int(y)
                                ny = int(in_group[rows].sum())
                                per[y] = {"n": ny, "rate": int(h[rows].sum()) / ny if ny else None}
                            by_year[f"{r:g}"][name][side][str(lev)] = per
                            favour[f"{r:g}"][name][side][str(lev)] = {"liq": liq, "share": int((h & good[side]).sum()) / liq if liq else None}
    return {"rates": rates, "by_year": by_year, "favourable": favour, "years": years}


def lookup(res: dict, group: str, side: str, leverage: int) -> dict | None:
    """The row the order ticket shows: the rates of one group, side and leverage at the maintenance rate fixed for that group."""
    r = f"{res['config']['shown_mmr'].get(group, 0):g}"
    row = res["rates"].get(r, {}).get(group, {}).get(side, {}).get(str(leverage))
    return None if row is None else {"group": group, "side": side, "leverage": leverage, "mmr": float(r), "holds": row}


def group_of(symbol: str, turnover_24h: float | None, cfg: dict = CONFIG) -> str | None:
    """The group of a contract on the order ticket: by name for BTC and ETH, else by a day's turnover (an approximation of the 30-day median)."""
    if symbol in cfg["named"]:
        return cfg["named"][symbol]
    if turnover_24h is None or turnover_24h < cfg["min_volume"]:
        return None
    return "large" if turnover_24h >= cfg["large_volume"] else "mid" if turnover_24h >= cfg["mid_volume"] else "small"


def run(data: Path, cfg: dict = CONFIG) -> dict:
    p = load(data, cfg)
    if p["days"] and max(p["days"]) >= base.CUTOFF:
        raise ValueError("2026 is the untouched final segment; it is not read")
    return {"generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "config": cfg,
            "data": {"symbols": len(p["symbols"]), "first_entry": cfg["first_entry"], "last_day": cfg["last_day"]}, **compute(p, cfg)}


def _pc(x) -> str:
    return "–" if x is None else f"{x * 100:.1f}%"


def render(res: dict) -> str:
    cfg = res["config"]
    levs, holds, detail = cfg["leverages"], cfg["holds"], cfg["detail_hold"]
    L = ["# 배율별 강제 청산 기저율", "",
         f"생성 {res['generated_at']}. 정의: [EXPERIMENTS.md](EXPERIMENTS.md) 64절. 실행 명령: `uv run argus liqrates`. 2026년은 읽지 않았다.", "",
         f"바이낸스 USDT 무기한 {res['data']['symbols']}종목의 일봉(닫힌 종목 포함). {res['data']['first_entry']}부터 {res['data']['last_day']}까지 모든 날의 시가에 들어갔다고 보고, "
         "보유 기간 안의 저가(매수)나 고가(매도)가 청산가에 닿은 진입의 비율을 센다. 격리 증거금, 추가 증거금 없음, 펀딩비 제외.",
         "전략의 성과가 아니다. 진입 시점을 고르지 않은 과거 빈도이고, 겹치는 창을 센 값이라 확률로 읽으면 안 된다. "
         "일봉의 고저는 체결가이므로 마크 가격으로 청산하는 실제보다 많게 나온다.", ""]
    for r in cfg["mmr"]:
        key = f"{r:g}"
        L += [f"## 청산 비율, 유지증거금률 {r * 100:g}%", "",
              "| 묶음 | 방향 | 진입 수 (7일) | " + " | ".join(f"{lev}배 {h}일" for lev in levs for h in holds) + " |",
              "|---|---|---|" + "---|" * (len(levs) * len(holds))]
        for g in GROUPS:
            for side, ko in SIDE_KO.items():
                row = res["rates"][key][g][side]
                L.append(f"| {GROUP_KO[g]} | {ko} | {row[str(levs[0])][str(detail)]['n']:,} | " + " | ".join(_pc(row[str(lev)][str(h)]["rate"]) for lev in levs for h in holds) + " |")
        L.append("")
    L += [f"## 연도별 ({detail}일 보유, 화면에 쓰는 유지증거금률)", "",
          "BTC·ETH는 0.5%, 그 밖은 2.5%다.", "",
          "| 묶음 | 방향 | 배율 | " + " | ".join(res["years"]) + " |", "|---|---|---|" + "---|" * len(res["years"])]
    for g in GROUPS:
        key = f"{cfg['shown_mmr'][g]:g}"
        for side, ko in SIDE_KO.items():
            for lev in levs:
                per = res["by_year"][key][g][side][str(lev)]
                L.append(f"| {GROUP_KO[g]} | {ko} | {lev}배 | " + " | ".join(_pc(per[y]["rate"]) for y in res["years"]) + " |")
    L += ["", f"## 방향은 맞았는데 도중에 청산된 비율 ({detail}일 보유)", "",
          "청산된 진입 가운데, 보유 기간의 마지막 종가가 진입가보다 유리했던 비율이다.", "",
          "| 묶음 | 방향 | " + " | ".join(f"{lev}배" for lev in levs) + " |", "|---|---|" + "---|" * len(levs)]
    for g in GROUPS:
        key = f"{cfg['shown_mmr'][g]:g}"
        for side, ko in SIDE_KO.items():
            f = res["favourable"][key][g][side]
            L.append(f"| {GROUP_KO[g]} | {ko} | " + " | ".join(f"{_pc(f[str(lev)]['share'])} ({f[str(lev)]['liq']:,}건)" for lev in levs) + " |")
    return "\n".join(L) + "\n"


def main(data: Path, out: Path) -> dict:
    res = run(data)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.with_name("liquidation_rates.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    out.write_text(render(res), encoding="utf-8")
    return res
