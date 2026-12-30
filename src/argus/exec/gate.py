"""Everything that stands between ARGUS and a real order.

Real trading is off unless ALL of these hold:
  1. the strategy is marked approved in APPROVED below (a code change, reviewed in git),
  2. config/live.toml exists, has enabled = true and lists the strategy and the market,
  3. the environment has ARGUS_LIVE set to the exact acknowledgement text,
  4. API keys are in the environment,
  5. no kill file exists (data/KILL),
  6. the broker has not halted itself after an order whose outcome it could not confirm.
Limits from the config are then applied to every order; the day's losses and the last hour's
order times survive a restart (data/live/gate-state.json). Sells that close a position are
never blocked by limits or the kill file: stopping must not trap an open position.
"""
from __future__ import annotations

import json
import os
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from argus.exec import upbit

ACK_ENV, ACK_TEXT = "ARGUS_LIVE", "I-ACCEPT-REAL-ORDERS"
KILL_CHECK = "비상 정지 파일 없음"

# Strategy id -> approved for real orders. A strategy is added here only after it has passed the
# pre-registered criteria in docs/research/EXPERIMENTS.md, a paper forward test, and the owner's sign-off.
APPROVED: dict[str, bool] = {}


# The connection test: one small buy and its immediate sell, started by hand. It is not a strategy and
# is not in APPROVED, so it cannot be started as a trading session.
SMOKE, SMOKE_MAX_KRW = "SMOKE-TEST", 10_000
APPROVAL_CHECK = "전략 승인 (코드)"


@dataclass
class LiveConfig:
    enabled: bool = False
    strategies: list[str] = field(default_factory=list)
    markets: list[str] = field(default_factory=list)
    max_order_krw: float = 10_000.0
    max_position_krw: float = 50_000.0
    max_daily_loss_krw: float = 10_000.0
    max_orders_per_hour: int = 10

    @classmethod
    def load(cls, path: Path) -> "LiveConfig":
        if not Path(path).exists():
            return cls()
        raw = tomllib.loads(Path(path).read_text(encoding="utf-8"))
        known = {k: raw[k] for k in cls.__dataclass_fields__ if k in raw}
        return cls(**known)


@dataclass
class Permit:
    market: str
    side: str
    ord_type: str
    volume: float | None
    price: float | None
    used: bool = False

    def covers(self, market, side, ord_type, volume, price) -> bool:
        return not self.used and (market, side, ord_type, volume, price) == (self.market, self.side, self.ord_type, self.volume, self.price)


def start_checks(cfg: LiveConfig, strategy: str, root: Path, env: dict | None = None) -> list[tuple[str, bool, str]]:
    """(check, passed, detail) for everything needed before a live session may start."""
    env = os.environ if env is None else env
    kill = Path(root) / "data" / "KILL"
    return [
        (APPROVAL_CHECK, APPROVED.get(strategy, False), f"{strategy}: argus/exec/gate.py의 APPROVED에 없음" if not APPROVED.get(strategy) else strategy),
        ("실거래 설정 enabled", cfg.enabled, "config/live.toml의 enabled = true 필요" if not cfg.enabled else "켜짐"),
        ("설정에 전략 등록", strategy in cfg.strategies, f"strategies = {cfg.strategies}"),
        ("설정에 종목 등록", bool(cfg.markets), f"markets = {cfg.markets}"),
        ("확인 문구 환경 변수", env.get(ACK_ENV) == ACK_TEXT, f"{ACK_ENV} 미설정" if env.get(ACK_ENV) != ACK_TEXT else "설정됨"),
        ("API 키 환경 변수", bool(env.get(upbit.ENV_ACCESS) and env.get(upbit.ENV_SECRET)), "값은 표시하지 않음"),
        (KILL_CHECK, not kill.exists(), str(kill) if kill.exists() else "없음"),
    ]


class Gate:
    """Issues a Permit for one order, or says why not."""

    def __init__(self, cfg: LiveConfig, strategy: str, root: Path, env: dict | None = None):
        self.cfg, self.strategy, self.root, self.env = cfg, strategy, Path(root), env
        self.halted: str | None = None
        self._state_path = self.root / "data" / "live" / "gate-state.json"
        self._day, self.day_loss_krw, self._orders = "", 0.0, []
        self._load_state()

    # The day's losses and the last hour's order times are kept on disk, so stopping and starting the
    # session does not hand out a fresh allowance. The day is the calendar day in KST.
    @staticmethod
    def _kst_day(now: float) -> str:
        return time.strftime("%Y-%m-%d", time.gmtime(now + 9 * 3600))

    def _load_state(self) -> None:
        try:
            d = json.loads(self._state_path.read_text(encoding="utf-8"))
            self._day, self.day_loss_krw = str(d["day"]), float(d["loss_krw"])
            self._orders = [float(t) for t in d["orders"]]
        except FileNotFoundError:
            return
        except (ValueError, KeyError, TypeError):
            # An unreadable state file must not be read as "no losses today".
            self.halted = f"한도 상태 파일을 읽을 수 없음: {self._state_path}"

    def _save_state(self) -> None:
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"day": self._day, "loss_krw": self.day_loss_krw, "orders": self._orders}), encoding="utf-8")
        tmp.replace(self._state_path)

    def _roll_day(self, now: float) -> None:
        day = self._kst_day(now)
        if day != self._day:
            self._day, self.day_loss_krw = day, 0.0

    def add_loss(self, krw: float, now: float | None = None) -> None:
        """Count a realised loss (a positive amount) against today's limit."""
        self._roll_day(time.time() if now is None else now)
        self.day_loss_krw += krw
        self._save_state()

    def _failed(self) -> list[str]:
        return [name for name, ok, _ in start_checks(self.cfg, self.strategy, self.root, self.env) if not ok]

    def permit(self, market: str, side: str, ord_type: str, volume: float | None, price: float | None,
               krw: float, position_krw: float, closing: bool, now: float | None = None) -> tuple[Permit | None, str]:
        now = time.time() if now is None else now
        failed = self._failed()
        if closing:
            failed = [f for f in failed if f != KILL_CHECK]  # the kill file never traps an open position
        if failed:
            return None, f"실거래 조건 미충족: {', '.join(failed)}"
        if not closing:
            c = self.cfg
            self._roll_day(now)
            if self.halted:
                return None, f"중단됨: {self.halted}"
            if market not in c.markets:
                return None, f"{market}은 설정에 없는 종목"
            if krw < upbit.MIN_ORDER_KRW:
                return None, f"주문 금액 {krw:,.0f}원이 최소 {upbit.MIN_ORDER_KRW:,}원 미만"
            if krw > c.max_order_krw:
                return None, f"주문 금액 {krw:,.0f}원이 한도 {c.max_order_krw:,.0f}원 초과"
            if position_krw + krw > c.max_position_krw:
                return None, f"보유 한도 {c.max_position_krw:,.0f}원 초과"
            if self.day_loss_krw >= c.max_daily_loss_krw:
                return None, f"일 손실 한도 {c.max_daily_loss_krw:,.0f}원 도달"
            self._orders = [t for t in self._orders if t > now - 3600]
            if len(self._orders) >= c.max_orders_per_hour:
                return None, f"시간당 주문 한도 {c.max_orders_per_hour}회 도달"
            self._orders.append(now)
            self._save_state()
        return Permit(market, side, ord_type, volume, price), ""


class SmokeGate(Gate):
    """Gate for the connection test: at most one buy of a capped amount in one market, then its sell.

    It waives only the strategy-approval check. The acknowledgement text, the API keys and the kill
    file are required exactly as for a session.
    """

    def __init__(self, market: str, krw: float, root: Path, env: dict | None = None):
        if not upbit.MIN_ORDER_KRW < krw <= SMOKE_MAX_KRW:
            raise ValueError(f"시험 금액은 {upbit.MIN_ORDER_KRW:,}원 초과 {SMOKE_MAX_KRW:,}원 이하여야 합니다")
        cfg = LiveConfig(enabled=True, strategies=[SMOKE], markets=[market], max_order_krw=krw,
                         max_position_krw=krw, max_daily_loss_krw=krw, max_orders_per_hour=1)
        super().__init__(cfg, SMOKE, root, env)

    def _failed(self) -> list[str]:
        return [f for f in super()._failed() if f != APPROVAL_CHECK]
