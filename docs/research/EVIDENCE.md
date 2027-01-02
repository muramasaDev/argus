# EVIDENCE | 근거 등록부

확인 날짜: 2026-12-29. 이 문서는 ARGUS가 다루는 전략군의 근거와 반대 근거를 기록한다. 연구 결론과 ARGUS의 자체 변형 실험은 구분한다. 실험은 [EXPERIMENTS.md](EXPERIMENTS.md), 전략 명세는 [STRATEGIES.md](STRATEGIES.md)에 둔다.

## 1. 읽는 법

**근거 등급**

| 등급 | 뜻 |
|---|---|
| J | 심사를 거친 학술지 논문 |
| W | 워킹페이퍼 또는 기관 보고서 |
| P | 프리프린트 |
| D | 개발자 문서 또는 예제 코드 |
| H | 사용자 가설 또는 재량 매매 개념. 근거 없음, 탐색 가설로만 등록 |

**열람 범위**

- `전문`: 본문 전체를 읽었다.
- `초록`: 초록만 읽었다. 세부 파라미터는 추정하지 않는다.
- `요약 인용`: 검색 결과 요약만 보았다. 원문 대조 전까지 근거로 쓰지 않는다.

같은 연구의 여러 버전은 근거 1건으로 센다.

## 2. 출발 자료 5편

### E-01 Hudson & Urquhart, Technical trading and cryptocurrencies

- 등급 J. Annals of Operations Research 297, 191–220 (2021, 온라인 2019). DOI 10.1007/s10479-019-03357-1
- 열람: 전문. CentAUR 공개본(CC-BY) https://centaur.reading.ac.uk/85715/
- 데이터: 일봉. 비트코인 2종(CoinDesk 지수 2010-07-18부터, Bitstamp 2012-12-01부터), 라이트코인, 리플, 이더리움(CoinMarketCap). 표본 내 구간은 2017-12-31까지.
- 규칙: 14,919개. 이동평균, 필터, 지지·저항, 오실레이터(RSI), 채널 돌파의 5개 군. 군별 개수는 미확인.
- 다중검정(5절, 표 8): 정상 부트스트랩 p값에 Bonferroni, Holm, Benjamini–Hochberg, Benjamini–Yekutieli 적용. Bonferroni 5% 기준으로 유의한 규칙 비율은 CoinDesk 33.61%, Bitstamp 27.11%, 라이트코인 23.26%, 리플 20.35%, 이더리움 23.37%.
- 비용(6.2절, 표 6): 차감하지 않고 손익분기 비용만 보고. 범위 7.88~147.56bp, 비트코인 최대 66.41bp(CoinDesk), 57.51bp(Bitstamp).
- 표본 외(6.5절, 표 9): 자산별 표본 내 최고 규칙 1개를 2018년 1~6월에 적용. 비트코인은 연율 수익률 -0.0010(CoinDesk), -0.0091(Bitstamp)로 음수. 라이트코인, 리플, 이더리움은 양수(정확한 값은 미확인).
- 그 밖의 결과(6.3절, 표 7): 단순 수익률로 매수 후 보유를 이기는 규칙은 적고, Sortino와 Calmar로는 훨씬 많다.
- 한계: 표본 외 구간이 하락장 6개월 한 번이고 규칙도 1개다. 워크포워드가 없고 비용을 차감하지 않았다. 일봉 종가 기준이다.

**ARGUS가 읽는 방식.** 이 논문은 "기술적 규칙이 통하지 않는다"는 결과가 아니다. 표본 내에서는 다중검정 보정 후에도 다수 규칙이 유의했고, 표본 외에서 무너진 것은 비트코인뿐이다. 그 표본 외 검증도 얇다. 따라서 "BTC 표본 외 예측력 소실"은 약한 근거로 등록한다.

### E-02 Balcilar, Bouri, Gupta, Roubaud, Can volume predict Bitcoin returns and volatility?

- 등급 J. Economic Modelling 64, 74–81 (2017). DOI 10.1016/j.econmod.2017.03.019
- 열람: 전문(저자 최종 원고). https://repository.up.ac.za/bitstream/handle/2263/60028/Balcilar_Can_2017.pdf 출판본은 읽지 않았다.
- 데이터(4.1절): Bitstamp BTC/USD 일봉, 2011-12-19~2016-04-25, 1,587개 관측. 거래량은 추세 제거, 변동성은 수익률 제곱.
- 방법: 비모수 분위수 인과성 검정. 매매 규칙, 비용, 표본 외 예측은 없다.
- 수익률: 선형 Granger 검정은 예측력 없음(p = 0.2232). 분위수 검정은 0.24~0.66 구간에서 5% 유의(0.24~0.51은 일관되게, 0.66까지는 간헐적으로). 양 꼬리(급락, 급등 구간)에서는 예측력 없음.
- 변동성: 수익률 제곱 기준으로는 어느 분위수에서도 예측하지 못함. GARCH(1,1) 분산을 쓰면 대부분 분위수에서 예측한다(부록 A). 저자는 수익률 제곱 결과를 택했다.
- 한계: 단일 거래소, 2017년 이전 표본.

**ARGUS가 읽는 방식.** 이 논문은 거래량이 수익률 분포의 중간 구간에서 정보가 있다는 인과성 결과다. 특정 RVOL 임계값이나 거래량 필터의 매매 수익을 입증하지 않는다. B2, B4의 `RVOL ≥ 1.5`는 ARGUS의 자체 가설이다.

### E-03 Han, Kang, Ryu, Momentum in the Cryptocurrency Market

- 등급 J. Review of Asset Pricing Studies, 선공개 2026-10-13. DOI 10.1093/rapstu/raag011
- 열람: 게재본은 **초록만**. 초록의 결론은 "시계열 모멘텀 근거는 강하고 횡단면 모멘텀 근거는 거의 없다", "일별 시가평가를 하면 횡단면 모멘텀 포트폴리오 다수가 청산된다"이다.
- 아래 세부는 제목이 다른 워킹페이퍼(등급 W, 전문 열람)에서 가져왔다. 게재본 수치와 대조하지 못했다. https://acfr.aut.ac.nz/__data/assets/pdf_file/0009/918729/Time_Series_and_Cross_Sectional_Momentum_in_the_Cryptocurrency_Market_with_IA.pdf
  - 대상: 시가총액과 일 거래대금이 각각 100만 달러 이상인 CoinMarketCap 종목, 2013-12-28~2023-08-28, 일봉. 종목 수 5~784개.
  - 비용(3.2.3절): 거래당 15bp. 바이낸스 선물 시장가 주문 15,661,698건의 수수료, 호가 단위, 슬리피지에서 산출.
  - 청산 모델(3.2.4, 3.2.6절): 종가 기준 일별 시가평가, 교차 증거금, 유지 증거금 0. 저자는 종가 기준이 청산 위험을 여전히 과소평가한다고 적었다.
  - 시계열 모멘텀: 매수 쪽에서만 강함. 최고 조합은 28일 관찰, 5일 보유로 Sharpe 1.51(시장 0.84). 시장 하락 시 매도는 대부분 손실.
  - 횡단면 모멘텀: 21개 포트폴리오 중 5개 청산, 6개만 시장 초과. 수익은 매수 쪽에서 나오고 매도 쪽은 급등 위험을 진다.
  - 검정: 평균 수익률 t > 2인 포트폴리오는 10개지만 평균 로그수익률 t > 2는 3개뿐이다.
  - 한계(저자 명시): 표본 약 10년, 관찰·보유 기간 조합을 탐색했고 리밸런싱 요일에 민감하다.

### E-04 Albers, Cucuringu, Howison, Shestopaloff, Fragmentation, Price Formation, and Cross-Impact in Bitcoin Markets

- 등급 P. arXiv:2108.09750v1 (2021-08-22). https://arxiv.org/abs/2108.09750
- 열람: 전문.
- 데이터: 2021년 2월 거래대금 상위 14개 BTC 시장(Binance, Huobi, Okex, Bybit, Bitmex, FTX, Deribit의 현물, 무기한, 분기선물). 호가와 체결. 학습 2021-02-22~27, 검증 02-28과 03-01. **표본 1주일.**
- 모형: 미시구조 변수의 선형 모형으로 500ms, 1000ms 뒤 수익률 예측. 500ms 수익률 변동의 10~37%를 설명.
- 선후행(4.1절): 선행 상위 5개는 모두 Binance와 Huobi. Bybit, FTX, Bitmex 무기한이 후행. 시간 단위는 1초 미만.
- 수익성(4.2절, 표 6): 기본 수수료에서는 손익이 전부 음수. VIP 수수료(약 1.5~7.5bp)에서만 양수.
- 한계: 지연과 시장충격을 모형에 넣지 않았다고 저자가 명시. 최우선 호가 잔량이 1,000달러 미만인 경우가 많아 규모를 키우기 어렵다. FTX는 이후 파산했다.

### E-05 Schmeling, Schrimpf, Todorov, Crypto carry

- 등급 W. BIS Working Paper 1087 (2023-04). https://www.bis.org/publications/working-paper-1087-crypto-carry
- 열람: 전문.
- 데이터(2.1절): BTC, ETH 일별, 2019-03~2022-01. Binance, OKEx, FTX, Huobi, BitMEX, Deribit, CME의 1개월·3개월 **만기선물** 베이시스.
- **이 논문은 만기선물만 다룬다.** 본문에 무기한선물과 펀딩비가 나오지 않는다. 무기한선물 펀딩 캐리의 근거로 인용하지 않는다.
- 크기: 거래소 평균 연 약 10%, 최대 연 60%.
- 원인: 금리차로는 거의 설명되지 않는다. 레버리지를 찾는 추세 추종 소액 투자자의 수요와 부족한 차익거래 자본이 주된 원인이다.
- 현물 매수·선물 매도(표 5, CME 1개월 BTC): Sharpe 약 0.6, 거래비용과 조달비용 차감 전. 10배 레버리지에서는 표본 월의 절반 이상에서 선물 쪽이 청산됐을 것이다(그림 5).
- 폭락 위험(표 6, 8): 캐리가 10% 오르면 매도 청산이 44% 늘어난다고 예측한다.
- 한계: 표본이 3년 미만이고 2022년 폭락 전에 끝난다. 비용을 차감하지 않았다.

## 3. 후속 검증과 반대 근거

아래는 대부분 **초록만** 읽었다. 기간과 비용 등 세부는 원문 대조 전까지 미확인이다.

### 기술적 매매 규칙

| ID | 출처 | 등급, 열람 | 시장, 기간 | 결과 |
|---|---|---|---|---|
| E-06 | Gerritsen 외 (2020), The profitability of technical trading rules in the Bitcoin market, Finance Research Letters 34. DOI 10.1016/j.frl.2019.08.011 | J, 초록 | BTC 일봉, 2010-07~2019-01 | 가격 범위 돌파 규칙이 예측력을 보이고 부트스트랩 Sharpe로 매수 후 보유를 이긴다. 주로 강한 추세장에서. 비용 반영 여부 미확인 |
| E-07 | Corbet 외 (2019), The effectiveness of technical trading rules in cryptocurrency markets, FRL 31. DOI 10.1016/j.frl.2019.04.027 | J, 초록 | BTC 고빈도, 기간 미확인 | 이동평균 규칙을 지지. 매수 신호가 매도 신호보다 낫다 |
| E-08 | Detzel 외 (2021), Learning and predictability via technical analysis, Financial Management 50(1). DOI 10.1111/fima.12310 | J, 초록 | BTC 일봉, 기간 미확인 | 가격 대 이동평균 비율이 표본 내외에서 수익률을 예측한다 |
| E-09 | Grobys, Ahmed, Sapkota (2020), Technical trading rules in the cryptocurrency market, FRL 32. DOI 10.1016/j.frl.2019.101396 | J, 초록 | 거래 상위 11종목 일봉, 2016~2018 | 20일 이동평균이 최고. 비트코인을 뺀 초과수익 연 8.76% |

**충돌 정리**

- E-08은 BTC 표본 외 예측력이 있다고 하고 E-01은 없다고 한다. 규칙 집합과 기간이 다르며 정확한 기간은 미확인이다.
- E-09의 결과가 "비트코인 제외"인 점은 E-01의 비트코인과 알트코인 차이와 맞는다.
- 긍정적 결과의 표본은 모두 2019년 초 이전에 끝난다. 2019년 이후 재검증은 찾지 못했다.

### 모멘텀

| ID | 출처 | 등급, 열람 | 시장, 기간 | 결과 |
|---|---|---|---|---|
| E-10 | Liu & Tsyvinski (2021), Risks and Returns of Cryptocurrency, Review of Financial Studies 34(6) | J, 워킹페이퍼 초록 | BTC, XRP, ETH | 강한 시계열 모멘텀 |
| E-11 | Liu, Tsyvinski, Wu (2022), Common Risk Factors in Cryptocurrency, Journal of Finance 77(2). DOI 10.1111/jofi.13119 | J, 초록 | 횡단면, 기간 미확인 | 시장, 규모, 모멘텀 요인이 10개 롱숏 전략을 설명 |
| E-12 | Grobys & Sapkota (2019), Cryptocurrencies and momentum, Economics Letters 180. DOI 10.1016/j.econlet.2019.03.028 | J, 초록 | 143종목, 2014~2018 | 유의한 모멘텀 수익 없음 |
| E-13 | Shen, Urquhart, Wang (2020), A three-factor pricing model for cryptocurrencies, FRL 34. DOI 10.1016/j.frl.2019.07.021 | J, 초록 | 1,700종목 이상, 2013-04~2019-03 | 모멘텀이 아니라 반전. 소형 종목에서 더 강함 |
| E-14 | Ammann 외 (2022), Survivorship and Delisting Bias in Cryptocurrency Markets, St. Gallen 대학 저장소 | W(심사 전), 초록 | 3,904종목, 2014~2021 | 편향 보정 후 1주 모멘텀과 수익률의 양의 관계 없음 |
| E-15 | Grobys, Sandretto, Äijö (2026), On survivor cryptocurrency momentum, FRL 92 | J, 요약 인용 | 주간 | 생존 종목에서 모멘텀 없음. 원문 미확인 |

**충돌 정리.** E-11은 횡단면 모멘텀을 찾았고 E-12는 없다고 하며 E-13은 반전을 찾았다. 차이는 종목 범위(대형 대 소형), 기간, 생존 편향 처리에 있다. E-03은 현실적인 청산을 넣으면 횡단면 모멘텀이 거의 사라진다고 본다. 초록 수준에서는 비용 처리를 비교할 수 없다.

### 거래량

- E-16 Bouri, Lau, Lucey, Roubaud (2019), Trading volume and the predictability of return and volatility in the cryptocurrency market, FRL 29. DOI 10.1016/j.frl.2018.08.015. 등급 J, 초록. 7종목 일봉. 거래량이 **극단** 수익률을 Granger 인과한다. 변동성은 3종목에서, 변동성이 낮을 때만 예측한다.
- **E-02와 충돌.** E-02는 중간 분위수에서만, E-16은 꼬리에서 예측력을 찾았다. 종목, 기간, 검정 방법이 다르다.
- **찾지 못한 것.** 거래량으로 확인한 돌파를 매매 규칙으로 만들어 비용 차감 후 검증한 연구는 찾지 못했다. Granger 인과성은 매매 수익이 아니다. EXP-001의 가설은 직접 근거가 없는 탐색 가설이다.

## 4. 과최적화 검증 방법론

| ID | 출처 | 열람 | 처방 |
|---|---|---|---|
| M-01 | Bailey & López de Prado (2014), The Deflated Sharpe Ratio, Journal of Portfolio Management | 저자 PDF 앞부분 | 시도 횟수, 시도 간 Sharpe 분산, 표본 길이, 왜도, 첨도로 관측 Sharpe를 깎는다 |
| M-02 | Bailey, Borwein, López de Prado, Zhu, The probability of backtest overfitting, Journal of Computational Finance | 초록, 권호 미확인 | 조합 대칭 교차검증으로 과최적화 확률을 추정. 단순 홀드아웃은 신뢰하기 어렵다 |
| M-03 | White (2000), A Reality Check for Data Snooping, Econometrica 68(5). DOI 10.1111/1468-0262.00152 | 초록 | 탐색으로 고른 최고 모형이 기준 대비 우월하지 않다는 가설을 검정 |
| M-04 | Hansen (2005), A Test for Superior Predictive Ability, Journal of Business & Economic Statistics 23 | 서지 정보만 | Reality Check보다 검정력이 높다는 설명은 미확인 |
| M-05 | Harvey, Liu, Zhu (2016), …and the Cross-Section of Expected Returns, Review of Financial Studies 29(1). DOI 10.1093/rfs/hhv059 | 초록 | 다중검정 아래에서 새 요인은 t 통계량 3.0 초과가 필요 |

## 5. 공개 구현

라이선스 결정: ARGUS의 MIT는 임의로 정한 것이며 필요하면 바꾼다. GPL-3.0 코드를 복사하거나 가져다 쓰면 ARGUS도 GPL-3.0으로 바꾸고 같은 변경에서 `LICENSE`를 고친다.

| ID | 저장소 | 확인 SHA | 라이선스 | 확인 내용 |
|---|---|---|---|---|
| C-01 | [freqtrade-strategies](https://github.com/freqtrade/freqtrade-strategies) `user_data/strategies/Strategy001.py` | 파일 최종 변경 `6fce5f3` (2023-07-15), 저장소 `0e5cccc` | GPL-3.0 | 아래 참조 |
| C-02 | [TA-Lib](https://github.com/TA-Lib/ta-lib) | `38e2d86` | BSD-3-Clause | 아래 참조 |
| C-03 | [vectorbt](https://github.com/polakowo/vectorbt) | `68f943b` | **미확인**(GitHub가 판별하지 못함) | 아래 참조 |
| C-04 | [hftbacktest](https://github.com/nkaz001/hftbacktest) | `5f3ec40` | MIT | 아래 참조 |
| C-05 | [freqtrade](https://github.com/freqtrade/freqtrade) lookahead-analysis | `a174483` | GPL-3.0 | 아래 참조 |

### C-01 Strategy001 (소스 전체 확인)

- 지표: `ta.EMA` 20, 50, 100. `qtpylib.heikinashi`의 시가와 종가.
- 진입: EMA20이 EMA50을 상향 돌파, 하이킨아시 종가 > EMA20, 하이킨아시 양봉.
- 청산 신호: EMA50이 EMA100을 **상향** 돌파, 하이킨아시 종가 < EMA20, 하이킨아시 음봉.
- 실행 설정: 주기 `5m`. ROI는 즉시 5%, 20분 뒤 4%, 30분 뒤 3%, 60분 뒤 1%. 손절 -10%. `exit_profit_only = True`라서 청산 신호는 수익 중일 때만 작동한다. 추적 손절은 꺼져 있다. 진입과 청산은 지정가, 손절은 시장가.
- 구현상 주의:
  - 청산 신호는 상승 교차에 음봉을 요구해 발생이 드물 것으로 보인다. 실제 청산은 ROI와 손절이 대부분 결정할 가능성이 높다. 재현 실험에서 청산 사유별 건수를 센다.
  - 하이킨아시는 합성 가격이다. 체결 가격으로 쓰지 않는다.
  - 저장소에 이 전략의 테스트와 성과 주장은 없다. 교육용 예제이며 수익성 근거가 아니다(등급 D).

### C-02 TA-Lib (소스 확인)

- EMA 초기값: 기본은 처음 N개 값의 단순평균. `main`에는 첫 봉으로 시작하는 변형(`TA_EMAVariation_FIRST_BAR_SEED`)이 있다. MetaStock 호환 변형은 0.8.1에서 제거됐다.
- 불안정 구간: 재귀 지표가 수렴하도록 앞부분 출력을 버리는 구간. 파이썬 래퍼의 기본값은 0이다.
- 결측: 준비 구간은 NaN으로 출력. 입력의 NaN은 출력 끝까지 전파된다(pandas rolling과 다름).
- 영향: 기본값 0에서는 EMA와 RSI의 초기값이 데이터 시작 위치에 좌우된다. ARGUS는 TA-Lib 버전과 불안정 구간을 고정하고 자체 계산과 대조 테스트를 둔다.

### C-03 vectorbt `Portfolio.from_signals` (소스 확인)

- 기본 체결가는 **같은 봉 종가**다(`price = np.inf`). 종가로 만든 신호는 한 봉 미뤄야 한다고 소스가 직접 경고한다.
- 같은 봉에 진입과 청산이 함께 나오면 기본으로 둘 다 무시한다.
- 손절: 진입한 봉에서는 처리하지 않는다. 같은 봉의 다른 신호보다 먼저 실행한다. `high`와 `low`를 넘기지 않으면 시가와 종가에서 유도하므로 봉 안의 손절 도달을 놓친다.
- 영향: ARGUS의 "신호 다음 봉 시가 체결" 규칙과 기본값이 다르다. 쓰더라도 대량 탐색 용도로 한정하고, 체결 가정을 명시적으로 덮어쓴 뒤 자체 시뮬레이터와 결과를 대조한다.

### C-04 hftbacktest (README와 문서 확인)

- 대기열 모형: 보수적 모형(`RiskAdverseQueueModel`), 확률 모형(`ProbQueueModel`), L3 모형.
- 지연: 피드 지연은 데이터의 거래소 시각과 수신 시각 차이에서 온다. 주문 지연은 진입과 응답으로 나뉜다.
- 데이터: L2 호가와 체결 틱이 필요하다. L3는 README에는 있으나 체결 문서는 L2만 지원한다고 적어 서로 다르다.
- 한계: 시장충격 없음. 실거래 결과와 대조하라고 문서가 권한다.
- 영향: 호가와 체결 데이터를 직접 수집하기 전에는 쓸 수 없다. 관련 실험은 `BLOCKED_DATA`다.

### C-05 Freqtrade lookahead-analysis (문서 확인)

- 방식: 전체 기간 백테스트와 잘라낸 데이터의 백테스트를 비교해 지표 값과 진입·청산이 달라지는지 본다. 전략 코드는 읽지 않는다.
- 한계: 발생하지 않은 신호는 검증하지 못한다(거짓 음성). 종목 목록에 의존하는 전략, 지정가 주문, 사용자 지정 체결가는 거짓 양성을 낸다.
- 영향: ARGUS는 같은 원리의 테스트(일괄 계산과 한 봉씩 계산 일치, 미래 데이터 변경 시 과거 신호 불변)를 자체로 둔다. 미발생 신호는 합성 데이터로 강제 발생시켜 따로 검증한다.

## 6. 비체계적 위험

시장 전체 하락(체계적 위험)과 별개로, 특정 거래소·종목·결제 수단에서만 생기는 위험이다. 분산으로 줄일 수 있지만 백테스트에는 잘 드러나지 않는다.

| ID | 위험 | 출처 | 등급, 열람 | 핵심 결과 |
|---|---|---|---|---|
| R-01 | 자전거래로 부풀린 거래량 | Cong, Li, Tang, Yang, Crypto Wash Trading, arXiv 2108.10984; Management Science 69(11) (2023) | P 초록 | 29개 거래소. 비규제 거래소 보고 거래량의 평균 70% 이상이 자전거래 |
| R-02 | 상장폐지와 생존 편향 | Ammann 외 (2022), E-14 | W, 초록 | 연율 편향이 시총가중 0.93%, 동일가중 62.19% |
| R-03 | 거래소 파산 | Vidal-Tomás, Briola, Aste, arXiv 2302.11371. DOI 10.1016/j.physa.2023.129044 | P 초록 | 테라·루나 붕괴가 FTX 유동성을 깎았고 FTX는 자체 토큰 FTT에 의존했다 |
| R-04 | 스테이블코인 디페깅 | Du, Sonawane, Watsky, FEDS Note (2025-12-17) | 전문 | SVB에 준비금 33억 달러가 묶여 USDC가 86센트까지 하락. 주말 동안 상환이 멈춰 2차 시장 매도만 가능했다 |
| R-05 | 거래소 장애 | Morin & Moore, How Cryptocurrency Exchange Interruptions Create Arbitrage Opportunities | 전문, 게재처·연도 미확인 | Bitfinex 장애 중 가격이 다른 시장과 벌어지고 주문이 묶인다 |

**구현 영향**

- 거래량 지표(RVOL, OBV 등)는 거래소가 보고한 값에 의존한다. 거래소 선택이 곧 데이터 품질 결정이다(R-01).
- 종목을 여럿 다루는 실험은 당시 상장 목록과 상장폐지 이력이 없으면 결론을 생존 종목으로 한정한다(R-02).
- 리스크 모듈은 시장 위험과 따로 거래소 한도, 종목 한도, 기준통화 위험, 장애 시 신규 진입 차단을 둔다. 상세는 [STRATEGIES.md](STRATEGIES.md) 5절.
- 백테스트 보고서는 종목별 성과와 최악 구간을 따로 내서 한 종목이 결과를 좌우하는지 보인다.

## 7. 미확인 목록

- E-03 게재본의 세부 수치(워킹페이퍼와 대조 필요).
- E-06~E-13, E-16의 본문(기간, 비용, 표본 외 검증).
- E-15 원문.
- E-01의 규칙군별 개수와 알트코인 표본 외 수치.
- vectorbt 라이선스 원문.
- 업비트 공식 API 명세(봉 경계 시각, 과거 봉 제공 범위, 수수료, 최소 주문, 호가 단위)와 거래지원 종료·입출금 정지 이력. 거래소가 확정되면 확인한다.
- 2019년 이후 기술적 규칙 재검증 연구, 거래량 확인 돌파의 비용 차감 후 검증 연구는 찾지 못했다.
