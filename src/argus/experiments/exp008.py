"""EXP-008: what does a passive round trip (limit buy at the bid, limit sell at the ask) really earn?

A replay of recorded order book snapshots and trades with a conservative queue
model. Every value in CONFIG and the decision rule were fixed in
docs/research/EXPERIMENTS.md section 18 before any result was seen.
"""
from __future__ import annotations

import json
import marshal
import tempfile
import zlib
from array import array
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from argus import stats
from argus.data import streamread
from argus.experiments import exp004

UTC = timezone.utc

CONFIG = {
    "id": "EXP-008",
    "order_krw": 100_000,
    "grid_s": 10,
    "entry_wait_s": 60,
    "exit_wait_s": 300,
    "gap_s": 30,
    "fee": 0.0005,
    "block_s": 300,
    "bootstrap_n": 2000,
    "seed": 20261229,
    "min_round_trips": 300,
    "min_days": 7,
    "alpha": 0.05,
}


HOUR_MS = 3_600_000
SPILL_AT = 50_000        # events held in memory before they go to the temporary files


def spill(root: Path, tmp: Path) -> dict[str, list[Path]]:
    """One pass over the recording, split into one temporary file per market and exchange hour. Returns each market's files in hour order.

    The recording grows by the day and does not fit in memory as Python objects. An event is stored with its sort key
    (exchange time, kind, sequence); a later message with the same key replaces the earlier one when the hour is read back.
    """
    held: dict[tuple[str, int], list] = {}
    paths: dict[tuple[str, int], Path] = {}
    n = 0

    def flush() -> None:
        for at, rows in held.items():
            f = paths.setdefault(at, Path(tmp) / f"{len(paths)}.bin")
            z = zlib.compress(marshal.dumps(rows), 1)
            with f.open("ab") as fh:
                fh.write(len(z).to_bytes(8, "little") + z)
        held.clear()

    def messages():
        for m in streamread.iter_messages(root, "orderbook"):
            u = m.get("orderbook_units")
            if u:
                ts = m["timestamp"]
                yield m["code"], (ts, 0, 0), (ts, 0, [(x["bid_price"], x["bid_size"]) for x in u], [(x["ask_price"], x["ask_size"]) for x in u])
        for m in streamread.iter_messages(root, "trade"):
            ts = m["trade_timestamp"]
            yield m["code"], (ts, 1, m["sequential_id"]), (ts, 1, m["trade_price"], m["trade_volume"], m["ask_bid"] == "BID")

    for code, key, event in messages():
        held.setdefault((code, key[0] // HOUR_MS), []).append((key, event))
        n += 1
        if n % SPILL_AT == 0:
            flush()
    flush()
    out: dict[str, list[Path]] = {}
    for code, hour in sorted(paths):
        out.setdefault(code, []).append(paths[code, hour])
    return out


def read_events(files: list[Path], seen: array):
    """One market's events in order of exchange time, an hour in memory at a time. Appends each event's time to `seen`."""
    for f in files:
        d: dict[tuple, tuple] = {}
        with f.open("rb") as fh:
            while size := fh.read(8):
                d.update(marshal.loads(zlib.decompress(fh.read(int.from_bytes(size, "little")))))
        for k in sorted(d):
            seen.append(k[0])
            yield d[k]


def _size_at(levels: list[tuple], price: float) -> float | None:
    for p, s in levels:
        if p == price:
            return s
    return None


def replay(events, cfg: dict = CONFIG, accept=None, strict: bool = False) -> dict:
    """Run the fixed passive round-trip rule over one market's events.

    `accept(ts)` may veto an attempt (EXP-012); without it every attempt is placed, as registered for EXP-008.
    `strict` (EXP-024) ignores trades at the order's own price: only a trade through it or a quote reaching it fills.
    """
    grid, wait_in, wait_out, gap = cfg["grid_s"] * 1000, cfg["entry_wait_s"] * 1000, cfg["exit_wait_s"] * 1000, cfg["gap_s"] * 1000
    trips: list[dict] = []
    orders: list[int] = []
    attempts = filled = aborted = 0
    state, next_try = "flat", 0
    bids: list[tuple] = []
    asks: list[tuple] = []
    px = queue = deadline = 0.0
    cur: dict = {}
    last_ts = None

    for e in events:
        ts = e[0]
        if last_ts is not None and ts - last_ts > gap and state != "flat":
            aborted += 1  # the recording has a hole while an order was resting: the outcome is unknown
            state, next_try = "flat", (ts // grid + 1) * grid
        last_ts = ts

        if state != "flat" and ts >= deadline:
            if state == "entry":
                state = "flat"  # cancelled unfilled
            elif bids:
                cur.update(exit_ts=ts, exit_px=bids[0][0], how="timeout")  # give up and hit the bid
                trips.append(cur)
                state = "flat"
            next_try = (ts // grid + 1) * grid

        if e[1] == 0:
            bids, asks = e[2], e[3]
            if state == "entry":
                s = _size_at(bids, px)
                if s is not None:
                    queue = min(queue, s)
                elif bids and px > bids[0][0]:
                    queue = 0.0  # everyone else at this price is gone
                if asks and asks[0][0] <= px:
                    state = "fill_entry"
            elif state == "exit":
                s = _size_at(asks, px)
                if s is not None:
                    queue = min(queue, s)
                elif asks and px < asks[0][0]:
                    queue = 0.0
                if bids and bids[0][0] >= px:
                    state = "fill_exit"
        else:
            _, _, tpx, vol, taker_buys = e
            if state == "entry" and not taker_buys:
                if tpx < px:
                    state = "fill_entry"
                elif tpx == px and not strict:
                    queue -= vol
                    if queue < 0:
                        state = "fill_entry"
            elif state == "exit" and taker_buys:
                if tpx > px:
                    state = "fill_exit"
                elif tpx == px and not strict:
                    queue -= vol
                    if queue < 0:
                        state = "fill_exit"

        if state == "fill_entry":
            filled += 1
            if not asks or not bids:
                state = "flat"
                continue
            mid = (bids[0][0] + asks[0][0]) / 2
            cur.update(entry_ts=ts, entry_px=px, mid_move_to_fill=mid / cur["mid_at_order"] - 1)
            px = max(asks[0][0], px)  # never offer below the purchase price level
            queue = _size_at(asks, px) or 0.0
            deadline, state = ts + wait_out, "exit"
        elif state == "fill_exit":
            cur.update(exit_ts=ts, exit_px=px, how="limit")
            trips.append(cur)
            state, next_try = "flat", (ts // grid + 1) * grid

        if state == "flat" and e[1] == 0 and ts >= next_try and bids and asks and asks[0][0] > bids[0][0]:
            if accept is not None and not accept(ts):
                next_try = (ts // grid + 1) * grid
                continue
            attempts += 1
            orders.append(ts)
            px, queue = bids[0][0], bids[0][1]
            cur = {"order_ts": ts, "mid_at_order": (bids[0][0] + asks[0][0]) / 2, "spread_at_order": (asks[0][0] - bids[0][0]) / bids[0][0]}
            deadline, state = ts + wait_in, "entry"

    for t in trips:
        t["net"] = t["exit_px"] / t["entry_px"] - 1 - 2 * cfg["fee"]
    return {"attempts": attempts, "entry_fills": filled, "aborted": aborted, "trips": trips, "orders": orders}


def summarise(r: dict, cfg: dict = CONFIG) -> dict:
    trips = r["trips"]
    out = {"attempts": r["attempts"], "entry_fills": r["entry_fills"], "aborted": r["aborted"], "round_trips": len(trips),
           "entry_fill_rate": r["entry_fills"] / r["attempts"] if r["attempts"] else None,
           "days": len({t["entry_ts"] // 86_400_000 for t in trips})}
    if not trips:
        return {**out, "net": {"mean": None, "ci_low": None, "ci_high": None, "p": None}}
    net = np.array([t["net"] for t in trips])
    ts = np.array([t["entry_ts"] for t in trips], dtype=np.int64)
    lim = np.array([t["how"] == "limit" for t in trips])
    out.update(
        net=exp004._boot(net, ts),
        limit_share=float(lim.mean()),
        net_limit=float(net[lim].mean()) if lim.any() else None,
        net_timeout=float(net[~lim].mean()) if (~lim).any() else None,
        win_share=float((net > 0).mean()),
        mean_spread_at_order=float(np.mean([t["spread_at_order"] for t in trips])),
        mean_mid_move_to_fill=float(np.mean([t["mid_move_to_fill"] for t in trips])),
        median_hold_s=float(np.median([(t["exit_ts"] - t["entry_ts"]) / 1000 for t in trips])),
    )
    return out


def run(root: Path) -> dict:
    cfg = CONFIG
    res = {"config": cfg, "markets": {}, "generated_at": datetime.now(UTC).isoformat(timespec="seconds")}
    with tempfile.TemporaryDirectory(prefix="argus-exp008-") as tmp:
        for code, files in spill(root, Path(tmp)).items():
            seen = array("q")
            s = summarise(replay(read_events(files, seen)))
            s["first_ts"], s["last_ts"], s["events"] = seen[0], seen[-1], len(seen)
            s["recorded_days"] = len({t // 86_400_000 for t in seen[:: max(1, len(seen) // 20000)]})
            res["markets"][code] = s
    cells = [m["net"] for m in res["markets"].values() if m["net"]["p"] is not None]
    for c, adj in zip(cells, stats.holm([c["p"] for c in cells])):
        c["p_holm"] = adj
    for m in res["markets"].values():
        n = m["net"]
        if m["round_trips"] < cfg["min_round_trips"] or m["recorded_days"] < cfg["min_days"]:
            m["verdict"] = "데이터 부족"
        elif n["mean"] <= 0:
            m["verdict"] = "기각"
        elif n.get("p_holm") is not None and n["p_holm"] < cfg["alpha"]:
            m["verdict"] = "모의투자 후보"
        else:
            m["verdict"] = "근거 부족"
    return res


def _bp(x, d=1):
    return "–" if x is None else f"{x * 1e4:+.{d}f}"


def render(res: dict) -> str:
    cfg = res["config"]
    L: list[str] = []
    w = L.append
    w("# EXP-008 결과 | 지정가 왕복의 실제 손익\n")
    w(f"생성: {res['generated_at']}. 실행 명령: `uv run argus exp008`. 이 파일은 자동 생성되며 손으로 고치지 않는다.\n")
    w("조건과 판정 기준은 결과를 보기 전에 [EXPERIMENTS.md](../../research/EXPERIMENTS.md) 18절에 고정했다. "
      "신호 없이 최우선 매수 호가에 지정가로 사고 최우선 매도 호가에 지정가로 파는 왕복을 기록 데이터 위에서 재생한 결과다. 단위 bp는 0.01%다.\n")
    if all(m["verdict"] == "데이터 부족" for m in res["markets"].values()):
        w(f"**데이터 부족.** 판정에는 종목별 완료 왕복 {cfg['min_round_trips']}건과 기록 {cfg['min_days']}일이 필요하다. 아래 수치는 예비 결과이며 판정이 아니다.\n")
    w("## 종목별 결과\n")
    w("| 종목 | 기록(분) | 시도 | 진입 체결률 | 완료 왕복 | 주문 시 스프레드(bp) | 순수익률 평균 (bp, 95% 구간) | Holm p | 이익인 비율 | 지정가 청산 비율 | 지정가 청산 평균(bp) | 시간 초과 청산 평균(bp) | 체결까지 중간가 이동(bp) | 판정 |\n|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for code, m in res["markets"].items():
        n = m["net"]
        mins = (m["last_ts"] - m["first_ts"]) / 60000
        fr = "–" if m["entry_fill_rate"] is None else f"{m['entry_fill_rate'] * 100:.0f}%"
        if not m["round_trips"]:
            w(f"| {code.replace('KRW-', '')} | {mins:.0f} | {m['attempts']} | {fr} | 0 | – | – | – | – | – | – | – | – | {m['verdict']} |")
            continue
        ph = "–" if n.get("p_holm") is None else f"{n['p_holm']:.3f}"
        w(f"| {code.replace('KRW-', '')} | {mins:.0f} | {m['attempts']} | {fr} | {m['round_trips']} | {m['mean_spread_at_order'] * 1e4:.1f} | "
          f"{_bp(n['mean'])} ({_bp(n['ci_low'])} ~ {_bp(n['ci_high'])}) | {ph} | {m['win_share'] * 100:.0f}% | {m['limit_share'] * 100:.0f}% | "
          f"{_bp(m['net_limit'])} | {_bp(m['net_timeout'])} | {_bp(m['mean_mid_move_to_fill'])} | {m['verdict']} |")
    w("")
    w("## 읽는 법\n")
    w("- 지정가 청산 평균은 스프레드를 얻은 경우다. 시간 초과 청산 평균은 매수한 뒤 가격이 내려가 매도 호가에 팔지 못하고 시장가로 정리한 경우다. 두 값과 그 비율이 전체 평균을 정한다.")
    w("- 체결까지 중간가 이동이 음수이면 매수 주문이 가격이 내려갈 때 체결됐다는 뜻이다. 대기 주문의 불리한 체결이 이 값이다.")
    w("")
    w("## 한계\n")
    w("- 호가에 순번이 없어 스냅샷 사이의 변화와 체결·호가의 정확한 선후를 알 수 없다. 대기열 위치는 추정이다.")
    w("- 주문 전송 지연, 거래소의 주문 거절, 내 주문이 호가에 주는 영향은 없다고 가정했다. 주문 크기 10만 원 기준이며 더 큰 주문은 결과가 나빠진다.")
    w("- 호가 단위가 큰 종목은 대기열이 길어 실제 체결률이 이 추정보다 낮을 수 있다.")
    w("- 수수료는 가정값이다. 재고를 안고 있는 동안의 급락 위험은 300초 시간 초과 청산으로만 제한했다.")
    return "\n".join(L) + "\n"


def main(root: Path, out_dir: Path) -> dict:
    res = run(root)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_dir / "report.md").write_text(render(res), encoding="utf-8")
    return res
