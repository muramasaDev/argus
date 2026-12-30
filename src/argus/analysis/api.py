"""Candle dicts in, JSON-serialisable dicts out, and the aiohttp handlers around them.

Candle shape, as live.engine.Market.candles holds it and sends it to the browser:
    {"time": epoch seconds of the bar's open (UTC), "open", "high", "low", "close", "volume"}
oldest first. The engine keeps 1-minute bars only (at most 600 per market, and a minute without a
trade has no bar), so higher timeframes are derived here with resample().

Nothing here registers itself. routes() returns (method, path, handler) for the app to add.
"""
from __future__ import annotations

import copy
import json
import math
from typing import Callable

import numpy as np
from aiohttp import web

from argus.analysis import indicators, patterns
from argus.analysis.indicators import BadInput

FIELDS = ("time", "open", "high", "low", "close", "volume")
GetCandles = Callable[[web.Request, str], "list[dict] | None"]

# confirmed_at -> confirmed_time and so on: bar indices in pattern dicts become bar open times.
_INDEX_KEYS = {"index": "time", "confirmed_at": "confirmed_time", "breakout_at": "breakout_time",
               "invalidated_at": "invalidated_time", "start": "start_time", "end": "end_time",
               "first_touch": "first_touch_time", "last_touch": "last_touch_time"}


def to_arrays(candles: list[dict]) -> dict[str, np.ndarray]:
    """Validate candles and return one array per field (time as int64, the rest float)."""
    if not isinstance(candles, list):
        raise BadInput("캔들은 목록이어야 합니다")
    try:
        rows = np.array([[c[k] for k in FIELDS] for c in candles], dtype=float).reshape(len(candles), len(FIELDS))
    except (KeyError, TypeError, ValueError):
        raise BadInput("캔들 형식이 올바르지 않습니다 (필요한 필드: time, open, high, low, close, volume)") from None
    if not np.isfinite(rows).all():
        raise BadInput("캔들에 숫자가 아닌 값이 있습니다")
    if (np.diff(rows[:, 0]) <= 0).any():
        raise BadInput("캔들 시간이 오름차순이 아닙니다")
    if (rows[:, 2] < rows[:, 3]).any():
        raise BadInput("고가가 저가보다 낮은 캔들이 있습니다")
    out = {k: rows[:, i] for i, k in enumerate(FIELDS)}
    out["time"] = out["time"].astype(np.int64)
    return out


def resample(candles: list[dict], minutes: int, include_partial: bool = False, now: int | None = None) -> list[dict]:
    """Aggregate candles into `minutes`-minute bars on boundaries aligned to the UTC epoch.

    minutes must divide 1440, so that bars also align to the UTC day. A source minute without a
    bar contributes nothing; a bucket exists if at least one of its source bars does.

    Only complete buckets are returned:
    - The first bucket is dropped unless the first candle sits exactly on its boundary, because
      history that starts mid-bucket cannot give its open.
    - The last bucket is dropped unless it is known to have ended: `now` (epoch seconds) is given and
      bucket start + minutes*60 <= now. Without `now` there is no way to tell, so it is always dropped.
      include_partial=True keeps the still-forming last bucket.
    """
    if isinstance(minutes, bool) or not isinstance(minutes, int) or not 1 <= minutes <= 1440 or 1440 % minutes:
        raise BadInput("봉 단위(분)는 1440의 약수여야 합니다 (예: 1, 3, 5, 15, 30, 60, 240, 1440)")
    step = minutes * 60
    out: list[dict] = []
    prev = None
    for c in candles:
        try:
            t = int(c["time"])
            o, h, l, cl, v = (float(c[k]) for k in FIELDS[1:])
        except (KeyError, TypeError, ValueError):
            raise BadInput("캔들 형식이 올바르지 않습니다 (필요한 필드: time, open, high, low, close, volume)") from None
        if prev is not None and t <= prev:
            raise BadInput("캔들 시간이 오름차순이 아닙니다")
        prev = t
        start = t // step * step
        if out and out[-1]["time"] == start:
            b = out[-1]
            b["high"], b["low"], b["close"] = max(b["high"], h), min(b["low"], l), cl
            b["volume"] += v
        else:
            out.append({"time": start, "open": o, "high": h, "low": l, "close": cl, "volume": v})
    if not out:
        return out
    last_start = out[-1]["time"]
    if int(candles[0]["time"]) != out[0]["time"]:
        del out[0]
    ended = now is not None and last_start + step <= now
    if out and out[-1]["time"] == last_start and not (include_partial or ended):
        del out[-1]
    return out


def catalog() -> dict:
    """Everything a UI needs to build its menus: the indicator CATALOG, pattern kinds and parameters, and the note."""
    return {
        "indicators": copy.deepcopy(indicators.CATALOG),
        "patterns": {"kinds": list(patterns.KINDS), "default_kinds": list(patterns.DEFAULT_KINDS),
                     "params": copy.deepcopy(patterns.PARAMS), "note_ko": patterns.NOTE_KO},
    }


def _points(time: np.ndarray, values: np.ndarray) -> list[list]:
    keep = np.isfinite(values)
    return [[int(t), float(v)] for t, v in zip(time[keep].tolist(), values[keep].tolist())]


def indicator_series(candles: list[dict], indicator_id: str, params: dict | None = None) -> dict:
    """One series indicator over the candles.

    Returns {"id", "params", "outputs": {name: [[time, value], ...]}, "shifts": {name: bars}}.
    Bars where a value is not defined are omitted. Values sit on the bar they were computed from;
    "shifts" lists the outputs a chart draws displaced (Ichimoku), in bars, + to the right.
    The last candle is used as given: if it is still forming, so is the last value.
    """
    p = indicators.validate_params(indicator_id, params)
    data = to_arrays(candles)
    out = indicators.compute(indicator_id, data, p)
    return {"id": indicator_id, "params": p, "outputs": {k: _points(data["time"], v) for k, v in out.items()},
            "shifts": indicators.output_shifts(indicator_id, p)}


def volume_profile(candles: list[dict], params: dict | None = None) -> dict:
    """Volume profile of the last `window` candles (0: all of them). See indicators.volume_profile."""
    p = indicators.validate_params("volume_profile", params)
    data = to_arrays(candles)
    cut = slice(-p["window"], None) if p["window"] else slice(None)
    prof = indicators.volume_profile(data["high"][cut], data["low"][cut], data["volume"][cut], p["bins"], p["value_area"])
    t = data["time"][cut]
    return {"id": "volume_profile", "params": p, "profile": prof,
            "from_time": int(t[0]) if len(t) else None, "to_time": int(t[-1]) if len(t) else None}


def _with_times(obj, time: np.ndarray):
    """Replace bar indices by bar open times throughout a pattern dict."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in _INDEX_KEYS:
                out[_INDEX_KEYS[k]] = None if v is None else int(time[v])
            else:
                out[k] = _with_times(v, time)
        return out
    if isinstance(obj, list):
        return [_with_times(v, time) for v in obj]
    if isinstance(obj, float) and not math.isfinite(obj):
        return None
    return obj


def detect_patterns(candles: list[dict], kinds: list[str] | None = None, params: dict | None = None) -> list[dict]:
    """Patterns over the candles, sorted by confirmed_time, with bar times in place of bar indices.

    kinds: any of patterns.KINDS; None means patterns.DEFAULT_KINDS. params: entries of patterns.PARAMS.
    The last candle is used as given; pass only closed candles if a forming bar must not count.
    """
    p = patterns.validate_params(params)
    if kinds is not None and (isinstance(kinds, str) or not all(isinstance(k, str) for k in kinds)):
        raise BadInput("kinds는 문자열 목록이어야 합니다")
    d = to_arrays(candles)
    found = patterns.detect(d["open"], d["high"], d["low"], d["close"], kinds, p)
    return [_with_times(x, d["time"]) for x in found]


# ---- HTTP ----

def _json(obj, status: int = 200) -> web.Response:
    return web.json_response(obj, status=status, dumps=lambda o: json.dumps(o, ensure_ascii=False, allow_nan=False))


def _engine_candles(request: web.Request, market: str) -> list[dict] | None:
    """1-minute candles of one market from the running engine, copied; None for an unknown market."""
    m = request.app["engine"].markets.get(market)
    return None if m is None else [dict(c) for c in m.candles]


def _now() -> int:
    from argus import clock

    return clock.now_ms() // 1000


def _number(name: str, text: str) -> float:
    try:
        v = float(text)
    except ValueError:
        raise BadInput(f"{name} 값은 숫자여야 합니다") from None
    return int(v) if v.is_integer() else v


def _request_candles(request: web.Request, get_candles: GetCandles, q: dict) -> list[dict]:
    """Pop market / tf / partial from the query and return that market's candles at that timeframe."""
    market = q.pop("market", "")
    if not market:
        raise BadInput("market 값이 필요합니다 (예: KRW-BTC)")
    tf = _number("tf", q.pop("tf", "1"))
    partial = q.pop("partial", "0")
    if partial not in ("0", "1"):
        raise BadInput("partial 값은 0 또는 1이어야 합니다")
    candles = get_candles(request, market)
    if candles is None:
        raise BadInput(f"알 수 없는 마켓입니다: {market}")
    return resample(candles, tf, include_partial=partial == "1", now=_now())


def routes(get_candles: GetCandles | None = None) -> list[tuple[str, str, Callable]]:
    """(method, path, handler) for the app to register.

    get_candles(request, market) must return that market's 1-minute candles oldest first, or None
    for an unknown market. By default they are read from request.app["engine"].

    GET /api/v1/analysis/catalog
    GET /api/v1/analysis/live/indicator?market=KRW-BTC&id=rsi&tf=5&n=14
        Every other query key is an indicator parameter. id=volume_profile returns a profile, not series.
    GET /api/v1/analysis/live/patterns?market=KRW-BTC&tf=5&kinds=harmonic,classical&threshold=0.01
        Every other query key is a pattern parameter.
    tf is the bar size in minutes (default 1; must divide 1440). The bar still forming is left out
    unless partial=1. Bad input is answered with 400 and {"error": Korean message}.
    """
    get = get_candles or _engine_candles

    def guarded(fn):
        async def handler(request: web.Request) -> web.Response:
            try:
                return _json(fn(request))
            except BadInput as e:
                return _json({"error": {"status": 400, "message": str(e)}}, 400)
        return handler

    def catalog_view(request):
        return catalog()

    def indicator_view(request):
        q = dict(request.query)
        indicator_id = q.pop("id", "")
        if not indicator_id:
            raise BadInput("id 값이 필요합니다 (지표 id)")
        indicators.validate_params(indicator_id)  # an unknown id is reported before anything else
        candles = _request_candles(request, get, q)
        params = {k: _number(k, v) for k, v in q.items()}
        if indicator_id == "volume_profile":
            return volume_profile(candles, params)
        return indicator_series(candles, indicator_id, params)

    def patterns_view(request):
        q = dict(request.query)
        kinds = [k for k in q.pop("kinds", "").split(",") if k] or None
        candles = _request_candles(request, get, q)
        params = {k: _number(k, v) for k, v in q.items()}
        return {"patterns": detect_patterns(candles, kinds, params), "note_ko": patterns.NOTE_KO}

    return [
        ("GET", "/api/v1/analysis/catalog", guarded(catalog_view)),
        ("GET", "/api/v1/analysis/live/indicator", guarded(indicator_view)),
        ("GET", "/api/v1/analysis/live/patterns", guarded(patterns_view)),
    ]
