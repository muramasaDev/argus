"""EXP-028: does the futures basis predict the next one and three months of spot returns (BTC, ETH)?

Registered in docs/research/EXPERIMENTS.md section 41 before any price was fetched. A prediction study,
not a trading rule: Binance quarterly futures against Binance spot, daily closes, 2021 to 2025.

The main test is the reverse regression of Hodrick (1992, 1B): the next day's spot return on the sum of the
last h days of the basis, so that no overlapping return enters the standard error. The long-horizon
regression of the source paper is reported beside it and is not used for the verdict.
"""
from __future__ import annotations

import io
import json
import math
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from argus import stats
from argus.data import binance

CUTOFF = "2026-01-01"       # nothing on or after this day is fetched or used
CONFIG = {
    "assets": ["BTC", "ETH"],
    "expiries": ["2021-03-26", "2021-06-25", "2021-09-24", "2021-12-31", "2022-03-25", "2022-06-24", "2022-09-30",
                 "2022-12-30", "2023-03-31", "2023-06-30", "2023-09-29", "2023-12-29", "2024-03-29", "2024-06-28",
                 "2024-09-27", "2024-12-27", "2025-03-28", "2025-06-27", "2025-09-26", "2025-12-26"],
    "min_days": 14,
    "horizons": [30, 90],
    "segments": {"overlap": ["2021-01-01", "2022-01-31"], "oos": ["2022-02-01", "2025-12-31"],
                 "first": ["2022-02-01", "2023-12-31"], "second": ["2024-01-01", "2025-12-31"]},
    "min_obs": 500,
    "alpha": 0.05,
    "spot_months": ["2021-01", "2025-12"],
}
SEGMENT_KO = {"overlap": "겹침", "oos": "표본 밖", "first": "전반", "second": "후반"}


def contract(asset: str, expiry: str) -> str:
    return f"{asset}USDT_{expiry[2:4]}{expiry[5:7]}{expiry[8:10]}"


def months(first: str, last: str) -> list[str]:
    y, m = int(first[:4]), int(first[5:7])
    out = []
    while f"{y:04d}-{m:02d}" <= last:
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def fetch(root: Path, cfg: dict = CONFIG, log=print) -> dict:
    """Download what the registration names, and nothing from 2026: spot daily bars and each quarterly contract's daily bars."""
    spot = binance.fetch_daily(root, [a + "USDT" for a in cfg["assets"]], months(*cfg["spot_months"]), log=log)
    found = {}
    for asset in cfg["assets"]:
        for expiry in cfg["expiries"]:
            sym = contract(asset, expiry)
            have = binance.um_months(sym)                      # names only; 2026 months are left out by the loader
            found[sym] = binance.fetch_um_daily(root, sym, have) | {"months": len(have)}
    return {"spot": spot, "futures": found}


def spot_closes(root: Path, symbol: str, month_list: list[str]) -> dict[str, float]:
    out: dict[str, float] = {}
    for month in month_list:
        p = binance.daily_path(root, symbol, month)
        if not p.exists():
            continue
        with zipfile.ZipFile(io.BytesIO(p.read_bytes())) as z:
            for day, _o, _h, _l, c in binance.parse_ohlc(z.read(z.namelist()[0]).decode("ascii", "replace")):
                if day < CUTOFF:
                    out[day] = c
    return out


def futures_closes(root: Path, asset: str, cfg: dict = CONFIG) -> dict[str, dict[str, float]]:
    """expiry -> {day: close} from the files on disk, days before the cutoff only."""
    out = {}
    for expiry in cfg["expiries"]:
        sym = contract(asset, expiry)
        folder = binance.um_daily_path(root, sym, "2021-01").parent
        have = sorted(p.name[len(sym) + 4:-4] for p in folder.glob(f"{sym}-1d-*.zip")) if folder.exists() else []
        bars = binance.um_daily(root, sym, have)
        out[expiry] = {d: v[3] for d, v in bars.items() if d < CUTOFF}
    return out


def _days(first: str, last: str) -> list[str]:
    a, b = date.fromisoformat(first), date.fromisoformat(last)
    return [(a + timedelta(days=i)).isoformat() for i in range((b - a).days + 1)]


def basis_series(spot: dict[str, float], futs: dict[str, dict[str, float]], min_days: int, first: str, last: str) -> dict:
    """Annualised basis of the front contract on a calendar grid; a day without both closes stays NaN (never filled).

    The front contract is the one with the fewest days to expiry among those with at least `min_days` left.
    """
    days = _days(first, last)
    b, s = np.full(len(days), np.nan), np.full(len(days), np.nan)
    left, used = np.full(len(days), np.nan), [""] * len(days)
    for i, day in enumerate(days):
        if day >= CUTOFF:
            break
        if day in spot:
            s[i] = spot[day]
        best = None
        for expiry, closes in futs.items():
            d = (date.fromisoformat(expiry) - date.fromisoformat(day)).days
            if d >= min_days and day in closes and (best is None or d < best[0]):
                best = (d, expiry)
        if best and day in spot and spot[day] > 0:
            d, expiry = best
            b[i] = math.log(futs[expiry][day] / spot[day]) * 365.0 / d
            left[i], used[i] = d, expiry
    return {"days": days, "basis": b, "spot": s, "days_left": left, "contract": used}


def _ols(y: np.ndarray, x: np.ndarray) -> tuple[float, float, np.ndarray, np.ndarray]:
    """Intercept and slope of y on x, the residuals and the centred x."""
    xc = x - x.mean()
    slope = float(xc @ (y - y.mean()) / (xc @ xc))
    alpha = float(y.mean() - slope * x.mean())
    return alpha, slope, y - alpha - slope * x, xc


def _p_two_sided(t: float) -> float:
    return math.erfc(abs(t) / math.sqrt(2.0))


def _index(days: list[str], lo: str, hi: str) -> tuple[int, int]:
    """First and last grid index inside [lo, hi]; (0, -1) when the grid does not reach the range."""
    inside = [i for i, d in enumerate(days) if lo <= d <= hi]
    return (inside[0], inside[-1]) if inside else (0, -1)


def reverse_regression(series: dict, h: int, lo: str, hi: str) -> dict:
    """Next-day spot log return on the sum of the last h days of the basis, White standard error.

    An observation at day t needs the basis on every day t-h+1..t, all inside the range, and the spot close on t and t+1,
    with t+1 inside the range too.
    """
    b, s = series["basis"], series["spot"]
    i0, i1 = _index(series["days"], lo, hi)
    ys, xs = [], []
    for t in range(i0 + h - 1, i1):
        window = b[t - h + 1:t + 1]
        if np.isnan(window).any() or np.isnan(s[t]) or np.isnan(s[t + 1]):
            continue
        ys.append(math.log(s[t + 1] / s[t]))
        xs.append(float(window.sum()))
    n = len(ys)
    if n < 10:
        return {"n": n, "coef": None, "se": None, "t": None, "p": None}
    y, x = np.array(ys), np.array(xs)
    _a, slope, e, xc = _ols(y, x)
    se = math.sqrt(float((xc ** 2 * e ** 2).sum())) / float(xc @ xc)
    t = slope / se if se > 0 else 0.0
    return {"n": n, "coef": slope, "se": se, "t": t, "p": _p_two_sided(t)}


def long_regression(series: dict, h: int, lo: str, hi: str) -> dict:
    """The source paper's form: the h-day spot log return on the standardised basis, Newey-West standard error with h lags."""
    b, s = series["basis"], series["spot"]
    i0, i1 = _index(series["days"], lo, hi)
    ys, xs = [], []
    for t in range(i0, i1 - h + 1):
        if np.isnan(b[t]) or np.isnan(s[t]) or np.isnan(s[t + h]):
            continue
        ys.append(math.log(s[t + h] / s[t]))
        xs.append(float(b[t]))
    n = len(ys)
    if n < 10 or np.std(xs) == 0:
        return {"n": n, "beta": None, "se": None, "t": None, "r2": None}
    y, x = np.array(ys), np.array(xs)
    z = (x - x.mean()) / x.std()
    _a, beta, e, zc = _ols(y, z)
    u = zc * e
    lrv = float(u @ u)
    for k in range(1, min(h, n - 1) + 1):
        lrv += 2.0 * (1.0 - k / (h + 1.0)) * float(u[k:] @ u[:-k])
    se = math.sqrt(max(lrv, 0.0)) / float(zc @ zc)
    r2 = 1.0 - float(e @ e) / float(((y - y.mean()) ** 2).sum())
    return {"n": n, "beta": beta, "se": se, "t": beta / se if se > 0 else None, "r2": r2}


def verdict(cell: dict, cfg: dict = CONFIG) -> str:
    """The registered rule for one asset and horizon. `cell` holds the reverse regression of each segment and the Holm p."""
    oos = cell["reverse"]["oos"]
    if oos["n"] < cfg["min_obs"] or oos["coef"] is None:
        return "데이터 부족"
    halves = [cell["reverse"][k]["coef"] for k in ("first", "second")]
    if oos["coef"] < 0 and cell["holm_p"] < cfg["alpha"] and all(c is not None and c < 0 for c in halves):
        return "지지"
    if oos["coef"] > 0 and cell["holm_p"] < cfg["alpha"]:
        return "반대"
    return "근거 부족"


def evaluate(series_by_asset: dict[str, dict], cfg: dict = CONFIG) -> list[dict]:
    cells = []
    for asset, series in series_by_asset.items():
        for h in cfg["horizons"]:
            cells.append({
                "asset": asset, "horizon": h,
                "reverse": {k: reverse_regression(series, h, lo, hi) for k, (lo, hi) in cfg["segments"].items()},
                "long": {k: long_regression(series, h, lo, hi) for k, (lo, hi) in cfg["segments"].items()},
            })
    tested = [c for c in cells if c["reverse"]["oos"]["p"] is not None]
    for c, p in zip(tested, stats.holm([c["reverse"]["oos"]["p"] for c in tested])):
        c["holm_p"] = p
    for c in cells:
        c.setdefault("holm_p", None)
        c["verdict"] = verdict(c, cfg) if c["holm_p"] is not None else "데이터 부족"
    return cells


def describe(series: dict) -> dict:
    ok = ~np.isnan(series["basis"])
    days = [d for d, m in zip(series["days"], ok) if m]
    b = series["basis"][ok]
    return {"first_day": days[0] if days else None, "last_day": days[-1] if days else None, "days": int(ok.sum()),
            "missing_days": int((~ok).sum()), "mean": float(b.mean()) if len(b) else None,
            "sd": float(b.std()) if len(b) else None, "min": float(b.min()) if len(b) else None,
            "max": float(b.max()) if len(b) else None, "contracts": sorted({c for c in series["contract"] if c})}


def run(root: Path, cfg: dict = CONFIG) -> dict:
    series = {}
    for asset in cfg["assets"]:
        spot = spot_closes(root, asset + "USDT", months(*cfg["spot_months"]))
        futs = futures_closes(root, asset, cfg)
        series[asset] = basis_series(spot, futs, cfg["min_days"], cfg["segments"]["overlap"][0], cfg["segments"]["oos"][1])
    return {
        "experiment": "EXP-028", "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "config": cfg, "segments_run": ["overlap", "oos"],
        "data": {a: describe(s) for a, s in series.items()},
        "cells": evaluate(series, cfg),
    }


def _f(x, d: int = 4) -> str:
    return "–" if x is None else f"{x:+.{d}f}"


def render(results: dict) -> str:
    cfg = results["config"]
    L: list[str] = []
    w = L.append
    w("# EXP-028 결과 | 만기 선물 베이시스와 이후 현물 수익률\n")
    w(f"생성: {results['generated_at']}. 실행 명령: `uv run argus exp028`. 이 파일은 자동 생성되며 손으로 고치지 않는다.\n")
    w("자료, 정의, 검정, 판정 기준은 결과를 보기 전에 [EXPERIMENTS.md](../../research/EXPERIMENTS.md) 41절에 고정했다. "
      "2026년 자료는 받지도 쓰지도 않았다.\n")
    w("## 판정\n")
    w("| 자산 | 지평 | 표본 밖 관측 | 계수 부호 | t | p | Holm p | 전반 | 후반 | 판정 |")
    w("|---|---|---|---|---|---|---|---|---|---|")
    for c in results["cells"]:
        r = c["reverse"]
        o = r["oos"]
        sign = "–" if o["coef"] is None else "음" if o["coef"] < 0 else "양"
        half = lambda k: "–" if r[k]["coef"] is None else "음" if r[k]["coef"] < 0 else "양"   # noqa: E731
        w(f"| {c['asset']} | {c['horizon']}일 | {o['n']} | {sign} | {_f(o['t'], 2)} | {_f(o['p'], 3).lstrip('+')} | "
          f"{_f(c['holm_p'], 3).lstrip('+')} | {half('first')} | {half('second')} | **{c['verdict']}** |")
    w("\n주 검정은 다음 날 현물 로그 수익률을 직전 h일 베이시스 합에 회귀한 것이다(White 표준오차, 양측). "
      "계수가 음이면 베이시스가 높았던 뒤에 수익률이 낮았다는 뜻이다.\n")
    w("## 논문과 같은 형태의 회귀 (판정에 쓰지 않음)\n")
    w("h일 현물 로그 수익률을 표준화한 베이시스에 회귀. 표준오차는 Newey-West(시차 h). 겹치는 수익률이라 t값은 과대일 수 있다.\n")
    w("| 자산 | 지평 | 구간 | 관측 | β | 표준오차 | t | R² |")
    w("|---|---|---|---|---|---|---|---|")
    for c in results["cells"]:
        for k in ("overlap", "oos", "first", "second"):
            g = c["long"][k]
            w(f"| {c['asset']} | {c['horizon']}일 | {SEGMENT_KO[k]} | {g['n']} | {_f(g['beta'])} | {_f(g['se']).lstrip('+')} | "
              f"{_f(g['t'], 2)} | {_f(g['r2'], 3).lstrip('+')} |")
    w("\n## 자료\n")
    w("| 자산 | 첫 날 | 끝 날 | 베이시스가 있는 날 | 없는 날 | 평균(연율) | 표준편차 | 최소 | 최대 | 쓴 종목 수 |")
    w("|---|---|---|---|---|---|---|---|---|---|")
    for a, d in results["data"].items():
        w(f"| {a} | {d['first_day']} | {d['last_day']} | {d['days']} | {d['missing_days']} | {_f(d['mean'], 3)} | "
          f"{_f(d['sd'], 3).lstrip('+')} | {_f(d['min'], 3)} | {_f(d['max'], 3)} | {len(d['contracts'])} |")
    w(f"\n근월물은 만기까지 {cfg['min_days']}일 이상 남은 종목 중 가장 가까운 것이다. 선물이나 현물 종가가 없는 날은 채우지 않았다.\n")
    w("## 읽는 법과 한계\n")
    w("- 이 실험은 매매 규칙이 아니라 예측 관계를 본다. 판정이 지지여도 모의 매매 규칙은 바뀌지 않는다.")
    w("- 독립된 관측이 적다(겹치지 않는 30일 구간 약 47개, 90일 구간 약 15개). 근거 부족은 효과가 없다는 뜻이 아니다.")
    w("- 베이시스는 지속성이 커서 작은 표본에서 계수가 치우칠 수 있다(보정하지 않음).")
    w("- 한 거래소의 분기물로 만든 근월물 베이시스다. 논문의 고정 만기 1개월 베이시스와 같지 않다.")
    return "\n".join(L) + "\n"


def main(data: Path, out_dir: Path, download: bool = True, log=print) -> dict:
    if download:
        got = fetch(data, log=log)
        log(f"spot {got['spot']}; futures contracts with files: {sum(1 for v in got['futures'].values() if v['months'])}")
    results = run(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_dir / "report.md").write_text(render(results), encoding="utf-8")
    return results
