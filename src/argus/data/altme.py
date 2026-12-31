"""The Crypto Fear and Greed Index of alternative.me, for EXP-032 (docs/research/EXPERIMENTS.md section 45).

The service returns its whole history in one answer, 2026 included. Rows from 2026-01-01 on are dropped before
anything is written or returned: 2026 is the untouched final segment.
"""
from __future__ import annotations

import json
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

URL = "https://api.alternative.me/fng/?limit=0&format=json"
CUTOFF = "2026-01-01"


def path(root: Path) -> Path:
    return Path(root) / "raw" / "alternativeme" / "fng.json"


def parse(payload: dict) -> list[dict]:
    """Rows of the answer as {date, value, label}, oldest first, one per UTC day, nothing from 2026 on."""
    rows = {}
    for r in payload["data"]:
        day = datetime.fromtimestamp(int(r["timestamp"]), timezone.utc).strftime("%Y-%m-%d")
        if day < CUTOFF:
            rows[day] = {"date": day, "value": int(r["value"]), "label": r["value_classification"]}
    return [rows[d] for d in sorted(rows)]


def fetch(root: Path, timeout: float = 60) -> dict:
    req = urllib.request.Request(URL, headers={"User-Agent": "argus-research"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        rows = parse(json.loads(resp.read()))
    p = path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    return {"rows": len(rows), "first": rows[0]["date"], "last": rows[-1]["date"]}


def load(root: Path) -> list[dict]:
    """Rows on disk, with the 2026 cut applied again in case the file came from elsewhere."""
    return [r for r in json.loads(path(root).read_bytes()) if r["date"] < CUTOFF]
