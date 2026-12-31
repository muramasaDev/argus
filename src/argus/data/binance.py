"""Binance public data files (data.binance.vision): spot 1-second klines, one zip per symbol and day, no key.

Only what EXP-014 registered is fetched (docs/research/EXPERIMENTS.md section 24). 2026 is refused.
A day without a file is recorded as missing; a second without trades has no bar and stays empty.
"""
from __future__ import annotations

import io
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

BASE = "https://data.binance.vision/data/spot/daily/klines"
DAY_S = 86_400


def path(root: Path, symbol: str, day: str) -> Path:
    return Path(root) / "external" / "binance" / "klines_1s" / symbol / f"{symbol}-1s-{day}.zip"


def fetch(root: Path, symbols: list[str], days: list[str], pause_s: float = 0.2, log=print) -> dict:
    got = had = missing = 0
    for day in days:
        if day >= "2026":
            raise ValueError("2026 is the untouched final segment; it is not fetched")
        for sym in symbols:
            p = path(root, sym, day)
            if p.exists() or p.with_suffix(".missing").exists():
                had += 1
                continue
            p.parent.mkdir(parents=True, exist_ok=True)
            try:
                with _open(f"{BASE}/{sym}/1s/{p.name}", timeout=60) as r:
                    body = r.read()
                p.write_bytes(body)
                got += 1
            except urllib.error.HTTPError as e:
                if e.code != 404:
                    raise
                p.with_suffix(".missing").write_text("404", encoding="utf-8")
                missing += 1
                log(f"missing {sym} {day}")
            time.sleep(pause_s)
    return {"downloaded": got, "already_there": had, "missing": missing}


def closes(root: Path, symbol: str, day: str) -> np.ndarray | None:
    """Close of each 1-second bar of the UTC day, indexed by the second the bar starts; NaN where there is no bar."""
    p = path(root, symbol, day)
    if not p.exists():
        return None
    day0 = int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp())
    out = np.full(DAY_S, np.nan)
    with zipfile.ZipFile(io.BytesIO(p.read_bytes())) as z:
        text = z.read(z.namelist()[0]).decode("ascii", "replace")
    for line in text.splitlines():
        f = line.split(",")
        if len(f) < 5 or not f[0].isdigit():
            continue                                  # a header line in some files
        t = int(f[0])
        sec = t // 1_000_000 if t > 10**14 else t // 1000   # microseconds from 2025, milliseconds before
        i = sec - day0
        if 0 <= i < DAY_S:
            out[i] = float(f[4])
    return out


# ---- perpetual funding history (monthly files), registered for EXP-017 ----

def _open(url: str, timeout: float = 60, tries: int = 5):
    """urlopen that waits and tries again when the connection drops. A 404 or another HTTP status is not retried."""
    for attempt in range(tries):
        try:
            return urllib.request.urlopen(urllib.parse.quote(url, safe=":/?&=%"), timeout=timeout)   # a few symbols are not ASCII
        except urllib.error.HTTPError:
            raise
        except (urllib.error.URLError, ConnectionError, TimeoutError):
            if attempt == tries - 1:
                raise
            time.sleep(2.0 * (attempt + 1))


FUNDING_BASE = "https://data.binance.vision/data/futures/um/monthly/fundingRate"


def funding_path(root: Path, symbol: str, month: str) -> Path:
    return Path(root) / "external" / "binance" / "funding" / symbol / f"{symbol}-fundingRate-{month}.zip"


def fetch_funding(root: Path, symbols: list[str], months: list[str], pause_s: float = 0.2, log=print) -> dict:
    """Download monthly funding files (month as YYYY-MM). A month the site does not have is marked and not asked again."""
    got = had = missing = 0
    for month in months:
        if month[:4] == "2026":
            raise ValueError("2026 is the untouched final segment; it is not fetched")
        for sym in symbols:
            p = funding_path(root, sym, month)
            if p.exists() or p.with_suffix(".missing").exists():
                had += 1
                continue
            p.parent.mkdir(parents=True, exist_ok=True)
            try:
                with _open(f"{FUNDING_BASE}/{sym}/{p.name}", timeout=60) as r:
                    body = r.read()
                p.write_bytes(body)
                got += 1
            except urllib.error.HTTPError as e:
                if e.code != 404:
                    raise
                p.with_suffix(".missing").write_text("404", encoding="utf-8")
                missing += 1
                log(f"missing {sym} {month}")
            time.sleep(pause_s)
    return {"downloaded": got, "already_there": had, "missing": missing}


def parse_funding(text: str) -> list[tuple[int, float]]:
    """(settlement time in ms, rate) from one monthly file. Columns: calc_time, funding_interval_hours, last_funding_rate.

    A header line, if present, is skipped. Rows are returned in file order.
    """
    out = []
    for line in text.splitlines():
        cells = line.strip().split(",")
        if len(cells) < 3 or not cells[0].strip().isdigit():
            continue
        out.append((int(cells[0]), float(cells[-1])))
    return out


def funding(root: Path, symbol: str, months: list[str]) -> list[tuple[int, float]]:
    """All settlements of the given months that are on disk, sorted by time."""
    out = []
    for month in months:
        p = funding_path(root, symbol, month)
        if not p.exists():
            continue
        with zipfile.ZipFile(io.BytesIO(p.read_bytes())) as z:
            out += parse_funding(z.read(z.namelist()[0]).decode("ascii", "replace"))
    return sorted(out)


DAILY_BASE = "https://data.binance.vision/data/spot/monthly/klines"


def daily_path(root: Path, symbol: str, month: str) -> Path:
    return Path(root) / "external" / "binance" / "klines_1d" / symbol / f"{symbol}-1d-{month}.zip"


def fetch_daily(root: Path, symbols: list[str], months: list[str], pause_s: float = 0.2, log=print) -> dict:
    """Download monthly files of spot daily klines (month as YYYY-MM). A month the site does not have is marked and not asked again."""
    got = had = missing = 0
    for month in months:
        if month[:4] == "2026":
            raise ValueError("2026 is the untouched final segment; it is not fetched")
        for sym in symbols:
            p = daily_path(root, sym, month)
            if p.exists() or p.with_suffix(".missing").exists():
                had += 1
                continue
            p.parent.mkdir(parents=True, exist_ok=True)
            try:
                with _open(f"{DAILY_BASE}/{sym}/1d/{p.name}", timeout=60) as r:
                    body = r.read()
                p.write_bytes(body)
                got += 1
            except urllib.error.HTTPError as e:
                if e.code != 404:
                    raise
                p.with_suffix(".missing").write_text("404", encoding="utf-8")
                missing += 1
                log(f"missing {sym} {month}")
            time.sleep(pause_s)
    return {"downloaded": got, "already_there": had, "missing": missing}


def parse_daily(text: str) -> list[tuple[str, float]]:
    """(UTC day as YYYY-MM-DD, open) from one monthly file. Columns: open_time, open, high, low, close, ...

    The open time is in milliseconds in older files and in microseconds from 2025; both are read. A header line is skipped.
    """
    out = []
    for line in text.splitlines():
        cells = line.strip().split(",")
        if len(cells) < 5 or not cells[0].strip().isdigit():
            continue
        t = int(cells[0])
        if t > 10**14:          # microseconds
            t //= 1000
        out.append((datetime.fromtimestamp(t / 1000, timezone.utc).strftime("%Y-%m-%d"), float(cells[1])))
    return out


def daily_opens(root: Path, symbol: str, months: list[str]) -> dict[str, float]:
    """Open by UTC day for the given months that are on disk. Days from 2026 on are dropped."""
    out: dict[str, float] = {}
    for month in months:
        p = daily_path(root, symbol, month)
        if not p.exists():
            continue
        with zipfile.ZipFile(io.BytesIO(p.read_bytes())) as z:
            for day, open_ in parse_daily(z.read(z.namelist()[0]).decode("ascii", "replace")):
                if day < "2026":
                    out[day] = open_
    return out


# ---- USD-M perpetual futures: daily bars, delisted symbols included ----

UM_BASE = "https://data.binance.vision/data/futures/um/monthly/klines"
UM_LIST = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
UM_PREFIX = "data/futures/um/monthly/klines/"


def _listing(prefix: str, pattern: str, pause_s: float = 0.05) -> list[str]:
    """Every match of `pattern` in the bucket listing under a prefix, following the pages."""
    out, marker = [], ""
    while True:
        url = f"{UM_LIST}?delimiter=/&prefix={prefix}" + (f"&marker={marker}" if marker else "")
        with _open(url, timeout=60) as r:
            text = r.read().decode("utf-8", "replace")
        out += re.findall(pattern, text)
        nxt = re.search(r"<NextMarker>([^<]+)</NextMarker>", text)
        if "<IsTruncated>true</IsTruncated>" not in text or not nxt:
            return out
        marker = nxt.group(1)
        time.sleep(pause_s)


def um_symbols() -> list[str]:
    """Every symbol that has monthly futures bars on the site, delisted ones too."""
    return sorted(set(_listing(UM_PREFIX, r"<Prefix>" + UM_PREFIX + r"([^/<]+)/</Prefix>")))


def um_months(symbol: str, with_2026: bool = False) -> list[str]:
    """Months (YYYY-MM) that have a daily-bar file for the symbol, from the file names alone. 2026 is left out unless asked for.

    `with_2026` is for finding a symbol's first month only (EXP-025): the names are read, the 2026 files are never fetched.
    """
    found = _listing(f"{UM_PREFIX}{symbol}/1d/", rf"{re.escape(symbol)}-1d-(\d{{4}}-\d{{2}})\.zip</Key>")
    return sorted(m for m in set(found) if with_2026 or m[:4] != "2026")


SPOT_PREFIX = "data/spot/monthly/klines/"


def spot_symbols() -> list[str]:
    """Every symbol that has monthly spot bars on the site, delisted ones too."""
    return sorted(set(_listing(SPOT_PREFIX, r"<Prefix>" + SPOT_PREFIX + r"([^/<]+)/</Prefix>")))


def spot_months(symbol: str) -> list[str]:
    """Months (YYYY-MM) that have a spot daily-bar file for the symbol, from the file names alone. 2026 is left out."""
    found = _listing(f"{SPOT_PREFIX}{symbol}/1d/", rf"{re.escape(symbol)}-1d-(\d{{4}}-\d{{2}})\.zip</Key>")
    return sorted(m for m in set(found) if m[:4] != "2026")


def um_daily_path(root: Path, symbol: str, month: str) -> Path:
    return Path(root) / "external" / "binance" / "um_daily" / symbol / f"{symbol}-1d-{month}.zip"


MARK_BASE = "https://data.binance.vision/data/futures/um/monthly/markPriceKlines"


def mark_daily_path(root: Path, symbol: str, month: str) -> Path:
    return Path(root) / "raw" / "binance_um_mark" / symbol / f"{symbol}-1d-{month}.zip"


def fetch_um_daily(root: Path, symbol: str, months: list[str], pause_s: float = 0.05, base: str = UM_BASE, where=None) -> dict:
    """Download monthly daily-bar files of one futures symbol. A month the site does not have is marked and not asked again.

    The mark-price bars have the same shape: base=MARK_BASE, where=mark_daily_path.
    """
    got = had = missing = 0
    for month in months:
        if month[:4] == "2026":
            raise ValueError("2026 is the untouched final segment; it is not fetched")
        p = (where or um_daily_path)(root, symbol, month)
        if p.exists() or p.with_suffix(".missing").exists():
            had += 1
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        try:
            with _open(f"{base}/{symbol}/1d/{p.name}", timeout=60) as r:
                p.write_bytes(r.read())
            got += 1
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            p.with_suffix(".missing").write_text("404", encoding="utf-8")
            missing += 1
        time.sleep(pause_s)
    return {"downloaded": got, "already_there": had, "missing": missing}


def parse_ohlc(text: str) -> list[tuple[str, float, float, float, float]]:
    """(UTC day, open, high, low, close) from one monthly file of daily bars. Milliseconds or microseconds; a header is skipped."""
    out = []
    for line in text.splitlines():
        cells = line.strip().split(",")
        if len(cells) < 5 or not cells[0].strip().isdigit():
            continue
        t = int(cells[0])
        if t > 10**14:
            t //= 1000
        out.append((datetime.fromtimestamp(t / 1000, timezone.utc).strftime("%Y-%m-%d"), *(float(c) for c in cells[1:5])))
    return out


def um_daily(root: Path, symbol: str, months: list[str]) -> dict[str, tuple[float, float, float, float]]:
    """(open, high, low, close) by UTC day from the files on disk. Days of 2026 are dropped."""
    out: dict[str, tuple] = {}
    for month in months:
        p = um_daily_path(root, symbol, month)
        if not p.exists():
            continue
        with zipfile.ZipFile(io.BytesIO(p.read_bytes())) as z:
            for day, *ohlc in parse_ohlc(z.read(z.namelist()[0]).decode("ascii", "replace")):
                if day[:4] != "2026":
                    out[day] = tuple(ohlc)
    return out


METRICS_BASE = "https://data.binance.vision/data/futures/um/daily/metrics"
METRICS_FROM = "2027-01-01"     # EXP-031 is a forward test: nothing before this day is fetched


def metrics_path(root: Path, symbol: str, day: str) -> Path:
    return Path(root) / "external" / "binance" / "um_metrics" / symbol / f"{symbol}-metrics-{day}.zip"


def fetch_metrics(root: Path, symbol: str, days: list[str], pause_s: float = 0.02) -> dict:
    """Download the daily metrics files of one futures symbol. A day the site does not have is marked and not asked again."""
    got = had = missing = 0
    for day in days:
        if day < METRICS_FROM:
            raise ValueError("EXP-031 reads 2027 onward; earlier metrics files are not fetched")
        p = metrics_path(root, symbol, day)
        if p.exists() or p.with_suffix(".missing").exists():
            had += 1
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        try:
            with _open(f"{METRICS_BASE}/{symbol}/{p.name}", timeout=60) as r:
                p.write_bytes(r.read())
            got += 1
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            p.with_suffix(".missing").write_text("404", encoding="utf-8")
            missing += 1
        time.sleep(pause_s)
    return {"downloaded": got, "already_there": had, "missing": missing}


def parse_metrics(text: str, column: str) -> list[tuple[str, float]]:
    """(create_time, value) of one named column, sorted by time. The rows of a file are not in time order.

    The column is found by its name in the header line, so a file without that name raises instead of reading another
    column. A row whose cell is empty or not a number is left out.
    """
    lines = text.splitlines()
    head = [c.strip() for c in lines[0].split(",")] if lines else []
    if "create_time" not in head or column not in head:
        raise ValueError(f"metrics file has no {column!r} column: {head}")
    t, k = head.index("create_time"), head.index(column)
    out = []
    for line in lines[1:]:
        cells = line.split(",")
        if len(cells) <= max(t, k):
            continue
        try:
            out.append((cells[t].strip(), float(cells[k])))
        except ValueError:
            continue
    return sorted(out)


def metrics(root: Path, symbol: str, day: str, column: str) -> list[tuple[str, float]]:
    """One day's values of a column from the file on disk; empty when the file is not there."""
    p = metrics_path(root, symbol, day)
    if not p.exists():
        return []
    with zipfile.ZipFile(io.BytesIO(p.read_bytes())) as z:
        return parse_metrics(z.read(z.namelist()[0]).decode("ascii", "replace"), column)

