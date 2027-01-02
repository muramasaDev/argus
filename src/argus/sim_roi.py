"""Long-only simulator with a time-decaying profit target and a fixed stop.

Research only. Timing matches argus.sim: a signal read at the close of bar i
fills at the open of the next existing bar. The target and the stop are
checked against each bar's high and low from the entry bar onward.
"""
from __future__ import annotations

from datetime import datetime

from argus.sim import floor8


def roi_threshold(roi: list[tuple[int, float]], minutes: float) -> float:
    """roi is sorted by minutes ascending; the entry with the largest minutes <= elapsed applies."""
    thr = roi[0][1]
    for m, v in roi:
        if minutes >= m:
            thr = v
    return thr


def simulate(
    ts: list[datetime], open_: list, high: list, low: list, close: list,
    entry: list[bool], exit_: list[bool], lo: int, hi: int, cash0: float,
    fee: float, slip: float, roi: list[tuple[int, float]], stop: float,
    exit_profit_only: bool = True, stop_first: bool = True, min_order: float = 5000.0,
) -> dict:
    """Profit is always measured after fees: got / spent - 1.

    Target fill: the target price, or the open if the bar opens above it (fee, no slip: a resting limit order).
    Stop fill: the stop price, or the open if the bar opens below it (fee and slip: a market order).
    When one bar touches both, `stop_first` decides which is assumed to have come first.
    """
    cash, qty = cash0, 0.0
    pending = None
    cur: dict | None = None
    trades: list[dict] = []
    eq_ts: list[datetime] = []
    equity: list[float] = []
    bars = bars_in = ambiguous = 0
    notional = 0.0

    def close_trade(i: int, px: float, reason: str) -> None:
        nonlocal cash, qty, cur, notional
        assert cur is not None
        got = qty * px * (1 - fee)
        cash += got
        notional += qty * px
        cur.update(exit_ts=ts[i], exit_px=px, got=got, ret=got / cur["spent"] - 1, reason=reason)
        trades.append(cur)
        cur, qty = None, 0.0

    for i in range(lo, hi):
        o = open_[i]
        if o is None:
            continue
        bars += 1
        if pending == "buy":
            px = o * (1 + slip)
            q = floor8(cash / (px * (1 + fee)))
            if q * px >= min_order:
                spent = q * px * (1 + fee)
                cash -= spent
                qty = q
                notional += q * px
                cur = {"entry_ts": ts[i], "entry_px": px, "qty": q, "spent": spent}
        elif pending == "sell" and qty > 0:
            close_trade(i, o * (1 - slip), "signal")
        pending = None

        if qty > 0:
            assert cur is not None
            minutes = (ts[i] - cur["entry_ts"]).total_seconds() / 60
            thr = roi_threshold(roi, minutes)
            target = cur["entry_px"] * (1 + fee) * (1 + thr) / (1 - fee)
            stop_px = cur["entry_px"] * (1 + stop)
            hit_stop, hit_target = low[i] <= stop_px, high[i] >= target
            if hit_stop and hit_target:
                ambiguous += 1
            if hit_stop and (stop_first or not hit_target):
                close_trade(i, min(o, stop_px) * (1 - slip), "stop")
            elif hit_target:
                close_trade(i, max(o, target), "roi")

        if qty == 0.0:
            if entry[i] and cur is None:
                pending = "buy"
        elif exit_[i]:
            assert cur is not None
            profit = qty * close[i] * (1 - fee) / cur["spent"] - 1
            if profit > 0 or not exit_profit_only:
                pending = "sell"

        if qty > 0:
            bars_in += 1
        eq_ts.append(ts[i])
        equity.append(cash + qty * close[i])

    return {"trades": trades, "open_trade": cur, "eq_ts": eq_ts, "equity": equity, "cash": cash, "qty": qty,
            "bars": bars, "bars_in": bars_in, "ambiguous_bars": ambiguous, "notional": notional,
            "cost_paid": 0.0, "liquidation_cost": 0.0}
