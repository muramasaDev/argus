"""Paper-trading strategy and risk gate.

OBI-SCALP is an UNVALIDATED exploratory rule. It exists so the live pipeline
(feed -> signal -> risk -> paper fill -> ledger) can be exercised and so that
forward evidence accumulates. Nothing here has passed EXPERIMENTS.md criteria.
"""
from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass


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
