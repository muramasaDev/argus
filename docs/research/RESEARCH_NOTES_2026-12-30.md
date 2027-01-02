# 리서치 노트 2026-12-30 — 파생상품 데이터, 알트코인 가설, 차트 패턴 근거

작성 기준일: 2026-12-30 (KST). 대상: 업비트 KRW 현물(공매도 불가, 편도 수수료 0.05%).

이 문서는 검증해 볼 항목의 목록이다. 매매 권고가 아니다.

표기 규칙

- [문서] = 공식 문서 페이지를 열어 확인함.
- [실측] = 키 없이 공개 엔드포인트를 직접 호출해 응답을 확인함(2026-12-30).
- [본문] = 논문 PDF 본문을 내려받아 해당 구절을 확인함.
- [초록] = 초록 페이지만 확인함. 표본·효과 크기·비용 처리의 세부는 본문 확인 전까지 쓰지 않는다.
- 미확인 = 페이지를 열지 못했거나 근거를 찾지 못함. 4절에 모아 둠.

---

## 1. 무료 파생상품·시장 구조 데이터

### 1.0 먼저 알아둘 한계

- 업비트는 현물 전용이다. 아래 데이터는 모두 다른 거래소(바이낸스·바이비트·OKX·데리빗)의 무기한/선물 시장에서 나온다. 업비트 가격에 대한 외부 신호일 뿐이고, 업비트 참여자의 포지션이나 청산을 보여 주지 않는다.
- 업비트 상장 알트코인 중 해외 무기한 선물이 없는 종목은 이 데이터가 아예 없다. 종목별 커버리지는 따로 대조해야 한다(미실시).
- 거래소가 공개하는 청산 스트림은 전수 기록이 아니다(바이낸스는 1초 구간당 심볼별 1건, OKX는 문서에 전체가 아님을 명시). 합계 금액으로 쓰면 과소 집계된다.

### 1.1 "청산 히트맵/청산 맵"이 실제로 무엇인가

- 상용 사이트의 청산 히트맵은 실제 청산 체결 기록이 아니라 추정치다. Coinglass 히트맵 페이지의 설명에 따르면 거래소 미결제약정과 흔히 쓰이는 레버리지 배수를 가정해, 가격대별로 강제 청산될 포지션 규모를 모형으로 계산한다. 캔들은 실제 체결가이지만 청산 밴드와 밝기는 모형 출력이다. 같은 페이지가 스스로 밝힌 한계: 호가창의 실제 주문이 아님, 추세·뉴스·유동성을 반영하지 않음, 밝기는 한 차트 안의 상대값이라 종목 간 비교 불가, 직접 매매 신호로 쓰지 말 것. [문서] https://www.coinglass.com/LiquidationHeatMap/DEEPSEEK
- Coinglass API 문서도 히트맵 엔드포인트를 시장 데이터와 여러 레버리지 배수로 청산 수준을 계산한 것이라고 설명하며, 모형 내부(레버리지 구간, OI 배분 방식)는 공개하지 않는다. [문서] https://docs.coinglass.com/reference/liquidation-heatmap
- 따라서 정직하게 만들 수 있는 것은 두 가지로 구분된다.
  1. 실제 청산 체결 테이프: 바이낸스·바이비트·OKX 웹소켓을 직접 수집. 과거분은 없으므로 수집 시작일부터만 쌓인다.
  2. 추정 청산 밀도: 5분 단위 OI 증감(바이낸스 metrics)과 그 시점 가격으로 "신규 진입 물량"을 근사하고, 가정한 레버리지 배수별 청산가를 계산해 가격대에 누적. 레버리지 분포와 롱/숏 구분은 관측되지 않으므로 전부 가정이다. 화면에는 "추정(가정 레버리지 기반)"이라고 표시해야 하며, 예측력은 별도 검증 전까지 없다고 본다.
- 호가창 히트맵: 업비트 자체 호가는 업비트 웹소켓으로 직접 기록해 만들 수 있다(과거분 없음). 바이낸스 선물은 data.binance.vision의 bookDepth 파일이 ±1~5% 구간 누적 잔량 스냅샷을 제공하나, 가격 단위별 전체 호가는 아니다(아래 1.2).

### 1.2 Binance USDⓈ-M 선물

공통: 기본 URL `https://fapi.binance.com`. 아래 시장 데이터는 키 없이 호출됨 [실측].

| 항목 | 엔드포인트 | 반환 | 무료 과거 깊이 | 제한 | 확인 |
|---|---|---|---|---|---|
| 강제청산 스트림(전체) | WS `wss://fstream.binance.com/market/ws/!forceOrder@arr` | 이벤트 `forceOrder`: 심볼, 방향, 수량, 가격, 평균가, 상태, 체결 시각 | 없음(실시간만) | 1000ms 갱신. 심볼별로 1초 구간 내 1건만 스냅샷으로 전송 | [문서] https://developers.binance.com/docs/derivatives/usds-margined-futures/websocket-market-streams/All-Market-Liquidation-Order-Streams · [실측] 40초 동안 15건 수신 |
| 강제청산 스트림(심볼별) | `<symbol>@forceOrder` (같은 `/market` 경로) | 위와 동일 | 없음 | 1000ms | 같은 문서 페이지 |
| 현재 OI | `GET /fapi/v1/openInterest?symbol=` | 현재 미결제약정 | 현재값만 | 문서 페이지 개별 확인 못함(미확인) | [실측] 200 응답 |
| OI 통계 | `GET /futures/data/openInterestHist` (symbol, period 5m~, limit ≤500) | sumOpenInterest, sumOpenInterestValue, timestamp | 최근 1개월만 | IP당 5분 1000회, 가중치 0 | [문서] https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Open-Interest-Statistics · [실측] 1개월보다 오래된 startTime은 -1130 오류 |
| 펀딩 이력 | `GET /fapi/v1/fundingRate` (limit ≤1000) | fundingRate, fundingTime, markPrice | 전체(BTCUSDT 2019-09-10부터 반환됨) | limit ≤200이면 IP당 5분 500회(fundingInfo와 공유), 초과 시 5분 100회 | [문서] https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Get-Funding-Rate-History · [실측] |
| 롱/숏 계정 비율 | `GET /futures/data/globalLongShortAccountRatio` (limit ≤500) | longShortRatio, longAccount, shortAccount | 최근 30일만 | IP당 5분 1000회 | [문서] https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Long-Short-Ratio · [실측] |
| 상위 트레이더 포지션 비율, 테이커 매수/매도량 | `/futures/data/topLongShortPositionRatio`, `/futures/data/takerlongshortRatio` | 비율·거래량 | 문서 미확인 | 문서 미확인 | [실측] 200 응답만 확인 |
| 프리미엄 지수 | `GET /fapi/v1/premiumIndex` | markPrice, indexPrice, lastFundingRate, nextFundingTime | 현재값 | 문서 미확인 | [실측] |

주의 사항

- 웹소켓 경로가 바뀌었다. 바이낸스 공지에 따르면 선물 웹소켓이 `/public`, `/market`, `/private`로 분리되었고 기존 URL은 2026-04-23 이후 폐지된다. 청산 스트림은 `/market` 소속이다. [문서] https://developers.binance.com/docs/derivatives/usds-margined-futures/websocket-market-streams/Important-WebSocket-Change-Notice · [실측] 기존 경로 `wss://fstream.binance.com/ws/!forceOrder@arr`는 연결은 되나 40초간 0건, `/market/ws/` 경로는 15건.
- REST `GET /fapi/v1/allForceOrders`는 404 [실측]. 공개 REST로 과거 청산을 받을 방법은 확인되지 않았다.

과거 파일(data.binance.vision) — 버킷 목록을 직접 조회해 확인 [실측]

- 목록 조회 URL 형식: `https://s3-ap-northeast-1.amazonaws.com/data.binance.vision?delimiter=/&prefix=data/futures/um/daily/<type>/<SYMBOL>/`
- 파일 URL 형식: `https://data.binance.vision/data/futures/um/daily/<type>/<SYMBOL>/<SYMBOL>-<type>-YYYY-MM-DD.zip` (+ `.CHECKSUM`)
- UM daily 유형: aggTrades, bookDepth, bookTicker, indexPriceKlines, klines, markPriceKlines, metrics, premiumIndexKlines, trades. UM monthly에는 fundingRate가 추가로 있음.
- `metrics`: 5분 간격(하루 288행). 열: create_time, symbol, sum_open_interest, sum_open_interest_value, count_toptrader_long_short_ratio, sum_toptrader_long_short_ratio, count_long_short_ratio, sum_taker_long_short_vol_ratio. BTCUSDT는 2020-09-01부터, SOLUSDT·DOGEUSDT는 2021-12-01부터, 최신 파일 2026-12-29. REST가 30일로 제한하는 OI·롱숏 비율의 장기 이력을 무료로 얻는 유일하게 확인된 경로다.
- `fundingRate`(monthly): BTCUSDT 2020-01부터 2026-11까지.
- `bookDepth`: BTCUSDT 2023-01-01부터. 약 30초 간격으로 중간가 대비 ±0.2/1/2/3/4/5% 구간의 누적 잔량(depth)과 명목액(notional). 거친 유동성 지도용이며 가격 단위별 전체 호가는 아니다.
- `liquidationSnapshot`: UM에는 폴더가 없다. COIN-M(`data/futures/cm/daily/liquidationSnapshot/`)에만 있고 BTCUSD_PERP 기준 2023-06-25 ~ 2024-10-14에서 끊겼다. 2026년 arXiv 논문 한 편도 이 덤프가 중단되어 일중 청산 미시구조를 공개 자료로 볼 수 없다고 적고 있다. [본문] https://arxiv.org/pdf/2607.27070
- 이용 조건: Binance Vision Dataset Terms v1.1(2026-12-21 개정)은 데이터셋을 CC BY-NC-SA 4.0으로 제공하고, 본인 자금의 개인 매매·개인 백테스트는 허용하되 제3자를 위한 매매, 유상 신호 배포, 데이터·파생 피드의 재판매·호스팅, 상용 제품 통합을 금지한다. 재배포하는 파생 저작물은 출처 표시와 동일 라이선스 유지가 요구된다. [문서] https://github.com/binance/binance-public-data (TERMS_AND_CONDITIONS.md: https://raw.githubusercontent.com/binance/binance-public-data/master/TERMS_AND_CONDITIONS.md). 이 프로젝트를 공개 배포하거나 타인에게 신호를 제공할 계획이 생기면 이 조건을 다시 검토해야 한다. REST/WS API 자체의 약관(재배포 조항)은 열어 보지 못했다(미확인).

### 1.3 Bybit v5 (공개)

기본 URL `https://api.bybit.com`, 공개 WS(선형) `wss://stream.bybit.com/v5/public/linear` [실측 연결·구독 성공].

| 항목 | 엔드포인트 | 반환 | 무료 과거 깊이 | 제한 | 확인 |
|---|---|---|---|---|---|
| 전체 청산 스트림 | WS 토픽 `allLiquidation.{symbol}` | T(시각), s(심볼), S(포지션 방향: Buy=롱 청산), v(수량), p(파산가) | 없음(실시간만) | 500ms 푸시. 문서상 Bybit에서 발생한 모든 청산을 전송 | [문서] https://bybit-exchange.github.io/docs/v5/websocket/public/all-liquidation · [실측] 구독 성공, 40초간 BTC/ETH/SOL 청산 0건(해당 시간에 발생 없음) |
| OI 이력 | `GET /v5/market/open-interest` (category, symbol, intervalTime 5min~1d, limit ≤200, cursor) | openInterest, timestamp | 심볼 상장 시점까지 | 아래 공통 | [문서] https://bybit-exchange.github.io/docs/v5/market/open-interest · [실측] BTCUSDT 2020-09 일봉, SOLUSDT 2021-12 1시간 값 반환 |
| 펀딩 이력 | `GET /v5/market/funding/history` (limit ≤200) | fundingRate, fundingRateTimestamp | 문서에 상한 기재 없음. 2020-05 값이 반환됨 | 아래 공통 | [문서] https://bybit-exchange.github.io/docs/v5/market/history-fund-rate · [실측] |
| 롱/숏 비율 | `GET /v5/market/account-ratio` (period 5min~1d, limit ≤500) | buyRatio, sellRatio | 최초 조회 가능 시점 2020-07-20 | 아래 공통 | [문서] https://bybit-exchange.github.io/docs/v5/market/long-short-ratio · [실측] |

- 공통 제한: IP당 5초 600회, 초과 시 403과 최소 10분 차단. WS는 IP당 5분 500회 연결. [문서] https://bybit-exchange.github.io/docs/v5/rate-limit
- 키 불필요 [실측]. 문서는 OI·롱숏 비율이 극단적 변동성 구간에서 지연될 수 있다고 경고한다(실시간 신호로 쓸 때의 약점).
- 종목별 펀딩 주기가 다르므로 instruments-info로 확인해야 한다(같은 펀딩 이력 문서).
- 약관의 재배포 조항: 미확인.

### 1.4 OKX v5 (공개)

기본 URL `https://www.okx.com`, 공개 WS `wss://ws.okx.com/ws/v5/public`. 문서 전체 페이지를 내려받아 해당 절을 확인: https://www.okx.com/docs-v5/en/

| 항목 | 엔드포인트 | 반환 | 무료 과거 깊이 | 제한 | 확인 |
|---|---|---|---|---|---|
| 청산 주문 채널 | WS 채널 `liquidation-orders` (instType: SWAP/FUTURES/MARGIN/OPTION) | instId, 방향(posSide/side), 수량(sz), 파산가(bkPx), 시각 | 없음(실시간만) | 문서가 OKX 전체 청산을 대표하지 않는다고 명시 | [문서] 위 페이지 "Liquidation orders channel" · [실측] 구독 후 수신 |
| 청산 주문 REST | `GET /api/v5/public/liquidation-orders` | 최근 청산 주문 | 미확인 | 미확인 | [실측] 200 응답. 그러나 현재 문서 페이지에서 이 경로를 찾지 못함. 문서화되지 않은 상태이므로 의존 금지(미확인) |
| 현재 OI | `GET /api/v5/public/open-interest` | oi, oiCcy, oiUsd | 현재값만 | 2초 20회(IP+종목) | [문서] · [실측] |
| OI 이력 | `GET /api/v5/rubik/stat/contracts/open-interest-history` | ts, oi, oiCcy, oiUsd | 최근 1,440개 항목. 1D는 2024-01-01까지, 그 외 주기는 2024년 2월 초까지 | 2초 10회 | [문서] · [실측] |
| 펀딩 이력 | `GET /api/v5/public/funding-rate-history` (limit ≤400) | fundingRate, realizedRate, fundingTime | 최대 3개월 | 2초 10회 | [문서] · [실측] |
| 상위 트레이더 롱/숏 비율 | `GET /api/v5/rubik/stat/contracts/long-short-account-ratio-contract-top-trader` | ts, ratio | 최근 1,440개 항목, 2024-03-22까지 | 2초 5회 | [문서] |

- WS 접속 시 8443 포트 폐지 예정이니 443으로 옮기라는 공지 메시지를 받았다 [실측]. 포트 없는 URL을 써야 한다.
- 일부 알트코인 무기한은 펀딩 주기가 8시간에서 더 짧게 조정될 수 있다고 문서에 적혀 있다. 주기를 고정값으로 가정하면 안 된다.
- 약관의 재배포 조항: 미확인.

### 1.5 Deribit (공개)

기본 URL `https://www.deribit.com/api/v2`. 종목 범위가 BTC·ETH 등 소수라 알트코인 용도로는 제한적이다.

- `public/get_funding_rate_history` (instrument_name, start/end timestamp): 1시간 단위 interest_1h, interest_8h, index_price. BTC-PERPETUAL 2019-10 구간이 반환됨 [실측]. 메서드별 문서 페이지는 열지 못함(미확인).
- `public/get_last_trades_by_instrument`: 체결 객체에 `liquidation` 필드가 있고 청산으로 생긴 체결에만 붙는다(M=메이커 측, T=테이커 측, MT=양측). 공개 메서드라 인증 불필요. 과거 체결을 거슬러 받으면 청산 체결 이력을 재구성할 수 있다는 뜻이지만, 조회 가능한 과거 깊이는 확인하지 못했다(미확인). [문서] https://docs.deribit.com/api-reference/market-data/public-get_last_trades_by_instrument · [실측]
- `public/get_book_summary_by_instrument`: open_interest, funding_8h, current_funding [실측].
- 제한: 비인증 요청은 IP 단위로 제한되며 수치는 공개되어 있지 않다. 시세/호가 계열은 초당 1회(버스트 5) 규칙이 비인증에도 적용된다. [문서] https://docs.deribit.com/articles/rate-limits.md

### 1.6 Coinglass

- API는 유료다. 가격 페이지에 Hobbyist $29/월(분당 30회), Startup $79, Standard $299, Professional $699, Enterprise 별도 문의가 있고 무료 API 등급은 페이지에 없다. [문서] https://www.coinglass.com/pricing
- 청산 히트맵 엔드포인트(`GET https://open-api-v4.coinglass.com/api/futures/liquidation/heatmap/model1`)는 Professional·Enterprise 전용이고 `CG-API-KEY`가 필요하다. [문서] https://docs.coinglass.com/reference/liquidation-heatmap
- 웹사이트 화면은 무료로 볼 수 있으나 화면 긁기는 약관 문제가 있을 수 있고 약관 본문은 열지 못했다(미확인). 이 프로젝트의 "키·계정 없이" 조건에서는 쓸 수 없는 소스로 분류한다.

### 1.7 업비트 자체 데이터

- 분봉: `GET https://api.upbit.com/v1/candles/minutes/{unit}` (1,3,5,10,15,30,60,240), 요청당 최대 200개, IP당 초당 10회. 체결이 없는 구간은 캔들이 생략된다. 과거 깊이는 문서에 없음. [문서] https://docs.upbit.com/kr/reference/list-candles-minutes
- 종목 목록과 경보: `GET https://api.upbit.com/v1/market/all?is_details=true`의 `market_event`에 `warning`(유의 종목)과 `caution` 5종(가격 급등락, 거래량 급증, 입금량 급증, 국내외 가격 차이, 소수 계정 집중)이 현재 상태로 들어 있다. 과거 이력은 제공되지 않으므로 지정·해제 시점을 연구하려면 지금부터 주기적으로 기록해야 한다. [문서] https://docs.upbit.com/kr/reference/list-trading-pairs · [실측]
- KRW-USDT: 월봉 기준 최초 캔들이 2024-06이다 [실측]. 그 이전의 원화 테더 가격은 업비트에서 얻을 수 없다.
- 공지(상장·거래지원 종료): `https://api-manager.upbit.com/api/v1/announcements?os=web&page=1&per_page=3&category=trade`가 키 없이 공지 목록(제목, 최초 게시 시각 `first_listed_at`)을 반환했다 [실측]. 다만 공식 Open API 문서에서 이 경로를 확인하지 못했다. 비공식 경로일 수 있어 언제든 바뀔 수 있고 이용 조건도 모른다(미확인).

### 1.8 기타 후보(이번에 열지 못함)

- Hyperliquid 공개 API, Bitget·Gate 공개 API, Coinalyze 무료 등급, Laevitas, Velo: 이번 세션에서 공식 문서를 열지 않았다. 전부 미확인.
- USD/KRW 환율의 무료·공식 소스(한국은행 ECOS, 서울외국환중개 등): 미확인. 김치 프리미엄 계산에 필요하다.

### 1.9 정리 — 무료로 확실히 되는 것

| 용도 | 실시간 | 과거 이력 |
|---|---|---|
| 청산 체결 | 바이낸스 `!forceOrder@arr`(1초당 심볼별 1건), 바이비트 `allLiquidation`, OKX `liquidation-orders`(부분) | 사실상 없음. 직접 수집한 날부터. (COIN-M 덤프 2023-06~2024-10, 데리빗 체결의 liquidation 필드는 예외적 보조 자료) |
| 미결제약정 | 각 거래소 REST | 바이낸스 metrics 파일(5분, 2020-09~ / 알트 2021-12~), 바이비트 REST(상장 시점~) |
| 펀딩 | 바이낸스 premiumIndex 등 | 바이낸스 REST·월별 파일(전체), 바이비트 REST, 데리빗 REST. OKX는 3개월 |
| 롱/숏 비율 | 각 거래소 REST | 바이낸스 metrics 파일, 바이비트(2020-07-20~). 바이낸스 REST는 30일 |
| 호가 깊이 | 업비트·각 거래소 WS 직접 기록 | 바이낸스 bookDepth(±5% 구간 누적, 2023-01~) |
| 청산 히트맵 | 추정 모형을 직접 구현해야 함(가정 명시) | 위 OI 이력으로 재계산 가능하나 검증된 모형 아님 |

---

## 2. 업비트 현물, 수 시간 ~ 수 일 보유로 검증해 볼 가설

공통 전제

- 롱 온리다. 논문의 롱숏 포트폴리오 수익 중 숏 쪽에서 나온 부분은 가져올 수 없다. 하락 예측 신호는 "진입 회피/청산" 필터로만 쓸 수 있다.
- 왕복 비용은 수수료 10bp에 스프레드·슬리피지를 더한 값이다. 알트코인은 스프레드가 더 넓다. 아래 논문 대부분은 업비트 비용을 반영하지 않았다.
- 발표된 효과는 출판 편향, 표본 내 선택, 생존 편향(상장 폐지 종목 누락), 소형 종목의 실행 불가능성을 의심하고 본다.
- 아래 테스트 스케치의 파라미터는 자리표시자다. 논문에서 수치를 가져올 때는 본문의 정의를 확인한 뒤에만 쓴다.

순위는 (근거 강도 × 데이터 가용성)의 주관적 평가다. 1이 가장 높다.

### 가설 1. 선물 베이시스·펀딩이 극단적으로 높으면 이후 현물 수익률이 낮고 급락 위험이 크다 (진입 회피 필터)

- 주장: 선물이 현물보다 크게 비쌀 때(캐리가 높을 때) 이후 현물 가격이 하락하고 음의 왜도가 커진다.
- 출처: Schmeling, Schrimpf, Todorov (2023), "Crypto carry", BIS Working Papers No 1087. https://www.bis.org/publ/work1087.htm (PDF: https://www.bis.org/publications/working-paper-1087-crypto-carry.pdf) [본문]
- 표본: BTC·ETH, 2019-03 ~ 2022-01 일별, 데이터 제공자 Skew, 만기 있는 1개월·3개월 선물의 베이시스(무기한 펀딩이 아님). 거래소는 OKEx, Deribit, CME 등.
- 보고된 효과: 베이시스가 높을수록 만기까지 현물·선물 가격이 모두 하락하는 방향으로 예측되며 3개월물에서 계수가 더 크고, 1개월물은 통계적 유의성이 더 낮다고 적혀 있다. 캐리가 10% 오르면 다음 달 숏 청산(sell liquidations, OI 대비)이 44% 늘어난다는 회귀 결과(Table 6)와, 높은 캐리가 낮은 실현 현물 수익률·음의 왜도를 예측한다는 결과가 있다. 매매 전략의 비용 차감 성과가 아니라 예측 회귀다.
- 보조 근거: He, Manela, Ross, von Wachter, "Fundamentals of Perpetual Futures", arXiv:2212.06888 (v7, 2026-09). https://arxiv.org/abs/2212.06888 [본문 일부]. 과거 현물 수익률이 높으면 무기한 선물이 무차익 가격 대비 더 비싸게 거래된다는 결과(레버리지 수요의 추종 성향)를 보고한다. 이 논문의 높은 샤프 비율은 현물 매수 + 선물 매도 차익거래에서 나온 것이며 선물을 팔 수 없는 이 프로젝트에는 직접 해당하지 않는다. 표본은 바이낸스, BTC·ETH·BNB·DOGE·ADA, 2024-03까지.
- 반대 근거·이전 불가 사유: (a) 예측 지평이 1~3개월이라 수 시간~수 일 보유와 맞지 않는다. (b) 표본이 BTC·ETH 두 종목, 약 3년, 중첩 관측이라 유효 표본이 작다. (c) 2022-01 이후 검증이 없다. He 외 논문은 괴리가 시간이 지나며 줄어든다고 보고한다. (d) 알트코인으로의 일반화 근거가 없다. (e) 강세장에서 캐리는 오래 높은 채로 유지될 수 있어 필터가 상승 구간을 통째로 놓칠 수 있다.
- 필요한 데이터: 바이낸스 펀딩 이력(REST 전체, 월별 파일 2020-01~), premiumIndexKlines, 바이비트 펀딩 — 모두 무료로 존재(1.2, 1.3). 업비트 캔들.
- 사전등록 테스트 스케치: 종목 i(업비트 KRW 상장 + 바이낸스 USDT 무기한 존재)에 대해 펀딩률의 과거 N일 롤링 분위수를 신호로 정의한다(N, 분위 임계값은 사전에 고정, 값은 자리표시자). 귀무가설은 "펀딩 상위 분위 구간 이후 H시간(H ∈ 사전 지정 집합) 업비트 수익률 분포가 나머지 구간과 같다". 평균 수익률 차이와 하위 5% 분위 차이를 블록 부트스트랩으로 검정하고, 종목·지평 수만큼 다중검정 보정을 한다. 2020-2022(논문 표본과 겹침)와 2023-2026(표본 외)을 나누어 보고하고, 표본 외 결과만으로 판정한다. 통과 기준은 "필터 적용 시 기존 전략의 비용 차감 후 성과 개선"으로 미리 적는다.

### 가설 2. 알트코인 횡단면 일간 반전: 전일 하락 종목이 다음 날 상대적으로 오른다 (단, 유동성이 큰 종목은 반대)

- 주장: 전일 수익률이 낮은 코인이 높은 코인보다 다음 날 수익률이 높다. 유동성이 낮은 종목에 집중되고, 가장 크고 거래가 활발한 소수 종목은 일간 모멘텀을 보인다.
- 출처 1: Zaremba, Bilgin, Long, Mercik, Szczygielski (2021), "Up or down? Short-term reversal, momentum, and liquidity effects in cryptocurrency markets", International Review of Financial Analysis 78. https://ideas.repec.org/a/eee/finana/v78y2021ics1057521921002349.html [초록]. 3,600개 이상 코인의 일별 가격. 기간·효과 크기·비용 처리: 논문 본문 확인 필요.
- 출처 2: Bianchi, Babiak, Dickerson (2022), "Trading volume and liquidity provision in cryptocurrency markets", Sveriges Riksbank Working Paper No. 413. https://www.riksbank.se/globalassets/media/rapporter/working-papers/2022/no.-413-trading-volume-and-liquidity-provision-in-cryptocurreny-markets.pdf [본문]. 2017-03-01 ~ 2022-03-01, 여러 중앙화 거래소의 대USD 거래쌍, 일별. 동일가중 반전 전략의 일평균 수익이 저거래량 조건에서 1.26%, 고거래량 조건에서 0.54%이고, 가치가중에서는 고거래량 쪽이 -0.19%(유의하지 않음)라고 보고한다. 비용은 롱 30bp, 숏 40bp의 고정 비용을 적용한 강건성 점검이 있으나, 저자 스스로 실시간 전략 처방이 목적이 아니라고 밝히고 종가에 지정가가 항상 체결된다는 가정에 기대고 있다.
- 반대 근거·이전 불가 사유: (a) 두 논문 모두 효과가 비유동·소형 종목에 몰려 있다고 말한다. 그런 종목은 스프레드가 넓고 체결 가능 물량이 작아 종가 기준 수익이 실현되지 않을 가능성이 크다(매수-매도 호가 반등이 반전처럼 보이는 문제 포함). (b) 롱숏 수익이며 롱 쪽만의 성과는 초록에서 알 수 없다. (c) 업비트 상위 알트코인은 "크고 유동적인" 쪽에 속할 수 있어 반전이 아니라 모멘텀이 나올 수 있다 — 방향 자체가 사전에 불확실하다. (d) 대USD 글로벌 표본이며 업비트 KRW 시장은 포함 여부 불명. (e) 상장 폐지 종목 처리 방식: 논문 본문 확인 필요.
- 필요한 데이터: 업비트 일봉·분봉(무료, 1.7). 상장 폐지 종목의 과거 캔들이 API에서 계속 제공되는지는 미확인(생존 편향 위험).
- 사전등록 테스트 스케치: 매일 고정 시각(예: 09:00 KST 일봉 경계)에 업비트 KRW 종목을 직전 24시간 수익률로 정렬하고, 거래대금 기준 상위/하위 그룹을 따로 본다(그룹 경계는 사전 고정). 하위 분위 종목을 다음 봉 시가에 매수해 H시간 보유한다. 귀무가설: 하위 분위의 다음 기간 수익률 − 전체 평균 = 0. 체결가는 시가 + 관측 스프레드의 절반 + 수수료로 계산하고, 거래대금 그룹별로 비용 차감 수익을 보고한다. 유동성 상위 그룹에서는 반대 부호(모멘텀)도 사전에 가설로 등록해 양측 검정한다. 시간 단위(1시간·4시간) 변형은 별도 가설로 세고 다중검정 보정에 포함한다.

### 가설 3. 신규 상장 직후 수익률은 음(-)이다 (상장 직후 매수 회피, 또는 상장 후 과열 반전)

- 주장: 거래소 교차 상장 전에는 양의 비정상 수익이 쌓이고, 상장 다음 날부터 음으로 돌아선다.
- 출처 1: Ante, Meyer (2021), "Cross-listings of blockchain-based tokens issued through initial coin offerings: Do liquidity and specific cryptocurrency exchanges matter?", Decisions in Economics and Finance 44(2). https://ideas.repec.org/a/spr/decfin/v44y2021i2d10.1007_s10203-021-00323-0.html [초록], 워킹페이퍼 본문 https://www.blockchainresearchlab.org/wp-content/uploads/2020/02/BRL-Working-Paper-5.pdf [본문]. 22개 거래소의 ICO 토큰 교차 상장 250건. 전체 평균 비정상 수익 상장일 6.51%, 7일 창 9.97%. 거래소별 표에 업비트가 12건 포함되어 있고, 상장일 누적 평균 비정상 수익이 양(+), 상장 다음 날이 -3.3%로 5% 수준에서 유의하다고 보고한다. 비용 미반영.
- 출처 2: Laucht (2022), "Cryptocurrency Cross-listing Incentives and Abnormal Returns", 석사 논문, Erasmus University Rotterdam. https://thesis.eur.nl/pub/65625/Laucht_603384_Thesis.pdf [본문 초록]. 11개 거래소, 2020-01 ~ 2021-12, 390건. 상장 전 양의 비정상 수익, 상장 1일 후부터 음. 상장일 2.35%(상수평균 모형), 2.02%(시장 모형). 심사 논문이 아니다.
- 반대 근거·이전 불가 사유: (a) 업비트 표본이 12건뿐이고 2019년 이전 ICO 토큰이다. (b) 논문의 수익률은 다른 거래소에서 이미 거래되던 토큰의 글로벌 가격 기준이다. 업비트에서는 상장 전에 살 수 없으므로 상장 전 상승은 이 프로젝트에서 취할 수 없다. (c) 음의 사후 수익은 롱 온리에서는 "사지 않는다"로만 쓸 수 있다. (d) 업비트 최초 체결 구간은 가격 급등락과 넓은 스프레드로 캔들 수익률이 실현 가능한 값과 크게 다를 수 있다. (e) 2024-2025년 업비트 상장에 대한 심사 논문은 찾지 못했다. 검색 결과에 업계 보고서(상장 후 장기 하락)가 있었으나 원문을 열지 않았으므로 근거로 쓰지 않는다(미확인).
- 필요한 데이터: 업비트 공지의 최초 게시 시각(1.7의 비공식 공지 경로 — 미확인), 상장 종목의 업비트 분봉, 같은 종목의 바이낸스 현물/선물 가격(무료).
- 사전등록 테스트 스케치: 사건 = 업비트 KRW 마켓 신규 거래지원 개시 시각. 사건 목록은 테스트 전에 확정하고 제외 기준을 적어 둔다. 측정 1: 거래 개시 후 T분(자리표시자) 시점 가격 대비 이후 H시간·D일 수익률(시장 조정: BTC 또는 동일가중 알트 지수 차감). 귀무가설: 평균 조정 수익률 = 0. 측정 2: 개시 직후 상승 폭이 큰 사건일수록 이후 수익률이 낮은지(횡단면 회귀). 사건 수가 적으므로 순열 검정과 중앙값을 함께 보고한다. 결과는 "상장 직후 종목을 유니버스에서 며칠간 제외할지"의 규칙으로만 쓴다.

### 가설 4. 거래량·관심 급증 이후의 수익률 (현재 진행 중인 거래량 급증 돌파 테스트의 근거 점검)

- 주장: 투자자 관심 지표가 암호화폐 수익률을 예측하고, 직전 수익률과 거래량의 상호작용이 이후 수익률에 정보가 있다.
- 출처 1: Liu, Tsyvinski (2021), "Risks and Returns of Cryptocurrency", Review of Financial Studies 34(6). NBER w24877: https://www.nber.org/papers/w24877 [초록]. BTC·XRP·ETH에서 시계열 모멘텀과 투자자 관심 대리변수가 수익률을 강하게 예측한다고 보고. 지평·효과 크기·비용: 논문 본문 확인 필요.
- 출처 2: Bianchi, Babiak, Dickerson (2022), 위 가설 2의 출처 2 [본문]. 패널 회귀에서 직전 수익률 × 거래량 상호작용이 유의하며, 반전 수익은 거래량이 낮은 쪽에 집중된다.
- 해석상 주의: 출처 2는 "거래량이 높을 때는 반전이 약하다"는 것이지 "거래량 급증 돌파가 지속된다"는 직접 증거가 아니다. 가치가중·고거래량 조건의 반전 수익이 음(-0.19%, 유의하지 않음)이라는 점은 지속 가능성과 어긋나지 않는 정도의 약한 정황이다.
- 반대 근거·이전 불가 사유: (a) 출처 1은 주요 3종목 대상이고(표본 기간은 논문 본문 확인 필요), 초록이 말하는 관심 대리변수는 15분봉 거래량과 같은 변수가 아니다. (b) 이 프로젝트의 선행 결과에서 일·주간 모멘텀과 돈치안 돌파가 BTC/ETH에서 통과하지 못했다. (c) 업비트는 `TRADING_VOLUME_SOARING` 주의 지정을 별도로 운영한다. 급증 구간은 거래소가 과열로 분류하는 구간과 겹친다. (d) 급증 순간의 스프레드 확대와 체결 지연으로 진입가가 불리해진다.
- 필요한 데이터: 업비트 분봉(무료), 업비트 `market_event` 기록(지금부터 수집).
- 사전등록 테스트 스케치: 이미 진행 중인 테스트에 다음을 사전 등록 항목으로 추가한다. (1) 급증 정의(기준 창, 배수)는 한 벌만 고정. (2) 급증 봉의 방향별로 이후 1~4시간 수익률을 지속/반전 양측으로 검정. (3) 거래대금 상위/하위 그룹을 분리(출처 2의 유동성 의존성 확인). (4) 무작위 진입 시점 대조군과 비교. (5) 비용 차감 후 판정.

### 가설 5. 일중 모멘텀·반전: 하루 중 앞 구간 수익률이 뒤 구간 수익률을 예측한다

- 주장: 비트코인에 일중 모멘텀과 일중 반전이 모두 있으며, 큰 가격 점프, FOMC 발표, 유동성 수준, 코로나 발생에 따라 패턴이 달라진다. ETH·LTC·XRP에서도 관찰된다.
- 출처: Wen, Bouri, Xu, Zhao (2022), "Intraday return predictability in the cryptocurrency markets: Momentum, reversal, or both", North American Journal of Economics and Finance 62. https://ideas.repec.org/a/eee/ecofin/v62y2022ics1062940822000833.html [초록]. 비트코인 고빈도 가격 2013-03-03 ~ 2020-05-31. 타이밍 전략이 항상 보유보다 경제적 가치가 높다고 보고. 구간 정의·효과 크기·비용 처리: 논문 본문 확인 필요(출판사 페이지는 403으로 열리지 않았다).
- 반대 근거·이전 불가 사유: (a) 24시간 시장에서 "하루"의 경계는 임의 선택이며 경계에 따라 결과가 달라질 수 있다. (b) 패턴이 상황에 따라 바뀐다는 것 자체가 불안정성의 표시다. (c) 표본이 2020-05에서 끝난다. (d) 이 프로젝트에서 10분 미만 지평은 이미 기각되었고 예측 변동폭이 비용보다 작았다. 시간 단위에서도 같은 문제가 재현될 가능성이 높다. (e) 2025년 Karasiński 논문이 대부분의 기간에 예측 불가능했다고 보고한다는 검색 요약이 있었으나 원문을 열지 않았다(미확인).
- 필요한 데이터: 업비트 분봉(무료).
- 사전등록 테스트 스케치: 하루 경계를 09:00 KST 하나로 고정하고, 구간 분할(앞 구간·마지막 구간 길이)은 논문 본문 확인 후 그대로 가져오거나, 확인 전이라면 한 벌만 사전 고정한다. 종속변수는 마지막 구간 수익률, 설명변수는 앞 구간 수익률. BTC·ETH와 상위 알트 각각에 대해 표본 외 R²와 비용 차감 타이밍 수익을 보고한다. 경계를 바꾼 변형은 탐색으로 표시하고 판정에 쓰지 않는다.

### 가설 6. 대규모 청산 급증 이후의 반전 또는 지속

- 주장(검증 대상): 타 거래소 무기한 선물에서 한쪽 방향 청산이 급증한 뒤 업비트 현물 가격이 수 시간 내 되돌리거나 계속 간다.
- 근거 상태: 반전·지속을 직접 측정한 심사 논문을 찾지 못했다. 열어 본 것은 두 가지다.
  - Schmeling 외 (2023) [본문]: 캐리가 숏 청산을 예측한다는 결과. 청산 "이후" 수익률은 다루지 않는다.
  - Garcia Seuma (2026), "Where does the criticality live? Early-warning signals are event-heterogeneous across seven crypto-perpetual liquidation cascades", arXiv:2607.27070 (프리프린트, 심사 전). https://arxiv.org/abs/2607.27070 [초록·본문 일부]. 2022-2025년 BTC 청산 캐스케이드 7건에서 모든 사건에 공통인 조기 경보 변수는 없었다고 보고한다. 사건마다 성격이 다르다는 뜻이며, 단일 규칙이 통할 것이라는 기대에 불리한 증거다.
- 반대 근거·이전 불가 사유: (a) 과거 청산 데이터가 무료로 없다(1.2). 백테스트 자체가 불가능하고 전진 수집만 가능하다. (b) 공개 스트림은 부분 집계다. (c) 대형 사건은 수가 적어 통계적 검정력이 낮다. (d) 사건 이질성(위 프리프린트).
- 필요한 데이터: 바이낸스·바이비트·OKX 청산 WS 직접 수집(오늘부터), 업비트 분봉. 보조로 바이낸스 metrics의 5분 OI 급감을 청산의 대리변수로 쓰면 2020-09부터 이력이 생긴다(대리변수의 타당성은 수집한 실제 청산과 대조해 따로 검증해야 한다).
- 사전등록 테스트 스케치: 1단계(지금): 수집기만 가동하고 규칙은 만들지 않는다. 2단계: OI 5분 급감 + 가격 급변을 "청산 사건 대리"로 정의(임계값은 분위수 기준, 사전 고정)하고 사건 후 1·4·24시간 업비트 수익률을 사건 방향별로 측정한다. 귀무가설: 사건 후 수익률의 평균 = 0(양측). 사건 수, 사건 간 군집(같은 날 여러 종목)을 보정한 표준오차를 쓴다. 3단계: 실제 청산 테이프가 6개월 이상 쌓이면 대리변수와의 일치도를 보고한 뒤 재검정한다.

### 가설 7. 김치 프리미엄의 평균 회귀 또는 심리 지표로서의 가치

- 주장(검증 대상): 업비트 KRW 가격과 (USD 가격 × USD/KRW)의 괴리가 극단일 때 이후 업비트 수익률이 달라진다.
- 근거 상태: 프리미엄의 원인을 다룬 논문은 열었으나, 프리미엄이 이후 수익률을 예측한다는 심사 논문은 찾지 못했다.
  - Makarov, Schoar (2020), "Trading and arbitrage in cryptocurrency markets", Journal of Financial Economics 135(2). https://ideas.repec.org/a/eee/jfinec/v135y2020i2p293-319.html [초록]. 국가 간 가격 괴리는 국가 내보다 훨씬 크고, 비트코인이 크게 오를 때 벌어지며, 미국 대비 프리미엄이 높은 국가일수록 상승기에 괴리가 더 벌어진다. 자본 통제가 차익 자본 이동을 막는다는 해석.
  - Choi, Lehar, Stauffer (2019), "Bitcoin Microstructure and the Kimchi Premium", 워킹페이퍼. https://snb.ch/dam/jcr:474400ba-255b-49a4-b2b8-5e3626719730/sem_2019_05_31_lehar.n.pdf [본문 초록]. 2016-01 ~ 2018-02 평균 프리미엄 4.73%, 2018-01에 최고 54.48%. 프리미엄은 거래 비용, 블록 확인 시간, 변동성과 양의 관계, 거래량과는 음의 관계.
  - Ok, Kim, Kim (2023), "Is the Kimchi premium a speculative bubble?", Finance Research Letters 57. https://ideas.repec.org/a/eee/finlet/v57y2023ics1544612323005792.html [초록]. 프리미엄과 거래량·변동성의 양의 관계(Eom 2021의 주장)가 시간에 걸쳐 강건하지 않다고 보고.
- 반대 근거·이전 불가 사유: (a) 프리미엄이 상승기에 벌어진다는 것은 동행 관계이지 선행 관계가 아니다. (b) 프리미엄은 수개월간 높은 수준에 머문 전례가 있어(2018-01) 평균 회귀에 기댄 진입 회피는 긴 상승을 놓친다. (c) 프리미엄이 줄어드는 경로는 업비트 가격 하락일 수도, 해외 가격 상승일 수도 있다. 롱 온리 현물에는 전자만 문제다. (d) 표본 대부분이 2018년 이전이다. 2024-2025년 구조(원화 테더 시장 개설 등)는 다르다. (e) 실무 백테스트가 서로 다른 결론을 낸다는 검색 요약이 있었으나 원문을 열지 않았다(미확인).
- 필요한 데이터: 업비트 캔들, 바이낸스 현물 캔들(무료), USD/KRW 환율(무료 공식 소스 미확인). 2024-06 이후는 업비트 KRW-USDT를 환율 대용으로 쓸 수 있으나 이는 테더 프리미엄이 섞인 값이다.
- 사전등록 테스트 스케치: 프리미엄 = 업비트 KRW-BTC / (바이낸스 BTCUSDT × 환율) − 1. 신호는 프리미엄 수준의 롤링 분위수와 변화량 두 가지만 사전 등록한다. 종속변수는 이후 H시간·D일 업비트 KRW-BTC 수익률과 알트 동일가중 수익률. 귀무가설: 분위 구간별 조건부 평균이 같다. 환율 소스를 바꿔도(공식 환율 vs KRW-USDT) 부호가 유지되는지 강건성 점검을 한다. 예측력이 없으면 화면 표시용 지표로만 둔다.

### 가설 8. 일중·요일 주기성 — 수익률이 아니라 변동성·유동성에 대해서만

- 주장: BTC·ETH의 변동성과 거래량에 요일, 시간대, 시간 내 분 단위 주기성이 있으며 해가 갈수록 강해졌다. 저자들은 알고리즘 거래와 무기한 선물 펀딩 시각과의 관련을 추정한다.
- 출처: Hansen, Kim, Kimbrough (2021), "Periodicity in Cryptocurrency Volatility and Liquidity", arXiv:2109.12142. https://arxiv.org/abs/2109.12142 [본문]. Coinbase Pro, Binance, Uniswap V2. 주 표본 2020-10-01 ~ 2021-06-01, 중앙화 거래소 확장 표본 2019-01-01 ~ 2021-06-01.
- 한계: 이 논문은 수익률의 방향을 예측한다고 말하지 않는다. 수익률의 시간대 효과에 대해서는 Baur, Cahill, Godfrey, Liu (2019, Finance Research Letters 31)가 시간대별 이상 현상이 시간에 걸쳐 유지되지 않는다고 보고한다는 검색 요약만 확인했고 초록 페이지에서 본문을 읽지 못했다(미확인). 한국 시간대(09:00 KST 일봉 경계, 국내 장중)에 특화된 심사 논문은 찾지 못했다.
- 쓸 수 있는 형태: 방향 가설이 아니라 실행 가설이다. "변동성·거래량이 높은 시간대에 스프레드와 체결 비용이 어떻게 달라지는가", "CPI 발표 후 절대 변동폭 확대(이 프로젝트에서 지지된 결과)와 펀딩 시각 주기성이 겹치는가".
- 필요한 데이터: 업비트 분봉과 호가 기록(무료, 호가는 직접 수집).
- 사전등록 테스트 스케치: 업비트 상위 종목의 15분 절대 수익률과 거래대금을 KST 시간대·요일별로 집계하고, 연도별로 패턴이 유지되는지(연도 간 순위 상관) 본다. 귀무가설: 시간대별 평균 절대 수익률이 같다. 방향성 수익률의 시간대 효과는 탐색으로만 보고하고, 절반 표본에서 찾은 시간대를 나머지 절반에서 검정하는 방식 외에는 판정하지 않는다.

### 순위 요약

| 순위 | 가설 | 근거 | 데이터 | 비고 |
|---|---|---|---|---|
| 1 | 베이시스·펀딩 극단 → 진입 회피 필터 | 본문 확인, 예측 회귀 | 무료 이력 충분 | 지평 불일치(1~3개월)가 최대 약점 |
| 2 | 알트 횡단면 일간 반전(유동성 의존) | 심사 논문 초록 + 워킹페이퍼 본문 | 업비트 캔들만으로 가능 | 비유동 종목 집중, 롱숏 수익 |
| 3 | 신규 상장 직후 음의 수익 | 업비트 12건 포함 사건 연구 | 공지 시각 소스가 비공식 | 회피 규칙으로만 사용 |
| 4 | 거래량·관심 급증 | 초록 + 간접 근거 | 업비트 캔들 | 진행 중 테스트와 연결 |
| 5 | 일중 모멘텀·반전 | 초록만 | 업비트 캔들 | 본문 미확인, 불안정 |
| 6 | 청산 급증 후 반전/지속 | 직접 근거 없음, 불리한 프리프린트 | 과거 이력 없음 | 수집부터 시작 |
| 7 | 김치 프리미엄 | 원인 연구만 있음, 예측 근거 없음 | 환율 소스 미확인 | 지표 표시는 가능 |
| 8 | 일중 주기성(변동성) | 본문 확인, 단 방향 예측 아님 | 업비트 캔들 | 실행 비용 연구용 |

### 검증 결과 (2026-12-30 추가)

| 가설 | 실험 | 결과 |
|---|---|---|
| 1 펀딩 극단 | EXP-017 | 지지되지 않음. 펀딩비가 높은 날 뒤 3 ~ 7일 수익률은 오히려 높았고 유의하지 않다 |
| 2 일간 반전 | EXP-016 | 기각. 비용 차감 전에도 그룹 보유보다 낮았다 |
| 3 신규 상장 | EXP-018 | 지지. 상장 다음 날부터 30일간 BTC 대비 평균 −23%(검증 구간). 상장일은 공지 시각 대신 첫 일봉으로 정의했다 |
| 4 거래량 급증 | EXP-013 | 기각. 급증 돌파 다음에 사면 1 ~ 4시간 뒤 건당 평균 −0.6 ~ −0.7% |
| 5 일중 모멘텀 | – | 미착수 |
| 6 청산 급증 | – | 청산 체결 기록을 쌓는 중. 이력이 없어 아직 시험할 수 없다 |
| 7 김치 프리미엄 | EXP-019 | 지지되지 않음. 프리미엄 자체는 3 ~ 7일에 0.5 ~ 1.0% 되돌아오나 원화 수익률 차이는 기준을 넘지 못했다. 환율은 FRED `DEXKOUS`를 썼다 |
| 8 일중 주기성 | – | 미착수 |

### 조사했으나 근거를 확보하지 못해 제외한 후보

- 미결제약정 변화와 가격의 조합: 수익률 예측을 직접 검정한 논문을 열지 못했다. 검색 결과에 거래소가 공시하는 OI가 체계적으로 부정확할 수 있다는 논문(Giagkiozis, Said, "Reconciling Open Interest with Traded Volume in Perpetual Swaps", arXiv:2310.14973)이 있었으나 원문을 열지 않았다(미확인). 사실이라면 OI 기반 신호 전체의 전제에 영향이 있으므로 다음에 반드시 읽어야 한다.
- 거래지원 종료 공지, 유의종목 지정 효과: 업비트 대상 심사 논문을 찾지 못했다. 타 거래소 사례(바이낸스의 모네로 상장폐지를 다룬 ECIS 2026 논문 등)는 검색 요약만 보았다(미확인). 공매도가 불가능하므로 이 사건은 "보유 종목 즉시 정리/유니버스 제외" 규칙의 문제이지 수익 기회가 아니다. `market_event` 기록을 시작해 자체 사건 표본을 쌓는 것이 선행 과제다.
- 스테이블코인(USDT-KRW) 프리미엄: 학술 근거를 찾지 못했다. 업비트 KRW-USDT 이력도 2024-06부터라 짧다. 가설 7의 강건성 점검용 변수로만 둔다.
- 펀딩률의 순수 역발상 신호(펀딩 음수 = 매수): 직접 검정한 논문을 찾지 못했다. 가설 1의 반대쪽 꼬리로 같은 테스트 안에서 함께 측정하되 별도 근거는 없다고 적어 둔다.

---

## 3. 차트 패턴·기술적 지표의 예측력에 대한 근거

### 3.1 확인한 문헌

- Lo, Mamaysky, Wang (2000), "Foundations of Technical Analysis: Computational Algorithms, Statistical Inference, and Empirical Implementation", Journal of Finance 55(4). NBER w7613: https://www.nber.org/papers/w7613 [초록]. 커널 회귀로 패턴(헤드앤숄더, 이중 바닥 등)을 자동 식별해 1962-1996년 미국 주식에 적용. 패턴 조건부 일간 수익률 분포가 무조건부 분포와 다르다는 것, 즉 일부 패턴에 추가 정보가 있을 수 있다는 결론이다. 초록은 수익성이나 비용 차감 성과를 주장하지 않는다. "정보가 있다"와 "돈이 된다"는 다른 명제다.
- Sullivan, Timmermann, White (1999), "Data-Snooping, Technical Trading Rule Performance, and the Bootstrap", Journal of Finance 54(5). 초록 https://ideas.repec.org/a/bla/jfinan/v54y1999i5p1647-1691.html [초록], 워킹페이퍼 https://www.fmg.ac.uk/sites/default/files/2020-11/dp303.pdf [본문]. 다우존스 지수 약 100년 일별 자료에 7,846개 규칙을 적용하고 White의 Reality Check로 데이터 스누핑을 보정. 워킹페이퍼 본문에 따르면 1986년까지의 표본에서 고른 최고 규칙은 이후 10년(1987-1996) 표본 외 구간에서 유의한 성과를 내지 못했다(해당 규칙의 명목 p값 0.322, 최고 규칙이 벤치마크를 못 이겼을 확률 약 12%).
- Park, Irwin (2007), "What Do We Know About the Profitability of Technical Analysis?", Journal of Economic Surveys 21(4). https://ideas.repec.org/a/bla/jecsur/v21y2007i4p786-826.html [초록]. 현대 연구 95편 중 긍정 56, 부정 20, 혼재 19. 그러나 저자들은 대부분의 연구가 데이터 스누핑, 사후적 규칙 선택, 위험·거래 비용 추정의 문제를 안고 있다고 지적하며 결론을 유보한다. 긍정 연구의 수가 많다는 사실은 출판 편향을 감안하면 증거로서 약하다.
- Bajgrowicz, Scaillet (2012), "Technical trading revisited: False discoveries, persistence tests, and transaction costs", Journal of Financial Economics 106(3). https://ideas.repec.org/a/eee/jfinec/v106y2012i3p473-491.html [초록]. 다우존스 1897-2011, 거짓 발견율(FDR)로 보정. 투자자가 미래의 최고 규칙을 사전에 고를 수 없었고, 표본 내 성과도 낮은 거래 비용만 넣으면 전부 상쇄된다고 결론짓는다.
- Ben Omrane, Van Oppens (2004), "The Predictive Success and Profitability of Chart Patterns in the Euro/Dollar Foreign Exchange Market", CORE Discussion Paper 2004/35. https://research.dial.uclouvain.be/bitstreams/b4472704-16de-4786-8a0d-5a575d0b4e11/download [본문 초록]. 유로/달러 일중 자료에서 12종 차트 패턴을 식별하고 몬테카를로로 유의성을 검정. 절반 이상의 패턴에 유의한 예측력이 있으나 유의한 수익성은 두 패턴뿐이고 그마저 거래 비용을 넘지 못한다.
- Hudson, Urquhart (2021), "Technical trading and cryptocurrencies", Annals of Operations Research 297. https://ideas.repec.org/a/spr/annopr/v297y2021i1d10.1007_s10479-019-03357-1.html [초록]. 비트코인 시장 2곳과 다른 3개 코인에 약 15,000개 규칙을 적용. 다중검정 보정 후에도 예측력과 수익성이 유의하고 손익분기 거래 비용이 실제 비용보다 높다고 보고한다. 그러나 같은 초록이 표본 외 기간에 비트코인에서는 예측력이 없다고 밝힌다(다른 코인에서는 남음). 표본 기간과 규칙 종류: 논문 본문 확인 필요(저장소 PDF는 403).

### 3.2 종합

- 주식·외환의 장기 표본에서 데이터 스누핑과 거래 비용을 제대로 보정한 연구(Sullivan 외, Bajgrowicz·Scaillet)는 공개된 단순 기술 규칙의 경제적 가치를 부정하거나 표본 외에서 사라진다고 본다.
- 차트 패턴은 "조건부 분포가 달라진다" 수준의 정보는 관찰되지만(Lo 외, Ben Omrane·Van Oppens) 비용 차감 수익성으로 이어진 증거는 확인하지 못했다.
- 암호화폐는 초기 표본에서 기술 규칙이 통했다는 결과가 있으나(Hudson·Urquhart) 가장 유동적인 비트코인에서 표본 외 예측력이 사라졌다. 이는 이 프로젝트에서 BTC/ETH 모멘텀·이동평균·돈치안이 통과하지 못한 결과와 일치한다. 알트코인에서 남아 있다는 부분은 표본 기간이 오래되었고 업비트 비용·유동성 조건에서 재검증된 바 없다.

### 3.3 하모닉 패턴

- 하모닉 패턴(가틀리, 배트, 버터플라이, 크랩 등 피보나치 비율 기반 패턴)의 수익성을 통계적으로 검정한 심사 논문은 찾지 못했다. 검색에서 나온 것은 학부 수준의 독립 연구 과제(HKUST), 2016년 러시아어 학술지 논문 한 편, 개인 블로그·트레이딩뷰 게시물이었다. HKUST 문서는 403으로 열리지 않았고 러시아어 논문도 열지 않았다(둘 다 미확인).
- 따라서 하모닉 패턴의 예측력에 대해서는 신뢰할 만한 증거가 없다고 적는다. "효과가 없다는 증거"가 아니라 "검증된 증거가 없다"는 것이다.
- 추가로 고려할 구조적 문제: 패턴 정의에 허용 오차와 스윙 식별 규칙 등 자유 파라미터가 많아, 같은 차트에서 분석자마다 다른 패턴이 나온다. 이는 Park·Irwin이 지적한 사후적 규칙 선택 문제가 가장 심하게 나타나는 조건이다.
- 터미널에 하모닉 패턴 모니터링을 넣는다면 권장 형태: (1) 패턴 정의를 코드로 한 벌 고정하고 버전을 기록, (2) 탐지된 모든 패턴(성공·실패 포함)을 전수 기록, (3) 탐지 시점 이후 수익률을 무작위 시점 대조군 및 "같은 스윙 구조이나 비율 조건을 충족하지 않는" 대조군과 비교, (4) 비용 차감 후 유의하지 않으면 화면에 "예측력 미검증" 표시를 유지. 이 절차는 Lo 외의 자동 식별 + 조건부 분포 비교, Ben Omrane·Van Oppens의 몬테카를로 검정을 본뜬 것이다.

---

## 4. 한계와 미확인

### 4.1 열지 못했거나 확인하지 못한 항목

API·데이터

- Binance: `/fapi/v1/openInterest`, `topLongShortPositionRatio`, `takerlongshortRatio`, `premiumIndex`의 개별 문서 페이지(응답만 확인). REST/WS API 약관의 재배포 조항.
- Binance 심볼별 청산 스트림 전용 문서 페이지(https://developers.binance.com/docs/derivatives/usds-margined-futures/websocket-market-streams/Liquidation-Order-Streams)는 일반 랜딩 페이지로 넘어가 내용을 읽지 못했다. 심볼별 스트림 정보는 전체 시장 스트림 문서 페이지에 함께 적힌 내용으로 확인했다.
- data.binance.vision의 웹 목록 화면은 빈 표로 렌더링되어 읽지 못했고, S3 목록 API로 대체 확인했다. 알트코인 전 종목의 metrics 시작일은 SOL·DOGE 두 종목만 확인했다.
- OKX `GET /api/v5/public/liquidation-orders`: 응답은 오지만 현재 문서에서 찾지 못함. 과거 깊이·제한 미확인. OKX·Bybit 약관의 재배포 조항 미확인.
- Bybit 펀딩 이력의 최대 과거 깊이(문서에 없음. 2020-05 값 반환만 확인).
- Deribit: `get_funding_rate_history` 문서 페이지, 과거 체결 조회 가능 깊이, 비인증 제한 수치.
- Coinglass: API 약관 본문, 웹 화면 데이터 이용 조건, 히트맵 모형의 구체적 산식(비공개).
- 업비트: 공지 API 경로의 공식 문서 여부와 이용 조건, 분봉 과거 깊이, 상장 폐지 종목의 캔들 제공 여부, `market_event` 과거 이력(제공되지 않는 것으로 보이나 문서로 확인하지는 못함).
- USD/KRW 환율의 무료 공식 소스. Hyperliquid, Bitget, Gate, Coinalyze, Laevitas, Velo.
- 업비트 KRW 상장 종목과 해외 무기한 선물 상장 종목의 대조표(미작성).

논문

- 초록만 확인한 논문(Zaremba 외 2021, Liu·Tsyvinski 2021, Wen 외 2022, Makarov·Schoar 2020, Ok 외 2023, Hudson·Urquhart 2021, Park·Irwin 2007, Bajgrowicz·Scaillet 2012, Lo 외 2000, Ante·Meyer 2021 학술지판): 표본 세부, 효과 크기, 비용 처리, 상장 폐지 종목 처리. 파라미터를 가져오기 전에 본문 확인 필요.
- Wen 외 (2022) 출판사 페이지(sciencedirect) 403. Hudson·Urquhart 저장소 PDF 403. NBER 페이지는 일반 조회 도구로 403이었고 직접 내려받아 초록을 확인했다.
- Eom (2021), "Kimchi premium and speculative trading in bitcoin", Finance Research Letters 38: 페이지 404. 내용은 Ok 외 (2023) 초록의 간접 서술로만 알고 있다.
- Baur, Cahill, Godfrey, Liu (2019): 제목·저자만 확인, 초록 본문 미확인.
- Schmeling 외 "Crypto carry"의 개정판(검색 요약상 2025년 개정, Management Science 게재 DOI 10.1287/mnsc.2024.05069): 미확인. 이 노트의 수치는 2023-03-24 판 본문 기준이다.
- Liu, Tsyvinski, Wu (2022), "Common Risk Factors in Cryptocurrency", Journal of Finance 77(2) (https://www.nber.org/papers/w25882): 초록만 확인(시장·규모·모멘텀 3요인). 주간 지평의 롱숏 요인이라 이번 가설 목록에는 넣지 않았다.
- Giagkiozis·Said (OI 공시 오류), Karasiński (2025), Öget (상장·상폐 공지 사건 연구), ECIS 2026 모네로 상폐 논문, Lim (2026, 하이퍼리퀴드 유동성 회복), HKUST 하모닉 패턴 과제, Rakhmangulov (2016): 검색 결과로만 존재를 알았고 원문 미확인. 본문에서 근거로 쓰지 않았다.
- 업계 보고서(국내 거래소 신규 상장 후 수익률), 김치 프리미엄 실무 백테스트: 미확인, 근거로 쓰지 않음.
- Detzel 외(비트코인 기술적 분석), Grobys 외 등 다른 암호화폐 기술 규칙 연구: 이번에 찾아보지 않음.

### 4.2 이 노트 자체의 한계

- 실측은 2026-12-30 하루, 한 IP에서 한 번씩 호출한 결과다. 지역 제한, 일시적 장애, 향후 변경을 반영하지 않는다.
- 웹소켓 청산 테스트는 40초 한 번이다. 바이비트 청산 메시지의 실제 형식은 문서로만 확인했다.
- 가설 순위는 주관적 평가이며 수치 근거가 없다.
- 긍정적 결과를 보고한 논문만 검색에 잘 잡히는 편향이 있다. 반대 근거 검색은 각 가설당 한두 번에 그쳤다.
- 2절의 어떤 가설도 업비트 2024-2026 자료로 검증된 바 없다. 전부 검증 전 상태다.
