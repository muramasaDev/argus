"""Performance figures for a list of closed trades, as shown in the terminal's review screen.

Everything is computed from realised trades after fees. Nothing is annualised and no ratio is
reported when its denominator is empty: a figure that cannot be computed is None, not zero.
"""
from __future__ import annotations


def trade_stats(closed: list[dict], seed: float) -> dict:
    """closed: rows with pnl (KRW, after fees), ret, fees, entry_ts, exit_ts; in order of exit."""
    n = len(closed)
    wins = [t["pnl"] for t in closed if t["pnl"] > 0]
    losses = [t["pnl"] for t in closed if t["pnl"] < 0]
    equity = peak = seed
    max_dd = max_dd_pct = 0.0
    for t in closed:
        equity += t["pnl"]
        peak = max(peak, equity)
        if peak - equity > max_dd:
            max_dd, max_dd_pct = peak - equity, (peak - equity) / peak if peak > 0 else 0.0
    gross_profit, gross_loss = sum(wins), -sum(losses)
    return {
        "trades": n,
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": len(wins) / n if n else None,
        "total_pnl": sum(t["pnl"] for t in closed),
        "total_ret": sum(t["pnl"] for t in closed) / seed if seed > 0 else None,
        "fees": sum(t.get("fees", 0.0) for t in closed),
        "gross_profit": gross_profit,
        "gross_loss": gross_loss,
        "profit_factor": gross_profit / gross_loss if gross_loss > 0 else None,
        "avg_ret": sum(t["ret"] for t in closed) / n if n else None,
        "avg_hold_s": sum(t["exit_ts"] - t["entry_ts"] for t in closed) / n / 1000 if n else None,
        "max_drawdown": max_dd,
        "max_drawdown_pct": max_dd_pct,
        "first_ts": closed[0]["entry_ts"] if n else None,
        "last_ts": closed[-1]["exit_ts"] if n else None,
    }
