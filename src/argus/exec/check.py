"""Read-only check of the API keys against the real exchange. It sends no order.

It answers what could not be verified without keys: that the request signature is accepted,
which fee rates the account really has, and how much KRW is available.
"""
from __future__ import annotations

from argus.exec import upbit

HINTS = {
    "no_authorization_ip": "이 PC의 공인 IP가 업비트 Open API 허용 목록에 없습니다.",
    "invalid_access_key": "Access key가 틀렸거나 삭제된 키입니다.",
    "jwt_verification": "Secret key가 틀렸거나 서명 형식이 거부됐습니다.",
    "invalid_query_payload": "query_hash가 거부됐습니다. 서명 규칙을 다시 확인해야 합니다(코드 문제).",
    "out_of_scope": "키에 필요한 권한이 없습니다. 자산조회, 주문조회, 주문하기가 필요합니다.",
    "expired_access_key": "키가 만료됐습니다. 새로 발급해야 합니다.",
}


def run(api: upbit.UpbitPrivate, market: str) -> tuple[bool, list[str]]:
    """(all passed, lines to print). Balances are shown; keys never are."""
    out: list[str] = []
    ok = True
    try:
        acc = api.accounts()
        krw = next((float(x["balance"]) for x in acc if x["currency"] == "KRW"), 0.0)
        coins = [x["currency"] for x in acc if x["currency"] != "KRW" and float(x["balance"]) + float(x.get("locked", 0)) > 0]
        out.append("충족    인증(서명) 및 자산조회: 통과")
        out.append(f"        주문 가능 KRW: {krw:,.0f}원, 보유 코인 {len(coins)}종 {' '.join(coins[:10])}")
    except upbit.UpbitError as e:
        return False, [f"미충족  인증 및 자산조회: {e}", f"        {HINTS.get(e.name, '업비트 오류 이름을 docs.upbit.com에서 확인하세요.')}"]
    try:
        c = api.chance(market)
        m = c.get("market", {})
        out.append(f"충족    주문 권한 및 query_hash(GET): 통과 ({market})")
        out.append(f"        수수료: 매수 {float(c['bid_fee']) * 100:.3f}%, 매도 {float(c['ask_fee']) * 100:.3f}%"
                   f" (지정가 대기 매수 {float(c.get('maker_bid_fee', c['bid_fee'])) * 100:.3f}%, 매도 {float(c.get('maker_ask_fee', c['ask_fee'])) * 100:.3f}%)")
        out.append(f"        최소 주문 금액: 매수 {float(m.get('bid', {}).get('min_total', 0)):,.0f}원, 매도 {float(m.get('ask', {}).get('min_total', 0)):,.0f}원")
    except upbit.UpbitError as e:
        ok = False
        out += [f"미충족  주문 권한 조회: {e}", f"        {HINTS.get(e.name, '업비트 오류 이름을 docs.upbit.com에서 확인하세요.')}"]
    out.append("주문은 보내지 않았습니다. POST 주문의 서명은 첫 실제 주문에서만 확인됩니다.")
    return ok, out
