<p>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="src/argus/live/static/brand/svg/argus-original-dark.svg">
    <img src="src/argus/live/static/brand/svg/argus-original-light.svg" width="252" height="60" alt="ARGUS">
  </picture>
</p>

# argus
Argus(아르고스)는 업비트 원화 시장의 매매 규칙을 검증하고, 검증을 통과한 규칙만 자동으로 매매하기 위한 시스템입니다. 가설과 판정 기준을 결과를 보기 전에 등록하고, 수수료와 체결 비용을 넣은 뒤에도 남는 규칙만 모의투자로 넘깁니다.

## 현재 상태

연구 단계입니다. 지금까지 사전 기준을 통과한 전략은 없으며, 실주문 경로는 승인된 전략이 없어 잠겨 있습니다. 주문 코드는 소액 왕복 연결 시험에만 쓰였습니다([docs/GO_LIVE.md](docs/GO_LIVE.md)).

- 연구 문서: [docs/research](docs/research) (근거, 전략, 실험, 업비트 명세)
- 실험 보고서: [docs/experiments](docs/experiments)
- 개발 절차 문서: [docs/process](docs/process) (요구사항, 설계, API, 시험, 형상관리, 보안, 운영)
- 실행에는 [uv](https://docs.astral.sh/uv/)가 필요합니다.

```bash
uv sync
uv run pytest                 # 네트워크 없이 도는 테스트
uv run argus fetch            # 업비트 KRW-BTC, KRW-ETH 15분·5분 봉 수집 (이어받기)
uv run argus validate         # 결측, 중복, 봉 경계, OHLC 검사
uv run argus stream           # 체결과 호가 기록, Ctrl+C로 종료
uv run argus exp001           # 데이터 검증 → EXP-001 실행 → 보고서 생성
uv run argus exp002           # Strategy001 규칙 재구현 (5분 봉)
uv run argus exp003           # 돌파 규칙을 1시간·4시간 봉에
uv run argus exp004           # 기록한 호가·체결로 신호 예측력 측정
uv run argus exp005           # 일봉 추세 규칙
uv run argus exp006           # 이동평균 길이 민감도
uv run argus exp007 --fetch   # 같은 규칙을 다른 KRW 종목 16개에
uv run argus hurdle           # 보유 기간별 비용 장벽
uv run argus spreads          # 전 종목 스프레드 조사 (약 5분)
uv run argus ready            # 실거래까지 남은 조건 점검 (읽기 전용)
# 기록기 상시 실행(PC 작업 스케줄러, 서버 systemd): docs/RECORDER.md
# 실거래 전환 절차와 잠금 장치: docs/GO_LIVE.md (현재 잠김)
uv run argus exp008           # 지정가 왕복을 기록 데이터로 재생
uv run argus exp009 --fetch   # 종목 간 모멘텀 (전 종목 일봉)
uv run argus exp010           # 과거 호가(Tardis 무료일)로 지정가 왕복과 호가 신호 재검증
uv run argus exp011           # FOMC·CPI 발표 전후의 가격 움직임 (사건 연구)
uv run argus exp012           # 날마다 다시 배우는 모형으로 왕복 시도 거르기
uv run argus exp013           # 알트코인 거래대금 급증 돌파 (15분 봉)
uv run argus exp014           # 바이낸스 가격의 초 단위 선행
uv run argus exp015           # 차트 패턴 뒤의 손익
uv run argus exp016           # 알트코인 일간 반전과 모멘텀
uv run argus exp017 --fetch   # 선물 펀딩비 극단 뒤의 현물 수익률
uv run argus exp018           # 원화 시장 신규 상장 직후의 수익률
uv run argus exp019 --fetch   # 김치 프리미엄 극단 뒤의 업비트 수익률
uv run argus exp020           # 상장 후 약세가 끝나는 시점
uv run argus exp021           # 펀딩비 수취의 일별 분포 (기술 통계)
uv run argus exp022 --fetch   # 알트코인 펀딩비의 지속성 (기술 통계)
uv run argus exp023 --fetch   # 선물 신규 상장 공매도 (BTC 헤지, 펀딩비 포함)
uv run argus exp024 --fetch   # 호가 단위 넓은 선물의 지정가 왕복 (메이커 수수료)
uv run argus exp025 --fetch   # 선물 신규 상장 공매도의 전진 기록 (2027년 상장분, 100건 전에는 건수만)
uv run argus exp026           # 변동성으로 비중을 조절한 일봉 추세
uv run argus exp027           # 결합 점수: 지표와 패턴 14개의 투표
uv run argus exp028           # 만기 선물 베이시스와 이후 현물 수익률
uv run argus exp029           # 결합 점수를 알트코인 16종목에 적용
uv run argus exp030           # 선물 종목 간 모멘텀 매수·매도 (상장폐지 종목 포함)
uv run argus exp032           # 공포·탐욕 지수의 극단 상태 뒤의 수익률 (예측 연구)
uv run argus exp033           # 복권 선호: 최대 일수익률 상위 매수·하위 매도
uv run argus live             # 모의투자 터미널, http://127.0.0.1:8787
```

## 지금까지의 실험

실험마다 가설, 데이터, 비용, 판정 기준을 [docs/research/EXPERIMENTS.md](docs/research/EXPERIMENTS.md)에 먼저 적어 커밋하고 그 뒤에 실행합니다. 개발 구간은 2018 ~ 2023년, 검증 구간은 2024 ~ 2025년이며 2026년은 마지막 확인용으로 한 번도 쓰지 않았습니다. 실패한 실험도 지우지 않습니다.

| 실험 | 가설 | 결과 |
|---|---|---|
| EXP-001 ~ 003 | 가격 돌파와 거래량·추세 필터 (5분 ~ 4시간 봉) | 기각 또는 근거 부족 |
| EXP-004, 008, 010, 012 | 호가 불균형·체결 흐름 신호, 지정가 왕복 | 신호에 예측력은 있으나 수수료를 넘지 못함. 기각 또는 데이터 부족 |
| EXP-005 ~ 007 | 일봉 추세 규칙과 다른 종목으로의 확장 | 근거 부족, 다른 종목에서 지지되지 않음 |
| EXP-009 | 종목 간 주 단위 모멘텀 | 기각 |
| EXP-011 | FOMC·CPI 발표 전후의 움직임 | 12칸 중 패턴 지지 2, 나머지 근거 부족 |
| EXP-014 | 바이낸스 가격의 초 단위 선행 | 선행은 있으나 비용 차감 후 음수. 기각 또는 데이터 부족 |
| EXP-016 | 알트코인 일간 반전·모멘텀 | 4칸 모두 기각 |
| EXP-017 | 선물 펀딩비 극단 뒤의 현물 수익률 | 지지된 칸 없음 |
| EXP-018 | 원화 시장 신규 상장 직후의 수익률 | 3칸 모두 패턴 지지: 상장 뒤 30일간 BTC 대비 평균 −23%. 매수 회피의 근거 |
| EXP-022 | 알트코인 펀딩비: 전달 상위 5종목을 달마다 교체 | 지속성 지지(전체 평균 대비 월 +0.8%p). 비용 후 연 +5.0%로 BTC·ETH 유지(+8.5%)보다 낮다 |
| EXP-023 | 선물 신규 상장을 둘째 날 공매도 + BTC 매수, 7·30일 보유 | 근거 부족 4. 평균은 양수(+1.1 ~ +5.3%)이나 0과 구별되지 않는다. 손절 없이는 한 건이 명목 금액의 수십 배를 잃는다 |
| EXP-024 | 한 틱이 5bp 이상인 무기한 선물에서 지정가 왕복 (메이커 수수료 왕복 4bp) | 기각. 검증 18개 종목·날 전부 음수, 왕복당 −11.5bp. 시간 초과 청산이 −56bp |
| EXP-025 | EXP-023의 30일·손절 칸을 고정해 2027년 상장분으로 한 번 판정 | 대기 중(0 / 100건). 100건 전에는 손익을 계산하지 않는다 |
| EXP-021 | 펀딩비 수취(현물 매수 + 선물 매도)의 일별 분포 | 판정 없음. 양수인 날 89 ~ 90%, 자본 대비 연율은 2021년 20%대에서 2025년 3%대로 줄었다 |
| EXP-020 | 상장 후 약세가 끝나는 시점 (기존 종목 대비) | 121 ~ 181일 구간 지지(−14%), 61 ~ 121일은 근거 부족. 제외 기간을 180일로 |
| EXP-019 | 김치 프리미엄 극단 뒤의 업비트 수익률 | 지지된 칸 없음. 프리미엄은 되돌아오지만 현물만으로는 가격 변동에 묻힘 |
| EXP-013 | 알트코인 거래대금 급증 돌파 (15분 봉) | 기각. 건당 평균 −0.6 ~ −0.7% |
| EXP-015 | 차트 패턴(하모닉, 이중 바닥, 역헤드앤숄더) 뒤의 손익 | 기각 5, 데이터 부족 1. 무작위 진입과 유의한 차이 없음 |
| EXP-026 | 일봉 추세 규칙의 비중을 변동성에 맞춰 조절 | BTC 근거 부족, ETH 기각 |
| EXP-027 | 지표와 패턴 14개를 다섯 묶음으로 투표시킨 결합 점수 (BTC, ETH) | 근거 부족 4. 두 구간 양수이고 낙폭은 줄지만 0과 구별되지 않는다. 터미널 모의 계좌의 기본 규칙으로만 쓴다 |
| EXP-028 | 분기 선물 베이시스가 30·90일 뒤 현물 수익률을 예측하는가 | 근거 부족 4. 겹치는 기간의 음의 관계가 표본 밖에서 사라졌다 |
| EXP-029 | 결합 점수를 알트코인 16종목에 그대로 적용 | 확장 불가. 기각 13, 근거 부족 3, 검증 구간 연율 중앙값 −24.7% |
| EXP-030 | 바이낸스 USDT 무기한에서 14일 수익률 상위 매수·하위 매도, 7일 보유 (상장폐지 종목 포함, 펀딩비 반영) | 근거 부족. 표본 밖 순 연율 +2.6%(p 0.82), 비용 두 배에서 −12.9% |
| EXP-032 | 공포·탐욕 지수가 극단 공포·극단 탐욕인 날 뒤의 BTC·ETH 7일·30일 수익률 (예측 연구) | 지지된 칸 없음. 극단 공포 뒤의 수익률은 나머지 날보다 높지 않고 낮았다(유의하지 않음) |

모의투자 후보로 넘어간 전략은 0개입니다. 알트코인을 자동으로 매매할 근거는 아직 없습니다.

모의투자 터미널 설명은 [docs/TERMINAL.md](docs/TERMINAL.md)에, 화면의 토큰과 컴포넌트 규칙은 [docs/DESIGN_SYSTEM.md](docs/DESIGN_SYSTEM.md)에 있습니다. 터미널은 실제 주문을 보내지 않습니다.

데이터는 `data/`에 저장되며 저장소에 올리지 않습니다.
