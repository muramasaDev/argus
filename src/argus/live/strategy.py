"""Paper-trading strategy and risk gate.

OBI-SCALP is an UNVALIDATED exploratory rule. It exists so the live pipeline
(feed -> signal -> risk -> paper fill -> ledger) can be exercised and so that
forward evidence accumulates. Nothing here has passed EXPERIMENTS.md criteria.
"""
from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass
from datetime import UTC, datetime


@dataclass
class ObiParams:
    depth: int = 5  # order book levels used for the imbalance
    imb_enter: float = 0.5  # (bid - ask) / (bid + ask) size over `depth` levels
    flow_window_s: float = 10.0
    flow_enter: float = 0.3  # (buy - sell) / total traded value in the window
    min_flow_krw: float = 3_000_000.0  # ignore the flow when too little traded
    tp: float = 0.0030  # gross take-profit, best bid vs average entry price
    sl: float = 0.0020  # gross stop-loss
    max_hold_s: float = 180.0
    imb_exit: float = -0.5
    cooldown_s: float = 30.0
    margin: float = 0.0005  # the target must beat round-trip cost by at least this


class ObiScalp:
    sid = "S-003"  # id in docs/research/STRATEGIES.md
    name = "OBI-SCALP v0"
    status = "기각"  # EXP-010 rejected this entry rule on historical order books; kept for the paper record

    def __init__(self, params: ObiParams | None = None):
        self.p = params or ObiParams()
        self._flow: dict[str, deque] = {}
        self._last_exit: dict[str, int] = {}

    def describe(self) -> dict:
        return {"name": self.name, "status": self.status, "params": asdict(self.p)}

    def on_trade(self, market: str, ts_ms: int, is_buy: bool, krw: float) -> None:
        self._flow.setdefault(market, deque()).append((ts_ms, krw if is_buy else -krw))

    def note_exit(self, market: str, ts_ms: int) -> None:
        self._last_exit[market] = ts_ms

    def features(self, market: str, asks: list, bids: list, now_ms: int) -> dict:
        d = self.p.depth
        a = sum(s for _, s in asks[:d])
        b = sum(s for _, s in bids[:d])
        q = self._flow.setdefault(market, deque())
        cutoff = now_ms - self.p.flow_window_s * 1000
        while q and q[0][0] < cutoff:
            q.popleft()
        total = sum(abs(v) for _, v in q)
        net = sum(v for _, v in q)
        ask, bid = asks[0][0], bids[0][0]
        return {
            "imb": (b - a) / (b + a) if a + b > 0 else 0.0,
            "flow": net / total if total > 0 else 0.0,
            "flow_krw": total,
            "spread": (ask - bid) / ((ask + bid) / 2),
        }

    def entry(self, market: str, asks: list, bids: list, now_ms: int, fee: float) -> tuple[bool, str, dict]:
        """Return (enter?, reason, features). The reason is shown in the decision log."""
        p, f = self.p, self.features(market, asks, bids, now_ms)
        if f["imb"] < p.imb_enter:
            return False, "", f  # no signal: not worth a log line
        if f["flow_krw"] < p.min_flow_krw or f["flow"] < p.flow_enter:
            return False, "", f
        cost = 2 * fee + f["spread"]
        if p.tp < cost + p.margin:
            return False, f"목표 수익 {p.tp:.2%}가 왕복 비용 {cost:.2%} + 여유 {p.margin:.2%}에 못 미침", f
        last = self._last_exit.get(market)
        if last is not None and now_ms - last < p.cooldown_s * 1000:
            return False, "청산 직후 대기 시간", f
        return True, f"호가 불균형 {f['imb']:+.2f}, 체결 흐름 {f['flow']:+.2f}, 스프레드 {f['spread']:.3%}", f

    def exit(self, market: str, asks: list, bids: list, now_ms: int, pos: dict) -> tuple[bool, str]:
        p = self.p
        entry_px = (pos["cost"] - pos["fees"]) / pos["qty"]
        r = bids[0][0] / entry_px - 1
        held = (now_ms - pos["entry_ts"]) / 1000
        if r >= p.tp:
            return True, f"익절 {r:+.2%}"
        if r <= -p.sl:
            return True, f"손절 {r:+.2%}"
        if held >= p.max_hold_s:
            return True, f"보유 시간 {held:.0f}초 초과 ({r:+.2%})"
        if self.features(market, asks, bids, now_ms)["imb"] <= p.imb_exit:
            return True, f"호가 불균형 반전 ({r:+.2%})"
        return False, ""


@dataclass
class PassiveParams:
    grid_s: float = 10.0          # a new attempt starts only on this time grid
    entry_wait_s: float = 60.0    # an unfilled buy is cancelled after this
    exit_wait_s: float = 300.0    # an unfilled sell is given up after this and the position is sold at market
    margin: float = 0.0002        # the spread must beat the round-trip fee by at least this
    max_spread: float = 0.02      # a wider book than this is treated as broken, not as an opportunity


class PassiveRoundTrip:
    """Rest a buy at the best bid, then a sell at the best ask. No signal: the rule EXP-008 registered, run forward on paper."""
    sid = "S-006"
    name = "지정가 왕복 v0"
    status = "미검증"   # EXP-008 needs 7 recorded days and 300 round trips a market; paper results here are not that test
    passive = True

    def __init__(self, params: PassiveParams | None = None):
        self.p = params or PassiveParams()
        self._next_try: dict[str, int] = {}

    def describe(self) -> dict:
        return {"name": self.name, "status": self.status, "params": asdict(self.p), "passive": True}

    def on_trade(self, market: str, ts_ms: int, is_buy: bool, krw: float) -> None:
        pass

    def note_exit(self, market: str, ts_ms: int) -> None:
        """After a round trip or a cancelled buy, wait for the next grid time."""
        grid = int(self.p.grid_s * 1000)
        self._next_try[market] = (ts_ms // grid + 1) * grid

    def features(self, market: str, asks: list, bids: list, now_ms: int) -> dict:
        ask, bid = asks[0][0], bids[0][0]
        return {"imb": 0.0, "flow": 0.0, "flow_krw": 0.0, "spread": (ask - bid) / ((ask + bid) / 2), "edge": (ask - bid) / bid}

    def entry(self, market: str, asks: list, bids: list, now_ms: int, fee: float) -> tuple[bool, str, dict]:
        p, f = self.p, self.features(market, asks, bids, now_ms)
        if now_ms < self._next_try.get(market, 0):
            return False, "", f
        need = 2 * fee + p.margin
        if f["edge"] <= need or f["edge"] > p.max_spread:
            return False, "", f      # the usual state of a tight market: not worth a log line
        return True, f"스프레드 {f['edge']:.3%} > 왕복 수수료 {2 * fee:.2%} + 여유 {p.margin:.2%}", f

    def exit_price(self, asks: list, pos: dict) -> float:
        """Offer at the best ask, never below the price paid."""
        return max(asks[0][0], (pos["cost"] - pos["fees"]) / pos["qty"])


@dataclass
class RiskLimits:
    position_frac: float = 0.10  # share of equity put into one entry
    daily_loss: float = 0.02  # new entries stop after losing this share of the day's starting equity
    max_trades_per_hour: int = 30
    stale_ms: int = 3000  # no order book update for this long means the data is stale
    max_spread: float = 0.0015
    min_listed_days: int = 180  # no entry in a market listed more recently than this (EXP-018, EXP-020)


class Risk:
    """Gate for NEW entries only. Exits are never blocked."""

    def __init__(self, limits: RiskLimits | None = None):
        self.limits = limits or RiskLimits()
        self.kill = False
        self._day = None
        self._day_start = None
        self._entries: deque = deque()

    def day_pnl(self, equity: float) -> float:
        return equity / self._day_start - 1 if self._day_start else 0.0

    def roll_day(self, day, equity: float) -> None:
        if day != self._day:
            self._day, self._day_start = day, equity

    def check_entry(self, now_ms: int, equity: float, spread: float, book_age_ms: float,
                    listed_days: int | None = None, listing_known: bool = True) -> tuple[bool, str]:
        """listed_days is the age of a recently listed market, None for an older one. An age not yet looked up blocks the entry."""
        L = self.limits
        if self.kill:
            return False, "비상 정지 켜짐"
        if not listing_known:
            return False, "상장일 확인 전"
        if listed_days is not None and listed_days < L.min_listed_days:
            return False, f"상장 {listed_days}일째: {L.min_listed_days}일 이내 종목은 진입하지 않음"
        if book_age_ms > L.stale_ms:
            return False, f"호가 데이터 지연 {book_age_ms:.0f}ms"
        if self._day_start and equity / self._day_start - 1 <= -L.daily_loss:
            return False, f"일 손실 한도 {L.daily_loss:.1%} 도달"
        while self._entries and self._entries[0] < now_ms - 3_600_000:
            self._entries.popleft()
        if len(self._entries) >= L.max_trades_per_hour:
            return False, f"시간당 진입 한도 {L.max_trades_per_hour}회 도달"
        if spread > L.max_spread:
            return False, f"스프레드 {spread:.3%}가 한도 {L.max_spread:.3%} 초과"
        return True, ""

    def note_entry(self, now_ms: int) -> None:
        self._entries.append(now_ms)

    def state(self, equity: float) -> dict:
        L = self.limits
        return {
            "kill": self.kill,
            "day_pnl": self.day_pnl(equity),
            "daily_loss": L.daily_loss,
            "entries_hour": len(self._entries),
            "max_trades_per_hour": L.max_trades_per_hour,
            "position_frac": L.position_frac,
            "max_spread": L.max_spread,
            "min_listed_days": L.min_listed_days,
            "stale_ms": L.stale_ms,
        }


# ---- S-004: daily trend hold ----

@dataclass
class TrendParams:
    ma_days: int = 20                              # the length EXP-005 registered
    markets: tuple = ("KRW-BTC", "KRW-ETH")        # the two markets EXP-005 tested
    position_frac: float = 0.5                     # half of equity a market: both on means fully invested
    max_spread: float = 0.0015


def daily_closes(bars: list[tuple[int, float]], today: str) -> list[tuple[str, float]]:
    """(UTC day, close) of finished days from (bar open time in seconds, close) of intraday bars. The day in progress is left out.

    A day's close is the close of its last bar. Nothing is filled in: a day with no bar is simply absent.
    """
    out: dict[str, tuple[int, float]] = {}
    for ts, close in bars:
        day = datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%d")
        if day < today and (day not in out or ts > out[day][0]):
            out[day] = (ts, close)
    return [(d, out[d][1]) for d in sorted(out)]


def trend_signal(closes: list[tuple[str, float]], n: int) -> dict | None:
    """Hold while the last finished day's close is above the mean of the last n finished closes, that day included (EXP-005, rule T1).

    None when fewer than n days exist or the n days are not consecutive: the signal is then unknown, not off.
    """
    if len(closes) < n:
        return None
    last = closes[-n:]
    first, end = datetime.strptime(last[0][0], "%Y-%m-%d"), datetime.strptime(last[-1][0], "%Y-%m-%d")
    if (end - first).days != n - 1:
        return None
    ma = sum(c for _, c in last) / n
    return {"day": last[-1][0], "close": last[-1][1], "ma": ma, "on": last[-1][1] > ma}


class TrendHold:
    """Hold BTC and ETH only while the daily close is above its 20-day mean. EXP-005 rule T1, run forward on paper."""
    sid = "S-004"
    name = "일봉 추세 보유 v0"
    status = "근거 부족"   # EXP-005: lower drawdown than holding, but not statistically separable from it
    trend = True

    def __init__(self, params: TrendParams | None = None):
        self.p = params or TrendParams()
        self.position_frac = self.p.position_frac
        self.signal: dict[str, dict] = {}

    def describe(self) -> dict:
        return {"name": self.name, "status": self.status, "params": {**asdict(self.p), "markets": list(self.p.markets)}, "trend": True}

    def update(self, market: str, bars: list[tuple[int, float]], now_ms: int) -> None:
        today = datetime.fromtimestamp(now_ms / 1000, UTC).strftime("%Y-%m-%d")
        sig = trend_signal(daily_closes(bars, today), self.p.ma_days)
        if sig:
            self.signal[market] = sig

    def fresh(self, market: str, now_ms: int) -> dict | None:
        """The signal, only when it is from yesterday's close (UTC). An older one is not acted on."""
        sig = self.signal.get(market)
        yesterday = datetime.fromtimestamp(now_ms / 1000 - 86_400, UTC).strftime("%Y-%m-%d")
        return sig if sig and sig["day"] == yesterday else None

    def signals(self, now_ms: int) -> dict:
        return {m: {**s, "fresh": self.fresh(m, now_ms) is not None} for m, s in self.signal.items()}

    def on_trade(self, market: str, ts_ms: int, is_buy: bool, krw: float) -> None:
        pass

    def note_exit(self, market: str, ts_ms: int) -> None:
        pass

    def features(self, market: str, asks: list, bids: list, now_ms: int) -> dict:
        ask, bid = asks[0][0], bids[0][0]
        return {"imb": 0.0, "flow": 0.0, "flow_krw": 0.0, "spread": (ask - bid) / ((ask + bid) / 2)}

    def entry(self, market: str, asks: list, bids: list, now_ms: int, fee: float) -> tuple[bool, str, dict]:
        f = self.features(market, asks, bids, now_ms)
        if market not in self.p.markets:
            return False, "", f
        sig = self.fresh(market, now_ms)
        if not sig or not sig["on"]:
            return False, "", f      # cash is a normal state of this rule: not worth a log line
        return True, f"{sig['day']} 종가 {sig['close']:,.0f} > {self.p.ma_days}일 평균 {sig['ma']:,.0f}", f

    def exit(self, market: str, asks: list, bids: list, now_ms: int, pos: dict) -> tuple[bool, str]:
        if market not in self.p.markets:
            return True, "이 전략의 대상 종목이 아님"
        sig = self.fresh(market, now_ms)
        if sig and not sig["on"]:
            return True, f"{sig['day']} 종가 {sig['close']:,.0f} ≤ {self.p.ma_days}일 평균 {sig['ma']:,.0f}"
        return False, ""         # an unknown or old signal changes nothing


@dataclass
class ComboParams:
    markets: tuple = ("KRW-BTC", "KRW-ETH")        # the two markets EXP-027 tested
    position_frac: float = 0.5
    max_spread: float = 0.0015
    ma_days: int = 20                              # shown beside the score, as the S-004 reading
    history_days: int = 320                        # the slowest component needs 200 finished days


def daily_bars(rows: list[dict], today: str) -> list[dict]:
    """Finished UTC days from 4-hour bars (ts in seconds, open, high, low, close, volume), oldest first.

    A day counts only when both its first (00:00) and last (20:00) bars exist, so its open and close are
    real prices. Nothing is filled: any other day is simply absent.
    """
    days: dict[str, list[dict]] = {}
    for r in rows:
        day = datetime.fromtimestamp(r["ts"], UTC).strftime("%Y-%m-%d")
        if day < today:
            days.setdefault(day, []).append(r)
    out = []
    for day in sorted(days):
        b = sorted(days[day], key=lambda r: r["ts"])
        if b[0]["ts"] % 86_400 != 0 or b[-1]["ts"] % 86_400 != 72_000:
            continue
        out.append({"day": day, "open": b[0]["open"], "high": max(r["high"] for r in b), "low": min(r["low"] for r in b),
                    "close": b[-1]["close"], "volume": sum(r["volume"] for r in b)})
    return out


class ComboHold(TrendHold):
    """Hold BTC and ETH while the combined score of fourteen indicator and pattern votes is above zero. EXP-027 rule C1, run forward on paper."""
    sid = "S-010"
    name = "결합 점수 v0"
    status = "근거 부족"   # EXP-027: positive in both segments and at twice the cost, not separable from zero after correction
    ohlcv = True            # the engine feeds 4-hour OHLCV rows, not closes

    def __init__(self, params: ComboParams | None = None):
        self.p = params or ComboParams()
        self.position_frac = self.p.position_frac
        self.signal: dict[str, dict] = {}
        self._chart: dict[str, tuple[str, list]] = {}     # market -> (last day, chart-pattern events): slow to find, the same all day

    def describe(self) -> dict:
        return {"name": self.name, "status": self.status, "params": {**asdict(self.p), "markets": list(self.p.markets)}, "trend": True, "combo": True}

    def update(self, market: str, rows: list[dict], now_ms: int) -> None:
        import numpy as np

        from argus import combo

        today = datetime.fromtimestamp(now_ms / 1000, UTC).strftime("%Y-%m-%d")
        days = daily_bars(rows, today)[-self.p.history_days:]
        if len(days) <= combo.WARMUP:
            return
        o, h, l, c, v = (np.array([d[k] for d in days], dtype=float) for k in ("open", "high", "low", "close", "volume"))
        last = days[-1]["day"]
        if self._chart.get(market, ("", []))[0] != last:
            self._chart[market] = (last, combo.chart_events(o, h, l, c))
        vs = combo.votes(o, h, l, c, v, self._chart[market][1])
        e = combo.explain(vs)
        if e["score"] is None:
            return
        shown = combo.readings(o, h, l, c, v)          # the figures behind the votes, for the screen only
        for g in e["groups"]:
            for it in g["items"]:
                it["value"] = shown.get(it["key"]) or ("없음" if not it["vote"] else "상승 쪽" if it["vote"] > 0 else "하락 쪽")
        self.signal[market] = {"day": last, "close": float(c[-1]), "ma": float(c[-self.p.ma_days:].mean()),
                               "score": e["score"], "groups": e["groups"], "on": e["score"] > 0}

    @staticmethod
    def _reason(sig: dict) -> str:
        parts = ", ".join(f"{g['name']} {g['mean']:+.2f}" for g in sig["groups"])
        return f"{sig['day']} 결합 점수 {sig['score']:+.2f} ({parts})"

    def entry(self, market: str, asks: list, bids: list, now_ms: int, fee: float) -> tuple[bool, str, dict]:
        f = self.features(market, asks, bids, now_ms)
        if market not in self.p.markets:
            return False, "", f
        sig = self.fresh(market, now_ms)
        if not sig or not sig["on"]:
            return False, "", f
        return True, self._reason(sig), f

    def exit(self, market: str, asks: list, bids: list, now_ms: int, pos: dict) -> tuple[bool, str]:
        if market not in self.p.markets:
            return True, "이 전략의 대상 종목이 아님"
        sig = self.fresh(market, now_ms)
        if sig and not sig["on"]:
            return True, self._reason(sig) + " ≤ 0"
        return False, ""
