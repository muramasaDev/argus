"""EXP-048: the spot-perpetual pair of EXP-046, held for as long as its funding stays positive.

EXP-046 picked the top tenth again every week and lost more to trading than it collected. Here a pair enters the
same way and then stays until the perpetual's funding of the last seven days is zero or less, or the pair stops
being eligible. Rule and verdict were fixed in docs/research/EXPERIMENTS.md section 61 before this was computed.
It reads the files of EXP-046 that are already on disk, and nothing from 2026.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from argus.experiments import exp041, exp044, exp046

CONFIG = {**exp046.CONFIG, "id": "EXP-048", "former": "hold_positive", "trials": 47}


def hold_positive(p: dict, t: int, cfg: dict = CONFIG) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(eligible pairs, spot columns to hold long, perpetual columns to hold short) at the close of day t.

    The pairs held after the last call stay if they are still eligible and their perpetual's funding of the last seven
    days is above zero. The top tenth by that funding joins them, unless fewer than the minimum of pairs are eligible.
    A pair without an open or a close on the next day on either side is not held. The book is remembered in the
    panel between calls; a call for a day not after the last one starts a new pass with an empty book.
    """
    n, none = p["n"], np.array([], dtype=int)
    state = p.setdefault("_hold", {"t": -1, "held": none})
    if t <= state["t"]:
        state["held"] = none
    state["t"] = t
    cols = exp041.eligible(p, t, cfg)
    el = np.intersect1d(cols[cols < n], cols[cols >= n] - n)
    if t + 1 >= len(p["days"]) or not len(el):
        state["held"] = none
        return el, none, none
    paid = p["funding"][t - cfg["funding_days"] + 1:t + 1, n + el].sum(axis=0)
    stay = np.intersect1d(state["held"], el[paid > 0])
    new = el[np.argsort(paid, kind="stable")][-(len(el) // cfg["groups"]):] if len(el) >= cfg["min_symbols"] else none
    now = np.union1d(stay, new).astype(int)
    o, c = p["open"][t + 1], p["close"][t + 1]
    now = now[~np.isnan(o[now]) & ~np.isnan(c[now]) & ~np.isnan(o[n + now]) & ~np.isnan(c[n + now])]
    state["held"] = now
    return el, now, n + now


exp041.FORMERS["hold_positive"] = hold_positive


def run(data: Path, cfg: dict = CONFIG) -> dict:
    return exp046.run(data, cfg)


def render(res: dict) -> str:
    cfg, d, a, q = res["config"], res.get("deflated"), res.get("active_only"), res.get("squeezes") or []
    L = [f"# EXP-048 현물 매수 + 무기한 매도, 펀딩비가 양수인 동안 보유 — {res['verdict']}", "",
         f"생성 {res['generated_at']}. 등록: docs/research/EXPERIMENTS.md 61절. 2026년은 읽지 않았다.",
         f"바이낸스에 같은 이름의 현물과 USDT 무기한이 있는 {res['data']['pairs']}쌍(닫힌 종목 포함). 첫 포지션 {res['data']['first_active_day'] or '없음'}. "
         f"월요일 시가에 무기한의 직전 {cfg['funding_days']}일 펀딩비 합 상위 10분의 1이 들어오고, 들고 있는 쌍은 그 합이 0보다 큰 동안 남는다. "
         f"다리마다 거래 금액의 {cfg['cost'] * 1e4:.0f}bp, 매주 동일가중, 월요일 00:00 정산은 재편성 전 포지션에 매김.", "",
         "| 구간 | 기간 | 포지션 있는 날 | 형성한 주 | 들고 있는 쌍 수 중앙값 | 주간 교체율 | 연율 (비용·펀딩비 후) | 95% 구간 | p | Sharpe | 비용 두 배 | 가격 | 펀딩비 | 비용 | 다리 최대 비중 | 최대 낙폭 | 하루 최악 | 보유 Sharpe |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
         *[exp044._row(k, cfg, s) for k, s in res["segments"].items()], "",
         "주간 교체율은 그 주에 새로 들어온 쌍 ÷ 들고 있는 쌍이다. 보유 Sharpe는 편입된 쌍의 현물을 동일가중으로 보유한 것이다.", ""]
    if a and a.get("ann") is not None:
        L += [f"표의 연율과 Sharpe는 구간의 모든 날로 계산해 첫 포지션 전의 빈 날을 0으로 센다. 포지션이 있던 {a['days']:,}일만 보면 연율 {exp044._pc(a['ann'])}, Sharpe {exp044._num(a['sharpe'])}.", ""]
    if d:
        L += [f"깎은 Sharpe(시도 {d['trials']}회): {d['deflated']:.3f} (통과선 0.95). 연 Sharpe {d['sharpe_ann']:.2f}, 우연한 최댓값 기대치 {d['threshold_ann']:.2f}, "
              f"포지션 있는 {d['periods']:,}일 기준.", ""]
    worst = ", ".join(f"{x['symbol']} {x['day']} {exp044._pc(x['move'], 0)}" for x in sorted(q, key=lambda x: -x["move"])[:5])
    L += [f"매도하던 무기한이 하루에 {cfg['squeeze'] * 100:.0f}% 넘게 오른 날: {len(q)}번" + (f" ({worst})." if q else "."),
          "이 계산은 그런 날에도 헤지가 유지된다고 본다. 증거금 1배의 매도는 그만한 상승에서 청산에 가깝다.", ""]
    return "\n".join(L)


def main(data: Path, out_dir: Path) -> dict:
    res = run(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
