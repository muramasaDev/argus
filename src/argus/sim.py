"""Long-only, single-position bar simulator. Research only: it never talks to an exchange.

Timing: a signal is read at the close of bar i and filled at the open of the
next existing bar. Missing bars (None) are skipped, so nothing fills while the
exchange has no data.
"""
from __future__ import annotations

import math
from datetime import datetime


def floor8(x: float) -> float:
    return math.floor(x * 1e8) / 1e8


def simulate(
    ts: list[datetime],
    open_: list,
    close: list,
    entry: list[bool],
    exit_: list[bool],
    lo: int,
    hi: int,
    cash0: float,
    fee: float,
    slip: float,
    min_order: float = 5000.0,
) -> dict:
    """Run bars lo..hi-1, starting flat with cash0.

    fee: fraction of traded value, charged on both sides.
    slip: adverse price adjustment; buys fill at open*(1+slip), sells at open*(1-slip).
    A buy spends as much cash as possible, fee included; quantity is cut to 8 decimals.
    """
    cash, qty = cash0, 0.0
    pending = None
    signal_ts = None
    cur: dict | None = None
    trades: list[dict] = []
    eq_ts: list[datetime] = []
    equity: list[float] = []
    cost_paid = notional = 0.0
    bars = bars_in = 0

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
                cost_paid += q * px * fee + q * o * slip
                notional += q * px
                cur = {"signal_ts": signal_ts, "entry_ts": ts[i], "entry_px": px, "qty": q, "spent": spent}
        elif pending == "sell":
            px = o * (1 - slip)
            got = qty * px * (1 - fee)
            cash += got
            cost_paid += qty * px * fee + qty * o * slip
            notional += qty * px
            assert cur is not None  # a sell is only ever pending while a trade is open
            cur.update(exit_ts=ts[i], exit_px=px, got=got, ret=got / cur["spent"] - 1)
            trades.append(cur)
            cur, qty = None, 0.0
        pending = None

        if qty == 0.0:
            if entry[i]:
                pending, signal_ts = "buy", ts[i]
        elif exit_[i]:
            pending = "sell"

        if qty > 0:
            bars_in += 1
        eq_ts.append(ts[i])
        equity.append(cash + qty * close[i])

    return {
        "trades": trades,
        "open_trade": cur,
        "eq_ts": eq_ts,
        "equity": equity,
        "cash": cash,
        "qty": qty,
        "cost_paid": cost_paid,
        "notional": notional,
        "bars": bars,
        "bars_in": bars_in,
        # What closing the open position at the last close would cost. Not deducted from equity.
        "liquidation_cost": qty * close_last(close, lo, hi) * (fee + slip) if qty > 0 else 0.0,
    }


def close_last(close: list, lo: int, hi: int) -> float:
    for i in range(hi - 1, lo - 1, -1):
        if close[i] is not None:
            return close[i]
    return 0.0


def metrics(res: dict, cash0: float) -> dict:
    eq, ts = res["equity"], res["eq_ts"]
    if not eq:
        return {"bars": 0}
    final = eq[-1]
    # Max drawdown and the longest time spent below a previous peak.
    peak, peak_t = cash0, ts[0]
    mdd, longest, unrecovered = 0.0, 0.0, False
    for t, v in zip(ts, eq):
        if v >= peak:
            peak, peak_t = v, t
        else:
            mdd = max(mdd, 1 - v / peak)
            longest = max(longest, (t - peak_t).total_seconds() / 86400)
    unrecovered = eq[-1] < peak
    tr = res["trades"]
    rets = [t["ret"] for t in tr]
    hold = [(t["exit_ts"] - t["entry_ts"]).total_seconds() / 3600 for t in tr]
    years = (ts[-1] - ts[0]).total_seconds() / (365 * 86400) or 1.0
    return {
        "bars": res["bars"],
        "final_equity": final,
        "net_return": final / cash0 - 1,
        "max_drawdown": mdd,
        "longest_underwater_days": longest,
        "underwater_at_end": unrecovered,
        "trades": len(tr),
        "open_at_end": res["open_trade"] is not None,
        "win_rate": sum(1 for r in rets if r > 0) / len(rets) if rets else None,
        "avg_trade_return": sum(rets) / len(rets) if rets else None,
        "avg_hold_hours": sum(hold) / len(hold) if hold else None,
        "exposure": res["bars_in"] / res["bars"],
        "turnover_per_year": res["notional"] / (sum(eq) / len(eq)) / years,
        "cost_paid": res["cost_paid"],
        "liquidation_cost": res["liquidation_cost"],
    }
