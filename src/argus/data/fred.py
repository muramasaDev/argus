"""FRED daily series as CSV, no key (fred.stlouisfed.org/graph/fredgraph.csv).

Used for the won/dollar rate DEXKOUS in EXP-019. The request carries an end date and 2026 is refused,
so the untouched final segment is never downloaded.
"""
from __future__ import annotations

import urllib.request
from pathlib import Path
from urllib.parse import urlencode

BASE = "https://fred.stlouisfed.org/graph/fredgraph.csv"


def path(root: Path, series: str) -> Path:
    return Path(root) / "external" / "fred" / f"{series}.csv"


def fetch(root: Path, series: str, start: str, end: str) -> Path:
    """Download one series between two dates (YYYY-MM-DD) and keep the file. An existing file is not downloaded again."""
    if end >= "2026":
        raise ValueError("2026 is the untouched final segment; it is not fetched")
    p = path(root, series)
    if p.exists():
        return p
    url = f"{BASE}?{urlencode({'id': series, 'cosd': start, 'coed': end})}"
    with urllib.request.urlopen(urllib.request.Request(url, headers={"user-agent": "argus-research"}), timeout=60) as r:
        body = r.read()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(body)
    return p


def parse(text: str) -> list[tuple[str, float]]:
    """(date, value) rows sorted by date. A day without a value (a holiday, written as '.' or left empty) is skipped; 2026 is dropped."""
    out = []
    for line in text.splitlines()[1:]:
        cells = line.strip().split(",")
        if len(cells) < 2 or cells[0] >= "2026":
            continue
        try:
            out.append((cells[0], float(cells[1])))
        except ValueError:
            continue
    return sorted(out)


def series(root: Path, name: str) -> list[tuple[str, float]]:
    return parse(path(root, name).read_text(encoding="ascii", errors="replace"))
