"""Read the recorder's jsonl.gz files, keeping whatever survived a hard stop.

A recorder that is killed leaves a gzip member without its trailer. Files
written before the recorder gave each run its own file can also hold a new
member appended after such a broken one, which ordinary gzip readers reject
from that point on. This reader splits on member headers and decodes each
member as far as it goes. Only whole lines are returned.
"""
from __future__ import annotations

import json
import re
import zlib
from pathlib import Path
from typing import Iterator

_MEMBER = re.compile(rb"\x1f\x8b\x08[\x00\x08]")


def _inflate(chunk: bytes) -> tuple[bytes, int | None]:
    """Decode one gzip member from the start of chunk.

    Returns (data, used): `used` is the member's length in bytes when it ends properly, else None.
    """
    d = zlib.decompressobj(wbits=31)
    out = []
    try:
        for i in range(0, len(chunk), 1 << 16):
            out.append(d.decompress(chunk[i : i + (1 << 16)]))
            if d.eof:
                return b"".join(out), len(chunk) - len(d.unused_data) - max(0, len(chunk) - i - (1 << 16))
    except zlib.error:
        pass
    return b"".join(out), None


def _starts_member(raw: bytes, pos: int) -> bool:
    """True if a gzip member of JSON lines really starts at pos (the 4-byte pattern alone can occur by chance)."""
    d = zlib.decompressobj(wbits=31)
    try:
        head = d.decompress(raw[pos : pos + (1 << 16)], 64)
    except zlib.error:
        return False
    return head[:1] in (b"{", b"") and (bool(head) or d.eof)


def read_lines(path: Path) -> tuple[list[bytes], int]:
    """All whole lines in the file, and the number of members that ended early.

    A member that was cut short is decoded only up to the next real member header. Bytes
    past that point are never fed to the same decoder: zlib can turn them into plausible
    looking output before it notices the stream is broken.
    """
    raw = Path(path).read_bytes()
    lines: list[bytes] = []
    damaged = 0
    pos = 0
    while pos < len(raw):
        data, used = _inflate(raw[pos:])
        if used is not None:
            pos += used
        else:
            damaged += 1
            nxt = next((m.start() for m in _MEMBER.finditer(raw, pos + 1) if _starts_member(raw, m.start())), len(raw))
            data = _inflate(raw[pos:nxt])[0]
            data = data[: data.rfind(b"\n") + 1]  # drop a half-written last line
            pos = nxt
        lines.extend(x for x in data.split(b"\n") if x)
    return lines, damaged


def _key(p: Path) -> tuple:
    parts = p.name.split(".")  # "14.jsonl.gz" or "14.2.jsonl.gz"
    return (p.parent.name, int(parts[0]), int(parts[1]) if parts[1].isdigit() else 0)


def files(root: Path, kind: str) -> list[Path]:
    return sorted((Path(root) / kind).glob("*/*.jsonl.gz"), key=_key)


def iter_messages(root: Path, kind: str) -> Iterator[dict]:
    """Every recorded message of `kind`, in file order. Unparseable lines are skipped."""
    for f in files(root, kind):
        for line in read_lines(f)[0]:
            try:
                yield json.loads(line)
            except ValueError:
                continue
