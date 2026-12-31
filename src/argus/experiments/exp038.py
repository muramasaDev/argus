"""EXP-038: the combined score, long and short, on five USDT perpetuals from 2021 to 2025, and what leverage does to it.

Registered in docs/research/EXPERIMENTS.md section 51 before this file existed. One series is tested (the 1x
long-short portfolio); the long-only and short-only legs and the four leverage books are described, not tested.
Prices and funding are the Binance files already on disk; nothing is downloaded and 2026 is never read.
"""
from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from argus import combo
from argus.data import binance
from argus.experiments import exp030

CUTOFF = "2026-01-01"
CONFIG = {
    "id": "EXP-038",
    "symbols": ["BTCUSDT", "ETHUSDT", "XRPUSDT", "SOLUSDT", "DOGEUSDT"],
    "first_day": "2020-01-01", "last_day": "2025-12-31",
    "segments": {"dev": ["2021-01-01", "2023-12-31"], "val": ["2024-01-01", "2025-12-31"]},
    "fee": 0.00055, "alpha": 0.05,
    "bootstrap": {"block_days": 7, "n": 5000, "seed": 20261231},
    "leverages": [1, 3, 5, 10], "seed": 10_000.0, "slots": 5, "min_notional": 5.0,
    "mmr": {"BTCUSDT": 0.0033, "ETHUSDT": 0.0033, "XRPUSDT": 0.005, "SOLUSDT": 0.005, "DOGEUSDT": 0.0075},
}
SEGMENT_KO = {"dev": "개발 (2021~2023)", "val": "검증 (2024~2025)"}
SERIES_KO = {"both": "매수·매도", "long": "매수만", "short": "매도만", "hold": "그대로 보유"}


def read_ohlcv(root: Path, symbol: str, folder: Path | None = None) -> dict[str, tuple[float, float, float, float, float]]:
    """day -> (open, high, low, close, base volume) from the monthly files on disk. Days from 2026 on are never read."""
    out: dict[str, tuple] = {}
    folder = folder or binance.um_daily_path(root, symbol, "2020-01").parent
    for p in sorted(folder.glob(f"{symbol}-1d-*.zip")) if folder.exists() else []:
        if p.name[-11:-4] >= CUTOFF[:7]:
            continue
        with zipfile.ZipFile(io.BytesIO(p.read_bytes())) as z:
            for line in z.read(z.namelist()[0]).decode("ascii", "replace").splitlines():
                c = line.strip().split(",")
                if len(c) < 6 or not c[0].strip().isdigit():
                    continue
                t = int(c[0])
                day = datetime.fromtimestamp((t // 1000 if t > 10**14 else t) / 1000, timezone.utc).strftime("%Y-%m-%d")
                if day < CUTOFF:
                    out[day] = tuple(float(x) for x in c[1:6])
    return out


def sides(score: np.ndarray) -> np.ndarray:
    """The position for each calendar day: the sign of the day before's score. Zero where that score is unknown."""
    s = np.zeros(len(score))
    prev = score[:-1]
    s[1:] = np.where(np.isnan(prev), 0.0, np.sign(prev))
    return s


def grid(bars: dict[str, dict], funding: dict[str, dict], cfg: dict = CONFIG) -> dict:
    """Arrays of shape (days, symbols). The score is computed over the days that have a bar, in order; none is filled."""
    days = exp030._days(cfg["first_day"], cfg["last_day"])
    idx = {d: i for i, d in enumerate(days)}
    n, m = len(days), len(cfg["symbols"])
    g = {k: np.full((n, m), np.nan) for k in ("open", "high", "low", "close", "volume", "score")}
    g["funding"] = np.zeros((n, m))
    for j, s in enumerate(cfg["symbols"]):
        for d, row in bars.get(s, {}).items():
            if d in idx:
                for k, x in zip(("open", "high", "low", "close", "volume"), row):
                    g[k][idx[d], j] = x
        ok = ~np.isnan(g["close"][:, j])
        if ok.sum() > combo.WARMUP:
            g["score"][ok, j] = combo.score(combo.votes(*(g[k][ok, j] for k in ("open", "high", "low", "close", "volume"))))
        for d, x in funding.get(s, {}).items():
            if d in idx:
                g["funding"][idx[d], j] = x
    g["side"] = np.column_stack([sides(g["score"][:, j]) for j in range(m)])
    g["side"][np.isnan(g["open"]) | np.isnan(g["close"])] = 0.0      # no bar, no position that day
    return {"days": days, "symbols": list(cfg["symbols"]), **g}


def portfolio(g: dict, side: np.ndarray, fee: float) -> dict[str, np.ndarray]:
    """Daily results of holding `side` at a fifth of capital a symbol, capital held constant."""
    m = side.shape[1]
    with np.errstate(invalid="ignore"):
        move = np.where(side != 0, g["close"] / g["open"] - 1, 0.0)
    price = (side * np.nan_to_num(move)).sum(axis=1) / m
    change = np.abs(np.diff(side, axis=0, prepend=np.zeros((1, m))))
    cost = change.sum(axis=1) * fee / m
    fund = -(side * g["funding"]).sum(axis=1) / m
    return {"price": price, "cost": cost, "funding": fund, "net": price - cost + fund}


def liquidation_price(side: float, entry: float, leverage: float, mmr: float) -> float:
    return entry * (1 - side * (1 / leverage - mmr))


def book(g: dict, lo: int, hi: int, leverage: float, cfg: dict = CONFIG) -> dict:
    """One isolated-margin book over days [lo, hi], opened and closed at the open, liquidated inside the day.

    Funding and the closing fee are settled against the position's own margin, so neither the free cash nor the book
    can go below zero. The first run charged both to the free cash and showed a book below zero; see section 51.
    """
    fee, seed = cfg["fee"], cfg["seed"]
    cash, pos = seed, {}
    fees = fund = 0.0
    liquidations = opens = 0
    curve = []
    for t in range(lo, hi + 1):
        o, h, l, c = (g[k][t] for k in ("open", "high", "low", "close"))
        for j in list(pos):
            p = pos[j]
            if not np.isnan(o[j]) and g["side"][t, j] != p["side"]:
                back = max(0.0, p["margin"] + p["side"] * p["qty"] * (o[j] - p["entry"]))
                paid = min(p["qty"] * o[j] * fee, back)          # the closing fee comes out of what the position returns
                cash += back - paid
                fees += paid
                del pos[j]
        for j in range(len(g["symbols"])):
            want = g["side"][t, j]
            if want == 0 or j in pos or np.isnan(o[j]):
                continue
            worth = cash + sum(max(0.0, p["margin"] + p["side"] * p["qty"] * ((o[i] if not np.isnan(o[i]) else p["last"]) - p["entry"])) for i, p in pos.items())
            margin = min(worth / cfg["slots"], cash / (1 + leverage * fee))
            if margin * leverage < cfg["min_notional"]:
                continue
            paid = margin * leverage * fee
            cash -= margin + paid
            fees += paid
            opens += 1
            pos[j] = {"side": want, "qty": margin * leverage / o[j], "entry": o[j], "margin": margin, "last": o[j],
                      "liq": liquidation_price(want, o[j], leverage, cfg["mmr"][g["symbols"][j]])}
        for j in list(pos):
            p = pos[j]
            if np.isnan(c[j]):
                continue
            if (l[j] <= p["liq"]) if p["side"] > 0 else (h[j] >= p["liq"]):
                liquidations += 1
                del pos[j]
                continue
            paid = p["side"] * p["qty"] * o[j] * g["funding"][t, j]
            p["margin"] -= paid                                   # isolated margin: funding settles against the position, not the free cash
            fund += paid
            p["last"] = c[j]
        curve.append(cash + sum(max(0.0, p["margin"] + p["side"] * p["qty"] * (p["last"] - p["entry"])) for p in pos.values()))
    eq = np.asarray(curve)
    peak = np.maximum.accumulate(np.concatenate(([seed], eq)))[1:]
    return {"leverage": leverage, "final": float(eq[-1]), "multiple": float(eq[-1] / seed), "max_drawdown": float((1 - eq / peak).max()),
            "low": float(eq.min()), "liquidations": liquidations, "opens": opens, "fees": float(fees), "funding": float(fund)}


def verdict(segments: dict, cfg: dict = CONFIG) -> str:
    """Section 51's table, on the long-short series."""
    val, dev = segments["val"]["both"], segments["dev"]["both"]
    if val["mean"] <= 0:
        return "기각"
    if val["p"] < cfg["alpha"] and dev["mean"] > 0 and segments["val"]["both_double_fee"]["mean"] > 0:
        return "지지"
    return "근거 부족"


def evaluate(g: dict, cfg: dict = CONFIG) -> dict:
    side = g["side"]
    series = {"both": portfolio(g, side, cfg["fee"]), "long": portfolio(g, np.maximum(side, 0), cfg["fee"]),
              "short": portfolio(g, np.minimum(side, 0), cfg["fee"]),
              "hold": portfolio(g, np.where(np.isnan(g["open"]) | np.isnan(g["close"]), 0.0, 1.0), cfg["fee"])}
    double = portfolio(g, side, 2 * cfg["fee"])["net"]
    out: dict = {"segments": {}, "books": {}}
    for name, (a, b) in cfg["segments"].items():
        lo, hi = g["days"].index(a), g["days"].index(b)
        sl = slice(lo, hi + 1)
        seg = {k: {**exp030.measure(v["net"][sl], cfg["bootstrap"] if k == "both" else None),
                   "price": float(v["price"][sl].mean()), "cost": float(v["cost"][sl].mean()), "funding": float(v["funding"][sl].mean())}
               for k, v in series.items()}
        seg["both_double_fee"] = exp030.measure(double[sl])
        seg["exposure"] = {"long": float((side[sl] > 0).mean()), "short": float((side[sl] < 0).mean()), "flat": float((side[sl] == 0).mean()),
                           "changes_per_symbol_year": float(np.abs(np.diff(side[sl], axis=0)).sum() / side.shape[1] / ((hi - lo + 1) / 365))}
        out["segments"][name] = seg
        out["books"][name] = [book(g, lo, hi, lev, cfg) for lev in cfg["leverages"]]
    out["verdict"] = verdict(out["segments"], cfg)
    return out


def run(data: Path, cfg: dict = CONFIG) -> dict:
    bars = {s: read_ohlcv(data, s) for s in cfg["symbols"]}
    funding = {s: exp030.read_funding(data, s)[0] for s in cfg["symbols"]}
    g = grid(bars, funding, cfg)
    first = {s: next((g["days"][i] for i in range(len(g["days"])) if not np.isnan(g["score"][i, j])), None) for j, s in enumerate(cfg["symbols"])}
    return {"experiment": cfg["id"], "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "config": cfg,
            "data": {"bars": {s: len(b) for s, b in bars.items()}, "first_score_day": first}, **evaluate(g, cfg)}


def _pc(x, d: int = 3) -> str:
    return "–" if x is None else f"{x * 100:+.{d}f}%"


def render(res: dict) -> str:
    cfg = res["config"]
    L = ["# EXP-038 결합 점수 매수·매도의 과거 시험과 배율별 강제 청산", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 51절. 바이낸스 USDT 무기한 5종목 일봉과 실제 펀딩비. 2026년 자료는 쓰지 않았다.",
         "", f"**판정: {res['verdict']}** (매수·매도 계열, 검증 구간 기준)", "",
         "## 1배 포트폴리오 (하루 평균, 자본 대비, 수수료와 펀딩비 뒤)", "",
         "| 구간 | 계열 | 하루 평균 | 연 환산 | 95% 구간(연) | p | 샤프 | 최대 낙폭 | 가격 | 수수료 | 펀딩비 |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for name, seg in res["segments"].items():
        for k in ("both", "long", "short", "hold"):
            m = seg[k]
            ci = f"{_pc(m['ci_low'], 1)} ~ {_pc(m['ci_high'], 1)}" if "p" in m else "–"
            L.append(f"| {SEGMENT_KO[name]} | {SERIES_KO[k]} | {_pc(m['mean'])} | {_pc(m['ann'], 1)} | {ci} | {format(m['p'], '.3f') if 'p' in m else '–'} | "
                     f"{'–' if m['sharpe'] is None else format(m['sharpe'], '+.2f')} | {_pc(-m['max_drawdown'], 1)} | {_pc(m['price'])} | {_pc(-m['cost'])} | {_pc(m['funding'])} |")
        d = seg["both_double_fee"]
        L.append(f"| {SEGMENT_KO[name]} | 매수·매도, 수수료 두 배 | {_pc(d['mean'])} | {_pc(d['ann'], 1)} | – | – | {'–' if d['sharpe'] is None else format(d['sharpe'], '+.2f')} | {_pc(-d['max_drawdown'], 1)} | – | – | – |")
    L += ["", "매수만과 매도만, 그대로 보유는 검정하지 않았다. 연 환산은 하루 평균 × 365다.", "", "## 포지션 비율", "",
          "| 구간 | 매수인 날 | 매도인 날 | 없는 날 | 종목당 연간 방향 변경 |", "|---|---|---|---|---|"]
    for name, seg in res["segments"].items():
        e = seg["exposure"]
        L.append(f"| {SEGMENT_KO[name]} | {e['long'] * 100:.1f}% | {e['short'] * 100:.1f}% | {e['flat'] * 100:.1f}% | {e['changes_per_symbol_year']:.1f} |")
    L += ["", "## 배율별 장부 (같은 신호, 격리 증거금, 구간마다 10,000에서 시작. 묘사이며 검정하지 않았다)", "",
          "| 구간 | 배율 | 최종 자산 | 배수 | 가장 낮았던 자산 | 최대 낙폭 | 강제 청산 | 연 횟수 | 수수료 | 펀딩비 |", "|---|---|---|---|---|---|---|---|---|---|"]
    for name, books in res["books"].items():
        for b in books:
            L.append(f"| {SEGMENT_KO[name]} | {b['leverage']}배 | {b['final']:,.0f} | {b['multiple']:.2f} | {b['low']:,.0f} | {_pc(-b['max_drawdown'], 1)} | "
                     f"{b['liquidations']}회 | {b['opens']}회 | {b['fees']:,.0f} | {b['funding']:+,.0f} |")
    L += ["", "펀딩비는 낸 금액이 양수다. 강제 청산은 일봉 저가·고가가 청산가에 닿은 날로 셌다.", "",
          "정정(2026-12-31): 첫 실행은 펀딩비와 닫는 수수료를 장부의 남은 현금에서 뺐고, 그래서 개발 구간 10배 장부가 0 아래(-1,150)로 내려갔다. 격리 증거금에서는 있을 수 없는 값이다. "
          "둘을 그 포지션의 증거금에서 정산하도록 고쳐 이 표만 다시 계산했다. 1배 포트폴리오 표와 판정은 이 장부 코드를 거치지 않아 바뀌지 않았다. 정정 전 표는 커밋 2d7545f에 있다.", "",
          "## 자료", "", "| 종목 | 일봉 수 | 점수가 처음 나온 날 |", "|---|---|---|"]
    for s in cfg["symbols"]:
        L.append(f"| {s} | {res['data']['bars'][s]:,} | {res['data']['first_score_day'][s]} |")
    return "\n".join(L + [""])


def main(data: Path, out_dir: Path) -> dict:
    res = run(Path(data))
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
