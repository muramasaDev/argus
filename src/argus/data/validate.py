"""Candle integrity checks. Reports problems; never repairs or fills data."""
from __future__ import annotations

from datetime import timedelta, timezone

EPOCH_ALIGN = timezone.utc


def validate_candles(rows: list[dict], unit: int, max_listed: int = 20) -> dict:
    """Check rows (any order) against the candle contract.

    errors: conditions that make the file unusable until fixed.
    gaps: missing bars inside the covered range. On Upbit a missing bar means
    no trade happened (or an outage); it is reported, not treated as an error.
    """
    step = timedelta(minutes=unit)
    errors: list[str] = []

    def err(msg: str) -> None:
        if len(errors) < max_listed:
            errors.append(msg)

    seen = set()
    n_dup = n_misaligned = n_ohlc = n_negative = n_unit = 0
    for r in rows:
        ts = r["ts"]
        if ts in seen:
            n_dup += 1
            err(f"duplicate ts {ts.isoformat()}")
        seen.add(ts)
        if ts.tzinfo is None or (ts.minute * 60 + ts.hour * 3600) % (unit * 60) or ts.second or ts.microsecond:
            n_misaligned += 1
            err(f"ts not on a {unit}m UTC boundary: {ts.isoformat()}")
        if r["unit"] != unit:
            n_unit += 1
            err(f"unit {r['unit']} != {unit} at {ts.isoformat()}")
        if not (r["low"] <= min(r["open"], r["close"]) and max(r["open"], r["close"]) <= r["high"] and r["low"] > 0):
            n_ohlc += 1
            err(f"inconsistent OHLC at {ts.isoformat()}")
        if r["volume"] < 0 or r["value"] < 0:
            n_negative += 1
            err(f"negative volume or value at {ts.isoformat()}")

    ordered = sorted(seen)
    gaps = []
    missing = 0
    for a, b in zip(ordered, ordered[1:]):
        n = int((b - a) / step) - 1
        if n > 0:
            missing += n
            gaps.append({"after": a.isoformat(), "before": b.isoformat(), "missing_bars": n})
    gaps.sort(key=lambda g: -g["missing_bars"])
    expected = int((ordered[-1] - ordered[0]) / step) + 1 if ordered else 0
    return {
        "rows": len(rows),
        "first_ts": ordered[0].isoformat() if ordered else None,
        "last_ts": ordered[-1].isoformat() if ordered else None,
        "expected_bars": expected,
        "missing_bars": missing,
        "missing_ratio": round(missing / expected, 6) if expected else 0.0,
        "gap_count": len(gaps),
        "largest_gaps": gaps[:max_listed],
        "zero_volume_bars": sum(1 for r in rows if r["volume"] == 0),
        "counts": {
            "duplicate": n_dup,
            "misaligned": n_misaligned,
            "wrong_unit": n_unit,
            "bad_ohlc": n_ohlc,
            "negative": n_negative,
        },
        "errors": errors,
        "ok": not (n_dup or n_misaligned or n_unit or n_ohlc or n_negative),
    }
