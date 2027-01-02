"""What the minutes before a surge looked like, against the same market a week earlier. A measurement, not a strategy test.

Registered in docs/research/EXPERIMENTS.md section 70 before anything here was computed. No verdict.
Surges are found on the quarter-hour bars on disk; the minutes around each one, and around its control time, are
fetched from the exchange and kept under data/ (never committed). Nothing from 2026 is read or fetched.
"""
from __future__ import annotations

import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np

from argus.data import store, upbit
from argus.experiments import exp009, exp051

CUTOFF = datetime(2026, 1, 1, tzinfo=UTC)
CONFIG = {
    "id": "presurge",
    "first": "2018-01-01", "segments": {"dev": ["2018-01-01", "2024-01-01"], "val": ["2024-01-01", "2026-01-01"]},
    "bar_minutes": 15, "min_bar_return": 0.05, "quiet_hours": 24,
    "before_minutes": 360, "after_minutes": 75,
    "control_days": [7, 14],
    "max_events": 2000, "seed": 20261231,
    "bootstrap_n": 5000,
}
FEATURES = ("r5", "r15", "r60", "r360", "v5", "v15", "v60", "act15", "up15", "pos360", "btc60", "bar", "after60")
KO = {"r5": "직전 5분 수익률", "r15": "직전 15분 수익률", "r60": "직전 60분 수익률", "r360": "직전 6시간 수익률",
      "v5": "거래대금 배수, 5분", "v15": "거래대금 배수, 15분", "v60": "거래대금 배수, 60분", "act15": "체결 있는 분, 15분", "up15": "오른 분, 15분",
      "pos360": "6시간 범위 안 위치", "btc60": "BTC 직전 60분 수익률", "bar": "기준 봉 수익률", "after60": "봉이 닫힌 뒤 60분 수익률"}
RATIOS = ("v5", "v15", "v60", "act15", "up15", "pos360")      # shown as plain numbers; the rest as percentages


# ---- finding the surges on the bars on disk ----

def read_bars(data: Path, market: str, cfg: dict = CONFIG) -> list[dict]:
    """Quarter-hour bars of one market before 2026, oldest first."""
    rows = store.read_candles(store.candle_path(data, "upbit", market, cfg["bar_minutes"]))
    first = datetime.fromisoformat(cfg["first"]).replace(tzinfo=UTC)
    return [r for r in rows if first <= r["ts"] < CUTOFF]


def surge_bars(rows: list[dict], cfg: dict = CONFIG) -> list[datetime]:
    """Open times of the bars that rose by the threshold, each the first in its quiet stretch."""
    out, last = [], None
    for r in rows:
        if r["open"] > 0 and r["close"] / r["open"] - 1 >= cfg["min_bar_return"]:
            if last is None or r["ts"] - last > timedelta(hours=cfg["quiet_hours"]):
                out.append(r["ts"])
            last = r["ts"]                                   # any qualifying bar restarts the quiet stretch
    return out


def all_surge_times(rows: list[dict], cfg: dict = CONFIG) -> list[datetime]:
    return [r["ts"] for r in rows if r["open"] > 0 and r["close"] / r["open"] - 1 >= cfg["min_bar_return"]]


def eligible_days(p: dict) -> dict[str, set[str]]:
    """market -> the UTC days on which it is in EXP-051's universe."""
    out: dict[str, set[str]] = {m: set() for m in p["markets"]}
    for d in range(len(p["dates"])):
        day = p["dates"][d].strftime("%Y-%m-%d")
        for j in exp051.universe(p, d):
            out[p["markets"][j]].add(day)
    return out


def control_time(t0: datetime, hot: list[datetime], days_ok: set[str], cfg: dict = CONFIG) -> datetime | None:
    """The same clock time a week or two earlier, on an eligible day with no surge bar within the quiet stretch either side."""
    quiet = timedelta(hours=cfg["quiet_hours"])
    for back in cfg["control_days"]:
        c = t0 - timedelta(days=back)
        if c.strftime("%Y-%m-%d") in days_ok and not any(abs(h - c) <= quiet for h in hot):
            return c
    return None


def find_events(data: Path, cfg: dict = CONFIG) -> tuple[list[dict], int]:
    """(the events kept, how many were found). An event: market, t0 and its control time or None."""
    p = exp009.load_panel(Path(data) / "raw" / "upbit" / "daily")
    ok = eligible_days(p)
    found = []
    for market in sorted(ok):
        rows = read_bars(data, market, cfg)
        if not rows:
            continue
        hot = all_surge_times(rows, cfg)
        for t0 in surge_bars(rows, cfg):
            if t0.strftime("%Y-%m-%d") in ok[market]:
                found.append({"market": market, "t0": t0, "control": control_time(t0, hot, ok[market], cfg)})
    kept = found
    if len(found) > cfg["max_events"]:
        kept = random.Random(cfg["seed"]).sample(found, cfg["max_events"])
    return sorted(kept, key=lambda e: (e["t0"], e["market"])), len(found)


# ---- the minutes around a time ----

def window(t0: datetime, cfg: dict = CONFIG) -> tuple[datetime, datetime]:
    return t0 - timedelta(minutes=cfg["before_minutes"]), t0 + timedelta(minutes=cfg["after_minutes"])


def minute_path(data: Path, market: str, t0: datetime) -> Path:
    return Path(data) / "raw" / "upbit" / "minute_events" / market / f"{t0.strftime('%Y%m%dT%H%M')}.json"


def fetch_window(market: str, t0: datetime, cfg: dict = CONFIG, fetch=upbit.fetch_minute_candles) -> list[dict]:
    """One-minute candles that opened inside the window, oldest first. Refuses a window that reaches 2026."""
    start, end = window(t0, cfg)
    if end >= CUTOFF:
        raise ValueError("a window that reaches 2026 is not fetched")
    rows, to = {}, end
    while to > start:
        page = fetch(market, 1, to, upbit.MAX_COUNT)
        if not page:
            break
        for c in page:
            ts = datetime.fromisoformat(c["candle_date_time_utc"]).replace(tzinfo=UTC)
            if start <= ts < end:
                rows[ts] = {"ts": ts.isoformat(), "open": float(c["opening_price"]), "high": float(c["high_price"]), "low": float(c["low_price"]),
                            "close": float(c["trade_price"]), "value": float(c["candle_acc_trade_price"])}
        oldest = min(datetime.fromisoformat(c["candle_date_time_utc"]).replace(tzinfo=UTC) for c in page)
        if oldest <= start or len(page) < upbit.MAX_COUNT:
            break
        to = oldest
    return [rows[k] for k in sorted(rows)]


def fetch_all(data: Path, events: list[dict], cfg: dict = CONFIG, log=print) -> int:
    """Fetch what is not on disk yet, for each event and its control. Returns the number of windows fetched."""
    todo = [(e["market"], t) for e in events for t in (e["t0"], e["control"]) if t is not None and not minute_path(data, e["market"], t).exists()]
    for i, (market, t) in enumerate(todo):
        path = minute_path(data, market, t)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(fetch_window(market, t, cfg)), encoding="utf-8")
        if log and (i + 1) % 200 == 0:
            log(f"{i + 1}/{len(todo)} windows")
    return len(todo)


# ---- what is measured ----

def features(rows: list[dict], t0: datetime, cfg: dict = CONFIG) -> dict:
    """The registered measures from one window of one-minute candles. A measure that cannot be formed is None."""
    m = {int((datetime.fromisoformat(r["ts"]) - t0).total_seconds() // 60): r for r in rows}       # minute offset from t0
    before = sorted(k for k in m if -cfg["before_minutes"] <= k <= -1)
    out = dict.fromkeys(FEATURES)
    if not before:
        return out

    def price(at: int):
        ks = [k for k in m if k <= at and k >= -cfg["before_minutes"]]
        return m[max(ks)]["close"] if ks else None

    last = price(-1)
    for k in (5, 15, 60):
        ref = price(-1 - k)
        out[f"r{k}"] = last / ref - 1 if ref else None
        recent = sum(m[i]["value"] for i in before if i >= -k)
        base = [m[i]["value"] for i in before if i < -k]
        per_minute = sum(base) / (cfg["before_minutes"] - k)
        out[f"v{k}"] = recent / (per_minute * k) if per_minute > 0 else None
    first = m[before[0]]["close"] if before[0] <= -cfg["before_minutes"] + 30 else None            # a window that starts late has no six-hour return
    out["r360"] = last / first - 1 if first else None
    tail = [m[i] for i in before if i >= -15]
    out["act15"] = len(tail) / 15
    out["up15"] = sum(1 for r in tail if r["close"] > r["open"]) / len(tail) if tail else None
    hi, lo = max(m[i]["high"] for i in before), min(m[i]["low"] for i in before)
    out["pos360"] = (last - lo) / (hi - lo) if hi > lo else None
    bar = [m[i] for i in sorted(m) if 0 <= i < cfg["bar_minutes"]]
    out["bar"] = bar[-1]["close"] / bar[0]["open"] - 1 if bar else None
    a, b = price(cfg["bar_minutes"] - 1), price(cfg["after_minutes"] - 1)
    late = [k for k in m if cfg["bar_minutes"] <= k < cfg["after_minutes"]]
    out["after60"] = b / a - 1 if a and late else None
    return out


def btc_60(bars: dict[datetime, dict], t0: datetime) -> float | None:
    """KRW-BTC over the hour before t0, from the quarter-hour bars: open of the bar an hour back to close of the bar just before."""
    a, b = bars.get(t0 - timedelta(minutes=60)), bars.get(t0 - timedelta(minutes=15))
    return b["close"] / a["open"] - 1 if a and b and a["open"] > 0 else None


def paired(ev: list[float | None], ct: list[float | None], days: list[str], cfg: dict = CONFIG) -> dict:
    """Medians, quartiles, the median paired difference with an interval from resampling UTC days, and how often the event is larger."""
    both = [(e, c, d) for e, c, d in zip(ev, ct, days) if e is not None and c is not None]
    q = lambda x: [float(v) for v in np.percentile(x, [25, 50, 75])] if len(x) else None
    out = {"events": sum(e is not None for e in ev), "pairs": len(both), "event": q([e for e in ev if e is not None]), "control": q([c for c in ct if c is not None])}
    if len(both) < 20:
        return {**out, "diff": None, "ci_low": None, "ci_high": None, "event_larger": None}
    diff = np.array([e - c for e, c, _ in both])
    by_day: dict[str, list[int]] = {}
    for i, (_, _, d) in enumerate(both):
        by_day.setdefault(d, []).append(i)
    groups = [np.array(v) for v in by_day.values()]
    rng = np.random.default_rng(cfg["seed"])
    draws = [float(np.median(diff[np.concatenate([groups[g] for g in rng.integers(0, len(groups), len(groups))])])) for _ in range(cfg["bootstrap_n"])]
    larger = float(np.mean(diff > 0) + 0.5 * np.mean(diff == 0))
    return {**out, "diff": float(np.median(diff)), "ci_low": float(np.percentile(draws, 2.5)), "ci_high": float(np.percentile(draws, 97.5)), "event_larger": larger}


def run(data: Path, download: bool = True, log=print) -> dict:
    cfg = CONFIG
    events, found = find_events(data, cfg)
    fetched = fetch_all(data, events, cfg, log) if download else 0
    btc = {r["ts"]: r for r in read_bars(data, "KRW-BTC", cfg)}
    rows = []
    for e in events:
        one = {"market": e["market"], "t0": e["t0"], "day": e["t0"].strftime("%Y-%m-%d"), "event": None, "control": None}
        for key, t in (("event", e["t0"]), ("control", e["control"])):
            path = minute_path(data, e["market"], t) if t is not None else None
            if path is not None and path.exists():
                f = features(json.loads(path.read_text(encoding="utf-8")), t, cfg)
                f["btc60"] = btc_60(btc, t)
                one[key] = f
        rows.append(one)
    out = {"config": cfg, "found": found, "kept": len(events), "with_control": sum(e["control"] is not None for e in events), "fetched_now": fetched,
           "markets": len({e["market"] for e in events}), "segments": {}, "generated_at": datetime.now(UTC).isoformat(timespec="seconds")}
    for name, (a, z) in cfg["segments"].items():
        seg = [r for r in rows if a <= r["day"] < z and r["event"] is not None]
        get = lambda r, side, k: None if r[side] is None else r[side][k]
        out["segments"][name] = {"events": len(seg), "features": {k: paired([get(r, "event", k) for r in seg], [get(r, "control", k) for r in seg], [r["day"] for r in seg], cfg)
                                                                    for k in FEATURES}}
    return out


def _fmt(k: str, x) -> str:
    if x is None:
        return "–"
    return f"{x:.2f}" if k in RATIOS else f"{x * 100:+.2f}%"


def render(res: dict) -> str:
    L = ["# 급등 직전 흐름: 급등 봉이 열리기 1분 전까지 (서술 분석)", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 70절. 판정이 없는 측정이다. 2026년 자료는 쓰지 않았다.",
         f"15분 봉이 5% 이상 오른 첫 봉 {res['found']:,}건을 찾았고 {res['kept']:,}건을 썼다({res['markets']}종목). 대조 시각(같은 종목의 1~2주 전 같은 시각)이 있는 것은 {res['with_control']:,}건이다.", ""]
    for name, title in (("dev", "개발 2018~2023"), ("val", "검증 2024~2025")):
        s = res["segments"][name]
        L += [f"## {title} (급등 {s['events']:,}건)", "",
              "| 재는 것 | 급등 직전 (중앙값) | 대조 (중앙값) | 짝 차이의 중앙값 | 95% 구간 | 급등 쪽이 큰 짝 | 짝 수 |", "|---|---|---|---|---|---|---|"]
        for k in FEATURES:
            f = s["features"][k]
            ev, ct = (f["event"][1] if f["event"] else None), (f["control"][1] if f["control"] else None)
            share = "–" if f["event_larger"] is None else f"{f['event_larger'] * 100:.0f}%"
            L.append(f"| {KO[k]} | {_fmt(k, ev)} | {_fmt(k, ct)} | {_fmt(k, f['diff'])} | {_fmt(k, f['ci_low'])} ~ {_fmt(k, f['ci_high'])} | {share} | {f['pairs']:,} |")
        L.append("")
    L += ["거래대금 배수는 마지막 k분의 거래대금을 그 앞 구간의 1분 평균 × k로 나눈 값이다(1이면 평소와 같다). 위치는 6시간 고저 범위에서 0이 저가, 1이 고가다.",
          "급등이 일어난 시각을 알고 거꾸로 본 값이다. 이 모양이 나타났을 때 급등이 뒤따르는 비율은 재지 않았다.", ""]
    return "\n".join(L)


def main(data: Path, out_dir: Path, download: bool = True, log=print) -> dict:
    res = run(data, download, log)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
