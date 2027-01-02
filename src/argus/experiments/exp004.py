"""EXP-004: do order book imbalance and trade flow predict the next price move, and by more than the cost?

A signal study on recorded Upbit data, not a strategy backtest. Every value in
CONFIG and the decision rule were fixed in docs/research/EXPERIMENTS.md
section 11 before any result was seen.
"""
from __future__ import annotations

import json
from bisect import bisect_right
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from argus import stats
from argus.data import streamread

UTC = timezone.utc

CONFIG = {
    "id": "EXP-004",
    "markets": ["KRW-BTC", "KRW-ETH"],
    "depth": 5,
    "flow_window_s": 10,
    "fresh_s": 3,
    "horizons_s": [1, 5, 10, 30, 60, 180],
    "entry": {"imb": 0.5, "flow": 0.3, "min_flow_krw": 3_000_000},
    "fee": 0.0005,
    "block_s": 300,
    "bootstrap_n": 2000,
    "seed": 20261229,
    "min_samples": 200_000,
    "min_days": 7,
    "alpha": 0.05,
    "imb_bins": [-1.0, -0.5, -0.2, 0.2, 0.5, 1.0],
}


def load_market(root: Path, market: str) -> dict:
    """Book and trade series for one market, sorted by exchange time (ms)."""
    books: dict[int, tuple] = {}
    d = CONFIG["depth"]
    for m in streamread.iter_messages(root, "orderbook"):
        if m.get("code") != market:
            continue
        u = m["orderbook_units"]
        if not u:
            continue
        books[m["timestamp"]] = (u[0]["bid_price"], u[0]["ask_price"],
                                 sum(x["bid_size"] for x in u[:d]), sum(x["ask_size"] for x in u[:d]))
    trades: dict[int, tuple] = {}
    for m in streamread.iter_messages(root, "trade"):
        if m.get("code") == market:
            trades[m["sequential_id"]] = (m["trade_timestamp"], m["trade_price"], m["trade_price"] * m["trade_volume"], m["ask_bid"] == "BID")
    bt = sorted(books)
    return {"book_ts": bt, "book": [books[t] for t in bt], "trades": sorted(trades.values())}


def side_check(d: dict) -> dict:
    """How often a trade labelled BID printed at or above the ask quoted just before it (and ASK at or below the bid)."""
    bt, book = d["book_ts"], d["book"]
    agree = at_quote = 0
    for ts, px, _, is_bid in d["trades"]:
        i = bisect_right(bt, ts - 1) - 1
        if i < 0 or ts - bt[i] > CONFIG["fresh_s"] * 1000:
            continue
        bid, ask = book[i][0], book[i][1]
        if px >= ask or px <= bid:  # trades printed inside the spread say nothing about the side
            at_quote += 1
            agree += (px >= ask) == is_bid
    return {"trades_at_quote": at_quote, "bid_label_is_taker_buy": agree / at_quote if at_quote else None}


def samples(d: dict) -> dict:
    """One row per second: features at t and quotes at t (None-free arrays plus a time index for look-ups)."""
    cfg = CONFIG
    bt, book, trades = d["book_ts"], d["book"], d["trades"]
    if not bt:
        return {"t": np.array([], dtype=np.int64)}
    fresh = cfg["fresh_s"] * 1000
    win = cfg["flow_window_s"] * 1000
    t0, t1 = -(-bt[0] // 1000) * 1000, bt[-1] // 1000 * 1000  # whole seconds inside the recording
    rows = []
    bi = ti = 0
    q: deque = deque()
    buy = sell = 0.0
    for t in range(t0, t1 + 1, 1000):
        while bi + 1 < len(bt) and bt[bi + 1] <= t:
            bi += 1
        while ti < len(trades) and trades[ti][0] <= t:
            q.append(trades[ti])
            if trades[ti][3]:
                buy += trades[ti][2]
            else:
                sell += trades[ti][2]
            ti += 1
        while q and q[0][0] <= t - win:
            old = q.popleft()
            if old[3]:
                buy -= old[2]
            else:
                sell -= old[2]
        if bt[bi] > t or t - bt[bi] > fresh:
            continue
        bid, ask, bsz, asz = book[bi]
        if bid <= 0 or ask <= bid or bsz + asz <= 0:
            continue
        tot = buy + sell
        rows.append((t, bid, ask, (bsz - asz) / (bsz + asz), (buy - sell) / tot if tot > 1e-9 else np.nan, max(tot, 0.0)))
    a = np.array(rows, dtype=float) if rows else np.zeros((0, 6))
    return {"t": a[:, 0].astype(np.int64), "bid": a[:, 1], "ask": a[:, 2], "imb": a[:, 3], "flow": a[:, 4], "flow_krw": a[:, 5]}


def _ranks(x: np.ndarray) -> np.ndarray:
    """Average ranks, ties shared."""
    _, inv, cnt = np.unique(x, return_inverse=True, return_counts=True)
    end = np.cumsum(cnt)
    return (end - (cnt - 1) / 2.0)[inv]


def _boot(z: np.ndarray, t: np.ndarray) -> dict:
    """Mean of z with a bootstrap over the means of non-overlapping time blocks."""
    cfg = CONFIG
    if len(z) == 0:
        return {"mean": None, "ci_low": None, "ci_high": None, "p": None, "blocks": 0}
    key = t // (cfg["block_s"] * 1000)
    _, inv, cnt = np.unique(key, return_inverse=True, return_counts=True)
    sums = np.bincount(inv, weights=z)
    obs = float(z.mean())
    k = len(cnt)
    if k < 2:
        return {"mean": obs, "ci_low": None, "ci_high": None, "p": None, "blocks": k}
    rng = np.random.default_rng(cfg["seed"])
    idx = rng.integers(0, k, size=(cfg["bootstrap_n"], k))
    means = sums[idx].sum(axis=1) / cnt[idx].sum(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    p = float((np.abs(means - obs) >= abs(obs) - 1e-18).mean()) if obs != 0 else 1.0
    return {"mean": obs, "ci_low": float(lo), "ci_high": float(hi), "p": p, "blocks": k}


def study(s: dict) -> dict:
    cfg = CONFIG
    t = s["t"]
    out = {"samples": int(len(t)), "days": len(set((t // 86_400_000).tolist())), "horizons": {}}  # UTC days with data
    if len(t) == 0:
        return out
    mid = (s["bid"] + s["ask"]) / 2
    out["mean_spread"] = float(((s["ask"] - s["bid"]) / mid).mean())
    e = cfg["entry"]
    cond = (s["imb"] >= e["imb"]) & (s["flow"] >= e["flow"]) & (s["flow_krw"] >= e["min_flow_krw"])
    out["entry_condition_share"] = float(cond.mean())
    pos = {int(x): i for i, x in enumerate(t)}
    for h in cfg["horizons_s"]:
        j = np.array([pos.get(int(x) + h * 1000, -1) for x in t])
        ok = j >= 0
        i0, i1 = np.nonzero(ok)[0], j[ok]
        fwd = np.log(mid[i1] / mid[i0])
        tt = t[i0]
        res = {"n": int(len(i0)), "ic": {}, "bins": []}
        for name in ("imb", "flow"):
            x = s[name][i0]
            keep = ~np.isnan(x)
            if keep.sum() < 3 or np.std(fwd[keep]) == 0 or np.std(x[keep]) == 0:
                res["ic"][name] = {"mean": None, "ci_low": None, "ci_high": None, "p": None, "n": int(keep.sum())}
                continue
            rx, ry = _ranks(x[keep]), _ranks(fwd[keep])
            zx, zy = (rx - rx.mean()) / rx.std(), (ry - ry.mean()) / ry.std()
            b = _boot(zx * zy, tt[keep])  # the mean of the product of standardised ranks is the Spearman correlation
            b["n"] = int(keep.sum())
            res["ic"][name] = b
        edges = cfg["imb_bins"]
        for a, b_ in zip(edges[:-1], edges[1:]):
            m = (s["imb"][i0] >= a) & ((s["imb"][i0] < b_) | (b_ == edges[-1]))
            res["bins"].append({"lo": a, "hi": b_, "n": int(m.sum()), "mean_fwd": float(fwd[m].mean()) if m.any() else None})
        c = cond[i0]
        rt = s["bid"][i1][c] / s["ask"][i0][c] - 1 - 2 * cfg["fee"]
        tb = _boot(rt, tt[c])
        tb.update(n=int(c.sum()), win_share=float((rt > 0).mean()) if len(rt) else None,
                  mean_mid_move=float(fwd[c].mean()) if c.any() else None)
        res["taker"] = tb
        out["horizons"][str(h)] = res
    return out


def verdicts(results: dict) -> dict:
    """Apply the decision rule fixed in EXPERIMENTS.md section 11."""
    cfg = CONFIG
    ms = results["markets"]
    enough = all(m["study"]["samples"] >= cfg["min_samples"] and m["study"]["days"] >= cfg["min_days"] for m in ms.values())
    out = {"data_sufficient": enough, "signals": [], "entry_rule": "데이터 부족"}
    for name in ("imb", "flow"):
        for h in cfg["horizons_s"]:
            cells = [m["study"]["horizons"].get(str(h), {}).get("ic", {}).get(name) for m in ms.values()]
            if not enough:
                v = "데이터 부족"
            elif all(c and c["mean"] is not None and c["mean"] > 0 and c.get("p_holm") is not None and c["p_holm"] < cfg["alpha"] for c in cells):
                v = "예측력 있음"
            else:
                v = "근거 부족"
            out["signals"].append({"signal": name, "horizon_s": h, "verdict": v})
    if enough:
        takers = {h: [m["study"]["horizons"][str(h)]["taker"] for m in ms.values()] for h in cfg["horizons_s"]}
        if any(all(c["mean"] is not None and c["mean"] > 0 and c.get("p_holm") is not None and c["p_holm"] < cfg["alpha"] for c in cs) for cs in takers.values()):
            out["entry_rule"] = "모의투자 후보"
        elif all(c["mean"] is not None and c["mean"] <= 0 for cs in takers.values() for c in cs):
            out["entry_rule"] = "기각"
        else:
            out["entry_rule"] = "근거 부족"
    return out


def run(root: Path) -> dict:
    cfg = CONFIG
    results = {"config": cfg, "markets": {}, "generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "files": {}}
    for kind in ("orderbook", "trade"):
        fs = streamread.files(root, kind)
        results["files"][kind] = {"count": len(fs), "damaged_members": sum(streamread.read_lines(f)[1] for f in fs)}
    for market in cfg["markets"]:
        d = load_market(root, market)
        s = samples(d)
        span = (d["book_ts"][0], d["book_ts"][-1]) if d["book_ts"] else (None, None)
        results["markets"][market] = {"books": len(d["book_ts"]), "trades": len(d["trades"]), "first_ts": span[0], "last_ts": span[1],
                                      "side_check": side_check(d), "study": study(s)}
    ic_cells = [c for m in results["markets"].values() for h in m["study"]["horizons"].values() for c in h["ic"].values() if c["p"] is not None]
    for c, adj in zip(ic_cells, stats.holm([c["p"] for c in ic_cells])):
        c["p_holm"] = adj
    tk = [h["taker"] for m in results["markets"].values() for h in m["study"]["horizons"].values() if h["taker"]["p"] is not None]
    for c, adj in zip(tk, stats.holm([c["p"] for c in tk])):
        c["p_holm"] = adj
    results["verdicts"] = verdicts(results)
    return results


def _bp(x, d=2):
    return "–" if x is None else f"{x * 1e4:+.{d}f}"


def _f(x, d=3):
    return "–" if x is None else f"{x:+.{d}f}"


def _when(ms):
    return "–" if ms is None else datetime.fromtimestamp(ms / 1000, UTC).strftime("%Y-%m-%d %H:%M")


SIG_KO = {"imb": "호가 불균형", "flow": "체결 흐름"}


def render(results: dict) -> str:
    cfg, v = results["config"], results["verdicts"]
    L: list[str] = []
    w = L.append
    w("# EXP-004 결과 | 호가 불균형과 체결 흐름의 예측력\n")
    w(f"생성: {results['generated_at']}. 실행 명령: `uv run argus exp004`. 이 파일은 자동 생성되며 손으로 고치지 않는다.\n")
    w("조건과 판정 기준은 결과를 보기 전에 [EXPERIMENTS.md](../../research/EXPERIMENTS.md) 11절에 고정했다. 전략 손익이 아니라 신호를 재는 실험이다.\n")
    if not v["data_sufficient"]:
        w(f"**데이터 부족.** 판정에는 종목별 유효 표본 {cfg['min_samples']:,}개와 기록 {cfg['min_days']}일이 필요하다. 아래 수치는 예비 결과이며 판정이 아니다.\n")
    w("## 데이터\n")
    w("| 종목 | 호가 스냅샷 | 체결 | 기록 시작 (UTC) | 기록 끝 (UTC) | 유효 표본(초) | 기록한 날 | 평균 스프레드 | 진입 조건 성립 비율 | BID 표시가 매수 주도인 비율 |\n|---|---|---|---|---|---|---|---|---|---|")
    for market, m in results["markets"].items():
        st, sc = m["study"], m["side_check"]
        w(f"| {market} | {m['books']:,} | {m['trades']:,} | {_when(m['first_ts'])} | {_when(m['last_ts'])} | {st['samples']:,} | {st['days']} | "
          f"{'–' if 'mean_spread' not in st else format(st['mean_spread'] * 100, '.3f') + '%'} | "
          f"{'–' if 'entry_condition_share' not in st else format(st['entry_condition_share'] * 100, '.2f') + '%'} | "
          f"{'–' if sc['bid_label_is_taker_buy'] is None else format(sc['bid_label_is_taker_buy'] * 100, '.1f') + '%'} ({sc['trades_at_quote']:,}건) |")
    w("")
    f_ = results["files"]
    w(f"파일: 호가 {f_['orderbook']['count']}개, 체결 {f_['trade']['count']}개. 강제 종료로 끝이 잘린 gzip 구간은 호가 {f_['orderbook']['damaged_members']}곳, 체결 {f_['trade']['damaged_members']}곳이며 그 앞까지의 줄만 썼다.\n")

    w("## 판정\n")
    w(f"- S-003 진입 조건(테이커 왕복): **{v['entry_rule']}**")
    for s_ in v["signals"]:
        w(f"- {SIG_KO[s_['signal']]}, {s_['horizon_s']}초: **{s_['verdict']}**")
    w("")

    w("## 순위상관 (신호와 이후 중간가 수익률)\n")
    for market, m in results["markets"].items():
        w(f"### {market}\n")
        w("| 기간(초) | 표본 | 호가 불균형 상관 (95% 구간) | Holm p | 체결 흐름 상관 (95% 구간) | Holm p |\n|---|---|---|---|---|---|")
        for h, r in m["study"]["horizons"].items():
            a, b = r["ic"]["imb"], r["ic"]["flow"]
            w(f"| {h} | {r['n']:,} | {_f(a['mean'])} ({_f(a['ci_low'])} ~ {_f(a['ci_high'])}) | {_f(a.get('p_holm')).lstrip('+')} | "
              f"{_f(b['mean'])} ({_f(b['ci_low'])} ~ {_f(b['ci_high'])}) | {_f(b.get('p_holm')).lstrip('+')} |")
        w("")
    w("## S-003 진입 조건의 테이커 왕복 순수익률\n")
    w(f"매도 호가에 사서 h초 뒤 매수 호가에 팔고 수수료 {cfg['fee'] * 100:.2f}%를 두 번 낸 결과다. 단위는 bp(0.01%).\n")
    for market, m in results["markets"].items():
        w(f"### {market}\n")
        w("| 기간(초) | 조건 성립 표본 | 중간가 평균 이동 (bp) | 왕복 순수익률 평균 (bp, 95% 구간) | Holm p | 이익인 비율 |\n|---|---|---|---|---|---|")
        for h, r in m["study"]["horizons"].items():
            t = r["taker"]
            win = "–" if t["win_share"] is None else f"{t['win_share'] * 100:.1f}%"
            w(f"| {h} | {t['n']:,} | {_bp(t['mean_mid_move'])} | {_bp(t['mean'])} ({_bp(t['ci_low'])} ~ {_bp(t['ci_high'])}) | {_f(t.get('p_holm')).lstrip('+')} | {win} |")
        w("")
    w("## 호가 불균형 구간별 이후 중간가 평균 이동 (bp)\n")
    for market, m in results["markets"].items():
        hs = list(m["study"]["horizons"])
        if not hs:
            continue
        w(f"### {market}\n")
        w("| 불균형 구간 | 표본(1초 기준) | " + " | ".join(f"{h}초" for h in hs) + " |\n|---|---|" + "---|" * len(hs))
        nb = len(m["study"]["horizons"][hs[0]]["bins"])
        for k in range(nb):
            b0 = m["study"]["horizons"][hs[0]]["bins"][k]
            w(f"| {b0['lo']:+.1f} ~ {b0['hi']:+.1f} | {b0['n']:,} | " + " | ".join(_bp(m["study"]["horizons"][h]["bins"][k]["mean_fwd"]) for h in hs) + " |")
        w("")
    w("## 한계\n")
    w("- 1초 간격 표본은 서로 겹치는 기간의 수익률을 쓴다. 불확실성은 300초 블록 부트스트랩으로 잡았지만 표본이 짧으면 블록 수가 적어 구간이 불안정하다.")
    w("- 테이커 왕복은 최우선 호가에 원하는 수량이 모두 체결된다고 본다. 주문 전송 지연과 내 주문의 가격 영향은 없다고 가정했다.")
    w("- 호가는 스냅샷이며 순번이 없어 스냅샷 사이의 변화는 보지 못한다. 수신 지연과 PC 시계 오차가 있어 거래소 시각을 기준으로 썼다.")
    w("- 수수료는 가정값이다. 한 거래소, 두 종목의 결과다.")
    return "\n".join(L) + "\n"


def main(root: Path, out_dir: Path) -> dict:
    results = run(root)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_dir / "report.md").write_text(render(results), encoding="utf-8")
    return results
