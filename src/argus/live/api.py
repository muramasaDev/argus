"""The terminal's HTTP interface in one place: every path, its group and what it returns.

Handlers stay in the modules that own the data. This module names them, registers them, answers
GET /api/v1 with the list, and gives every error under /api/ one JSON shape.

Paths are nouns grouped by what they describe:
    market    quotes, candles and recorded depth of the exchange
    analysis  indicators and patterns computed from candles
    derivs    futures figures used as context
    paper     the paper account of this terminal
    accounts  real balances, read only
    research  experiment verdicts
    system    readiness of the installation
All of them are GET. Commands go through the WebSocket at /ws.
"""
from __future__ import annotations

import json

from aiohttp import web

PREFIX = "/api/v1"

# path below PREFIX -> (group, what the answer is). A route without an entry here does not start.
DOC: dict[str, tuple[str, str]] = {
    "/market/tickers": ("market", "전 KRW 종목 시세 스냅샷"),
    "/market/candles": ("market", "거래소 봉 (종목, 주기, 개수)"),
    "/market/lift": ("market", "직전 15분 봉의 거래대금 배수와 급증 여부 (EXP-056의 정의, 표시용)"),
    "/market/depth": ("market", "이 터미널이 기록한 호가 잔량 스냅샷"),
    "/market/logo": ("market", "종목 로고 이미지 (PNG, 이 PC에 보관)"),
    "/analysis/catalog": ("analysis", "지표와 패턴의 매개변수 목록"),
    "/analysis/indicator": ("analysis", "거래소 봉으로 계산한 지표 값"),
    "/analysis/patterns": ("analysis", "거래소 봉에서 찾은 패턴"),
    "/analysis/scan": ("analysis", "거래대금 상위 종목의 최근 패턴"),
    "/analysis/live/indicator": ("analysis", "터미널의 1분 봉으로 계산한 지표 값"),
    "/analysis/live/patterns": ("analysis", "터미널의 1분 봉에서 찾은 패턴"),
    "/derivs/summary": ("derivs", "미결제약정, 펀딩비, 롱·숏 비율"),
    "/derivs/contracts": ("derivs", "바이비트 USDT 무기한 전 종목의 가격, 펀딩비, 거래대금"),
    "/derivs/liquidations": ("derivs", "수집한 강제 청산 체결"),
    "/derivs/liqmap": ("derivs", "레버리지 가정에 따른 청산 가격대 추정"),
    "/paper/trades": ("paper", "모의 계좌의 청산 거래와 요약"),
    "/paper/shadow": ("paper", "알트코인 관찰 장부 (EXP-036, 본 모의 계좌와 별도)"),
    "/paper/futures": ("paper", "선물 모의 장부 (EXP-037, 배율 1·3·5·10배, 주문 없음)"),
    "/paper/futures/tenfold": ("paper", "선물 10배 모의 장부 (EXP-055, 결합 점수 + 거래량·펀딩비·상장 조건, 1배와 10배, 주문 없음)"),
    "/paper/futures/tiers": ("paper", "선물 배율별 모의 장부 (EXP-058, EXP-055와 같은 규칙, 배율 1·3·5·10·20배, 주문 없음)"),
    "/paper/futures/split": ("paper", "분할 진입과 변동성 비중을 더한 선물 배율별 모의 장부 (EXP-061, 주문 없음)"),
    "/paper/carry": ("paper", "펀딩비 캐리 관찰 장부 (EXP-040, 주문 없음)"),
    "/paper/carry/equal": ("paper", "동일가중 캐리 관찰 장부 (EXP-043, 주문 없음)"),
    "/paper/carry/core": ("paper", "혁신 구역을 뺀 동일가중 캐리 관찰 장부 (EXP-047, 주문 없음)"),
    "/paper/hedge": ("paper", "현물 매수 + 무기한 매도 관찰 장부 (EXP-049, 배율 1·3·5·10배, 주문 없음)"),
    "/paper/perp": ("paper", "선물 모의 계좌: 잔고, 포지션, 청산가 (화면에서 넣은 모의 주문, 주문 전송 없음)"),
    "/paper/perp/quote": ("paper", "무기한 계약의 호가, 배율 한도, 수수료율, 수량 단위, 과거 청산 비율 (symbol)"),
    "/paper/perp/board": ("paper", "무기한 계약의 공개 호가 25단계, 최근 체결 60건, 24시간 시세 (symbol, 표시용)"),
    "/accounts/upbit": ("accounts", "업비트 실계좌 잔고, 조회 전용"),
    "/accounts/bybit": ("accounts", "바이비트 실계좌 잔고, 조회 전용"),
    "/research/experiments": ("research", "실험 판정 요약"),
    "/system/readiness": ("system", "실거래 준비 점검 항목"),
}


def _dumps(o) -> str:
    return json.dumps(o, ensure_ascii=False)


def error_body(status: int, message: str) -> dict:
    return {"error": {"status": status, "message": message}}


@web.middleware
async def json_errors(request: web.Request, handler):
    """Every refusal under /api/ carries the same body: {"error": {"status", "message"}}."""
    try:
        return await handler(request)
    except web.HTTPException as e:
        if not request.path.startswith("/api/") or e.status < 400:
            raise
        return web.json_response(error_body(e.status, e.text or e.reason), status=e.status, dumps=_dumps)


def routes(core: list[tuple[str, str, object]]) -> list[tuple[str, str, object]]:
    from argus.analysis import api as analysis_api
    from argus.live import depth_api, derivs, market_api

    return [*core, *market_api.routes(), *market_api.analysis_routes(), *analysis_api.routes(), *derivs.routes(), *depth_api.routes()]


def register(app: web.Application, core: list[tuple[str, str, object]]) -> None:
    rows = routes(core)
    paths = [p for _, p, _ in rows]
    unknown = [p for p in paths if not p.startswith(PREFIX + "/") or p[len(PREFIX):] not in DOC]
    absent = [PREFIX + p for p in DOC if PREFIX + p not in paths]
    if unknown or absent or len(set(paths)) != len(paths):
        raise RuntimeError(f"API table and handlers disagree: unknown {unknown}, without handler {absent}")
    for method, path, handler in rows:
        app.router.add_route(method, path, handler)
    app["api_index"] = {"version": "v1", "routes": [
        {"method": m, "path": p, "group": DOC[p[len(PREFIX):]][0], "summary": DOC[p[len(PREFIX):]][1]} for m, p, _ in rows]}
    app.router.add_get(PREFIX, index_handler)


async def index_handler(request: web.Request) -> web.Response:
    return web.json_response(request.app["api_index"], dumps=_dumps)
