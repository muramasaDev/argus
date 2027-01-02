"""Summary of the experiment results for the terminal's research view. Reads files only."""
from __future__ import annotations

import json
from pathlib import Path

UNIT = {60: "1시간 봉", 240: "4시간 봉"}


SIGNAL = {"imb": "호가 불균형", "flow": "체결 흐름"}


def _rows_exp004(res: dict) -> list[dict]:
    """A signal study: one row for the S-003 entry rule, one per signal and horizon. There is no annual return."""
    v = res["verdicts"]
    n = min(m["study"]["samples"] for m in res["markets"].values())
    out = [{"market": "BTC·ETH", "rule": "S-003 진입 조건, 테이커 왕복", "kind": "신호 연구", "val": None, "trades": n, "verdict": v["entry_rule"]}]
    for s in v["signals"]:
        out.append({"market": "BTC·ETH", "rule": f"{SIGNAL[s['signal']]}, {s['horizon_s']}초 뒤", "kind": "신호 연구",
                    "val": None, "trades": n, "verdict": s["verdict"]})
    return out


def _rows_exp008(res: dict) -> list[dict]:
    """Passive round trips per market. The number shown is the mean net return per round trip, not an annual figure."""
    return [{"market": code.replace("KRW-", ""), "rule": "지정가 매수 → 지정가 매도", "kind": "왕복당 순수익률",
             "val": m["net"]["mean"], "trades": m["round_trips"], "verdict": m["verdict"]} for code, m in res["markets"].items()]


def _mean(seg: dict):
    """Mean net return of a segment summary, or None when it holds no trades."""
    net = seg.get("net") or {}
    return net.get("mean")


def _rows_exp010(res: dict) -> list[dict]:
    """Passive round trips on historical order books, then the signal study on the same days."""
    out = [{"market": code.replace("KRW-", ""), "rule": "지정가 왕복 (과거 호가)", "kind": "왕복당 순수익률",
            "val": _mean(m["val"]), "trades": m["val"]["round_trips"], "verdict": m["verdict"]} for code, m in res["passive"].items()]
    v = res["signal_verdicts"]
    out.append({"market": "BTC·ETH", "rule": "S-003 진입 조건, 테이커 왕복", "kind": "신호 연구", "val": None, "trades": None, "verdict": v["entry_rule"]})
    out += [{"market": "BTC·ETH", "rule": f"{SIGNAL[x['signal']]}, {x['horizon_s']}초 뒤", "kind": "신호 연구", "val": None, "trades": None,
             "verdict": x["verdict"]} for x in v["signals"]]
    return out


def _rows_exp014(res: dict) -> list[dict]:
    """The registered threshold only; the sensitivity thresholds carry no verdict."""
    out = []
    for code, m in res["markets"].items():
        for r in m["val"]["rules"].values():
            if "verdict" in r:
                out.append({"market": code.replace("KRW-", ""), "rule": f"바이낸스 {r['threshold'] * 100:.2f}% 선행, {r['hold_s']}초 보유",
                            "kind": "건당 순수익률", "val": _mean(r), "trades": r["trades"], "verdict": r["verdict"]})
    return out


EVENT = {"fomc": "FOMC", "cpi": "CPI"}
BARS = {"15m": "15분", "60m": "1시간", "240m": "4시간"}
PATTERN = {"H": "하모닉 상승형", "D": "이중 바닥", "I": "역헤드앤숄더"}
PERP_PATTERN = {("short", "H"): "하모닉 하락형 매도", ("short", "D"): "이중 천장 매도", ("short", "I"): "헤드앤숄더 매도",
                ("long", "H"): "하모닉 상승형 매수", ("long", "D"): "이중 바닥 매수", ("long", "I"): "역헤드앤숄더 매수"}
GROUP = {"top": "거래대금 1~20위", "lower": "거래대금 21~60위"}
WINDOW = {"d1_7": "상장 다음 날부터 7일", "d1_30": "상장 다음 날부터 30일", "d31_61": "상장 31일째부터 30일",
          "d61_91": "상장 61 ~ 91일", "d91_121": "상장 91 ~ 121일", "d121_181": "상장 121 ~ 181일"}
SIDE = {"reversal": "전일 하락 5분의 1 매수", "momentum": "전일 상승 5분의 1 매수"}


def _rows_cells(exp_id: str, res: dict) -> list[dict]:
    """Experiments whose result file is a flat list of cells, each with its validation summary and verdict."""
    out = []
    for c in res["cells"]:
        v = c["val"]
        if exp_id == "EXP-011":
            row = {"market": c["market"].replace("KRW-", ""), "rule": f"{EVENT.get(c['event'], c['event'])} {c['hyp']}", "kind": "발표 구간 평균 수익률",
                   "val": v.get("mean"), "trades": v.get("n")}
        elif exp_id == "EXP-012":
            row = {"market": c["market"].replace("KRW-", ""), "rule": f"모형으로 거른 지정가 왕복 ({c['variant']})", "kind": "왕복당 순수익률",
                   "val": _mean(v), "trades": v.get("round_trips")}
        elif exp_id == "EXP-013":
            row = {"market": "알트 상위 20", "rule": f"거래대금 급증 돌파, {c['hold_bars'] * 15}분 보유", "kind": "건당 순수익률",
                   "val": _mean(v), "trades": v.get("trades")}
        elif exp_id == "EXP-015":
            row = {"market": "BTC·ETH·알트 상위 20", "rule": f"{PATTERN[c['cell']]} ({BARS.get(c['timeframe'], c['timeframe'])} 봉)", "kind": "건당 순수익률",
                   "val": _mean(v), "trades": v.get("trades")}
        elif exp_id == "EXP-059":
            row = {"market": "바이낸스 USDT 무기한 30종목", "rule": f"{PERP_PATTERN[c['side'], c['cell']]} (1시간 봉)", "kind": "건당 순수익률",
                   "val": _mean(v), "trades": v.get("trades")}
        elif exp_id == "EXP-019":
            row = {"market": c["market"].replace("KRW-", ""), "rule": f"프리미엄 {'상위' if c['side'] == 'high' else '하위'} 10%인 날, {c['horizon_days']}일 뒤",
                   "kind": "나머지 날과의 수익률 차이", "val": v.get("diff"), "trades": v.get("flagged")}
        elif exp_id == "EXP-017":
            row = {"market": c["market"].replace("KRW-", ""), "rule": f"펀딩비 {'상위' if c['side'] == 'high' else '하위'} 10%인 날, {c['horizon_days']}일 뒤",
                   "kind": "나머지 날과의 수익률 차이", "val": v.get("diff"), "trades": v.get("flagged")}
        elif exp_id == "EXP-032":
            row = {"market": c["market"].replace("KRW-", ""), "rule": f"공포·탐욕 지수 {'극단 공포' if c['state'] == 'fear' else '극단 탐욕'}인 날, {c['horizon_days']}일 뒤",
                   "kind": "나머지 날과의 수익률 차이", "val": v.get("diff"), "trades": v.get("flagged")}
        elif exp_id == "EXP-034":
            row = {"market": c["market"].replace("KRW-", ""), "rule": f"어림수 가격을 넘은 뒤 {c['horizon_bars'] * 15 // 60}시간 (15분 봉)",
                   "kind": "가짜 수준과의 수익률 차이", "val": v.get("diff"), "trades": v.get("round")}
        elif exp_id == "EXP-053":
            row = {"market": "업비트 신호, 바이낸스 무기한 가격", "rule": "업비트 거래량 상위 5분의 1, 다음 날 선물 수익률", "kind": "하위 5분의 1과의 수익률 차이",
                   "val": (v.get("d1") or {}).get("mean"), "trades": v.get("days")}
        elif exp_id == "EXP-052":
            row = {"market": "바이낸스 USDT 무기한", "rule": "자기 대비 거래대금 상위 5분의 1, 다음 날", "kind": "하위 5분의 1과의 수익률 차이",
                   "val": (v.get("d1") or {}).get("mean"), "trades": v.get("days")}
        elif exp_id == "EXP-056":
            row = {"market": "KRW 거래대금 10억 원 이상", "rule": "거래대금이 2.4배로 늘며 오른 15분 봉, 다음 60분", "kind": "다른 봉과의 수익률 차이",
                   "val": (v.get("d4") or {}).get("mean"), "trades": v.get("days")}
        elif exp_id == "EXP-051":
            row = {"market": "KRW 거래대금 10억 원 이상", "rule": "자기 대비 거래량 상위 5분의 1, 다음 날", "kind": "하위 5분의 1과의 수익률 차이",
                   "val": (v.get("d1") or {}).get("mean"), "trades": v.get("days")}
        elif exp_id == "EXP-020":
            row = {"market": "KRW 신규 상장", "rule": WINDOW[c["window"]], "kind": "기존 종목 대비 수익률", "val": v.get("mean"), "trades": v.get("events")}
        elif exp_id == "EXP-018":
            row = {"market": "KRW 신규 상장", "rule": WINDOW[c["window"]], "kind": "BTC 대비 초과 수익률", "val": v.get("mean"), "trades": v.get("events")}
        else:  # EXP-016
            row = {"market": GROUP[c["group"]], "rule": SIDE[c["side"]], "kind": "하루 평균 순수익률", "val": _mean(v), "trades": v.get("days")}
        out.append({**row, "verdict": c["verdict"]})
    return out


def _rows(exp_id: str, res: dict) -> list[dict]:
    if exp_id == "EXP-004":
        return _rows_exp004(res)
    if exp_id == "EXP-010":
        return _rows_exp010(res)
    if exp_id == "EXP-014":
        return _rows_exp014(res)
    if exp_id in ("EXP-011", "EXP-012", "EXP-013", "EXP-015", "EXP-016", "EXP-017", "EXP-018", "EXP-019", "EXP-020", "EXP-032", "EXP-034", "EXP-051", "EXP-052", "EXP-053", "EXP-056", "EXP-059"):
        return _rows_cells(exp_id, res)
    if exp_id == "EXP-025":      # no mean before the registered count: the row shows progress only
        return [{"market": "선물 신규 상장 (2027년~)", "rule": "둘째 날 공매도 + BTC 매수, 30일 보유, 손절 1.5배 (전진 기록)", "kind": "건당 평균 순수익",
                 "val": (res.get("summary") or {}).get("mean"), "trades": res["events"], "verdict": res["verdict"]}]
    if exp_id == "EXP-030":      # one rule, one verdict on the months after the source paper's data
        o = res["segments"]["oos"]
        return [{"market": "바이낸스 USDT 무기한", "rule": "14일 수익률 상위 매수·하위 매도, 7일 보유", "kind": "연율 (비용·펀딩비 후)",
                 "val": o["net"]["ann"], "trades": o["active_days"], "verdict": res["verdict"]}]
    if exp_id == "EXP-039":      # the same engine as EXP-030, ranked by last week's funding
        o = res["segments"]["oos"]
        return [{"market": "바이낸스 USDT 무기한", "rule": "7일 펀딩비 하위 매수·상위 매도, 7일 보유", "kind": "연율 (비용·펀딩비 후)",
                 "val": o["net"]["ann"], "trades": o["active_days"], "verdict": res["verdict"]}]
    if exp_id == "EXP-050":      # the book of EXP-048 with leverage on its short leg: one row for each leverage
        return [{"market": "바이낸스 현물·USDT 무기한", "rule": f"EXP-048 장부, 매도 배율 {b['leverage']:g}배 (강제 청산 {b['segments']['oos']['liquidations']:,}번)",
                 "kind": "연율 (비용·펀딩비·청산 후)", "val": b["segments"]["oos"]["net"]["ann"], "trades": b["segments"]["oos"]["active_days"],
                 "verdict": b["verdict"]} for b in res["books"]]
    if exp_id == "EXP-048":      # the pair of EXP-046, kept while its funding stays positive
        o = res["segments"]["oos"]
        return [{"market": "바이낸스 현물·USDT 무기한", "rule": "펀딩비 상위 10분의 1 진입, 7일 펀딩비가 양수인 동안 보유", "kind": "연율 (비용·펀딩비 후)",
                 "val": o["net"]["ann"], "trades": o["active_days"], "verdict": res["verdict"]}]
    if exp_id == "EXP-046":      # the coin bought and its perpetual sold
        o = res["segments"]["oos"]
        return [{"market": "바이낸스 현물·USDT 무기한", "rule": "주 1회 7일 펀딩비 상위 10분의 1, 현물 매수 + 무기한 매도", "kind": "연율 (비용·펀딩비 후)",
                 "val": o["net"]["ann"], "trades": o["active_days"], "verdict": res["verdict"]}]
    if exp_id == "EXP-045":      # the same contract long on one venue and short on the other
        o = res["segments"]["oos"]
        return [{"market": "바이낸스·바이비트 USDT 무기한", "rule": "주 1회 7일 펀딩비 차이 상·하위 쌍, 두 거래소 반대 포지션", "kind": "연율 (비용·펀딩비 후)",
                 "val": o["net"]["ann"], "trades": o["active_days"], "verdict": res["verdict"]}]
    if exp_id == "EXP-044":      # the rule of EXP-042 on Bybit's own bars and funding
        o = res["segments"]["oos"]
        return [{"market": "바이비트 USDT 무기한", "rule": "주 1회 7일 펀딩비 하위 매수·상위 매도, 매주 동일가중", "kind": "연율 (비용·펀딩비 후)",
                 "val": o["net"]["ann"], "trades": o["active_days"], "verdict": res["verdict"]}]
    if exp_id == "EXP-042":      # EXP-041 with every position reset to equal weight each week
        o = res["segments"]["oos"]
        return [{"market": "바이낸스 USDT 무기한", "rule": "주 1회 7일 펀딩비 하위 매수·상위 매도, 매주 동일가중", "kind": "연율 (비용·펀딩비 후)",
                 "val": o["net"]["ann"], "trades": o["active_days"], "verdict": res["verdict"]}]
    if exp_id == "EXP-041":      # the weekly rule of the EXP-040 paper book, on history
        o = res["segments"]["oos"]
        return [{"market": "바이낸스 USDT 무기한", "rule": "주 1회 7일 펀딩비 하위 매수·상위 매도, 남는 종목 유지", "kind": "연율 (비용·펀딩비 후)",
                 "val": o["net"]["ann"], "trades": o["active_days"], "verdict": res["verdict"]}]
    if exp_id == "EXP-038":      # the tested series only; the leverage books are in the report
        v = res["segments"]["val"]["both"]
        return [{"market": "바이낸스 USDT 무기한 5종목", "rule": "결합 점수 매수·매도 (일봉, 1배)", "kind": "연율 (비용·펀딩비 후)",
                 "val": v["ann"], "trades": v.get("days"), "verdict": res["verdict"]}]
    if exp_id == "EXP-057":      # the tested 1x book only; the tenfold book is in the report
        v = res["segments"]["val"]["tested"]
        return [{"market": "바이낸스 USDT 무기한 30종목", "rule": "결합 점수 + 거래량·펀딩비·상장 조건 (일봉, 1배)", "kind": "연율 (비용·펀딩비 후)",
                 "val": v["ann"], "trades": v.get("days"), "verdict": res["verdict"]}]
    if exp_id == "EXP-054":      # a one-day long-short on perpetuals, sorted by the Upbit volume signal
        o = res["segments"]["oos"]
        return [{"market": "업비트 신호, 바이낸스 무기한", "rule": "거래량 상위 5분의 1 매도·나머지 매수, 하루 보유", "kind": "연율 (비용·펀딩비 후)",
                 "val": o["net"]["ann"], "trades": o["active_days"], "verdict": res["verdict"]}]
    if exp_id == "EXP-033":      # the same engine as EXP-030 with another ranking
        o = res["segments"]["oos"]
        return [{"market": "바이낸스 USDT 무기한", "rule": "30일 최대 일수익률 상위 매수·하위 매도, 7일 보유", "kind": "연율 (비용·펀딩비 후)",
                 "val": o["net"]["ann"], "trades": o["active_days"], "verdict": res["verdict"]}]
    if exp_id == "EXP-028":      # a prediction study: the sign and the test are in the report, there is no return to show
        return [{"market": c["asset"], "rule": f"선물 베이시스 → {c['horizon']}일 뒤 현물 수익률", "kind": "예측 연구",
                 "val": None, "trades": c["reverse"]["oos"]["n"], "verdict": c["verdict"]} for c in res["cells"]]
    if exp_id == "EXP-024":
        return [{"market": "호가 단위 넓은 선물", "rule": "지정가 왕복 (메이커 수수료)", "kind": "왕복당 평균 순수익",
                 "val": res["val"].get("mean"), "trades": res["val"].get("n", 0), "verdict": res["verdict"]}]
    if exp_id == "EXP-023":
        return [{"market": "선물 신규 상장", "rule": f"둘째 날 공매도 + BTC 매수, {c['horizon']}일 보유, 손절 {'1.5배' if c['stop'] else '없음'}",
                 "kind": "건당 평균 순수익", "val": c["val"].get("mean"), "trades": c["val"].get("events", 0), "verdict": c["verdict"]} for c in res["cells"]]
    if exp_id == "EXP-022":      # one segment, descriptive: a single row
        s = res["summary"]
        return [{"market": f"알트코인 {len(res['matched'])}종", "rule": f"전달 펀딩비 상위 {res['config']['top']}종목, 월 교체",
                 "kind": "펀딩비 연율 (자본 대비, 비용 후)", "val": s.get("net_annual_on_capital"), "trades": s["months"], "verdict": s["verdict"]}]
    if exp_id == "EXP-021":      # descriptive: one row per symbol and period, no pass or fail
        return [{"market": sym.replace("USDT", ""), "rule": f"현물 매수 + 선물 매도, {name}", "kind": "펀딩비 연율 (자본 대비)",
                 "val": s[key]["annual_on_capital"], "trades": s[key]["days"], "verdict": "판정 없음"}
                for sym, s in res["symbols"].items() for key, name in (("all", "2020 ~ 2025"), ("recent", "2024 ~ 2025"))]
    if exp_id == "EXP-008":
        return _rows_exp008(res)
    if exp_id == "EXP-009":
        val = res["segments"]["val"]["lookbacks"]
        return [{"market": "KRW 상위 30", "rule": f"{lb}일 모멘텀 상위 20%", "kind": "전체 대비 차이", "val": val[lb]["W"]["diff"],
                 "trades": None, "verdict": v} for lb, v in res["verdicts"].items()]
    out = []
    for v in res.get("verdicts", []):
        m = res["markets"][v["market"]]
        if exp_id == "EXP-001":  # a filter comparison: the number is a difference between two variants
            val = next((c for c in m["segments"]["val"]["comparisons"] if f"{c['a']} - {c['b']}" == v["comparison"]), None)
            out.append({"market": v["market"], "rule": f"15분 봉, {v['comparison']}", "kind": "연율 차이 (필터)",
                        "val": val and val["annual_log_diff"], "trades": val and val["trades_a"], "verdict": v["verdict"]})
            continue
        if exp_id == "EXP-003":
            run = m["units"][str(v["unit"])]["val"]["runs"][v["variant"]]
            rule = f"{UNIT.get(v['unit'], v['unit'])}, {v['variant']}"
        else:
            run = m["segments"]["val"]["runs"][v["variant"]]
            rule = RULE.get(v["variant"], v["variant"])
        out.append({"market": v["market"], "rule": rule, "kind": "연율 로그수익률",
                    "val": run["ann_log"], "trades": run["trades"], "verdict": v["verdict"]})
    return out


RULE = {"V1": "20일 이동평균 × 변동성 비중", "C1": "결합 점수 > 0", "C2": "결합 점수 > 0 × 변동성 비중"}
TITLES = {
    "EXP-001": "돌파와 거래량·추세 필터 (15분 봉)",
    "EXP-002": "Strategy001 규칙 재구현 (5분 봉)",
    "EXP-003": "돌파 규칙을 1시간·4시간 봉에",
    "EXP-004": "호가 불균형과 체결 흐름의 예측력 (기록 데이터)",
    "EXP-005": "일봉 추세 규칙 (20일 이동평균, 28일 모멘텀)",
    "EXP-008": "지정가 왕복의 실제 손익 (기록 데이터)",
    "EXP-009": "종목 간 모멘텀 (주 단위 재구성)",
    "EXP-010": "과거 호가로 지정가 왕복과 호가 신호 재검증",
    "EXP-011": "FOMC·CPI 발표 전후의 가격 움직임 (사건 연구)",
    "EXP-012": "날마다 다시 배우는 모형으로 왕복 시도 거르기",
    "EXP-013": "알트코인 거래대금 급증 돌파 (15분 봉)",
    "EXP-014": "바이낸스 가격의 초 단위 선행",
    "EXP-015": "차트 패턴 뒤의 손익",
    "EXP-016": "알트코인 일간 반전과 모멘텀 (유동성 그룹별)",
    "EXP-017": "선물 펀딩비 극단 뒤의 현물 수익률 (예측 연구)",
    "EXP-018": "원화 시장 신규 상장 직후의 수익률 (예측 연구)",
    "EXP-019": "김치 프리미엄 극단 뒤의 업비트 수익률 (예측 연구)",
    "EXP-020": "상장 후 약세가 끝나는 시점 (예측 연구)",
    "EXP-021": "펀딩비 수취의 일별 분포 (기술 통계)",
    "EXP-022": "알트코인 펀딩비의 지속성 (기술 통계)",
    "EXP-023": "선물 신규 상장 공매도 (BTC 헤지)",
    "EXP-024": "호가 단위 넓은 선물의 지정가 왕복",
    "EXP-025": "선물 신규 상장 공매도의 전진 기록",
    "EXP-026": "변동성으로 비중을 조절한 일봉 추세",
    "EXP-027": "결합 점수: 지표와 패턴 14개의 투표",
    "EXP-028": "만기 선물 베이시스와 이후 현물 수익률",
    "EXP-029": "결합 점수를 알트코인 16종목에 적용",
    "EXP-030": "선물 종목 간 모멘텀 매수·매도",
    "EXP-032": "공포·탐욕 지수 극단 뒤의 수익률 (예측 연구)",
    "EXP-033": "복권 선호: 최대 일수익률 매수·매도",
    "EXP-034": "어림수 가격을 넘은 뒤의 움직임 (예측 연구)",
    "EXP-035": "큰 청산 뒤의 수익률 (전진 기록)",
    "EXP-038": "결합 점수 매수·매도와 배율별 강제 청산 (선물 5종목)",
    "EXP-039": "종목 간 펀딩비 캐리 매수·매도",
    "EXP-041": "주 1회 펀딩비 캐리 (남는 종목 유지)",
    "EXP-042": "주 1회 펀딩비 캐리 (매주 동일가중)",
    "EXP-044": "주 1회 펀딩비 캐리 (동일가중, 바이비트 자료)",
    "EXP-045": "두 거래소 사이의 펀딩비 차이 (쌍 헤지)",
    "EXP-046": "현물 매수 + 무기한 매도 (펀딩비 상위)",
    "EXP-048": "현물 매수 + 무기한 매도 (펀딩비 양수인 동안 보유)",
    "EXP-050": "현물 매수 + 무기한 매도에 배율을 걸었을 때의 강제 청산",
    "EXP-051": "자기 대비 비정상 거래량 뒤의 다음 날 수익률 (예측 연구)",
    "EXP-052": "팔 수 있는 선물 시장에서의 같은 정렬 (예측 연구)",
    "EXP-053": "업비트 거래량 신호로 본 같은 코인의 선물 수익률 (예측 연구)",
    "EXP-054": "거래량이 튄 코인 하루 매도·나머지 매수 (비용·펀딩비 포함)",
    "EXP-056": "거래대금이 먼저 늘어난 15분 봉 뒤의 급등 비율과 다음 60분 (예측 연구)",
    "EXP-057": "선물 10배 모의 장부 규칙의 과거 시험 (30종목, 1배와 10배)",
    "EXP-059": "선물에서 차트 패턴 뒤의 손익 (하락형 매도, 상승형 매수)",
}


def liquidation_progress(directory: Path, now_ms: int | None = None) -> dict:
    """EXP-035 before its single run: how many events the terminal's own record holds so far. No price and no return is read."""
    from argus.experiments import exp035

    c = exp035.count(directory, now_ms=now_ms)
    rows = [{"market": "바이비트 5종목 (2027년~)", "rule": f"{name} 청산 급증 뒤 1·4·24시간 (15분 봉)", "kind": "사건 수 (수익률은 실행 때 계산)",
             "val": None, "trades": c["events"][side], "verdict": "데이터 부족"} for side, name in (("long", "매수 포지션"), ("short", "매도 포지션"))]
    return {"id": "EXP-035", "title": TITLES["EXP-035"], "generated_at": None, "final_run": False, "counts": {"데이터 부족": 2}, "rows": rows,
            "covered_share": c["covered_share"], "run_due": c["run_due"]}


def summary(root: Path, liquidation_dir: Path | None = None) -> list[dict]:
    """Verdict rows of every experiment with a result file, and the progress of the liquidation record while EXP-035 has none."""
    out = []
    for f in sorted(root.glob("EXP-*/results.json")):
        try:
            res = json.loads(f.read_text(encoding="utf-8"))
            exp_id = res["config"].get("id") or res["experiment"]
            rows = _rows(exp_id, res)
        except (ValueError, KeyError, TypeError):
            continue  # an unreadable result file is left out rather than shown half-parsed
        counts: dict = {}
        for r in rows:
            counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
        out.append({"id": exp_id, "title": TITLES.get(exp_id, ""), "generated_at": res.get("generated_at"),
                    "final_run": "final" in res.get("segments_run", []), "counts": counts, "rows": rows})
    if liquidation_dir is not None and all(x["id"] != "EXP-035" for x in out):
        try:
            out.append(liquidation_progress(liquidation_dir))
        except (OSError, ValueError, KeyError):
            pass  # an unreadable record leaves the progress row out; the experiment's own run reads it again and fails loudly
    return out
