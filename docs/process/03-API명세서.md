# API명세서

기준일 2026-12-31. (가) 터미널이 제공하는 내부 인터페이스, (나) 코드가 호출하는 외부 API, (다) API 키 관리를 적는다. 모두 코드에서 읽은 내용이다.

## 가. 터미널 내부 인터페이스

### 가.1 공통

| 항목 | 내용 | 근거 |
|---|---|---|
| 서버 | aiohttp. `127.0.0.1`에만 바인딩 | `live/engine.py` `serve` |
| 포트 | 모의 터미널 8787(기본), 실주문 터미널 8788 | `cli.py`, `scripts/start-live.ps1` |
| 프로토콜 | HTTP 평문. TLS 없음 | – |
| 인증 | 없음. 계정, 세션, 토큰이 없다 | – |
| Host 제한 | 모든 요청에 적용. `http://` + Host 헤더(소문자)가 `http://127.0.0.1:<포트>` 또는 `http://localhost:<포트>`가 아니면 403 `this terminal answers only on its own local address` | `require_local_host` |
| Origin 제한 | `/ws`에만 적용. Origin 헤더가 위 두 값 중 하나가 아니면 403 `origin not allowed`. Origin이 없는 요청도 거부된다 | `ws_handler` |
| 응답 형식 | JSON(UTF-8, 한글을 이스케이프하지 않음) | – |
| 경로 규칙 | `/api/v1/<묶음>/<대상>`. 묶음은 market, analysis, derivs, paper, accounts, research, system 일곱 가지. 이름은 소문자 명사 | `live/api.py` `DOC` |
| 경로 목록 | `GET /api/v1`이 등록된 경로 전체를 `method`, `path`, `group`, `summary`로 돌려준다 | `live/api.py` `index_handler` |
| 오류 형식 | `/api/` 아래의 거절은 모두 `{"error": {"status": 400, "message": "..."}}`. 메시지는 한글 문장 | `live/api.py` `json_errors` |
| 등록 검사 | 경로표(`DOC`)에 없는 경로나 처리기가 없는 경로가 있으면 서버가 시작하지 않는다. 이 문서의 경로 목록도 테스트가 경로표와 대조한다 | `live/api.py` `register`, `tests/test_live.py` |

쓰기 동작은 `/ws`로 보내는 명령뿐이다(가.3). HTTP 경로는 모두 GET이다.

### 가.2 HTTP 경로

| 경로 | 메서드 | 요청 | 응답 | 비고 |
|---|---|---|---|---|
| `/` | GET | 없음 | `static/index.html` | – |
| `/static/*` | GET | 없음 | 정적 파일(스크립트, 스타일, 글꼴, 차트 라이브러리, 로고) | – |
| `/api/v1/research/experiments` | GET | 없음 | 실험 요약 배열 | `docs/experiments` 아래 결과 파일을 읽는다. 현재 작업 디렉터리 기준 상대 경로다. 결과 파일이 아직 없는 EXP-035는 청산 기록에서 센 사건 수만 넣는다(가격은 읽지 않음). 10분 동안 같은 응답을 쓴다 |
| `/api/v1/system/readiness` | GET | 없음 | 점검 항목 배열. 항목마다 `group`, `name`, `ok`, `detail`, `blocking`(실주문을 막는지), `next`(충족하려면 누가 무엇을 하는지, 충족이면 빈 문자열) | 시계는 새로 재지 않고 터미널이 갖고 있는 보정값을 쓴다 |
| `/api/v1/accounts/upbit` | GET | 없음 | 실계좌 잔고 스냅샷 | 키 없이 시작했으면 `{"linked": false}` |
| `/api/v1/accounts/bybit` | GET | 없음 | 바이비트 실계좌 지갑 스냅샷 | 키 없이 시작했으면 `{"linked": false}`. 조회 전용 키만 쓴다 |
| `/api/v1/market/tickers` | GET | 없음 | 전 KRW 종목 시세 스냅샷 | 서버가 5초마다 받아 둔 값을 그대로 준다 |
| `/api/v1/market/candles` | GET | 쿼리 `market`, `unit`, `count` | 봉 배열 | 요청 시 거래소에서 받는다. 같은 요청은 2초 동안 캐시. `market`에 `BTCUSDT`를 넣으면 바이비트 USDT 무기한 봉(`volume` 수량, `value` USDT)을 준다. 계약이 없으면 404. 화면 표시용이며 저장하지 않는다 |
| `/api/v1/market/lift` | GET | 쿼리 `market` | `market`, `time`(직전에 닫힌 15분 봉의 시작, UTC 초), `ratio`(그 봉의 거래대금 ÷ 앞선 23개 봉 자리의 평균, 거래가 없었으면 null), `ret`(봉 수익률), `lift`(EXP-056의 전조 봉이면 true), `in_universe`(그날 거래량 표의 대상 종목인지, 표가 없으면 null) | 표시용. 최근 봉 200개를 거래소에서 받아 메모리에서만 계산한다. 종목마다 15분 봉 하나에 한 번 묻는다. 과거 빈도이고 예측이 아니다 |
| `/api/v1/paper/trades` | GET | 없음 | `seed`, `stats`, `trades` | 모의 원장의 청산 거래 최근 500건과 요약 수치(`live/perf.py`). 계산할 수 없는 비율은 `null` |
| `/api/v1/paper/shadow` | GET | 없음 | `id`, `rule`, `rule_status`, `started`, `note`와, 시작 뒤에는 `equity`, `ret`, `benchmark_ret`, `markets`, `curve`, `events`, `verdict` | 알트코인 관찰 장부(EXP-036, `live/shadow.py`). 본 모의 계좌와 현금·포지션을 공유하지 않는다. 2027-01-01 00:00 UTC 전에는 종목도 고르지 않는다. `verdict`는 2027-12-31 전에는 `null`. 실주문 실행에서는 404 |
| `/api/v1/paper/futures` | GET | 없음 | `id`, `rule`, `rule_status`, `started`, `note`, `seed`, `fee`와, 시작 뒤에는 `signals`(종목별 점수·방향·마크 가격), `books`(배율별 `equity`, `return`, `fees`, `funding`, `liquidations`, `max_drawdown`, `positions`), `days`, `marked_at`(장부를 평가한 마크 가격을 읽은 시각, ms. 10분마다 바뀐다), `events`, `verdict` | 선물 모의 장부(EXP-037, `live/futures.py`). 바이비트 USDT 무기한 5종목을 배율 1·3·5·10배 장부 네 권에 기록한다. 주문을 보내지 않고 키를 쓰지 않는다. 금액 단위는 USDT. 2027-01-01 00:00 UTC 전에는 `started`가 `false`. `verdict`는 2027-12-31 전에는 `null`. 실주문 세션에서는 기록하지 않는다 |
| `/api/v1/paper/futures/tenfold` | GET | 없음 | `/paper/futures`와 같은 꼴에 `max_positions`, `margin_share`(포지션 하나의 증거금이 자산에서 차지하는 몫), `universe_day`(그날의 대상 종목을 정한 UTC 날짜), `judged`(판정하는 장부인지)가 더 있고, `signals`의 원소에 `market`(맞춘 업비트 종목), `surge`(거래량 급증 여부), `funding`(판단 때 표시된 펀딩비)이 더 있다. `side`는 조건까지 본 방향이다 | 선물 10배 모의 장부(EXP-055). 장부는 1배와 10배 두 권. 주문 없음, 키 없음. 2027-01-01 00:00 UTC 전에는 `started`가 false |
| `/api/v1/paper/futures/tiers` | GET | 없음 | `/paper/futures/tenfold`와 같고, `judged`가 `false`이며 `verdict`는 시작 뒤에도 `null`이다. `closing`은 2027-12-31에 마감하면 `closed_at`, `days`, `books`(배율별 `equity`, `max_drawdown`, `liquidations`, `fees`, `funding`)가 되고 그 전에는 `null`이다 | 선물 배율별 모의 장부(EXP-058). EXP-055와 같은 규칙을 배율 1·3·5·10·20배 장부 다섯 권에 기록한다. 계약의 최대 배율이 장부의 배율보다 낮으면 그 장부에서는 열지 않는다. 자료는 `data/paper/tiers/`. 주문 없음, 키 없음. 2027-01-02 00:00 UTC 전에는 `started`가 false |
| `/api/v1/paper/futures/split` | GET | 없음 | `/paper/futures/tiers`와 같고 `parts`(분할 횟수), `weight_range`가 더 있다. 포지션마다 `part`(지금 단계)와 `weight`(비중, 변동성이 없으면 `null`)가 있다 | 분할 진입과 변동성 비중을 더한 선물 배율별 모의 장부(EXP-061). 언제 사고파는지는 EXP-058과 같고 크기만 다르다. 자료는 `data/paper/split/`. 주문 없음, 키 없음. 2027-01-03 00:00 UTC 전에는 `started`가 false |
| `/api/v1/paper/carry` | GET | 없음 | `id`, `rule`, `equal_weight`, `innovation`(혁신 구역 종목을 편입하는지), `started`, `note`, `seed`, `fee`, `fee_innovation`(혁신 구역 종목의 수수료), `assumed_cost`와, 시작 뒤에는 `equity`, `return`, `cash`, `fees`, `funding_income`, `fills`, `cost`(체결 금액 가중 편도 비용), `skips`, `held`, `max_drawdown`, `weeks`, `days`, `positions`(종목별 방향·7일 펀딩비·평균단가·마크 가격·평가손익·펀딩비), `last_form`, `events`, `verdict` | 펀딩비 캐리 관찰 장부(EXP-040, `live/carry.py`). 바이비트 USDT 무기한을 주 1회 7일 펀딩비로 줄 세워 하위 10분의 1 롱, 상위 10분의 1 숏으로 기록하고 체결마다 실제 호가로 잰 비용을 남긴다. 주문을 보내지 않고 키를 쓰지 않는다. 금액 단위는 USDT. 2027-01-04 00:00 UTC 전에는 `started`가 `false`. `verdict`는 2027-12-31 전에는 `null`. 실주문 세션에서는 기록하지 않는다 |
| `/api/v1/paper/carry/equal` | GET | 없음 | `/api/v1/paper/carry`와 같고, `equal_weight`가 `true`이며 `resized`(크기 맞춤 체결 건수), `resized_value`(그 금액), `top_weight`(가장 큰 포지션의 자산 대비 비율)를 함께 준다 | 동일가중 캐리 관찰 장부(EXP-043, `live/carry.py`). 매주 형성 때 남는 포지션을 그 주의 크기로 되돌리고 차이만 호가에 체결한다. 자료는 `data/paper/carry-ew/`. 주문을 보내지 않고 키를 쓰지 않는다. 2027-01-04 00:00 UTC 전에는 `started`가 `false`. 실주문 실행에서는 `started`가 `false`이고 `note`에 사유가 온다 |
| `/api/v1/paper/carry/core` | GET | 없음 | `/api/v1/paper/carry/equal`과 같고, `innovation`이 `false`다 | 혁신 구역을 뺀 동일가중 캐리 관찰 장부(EXP-047, `live/carry.py`). 형성 시점에 거래소가 혁신 구역으로 분류한 종목은 줄 세우지 않는다. 주문 없음 |
| `/api/v1/paper/hedge` | GET | 없음 | `id`, `rule`, `leverages`, `start`, `decide_on`, `note`, `seed`, `fee`, `fee_spot`, `fee_innovation`, `assumed_cost`, `started`. 기록이 시작되면 `days`, `events`, `verdict`와 `books`(배율별 `leverage`, `equity`, `return`, `cash`, `fees`, `funding_income`, `fills`, `cost`, `skips`, `closed`, `resized`, `held`, `liquidations`, `lost`, `max_drawdown`, `weeks`, `last_form`, `positions`)를 함께 준다. `positions`의 한 줄은 `symbol`, `signal`, `spot_qty`, `spot_entry`, `spot_last`, `perp_qty`, `perp_entry`, `mark`, `margin`, `liq`(청산가), `value`, `pnl`, `funding`, `opened_at`, `hedged`(매도 다리가 남아 있는지) | 현물 매수 + 무기한 매도 관찰 장부(EXP-049, `live/hedge.py`). 배율 1·3·5·10배 장부를 따로 적는다. 주문 없음, 키 없음 |
| `/api/v1/paper/perp` | GET | 없음 | 선물 모의 계좌. `enabled`, `seed`, `equity`, `available`, `margin`, `open_pnl`, `realized`, `fees`, `funding`, `liquidations`, `max_positions`, `leverages`, `note`, `halted`(비상 정지 여부), `ts`, `last`(마지막 주문의 `ts`, `ok`, `text`), `events`, `positions`(종목별 `symbol`, `side`, `leverage`, `qty`, `entry`, `mark`, `value`, `liquidation`, `distance`, `margin`, `funding`, `pnl`, `roe`, `stop`, `target`, `opened_at`). 실주문 세션에서는 `enabled`가 `false`다 | `perp.handler` |
| `/api/v1/paper/perp/quote` | GET | `symbol`(예: `BTCUSDT`, 대문자·숫자 뒤에 `USDT`) | 주문 창의 예상값 계산용. `symbol`, `listed`. 거래 중인 USDT 무기한이면 `mark`, `bid`, `ask`, `funding_rate`, `next_funding_ms`, `max_leverage`, `mmr`, `fee`, `zone`, `step`, `min_qty`, `min_notional`, `turnover_24h`, `past`(과거 청산 비율: `group`, `mmr`, `from`, `to`, 방향별·배율별·보유 일수별 비율. 표가 없거나 거래대금이 100만 USDT 미만이면 null). 형식이 틀리면 400, 거래소가 답하지 않으면 502 | `perp.handler_quote` |
| `/api/v1/paper/perp/board` | GET | `symbol` | 선물 주문 창을 열었을 때의 호가·체결 화면용. `symbol`, `listed`. 거래 중인 USDT 무기한이면 `ts`, `decimals`(가격 소수 자릿수), `a`·`b`(호가 25단계, `[가격, 수량]`), `trades`(최근 60건, 오래된 것부터 `ts`, `p`, `v`, `b`=매수 체결), `price`, `prev`(24시간 전), `high`, `low`, `value_24h`, `mark`. 계약마다 0.8초 안의 요청은 한 번만 거래소에 묻고 저장하지 않는다. 오류는 `quote`와 같다 | `perp.handler_board` |
| `/api/v1/analysis/indicator` | GET | 쿼리 `market`, `unit`, `count`, `id`, 그 밖의 키는 지표 매개변수 | 지표 계열 | `market`은 `BTCUSDT`꼴의 무기한도 된다. 형성 중인 마지막 봉을 뺀 뒤 계산. 알 수 없는 지표나 범위를 벗어난 값은 400 |
| `/api/v1/analysis/patterns` | GET | 쿼리 `market`, `unit`, `count`, `kinds`, 그 밖의 키는 탐지 매개변수 | `patterns`(패턴마다 `past`, `reached`), `note_ko` | 위와 같은 봉으로 탐지. `note_ko`는 예측력을 검증하지 않았다는 안내문. `reached`는 확정이나 돌파 뒤의 마감 봉이 먼저 닿은 가격(`target`, `stop`, 없으면 `null`). `past`는 같은 조건에서 잰 과거 결과(원화 종목은 EXP-015, 무기한은 EXP-059. `exp`, `cell`, `timeframe`, `trades`, `target_share`, `stop_share`, `time_share`, `win_share`, `mean_bars`, `net`, `verdict`, `from`, `before`)이고, 재지 않은 조건이면 `null` |
| `/api/v1/analysis/scan` | GET | 쿼리 `unit`(15, 60, 240, D), `top`(5~30), `threshold`(0.005~0.05) | `rows`(종목, 패턴, 방향, 상태, 발생 시각, 경과 봉 수, 관례 목표가·손절가, `breakout_direction`, `reached`(확정 봉이 먼저 닿은 선: target, stop, 없으면 null), `past`), `scanned`, `failed`, `note_ko` | 거래대금 상위 종목마다 봉 200개를 한 번 조회해 최근 12봉 안의 유효한 패턴만 낸다. 결과는 조건별로 2분 캐시, 탐색은 한 번에 하나만. 시세를 아직 못 받았으면 503 |
| `/api/v1/market/depth` | GET | 쿼리 `market`, `since`(초, 이보다 뒤의 스냅샷만), `limit`(1~1800) | `rows`(시각, 매도 가격·잔량, 매수 가격·잔량), `walls`(금액이 큰 호가 8개), `trades`, `markets` | 터미널이 구독하는 종목의 1초 간격 호가 이력(메모리, 최대 30분). `trades`는 같은 30분의 체결(종목당 최대 20,000건). 구독하지 않는 종목은 404 |
| `/api/v1/market/logo` | GET | 쿼리 `symbol`(영문 대문자와 숫자, 예: `BTC`) | PNG 이미지. 처음 한 번 거래소의 공개 이미지 주소에서 받아 이 PC의 자료 폴더에 두고 그 뒤로는 디스크에서 보낸다. 이미지가 없으면 404, 형식이 틀리면 400 |
| `/api/v1/analysis/catalog` | GET | 없음 | 지표와 패턴 매개변수 목록 | |
| `/api/v1/analysis/live/indicator`, `/api/v1/analysis/live/patterns` | GET | 쿼리 `market`, `tf`(분) | 위와 같음 | 터미널이 보관한 1분 봉(종목당 최대 600개)으로 계산 |
| `/api/v1/derivs/contracts` | GET | 없음 | `venue`, `contracts`(종목마다 `symbol`, `last`, `change_24h`, `funding_rate`, `open_interest_usd`, `turnover_24h_usd`) | 바이비트 USDT 무기한 전 종목, 거래대금 순. 만기가 있는 선물은 뺀다. 10초 보관 |
| `/api/v1/derivs/summary` | GET | 쿼리 `symbol`(예: `BTCUSDT`) | `summary`, `oi`, `funding`, `ratio`, `upbit`(업비트 원화 가격, KRW-USDT 가격, 테더 환산 괴리. 업비트에 없는 종목은 `null`) | 바이비트 공개 REST. 요약 5초, 계열 60~300초 캐시 |
| `/api/v1/derivs/liqmap` | GET | 쿼리 `symbol` | `estimate: true`, 가격 구간 경계, 구간별 롱·숏 추정 금액, 가정한 레버리지, 쓴 시간 수 | 추정값이다. 바이비트 미결제약정 1시간 계열과 1시간 봉 200개로 계산. 60초 캐시 |
| `/api/v1/derivs/liquidations` | GET | 쿼리 `symbol` | 수집 상태, 합계, 가격대별 금액, 최근 200건 | 프로세스 시작 뒤 받은 체결만. 연결이 끊기면 `since_ms`가 `null` 주요 5종목과 연결 때 고른 알트 200종목만 받는다(`tracked`). |

`/api/v1/research/experiments` 응답의 각 원소는 실험 하나이고 필드는 `id`, `title`, `generated_at`, `final_run`(최종 구간 실행 여부), `counts`, `rows`다(`live/research.py` `summary`). `rows`의 각 행은 `market`, `rule`, `kind`, `val`, `trades`, `verdict`를 가진다. 실험 종류에 따라 행에 다른 값이 더 붙는지는 이 문서에서 전부 대조하지 않았다(미확인).

`/api/v1/system/readiness` 응답의 각 원소:

| 필드 | 형 | 뜻 |
|---|---|---|
| `group` | 문자열 | `연구`, `잠금 장치`, `운영` |
| `name` | 문자열 | 점검 항목 이름 |
| `ok` | 불리언 | 충족 여부 |
| `detail` | 문자열 | 설명. API 키 항목은 값 대신 "값은 표시하지 않음"을 낸다 |
| `blocking` | 불리언 | 참이면 실주문 시작을 막는 항목 |

`/api/v1/accounts/upbit` 응답(연결된 경우):

| 필드 | 형 | 뜻 |
|---|---|---|
| `linked` | 불리언 | 키를 받아 시작했는지 |
| `ts` | 정수(ms) 또는 null | 마지막으로 성공한 조회 시각 |
| `krw` | 숫자 | 원화 잔고(주문 대기분 포함) |
| `coins` | 배열 | 원소: `currency`, `qty`, `avg_px`, `px`, `value`, `ret`. 원화 시세가 없으면 `px`, `value`, `ret`가 null |
| `coin_value` | 숫자 | 시세가 있는 코인 평가액 합 |
| `total` | 숫자 | `krw` + `coin_value` |
| `unpriced` | 배열 | 합계에서 빠진 코인 |
| `error` | 문자열 또는 null | 마지막 조회가 실패했으면 예외 이름과 메시지(200자까지). 직전 값은 그대로 둔다 |

이 응답에는 실제 잔고가 들어 있다. 화면 캡처나 응답 본문을 저장소, 이슈, 문서에 붙이지 않는다.

`/api/v1/market/tickers` 응답(`live/market_api.py`):

| 필드 | 형 | 뜻 |
|---|---|---|
| `ts` | 숫자(ms) 또는 null | 마지막으로 성공한 조회 시각 |
| `error` | 문자열 또는 null | 마지막 조회가 실패했으면 예외 이름과 메시지(200자까지). 직전 목록은 그대로 둔다 |
| `markets` | 배열 | 원소: `market`, `name`(한글 이름), `warning`(유의 종목 여부), `price`, `change`, `value_24h`, `high`, `low`, `prev_close`, `young_days`(첫 일봉이 180일 이내면 지난 날 수, 아니면 null), `vol_surge`(전일 거래량이 자기 직전 30일 대비 그날 상위 5분의 1이면 true, 대상이 아니거나 아직 계산 전이면 null), `vol_z`(그 값. 직전 30일의 평균과 표본 표준편차로 맞춘 전일 거래량) |

`/api/v1/market/candles` 요청과 응답:

| 항목 | 내용 |
|---|---|
| `market` | 필수. `KRW-` 뒤에 영문 대문자·숫자 1~15자. 아니면 400 |
| `unit` | `1`, `3`, `5`, `15`, `30`, `60`, `240`, `D`, `W` 중 하나. 기본 `1`. 아니면 400 |
| `count` | 1 이상 600 이하 정수. 기본 300. 아니면 400 |
| 응답 | `market`, `unit`, `candles`(오래된 것부터. 원소: `time` 봉 시작 UTC 초, `open`, `high`, `low`, `close`, `volume`, `value`) |
| 거래소 조회 실패 | 502 `거래소 조회 실패: <예외 이름>` |

거래가 없던 구간에는 봉이 없고 채우지 않는다.

### 가.3 WebSocket `/ws`

연결 직후 서버가 `init` 메시지를 한 번 보내고, 이후 0.1초마다 `tick` 메시지를 보낸다. 서버는 20초 간격으로 하트비트를 보낸다.

`init` 메시지 필드:

| 필드 | 내용 |
|---|---|
| `t` | `"init"` |
| `markets` | 종목 코드 배열 |
| `added` | 그중 화면에서 추가한 종목 |
| `fee` | 편도 수수료율 |
| `strategy` | 전략 설명(`ObiScalp.describe()`) |
| `candles` | 종목별 1분 봉 최근 600개 (`time` 초, `open`, `high`, `low`, `close`, `volume`) |
| `trades` | 종목별 최근 체결 60건 (`ts`, `p`, `v`, `b`) |
| `books` | 종목별 호가 (`a` 매도, `b` 매수, `ts`) |
| `tickers` | 종목별 시세 (`price`, `chg`, `chg_abs`, `high`, `low`, `prev`, `vol24`, `val24`) |
| `logs` | 판단 기록 최근 200건 (`ts`, `kind`, `market`, `text` 및 부가 값) |
| `blotter` | 청산된 거래 최근 200건 |
| `equity` | 평가자산 곡선 `[초, 금액]` |
| `account` | 브로커 요약, `risk`(위험 한도 상태), `orders`(대기 중인 모의 지정가 주문: `oid`, `market`, `side`, `price`, `qty`, `filled`, `queue`, `placed_ts`, `expires_ts`) |
| `status` | 아래 표 |

`tick` 메시지는 `t: "tick"`, `status`, `account`, `eq`를 항상 담고, 바뀐 것이 있을 때만 `books`, `trades`, `candles`(종목별 마지막 봉 하나), `tickers`, `logs`를 담는다.

`status` 필드:

| 필드 | 뜻 |
|---|---|
| `connected` | 거래소 시세 연결 여부 |
| `reconnects` | 재연결 횟수 |
| `stale` | 호가가 3초 넘게 갱신되지 않은 종목 |
| `msgs_per_s` | 최근 1초 수신 메시지 수 |
| `lag_ms` | 수신 지연 중앙값 |
| `uptime_s` | 가동 시간 |
| `auto` | 자동 진입 켜짐 여부 |
| `now` | 서버 시각(ms, NTP 보정) |
| `recording` | 디스크 기록 여부 |
| `live` | 실주문 브로커 여부 |
| `clock_offset_ms` | 측정한 시계 오차. 측정 전이면 null |
| `trend` | 추세 규칙일 때만. 종목별 `day`(기준일, UTC), `close`, `ma`, `on`(보유 신호), `fresh`(어제 종가 기준인지) |

클라이언트가 보내는 명령(JSON 객체). 그 밖의 메시지와 JSON이 아닌 텍스트는 무시된다.

| 명령 | 예 | 동작 |
|---|---|---|
| `kill` | `{"cmd":"kill","on":true}` | 비상 정지를 걸거나 푼다. 걸면 신규 진입이 차단된다 |
| `auto` | `{"cmd":"auto","on":false}` | 자동 진입을 켜거나 끈다. 보유 포지션의 청산 규칙은 유지된다 |
| `flatten` | `{"cmd":"flatten"}` | 보유 포지션을 모두 청산한다. 두 번 확인은 화면 쪽에서 한다 |
| `order` | `{"cmd":"order","market":"KRW-XRP","side":"buy","krw":100000}` 또는 `{"cmd":"order","market":"KRW-XRP","side":"sell","share":0.5}` | 모의 계좌의 수동 시장가 주문. 매수는 금액, 매도는 보유 수량의 비율(생략하면 전량). 실주문 세션에서는 거절한다. 비상 정지 중에는 매수를 거절한다. 거절 사유는 판단 기록에 `WARN`으로 남는다 |
| `watch` | `{"cmd":"watch","market":"KRW-SOL"}` | 감시 종목을 하나 늘린다. 형식(`KRW-` + 대문자·숫자 1~12자)과 거래소 상장 여부를 확인하고, 합계 16개까지만 받는다. 시세 구독을 다시 보내고 모든 화면에 `init`을 새로 보낸다. 전략의 대상 종목은 바뀌지 않는다 |
| `unwatch` | `{"cmd":"unwatch","market":"KRW-SOL"}` | 화면에서 추가한 종목만 뺀다. 보유 중이거나 미체결 주문이 있으면 거절한다 |
| `perp_order` | `{"cmd":"perp_order","symbol":"BTCUSDT","side":"long","margin":500,"leverage":5}` | 선물 모의 계좌의 시장가 주문. `side`는 `long` 또는 `short`, `margin`은 격리 증거금(USDT), `leverage`는 1부터 계약 한도까지의 정수, `stop`과 `target`은 생략할 수 있는 손절가와 목표가. 공개 호가로 체결을 계산하고 수량 단위로 내림한다. 같은 방향·같은 배율이면 기존 포지션에 더하고, 반대 방향이나 다른 배율은 거절한다. 비상 정지 중에는 거절한다. 거래소로 가는 주문은 없다 |
| `perp_levels` | `{"cmd":"perp_levels","symbol":"BTCUSDT","stop":46000,"target":null}` | 열린 선물 모의 포지션의 손절가와 목표가. 빼면 그대로 두고 `null`이면 해제한다. 현재 마크 가격의 반대쪽이거나 손절가가 강제 청산가보다 멀면 거절한다 |
| `perp_close` | `{"cmd":"perp_close","symbol":"BTCUSDT","share":1}` | 선물 모의 포지션을 공개 호가로 청산한다. `share`는 비율(생략하면 전량). 그 전에 마크 가격이 청산가에 닿았으면 강제 청산으로 기록하고 거절한다 |

명령에 대한 응답 메시지는 없다. 결과는 다음 `tick`의 `logs`와 `account.risk`로 확인한다. `watch`와 `unwatch`가 받아들여지면 `init`이 다시 온다. `perp_order`, `perp_levels`, `perp_close`의 결과는 `/api/v1/paper/perp`의 `last`와 `events`로 확인한다.

## 나. 외부 API 목록

### 나.1 업비트 공개 (키 없음)

| 엔드포인트 | 용도 | 호출 모듈 | 요청 한도 처리 | 실패 처리 |
|---|---|---|---|---|
| `GET https://api.upbit.com/v1/candles/minutes/{unit}` | 분봉 수집, 터미널 시작 시 과거 1분 봉 200개 | `data/upbit.py` (`cli fetch`, `scripts/fetch_exp013.py`, `engine.seed_candles`) | 호출 간격 0.13초 이상. 429면 1초, 2초… 늘려 가며 최대 6회 | 429가 아닌 HTTP 오류는 즉시 예외(418 포함). 네트워크 오류와 시간 초과는 1, 2, 4…초 뒤 재시도, 6회 실패 시 예외. 터미널에서는 경고 한 줄을 남기고 과거 봉 없이 진행 |
| `GET /v1/candles/days` | 일봉 수집, 상장 시점 확인 | `data/daily.py` (EXP-007, EXP-009) | 위와 같은 방식(같은 모듈 안에서만 간격 공유) | 위와 같음 |
| `GET /v1/market/all` | KRW 종목 목록 | `data/daily.py` (EXP-007, EXP-009, `spreads`, 터미널의 실계좌 조회에서 1시간 캐시) | 위와 같음 | 위와 같음 |
| `GET /v1/orderbook` | 스프레드 조사 | `experiments/spreads.py` → `daily.get` | 위와 같음 | 위와 같음 |
| `GET /v1/ticker` | 스프레드 조사의 거래대금 | `experiments/spreads.py` → `daily.get` | 위와 같음 | 위와 같음 |
| `GET /v1/market/all` (`is_details=true`), `GET /v1/ticker` (전 종목) | 터미널의 전 종목 시세. 목록은 1시간 캐시, 시세는 5초마다 | `live/market_api.py` → `daily.get` | 위와 같음 | 예외가 나면 직전 목록을 두고 `error`에 사유를 넣는다 |
| `GET /v1/market/all` (`is_details=true`), `GET /v1/ticker` (전 종목, 100종목씩) | 종목 일일 기록. 하루 한 번(UTC 00:05 뒤) | `live/census.py` → `daily.get` | 위와 같음 | 예외가 나면 파일을 쓰지 않고 10분 뒤 다시 시도한다. 그날 끝까지 실패하면 그날은 빈다 |
| `GET /v1/candles/{minutes/N\|days\|weeks}` | 터미널의 봉 조회(200개씩 뒤로 넘기며 최대 600개) | `live/market_api.py` → `daily.get` | 위와 같음. 같은 요청은 2초 캐시 | 예외는 502 응답으로 바꾼다 |
| `GET /v1/ticker` | 실계좌 보유 코인의 원화 시세 | `live/account.py` `public_prices` | 없음. 15초마다 한 번 호출 | 예외가 나면 직전 잔고 값을 두고 `error`에 사유를 넣는다. 시간 초과 10초 |
| `wss://api.upbit.com/websocket/v1` | 체결·호가 기록 | `data/stream.py` | 해당 없음 | 끊기면 1초부터 두 배씩, 최대 60초 간격으로 재연결. 끊김을 `events.jsonl`에 기록. 서버 오류 메시지도 기록 |
| `wss://api.upbit.com/websocket/v1` | 터미널의 시세·체결·호가 | `live/engine.py` `feed` | 해당 없음 | 끊기면 1초부터 두 배씩, 최대 30초 간격으로 재연결. 판단 기록에 경고 |

`data/upbit.py`와 `data/daily.py`는 호출 간격 변수를 각자 갖는다. 두 모듈을 한 프로세스에서 동시에 쓰면 합산 호출 수는 조절되지 않는다. 기록기, 터미널, 실험은 별도 프로세스라서 프로세스 사이의 합산도 조절되지 않는다. 응답 헤더 `Remaining-Req`는 읽지 않는다.

WebSocket은 30초마다 ping을 보내고 20초 안에 응답이 없으면 끊긴 것으로 본다.

### 나.2 업비트 비공개 (JWT 필요)

모두 `exec/upbit.py`의 `UpbitPrivate`를 거친다. 시간 초과는 10초다.

| 엔드포인트 | 용도 | 호출하는 곳 | 필요한 키 권한 |
|---|---|---|---|
| `GET /v1/accounts` | 잔고 | `exec/check.py`, `cli smoke`, `cli live --real`, `live/account.py`(터미널 `--account`) | 자산조회 |
| `GET /v1/orders/chance` | 수수료율, 최소 주문 금액 | `exec/check.py`, `cli smoke`, `cli live --real` | 주문조회 |
| `GET /v1/order` | 주문 결과 조회(uuid 또는 identifier) | `exec/live.py` `_wait` | 주문조회 |
| `POST /v1/orders` | 주문 | `exec/live.py` `_send` → `UpbitPrivate.place` | 주문하기 |
| `DELETE /v1/order` | 주문 취소 | 호출하는 곳 없음(함수만 있음) | 주문하기 |

엔드포인트별 필요 권한은 업비트 문서 기준으로 적은 것이다. 저장소에는 세 권한이 필요하다는 것만 기록돼 있고(`docs/GO_LIVE.md` 2절, `exec/check.py`의 `out_of_scope` 안내) 엔드포인트별 대응은 기록돼 있지 않다.

요청 한도와 실패 처리(`UpbitPrivate._call`):

- GET과 DELETE는 429를 받으면 1초, 2초 쉬고 최대 3회 보낸다. POST는 429를 받아도 다시 보내지 않는다.
- 상태 코드 400 이상은 `UpbitError(status, name, message)`로 올린다. 오류 이름은 응답 본문의 `error.name`이다.
- 네트워크 오류는 그대로 예외로 올라간다. 재시도하지 않는다.
- `exec/check.py`는 오류 이름 여섯 가지(`no_authorization_ip`, `invalid_access_key`, `jwt_verification`, `invalid_query_payload`, `out_of_scope`, `expired_access_key`)에 한국어 안내를 붙인다.
- `LiveBroker._send`는 주문 전송이나 결과 조회에서 예외가 나면 재주문하지 않고 `gate.halted`를 세운다. 운영자가 거래소에서 원장의 `identifier`로 주문을 확인해야 한다.
- 주문마다 `identifier`(`argus-` + 무작위 32자리 16진수)를 붙인다. 원장에는 `identifier`와 거래소 `uuid`가 남는다.

서명은 HS512 JWT다. 페이로드는 `access_key`, `nonce`(UUID), 그리고 파라미터가 있을 때 `query_hash`(파라미터 문자열의 SHA-512)와 `query_hash_alg`이다. 파라미터 문자열은 `key=value`를 `&`로 이은 것이고 URL 인코딩하지 않는다. GET 서명과 시장가 POST 서명은 실제 거래소가 받아들였다(`docs/GO_LIVE.md` 6절). 지정가 주문과 취소의 서명은 실제 거래소에서 확인하지 않았다(미확인).

실주문 브로커가 실제로 보내는 주문은 시장가 매수(`side=bid`, `ord_type=price`)와 시장가 매도(`side=ask`, `ord_type=market`) 둘이다.

### 나.3 외부 공개 파일 (키 없음)

| 엔드포인트 | 용도 | 호출 모듈 | 요청 간격 | 실패 처리 |
|---|---|---|---|---|
| `https://datasets.tardis.dev/v1/upbit/{trades\|book_snapshot_5}/YYYY/MM/DD/{종목}.csv.gz` | 매월 1일 무료 파일(EXP-010, EXP-012, EXP-014) | `data/tardis.py` `fetch` | 파일마다 0.3초 쉼 | 404는 `.missing` 표시 파일을 남기고 넘어간다. 그 밖의 HTTP 오류와 네트워크 오류는 예외로 중단. 재시도 없음. 내려받기는 `.part`에 쓴 뒤 이름을 바꾼다. 시간 초과 120초 |
| `https://data.binance.vision/data/spot/daily/klines/{심볼}/1s/{심볼}-1s-{날짜}.zip` | 1초 봉(EXP-014) | `data/binance.py` `fetch` | 파일마다 0.2초 쉼 | 404는 `.missing` 표시. 그 밖의 오류는 예외로 중단. 재시도 없음. 임시 파일을 거치지 않고 바로 쓴다. 시간 초과 60초 |

| `https://api.bybit.com/v5/market/{tickers\|open-interest\|funding/history\|account-ratio}` | 파생 지표 화면 | `live/derivs.py` `_get` | 화면이 열려 있을 때 5초마다 요청하되 캐시 시간 안에서는 호출하지 않음 | 오류는 화면에 502로 표시. 재시도 없음 |
| `https://api.bybit.com/v5/market/{kline\|tickers\|orderbook\|mark-price-kline\|funding/history\|risk-limit}` | 선물 모의 장부(EXP-037)의 신호, 체결 계산, 펀딩비, 강제 청산 점검 | `live/futures.py` → `derivs._get` | 10분마다 한 번. 4시간 봉은 종목마다 하루 한 번, 호가는 포지션이 바뀔 때만 | 실패한 종목은 그 판단에서 빼고 10분 뒤 다시 본다. 정산을 미루면 원장에 아무것도 쓰지 않는다 |
| `https://api.bybit.com/v5/market/{instruments-info\|tickers\|funding/history\|orderbook\|mark-price-kline}` | 펀딩비 캐리 관찰 장부(EXP-040, EXP-043)의 종목 목록, 7일 펀딩비, 체결 계산, 펀딩비 정산 | `live/carry.py` → `derivs._get` | 10분마다 전 종목 시세 한 번. 월요일 00:05 UTC 뒤 첫 판단에서 종목 목록 한 번과 후보 종목마다 펀딩비 이력 한 번(2026-12-31 점검에서 222종목, 요청 사이 0.05초), 바뀌는 포지션마다 호가 한 번. 하루 한 번 보유 포지션마다 펀딩비 이력 | 펀딩비 이력 실패가 후보의 5%를 넘으면 그 주 형성을 다음 판단으로 미룬다. 정산을 받지 못한 포지션은 닫지 않고 10분 뒤 다시 본다 |
| `wss://stream.bybit.com/v5/public/linear` 토픽 `allLiquidation.{심볼}` | 청산 체결 수집(BTC, ETH, XRP, SOL, DOGE, 별도 연결로 거래대금 상위 알트 200종목) | `live/derivs.py` `keep_streaming` | 상시 연결, 20초 하트비트 | 끊기면 1초부터 60초까지 늘려 가며 재연결. 끊긴 구간은 채우지 않는다. 받은 체결과 연결·끊김 표시는 `data/raw/bybit/liquidations/`에 날짜별로 기록 |

두 로더 모두 2026년 날짜를 요청하면 `ValueError`를 낸다. 파일의 체크섬은 검증하지 않는다.

### 나.4 NTP

| 서버 | 용도 | 호출 모듈 | 주기 | 실패 처리 |
|---|---|---|---|---|
| `time.google.com`, `time.cloudflare.com`, `time.windows.com`, `pool.ntp.org` (UDP 123) | PC 시계 오차 측정 | `clock.py` (기록기, 터미널, `argus ready`) | 10분마다. 측정 실패 시 60초 뒤 다시 | 서버별 시간 초과 2초. 왕복 지연 0.5초 초과 응답은 버린다. 응답한 서버가 둘 미만이거나 서버 간 차이가 1초를 넘으면 측정을 받아들이지 않고 직전 보정값을 유지한다 |

### 나.5 설치·배포 시에만 쓰는 외부 주소

| 주소 | 쓰는 곳 |
|---|---|
| PyPI (uv가 사용) | `uv sync` |
| `https://astral.sh/uv/install.sh` | `deploy/recorder-setup.sh` (서버에 uv가 없을 때) |
| 이 저장소의 GitHub 주소 | `deploy/recorder-setup.sh` (저장소 복제) |
| Ubuntu 패키지 저장소 | `deploy/recorder-setup.sh` (`git`, `curl`, `chrony`) |

화면은 외부 주소에서 아무것도 받지 않는다. 차트 라이브러리와 글꼴은 `live/static/vendor/`에 있다.

## 다. API 키 관리

### 다.1 보관 위치와 읽을 수 있는 주체

| 단계 | 위치 | 형태 | 읽을 수 있는 주체 |
|---|---|---|---|
| 발급 | 업비트 Open API 관리 화면 | – | 운영자 |
| 저장 | `%LOCALAPPDATA%\argus\upbit-keys.xml` | PowerShell `SecureString`을 `Export-Clixml`로 저장. Windows DPAPI로 암호화된다 | 같은 PC의 같은 Windows 사용자로 도는 프로세스 |
| 사용 | 프로세스 환경 변수 `ARGUS_UPBIT_ACCESS_KEY`, `ARGUS_UPBIT_SECRET_KEY` | 평문 | 그 PowerShell 프로세스와 자식 프로세스(`uv`, `python`) |
| 프로그램 안 | `UpbitPrivate`의 비공개 속성 | 평문 | 해당 프로세스 |

키를 환경 변수에 올리는 스크립트는 `scripts/start-live.ps1`(점검, 연결 시험, 실주문)과 `scripts/terminal.ps1`(잔고 조회용)이다. `scripts/record.ps1`과 `scripts/report.ps1`은 키를 읽지 않는다. 저장소, `config/live.toml`, `data/`에는 키가 들어가지 않는다.

`scripts/set-keys.ps1`은 입력을 가린 채 받고(`Read-Host -AsSecureString`), 빈 값이면 저장하지 않는다.

### 다.2 필요한 권한과 거래소 쪽 설정

`docs/GO_LIVE.md` 2절에 따른다. 거래소 화면에서 운영자가 직접 설정하며 코드가 강제하지 않는다.

- 켜는 권한: 자산조회, 주문조회, 주문하기.
- 켜지 않는 권한: 출금하기.
- 이 PC의 공인 IP를 허용 목록에 등록한다. 등록하지 않으면 `no_authorization_ip`가 온다. IP 값은 어떤 문서에도 적지 않는다.
- 실거래용 키는 따로 발급하고 계좌에는 잃어도 되는 금액만 둔다.

잔고 조회만 쓰는 터미널(`--account`)도 같은 키 파일을 쓴다. 조회 전용 키를 따로 두는 구조는 없다(미구축). 주문 권한이 있는 키가 터미널 프로세스의 환경 변수에 올라간다는 뜻이다. 터미널 코드에는 잔고 목록 함수만 넘어가지만, 프로세스 수준에서는 분리되지 않는다.

### 다.3 교체와 폐기

자동 교체는 없다. 구현된 수단은 다음 둘이다.

| 작업 | 방법 | 근거 |
|---|---|---|
| 로컬 키 삭제 | `Remove-Item "$env:LOCALAPPDATA\argus\upbit-keys.xml"` | `scripts/set-keys.ps1` 주석 |
| 로컬 키 교체 | `scripts/set-keys.ps1`을 다시 실행한다(파일을 덮어쓴다) | `scripts/set-keys.ps1` |

키 파일을 지우거나 바꾼 뒤에도 이미 떠 있는 터미널 프로세스는 옛 키를 환경 변수에 갖고 있다. `ARGUS Terminal` 작업을 다시 시작해야 반영된다([07](07-운영절차서.md) 2절).

거래소 쪽 폐기(업비트 화면에서 키 삭제)와 정기 교체 주기는 문서에 절차가 없다(미구축). 키가 만료되거나 삭제되면 `argus keycheck`가 `expired_access_key` 또는 `invalid_access_key`로 알려 준다.

### 다.4 기록하지 않는 것

| 항목 | 처리 | 근거 |
|---|---|---|
| 키 값 | 출력, 로그, 원장 어디에도 쓰지 않는다. `UpbitPrivate`의 `repr`은 `UpbitPrivate(keys hidden)`이다 | `exec/upbit.py`, `tests/test_exec.py` |
| 준비 점검표의 키 항목 | 유무만 보이고 값은 "값은 표시하지 않음" | `exec/gate.py` `start_checks` |
| JWT, Authorization 헤더 | 기록하지 않는다 | `exec/upbit.py`에 출력·로그 호출이 없다 |
| 오류 메시지 | `UpbitError`에는 상태 코드, 오류 이름, 거래소 메시지만 들어간다 | `exec/upbit.py` |

기록되는 것 가운데 민감한 것은 다음과 같다. 모두 `data/` 아래이고 저장소에 올라가지 않는다.

- `argus keycheck`는 주문 가능 원화 금액과 보유 코인 종류를 콘솔에 출력한다. `start-live.ps1`은 이 출력을 로그 파일에 쓰지 않는다.
- 실주문 원장과 연결 시험 원장에는 주문 `identifier`, 거래소 `uuid`, 수량, 금액, 수수료가 남는다.
- `data/logs/live-real.log`에는 실주문 터미널의 콘솔 출력이 남는다.

## 라. 문서와 코드의 차이

| 문서 | 코드 | 내용 |
|---|---|---|
| `src/argus/exec/upbit.py:7`, `src/argus/exec/live.py:1` | `docs/GO_LIVE.md:77` | 모듈 설명은 실제 거래소에서 실행한 적이 없다고 한다. GO_LIVE.md에는 연결 시험 통과가 기록돼 있다 |
| `docs/GO_LIVE.md:25` | `scripts/set-keys.ps1:11` | "환경 변수로만 넣는다"고 하나 키는 DPAPI 파일에 저장되고 스크립트가 환경 변수로 옮긴다. 같은 문서 35행이 이를 설명한다 |
| `docs/research/EXCHANGE_UPBIT.md:65`~`67` | `docs/GO_LIVE.md:75` | 수수료 확정값을 조회하지 않았다고 하나 이후 실제 계정에서 확인됐다 |

`vol_surge`와 `vol_z`는 EXP-051의 대상 종목 규칙과 신호를 그대로 쓴다(`live/surge.py`가 실험의 함수를 부른다). UTC 날짜가 바뀌고 1분 뒤부터 종목마다 일봉 63개를 1초에 한 번씩 받아 계산하고, 그날 한 번만 한다. 받은 일봉은 메모리에만 두고 파일로 남기지 않는다. 표시일 뿐이고 어떤 진입 규칙에도 쓰이지 않는다.
