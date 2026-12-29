"""Spread survey of every Upbit KRW market, from the public order book endpoint.

A description of the market, not a strategy test. The selection rule for the
recorder was fixed in docs/research/EXPERIMENTS.md section 17 first.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from statistics import median

from argus.data import daily

UTC = timezone.utc
CONFIG = {"samples": 20, "interval_s": 15, "chunk": 40, "min_spread": 0.0015, "min_value_24h": 1e9, "top": 5, "fee": 0.0005}


def one_book(b: dict) -> dict | None:
    u = b.get("orderbook_units") or []
    if not u or u[0]["ask_price"] <= u[0]["bid_price"] or u[0]["bid_price"] <= 0:
        return None
    bid, ask = u[0]["bid_price"], u[0]["ask_price"]
    prices = sorted({x["ask_price"] for x in u} | {x["bid_price"] for x in u})
    steps = [b_ - a for a, b_ in zip(prices, prices[1:]) if b_ > a]
    tick = min(steps) if steps else ask - bid  # smallest gap between quoted prices: an upper bound on the tick size
    mid = (bid + ask) / 2
    return {"spread": (ask - bid) / mid, "ticks": (ask - bid) / tick, "tick_rel": tick / mid,
            "top_value": min(bid * u[0]["bid_size"], ask * u[0]["ask_size"])}


def summarise(samples: dict[str, list[dict]], value_24h: dict[str, float]) -> list[dict]:
    rows = []
    for m, xs in samples.items():
        if not xs:
            continue
        rows.append({"market": m, "n": len(xs), **{k: median(x[k] for x in xs) for k in ("spread", "ticks", "tick_rel", "top_value")},
                     "value_24h": value_24h.get(m, 0.0)})
    return sorted(rows, key=lambda r: -r["value_24h"])


def candidates(rows: list[dict]) -> list[str]:
    ok = [r for r in rows if r["spread"] >= CONFIG["min_spread"] and r["value_24h"] >= CONFIG["min_value_24h"]]
    return [r["market"] for r in sorted(ok, key=lambda r: -r["value_24h"])[: CONFIG["top"]]]


def survey() -> dict:
    cfg = CONFIG
    markets = daily.krw_markets()
    chunks = [markets[i : i + cfg["chunk"]] for i in range(0, len(markets), cfg["chunk"])]
    samples: dict[str, list[dict]] = {m: [] for m in markets}
    started = datetime.now(UTC)
    for k in range(cfg["samples"]):
        t0 = time.monotonic()
        for ch in chunks:
            for b in daily.get("/orderbook", {"markets": ",".join(ch)}):
                s = one_book(b)
                if s:
                    samples[b["market"]].append(s)
        if k + 1 < cfg["samples"]:
            time.sleep(max(0.0, cfg["interval_s"] - (time.monotonic() - t0)))
    value = {}
    for ch in chunks:
        for t in daily.get("/ticker", {"markets": ",".join(ch)}):
            value[t["market"]] = t["acc_trade_price_24h"]
    rows = summarise(samples, value)
    return {"config": cfg, "started_at": started.isoformat(timespec="seconds"), "markets": len(markets), "rows": rows, "candidates": candidates(rows)}


def render(res: dict) -> str:
    cfg, rows = res["config"], res["rows"]
    L: list[str] = []
    w = L.append
    w("# 스프레드 조사\n")
    w(f"조사 시작: {res['started_at']} (UTC). 실행 명령: `uv run argus spreads`. 이 파일은 자동 생성되며 손으로 고치지 않는다.\n")
    w(f"업비트 KRW 시장 {res['markets']}개 종목의 공개 호가를 {cfg['interval_s']}초 간격으로 {cfg['samples']}회 조회했다. "
      "약 5분의 한 시점 조사이며 시간대와 시장 상황에 따라 달라진다.\n")
    fee2 = 2 * cfg["fee"]
    wide = [r for r in rows if r["spread"] > fee2]
    liquid = [r for r in rows if r["value_24h"] >= cfg["min_value_24h"]]
    w("## 요약\n")
    w(f"- 스프레드 중앙값이 왕복 수수료 {fee2 * 1e4:.0f}bp보다 넓은 종목: {len(wide)}개 / {len(rows)}개.")
    w(f"- 24시간 거래대금 10억 원 이상인 종목 {len(liquid)}개 중에서는 {sum(1 for r in liquid if r['spread'] > fee2)}개.")
    w(f"- 그 가운데 스프레드가 호가 단위 1~1.5틱인 종목(호가 단위 자체가 넓은 종목): {sum(1 for r in liquid if r['spread'] > fee2 and r['ticks'] <= 1.5)}개.")
    w(f"- 기록 대상에 추가할 후보(스프레드 ≥ {cfg['min_spread'] * 1e4:.0f}bp, 거래대금 ≥ 10억 원, 거래대금 상위 {cfg['top']}개): "
      + (", ".join(res["candidates"]) or "없음") + ".\n")
    w("## 거래대금 10억 원 이상 종목\n")
    w("| 종목 | 24시간 거래대금(억 원) | 스프레드 중앙값(bp) | 스프레드(틱) | 호가 단위(bp) | 최우선 호가 잔량(만 원) | 스프레드 − 왕복 수수료(bp) |\n|---|---|---|---|---|---|---|")
    for r in liquid:
        w(f"| {r['market'].replace('KRW-', '')} | {r['value_24h'] / 1e8:,.0f} | {r['spread'] * 1e4:.1f} | {r['ticks']:.1f} | {r['tick_rel'] * 1e4:.1f} | "
          f"{r['top_value'] / 1e4:,.0f} | {(r['spread'] - fee2) * 1e4:+.1f} |")
    w("")
    w("## 읽는 법과 한계\n")
    w("- 마지막 열이 양수라는 것은 지정가로 사고 지정가로 팔아 스프레드 전부를 얻었을 때 수수료를 내고도 남는다는 뜻이다. 실제로는 대기 주문이 가격이 불리하게 움직일 때 주로 체결되므로 이보다 나쁘다. 그 크기는 기록 데이터로 재야 한다(EXP-008).")
    w("- 호가 단위는 호가창에 보이는 가격 간격의 최솟값으로 추정했다. 실제 호가 단위보다 클 수 있다.")
    w("- 최우선 호가 잔량은 매수·매도 중 작은 쪽이다. 이 금액보다 큰 주문은 가격을 움직인다.")
    w("- 수수료 편도 0.05%는 가정값이다.")
    return "\n".join(L) + "\n"


def main(out: Path, data: Path) -> dict:
    res = survey()
    out.write_text(render(res), encoding="utf-8")
    d = data / "raw" / "upbit" / "survey"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"spreads-{datetime.now(UTC):%Y%m%dT%H%M%S}.json").write_text(json.dumps(res), encoding="utf-8")
    return res
