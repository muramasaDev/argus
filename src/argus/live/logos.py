"""Coin logos for the terminal, kept on this machine.

A logo is asked for once from the exchange's public image host and then served from disk. The files stay
under the data folder, outside the repository: they are the projects' own marks.
"""
from __future__ import annotations

import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

SYMBOL = re.compile(r"^[A-Z0-9]{1,15}$")
SOURCE = "https://static.upbit.com/logos/{}.png"
PNG = b"\x89PNG\r\n\x1a\n"
MAX_BYTES = 2_097_152      # the largest file on the host is about 1.6 MB
RETRY_S = 86_400.0          # a symbol the host does not have is asked for again after a day


def _fetch(symbol: str) -> bytes | None:
    """The image bytes, or None when the host has no such file. Other failures raise."""
    req = urllib.request.Request(SOURCE.format(symbol), headers={"User-Agent": "argus"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        if e.code in (403, 404):
            return None
        raise


class Logos:
    def __init__(self, root: Path | None, fetch=_fetch, clock=time.time):
        self.root = Path(root) if root else None
        self._fetch, self._clock = fetch, clock

    def path(self, symbol: str) -> Path:
        if self.root is None or not SYMBOL.fullmatch(symbol):
            raise ValueError("symbol must be capital letters and digits")
        return self.root / f"{symbol}.png"

    def get(self, symbol: str) -> bytes | None:
        """PNG bytes from disk, fetched once when absent. None when there is no usable image."""
        if self.root is None or not SYMBOL.fullmatch(symbol):
            return None
        p = self.path(symbol)
        if p.exists():
            return p.read_bytes()
        miss = p.with_suffix(".missing")
        if miss.exists() and self._clock() - miss.stat().st_mtime < RETRY_S:
            return None
        body = self._fetch(symbol)
        self.root.mkdir(parents=True, exist_ok=True)
        if body is None or not body.startswith(PNG) or len(body) > MAX_BYTES:
            miss.write_text("no image", encoding="utf-8")
            os.utime(miss, (self._clock(), self._clock()))
            return None
        tmp = p.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_bytes(body)
        tmp.replace(p)
        return body

    def fetch_all(self, symbols: list[str], pause_s: float = 0.1, log=lambda *_: None) -> dict:
        """Ask for every symbol that is not on disk yet. Returns how many are there, absent, or failed."""
        have = absent = failed = 0
        for s in symbols:
            cached = self.root is not None and SYMBOL.fullmatch(s) and self.path(s).exists()
            try:
                got = self.get(s)
            except Exception as e:      # one unreachable file must not stop the rest
                failed += 1
                log(f"failed {s}: {type(e).__name__}")
                continue
            have, absent = have + (got is not None), absent + (got is None)
            if not cached:
                time.sleep(pause_s)
        return {"on_disk": have, "absent": absent, "failed": failed}
