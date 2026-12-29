"""Parquet storage for candles, with a manifest that records the file hash."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

SCHEMA = pa.schema(
    [
        ("market", pa.string()),
        ("unit", pa.int32()),
        ("ts", pa.timestamp("ms", tz="UTC")),
        ("open", pa.float64()),
        ("high", pa.float64()),
        ("low", pa.float64()),
        ("close", pa.float64()),
        ("volume", pa.float64()),
        ("value", pa.float64()),
        ("last_trade_ts", pa.timestamp("ms", tz="UTC")),
    ]
)


def candle_path(root: Path, exchange: str, market: str, unit: int) -> Path:
    return Path(root) / "raw" / exchange / "candles" / market / f"{unit}m.parquet"


def read_candles(path: Path) -> list[dict]:
    return pq.read_table(path).to_pylist() if Path(path).exists() else []


def merge(old: list[dict], new: list[dict]) -> list[dict]:
    """Union by ts; a newly fetched row replaces a stored one. Sorted oldest first."""
    by_ts = {r["ts"]: r for r in old}
    by_ts.update({r["ts"]: r for r in new})
    return [by_ts[k] for k in sorted(by_ts)]


def write_candles(path: Path, rows: list[dict]) -> dict:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(rows, schema=SCHEMA), path, compression="zstd")
    manifest = {
        "file": path.name,
        "rows": len(rows),
        "first_ts": rows[0]["ts"].isoformat() if rows else None,
        "last_ts": rows[-1]["ts"].isoformat() if rows else None,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "written_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    path.with_suffix(".manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest
