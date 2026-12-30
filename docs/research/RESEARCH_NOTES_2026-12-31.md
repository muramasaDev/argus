# 연구 노트 2026-12-31: 알트코인 가설 문헌 조사

## 목적

알트코인 대상 실험이 모두 기각 또는 근거 부족으로 끝났다(EXP-007, 009, 013, 015, 016, 017, 018, 019, 020, 023, 024). 자료를 다시 돌려 보며 가설을 고르면 우연히 맞는 결과를 고르게 된다. 그래서 자료를 보지 않고 문헌에서 먼저 찾았다.

조건: 업비트 원화 현물, 매수만, 수수료 편도 0.05%, 보유 수 분 ~ 수 일. 이미 시험한 가설은 제외했다.

## 결론

**사전 등록할 만한 가설을 찾지 못했다.** 전문을 읽은 두 편은 모두 매수만 하는 현물에서 비용을 넘기 어렵다. 나머지는 초록 수준의 확인이다. 새 실험은 등록하지 않는다.

확인 수준 표기: 전문 = 본문을 읽음, 초록 = 초록만 읽음, 미확인 = 검색 요약에서만 봄. 아래 수치는 조사 단계의 인용이다. 실험을 등록하게 되면 그 전에 원문을 다시 읽어 맞춘다.

## 검토한 가설

### 1. 같은 요일 계절성 (전문)

- 주장: 지난 20주 동안 같은 요일의 평균 수익률이 높았던 종목이 그 요일에 더 오른다.
- 출처: Long, Zaremba, Demir, Szczygielski, Vasenin (2020), "Seasonality in the Cross-Section of Cryptocurrency Returns", Finance Research Letters 35, 101566. https://repository.up.ac.za/handle/2263/76329
- 표본: 151종목, 일별 종가, 2016-08-05 ~ 2019-12-16.
- 보고된 효과: 매수-매도 5분위 차이의 일평균 0.31%(동일가중), t 2.05.
- 약점: 매수 쪽만 보면 유의하지 않다(상위 5분위 평균 0.27%, t 1.62, 3요인 알파 0.03, t 0.29). 효과는 하위 5분위(공매도 쪽)에서 나온다. 거래 비용을 다루지 않았다.
- 반대 증거: Mueller (2024), "Revisiting seasonality in cryptocurrencies", Finance Research Letters 64 (초록). 견고하지 않다고 보고한다. https://ideas.repec.org/a/eee/finlet/v64y2024ics1544612324004598.html
- 판단: 등록하지 않는다. 효과가 공매도 쪽에 있고, 매일 교체하면 왕복 0.10%와 스프레드가 든다. 이 구조는 EXP-016(일간 반전·모멘텀, 기각)과 같다.

### 2. 비트코인이 소형 알트코인을 1 ~ 3분 선행 (전문)

- 주장: 직전 1분의 비트코인 수익률이 유동성 낮은 알트코인의 다음 수익률을 예측한다.
- 출처: Kurihara, Matsumoto (2026), "Price Transmission from Bitcoin to Altcoins: High-Frequency Evidence and Implications for Trading Strategy", Asia-Pacific Financial Markets, doi 10.1007/s10690-026-09589-z.
- 표본: 바이낸스 1분 종가. 매매 시험은 소형 5종목과 ETH, LTC, 한 달 창의 마지막 주.
- 보고된 효과: 소형 종목의 1분 지연 상관 0.12 ~ 0.19.
- 약점: 수수료를 0.02%로 가정했다. 1분 종가에 체결된다고 보았고 스프레드가 없다. 진입 기준이 로그수익률 0 ~ 0.0002다. ETH와 LTC에서는 손실이다.
- 반대 증거: Jia, Wu, Yan, Liu (2023), Journal of Empirical Finance 74 (초록). 음의 선행-후행 효과를 보고한다. https://ideas.repec.org/a/eee/empfin/v74y2023ics0927539823000956.html
- 판단: 등록하지 않는다. 논문의 기준으로 거래당 기대값이 1 ~ 2bp인데 업비트 왕복 비용은 10bp와 스프레드다. EXP-014(바이낸스 선행, 예측력은 있으나 비용을 넘지 못해 기각)와 같은 결론이다.

### 3. 일중 시계열 모멘텀 (초록)

- 주장: 첫 30분 수익률이 마지막 30분 수익률을 예측한다.
- 출처: Shen, Urquhart, Wang (2022), "Bitcoin intraday time series momentum", Financial Review 57(2); Wen, Bouri, Xu, Zhao (2022), North American Journal of Economics and Finance 62, 101733.
- 표본과 효과 크기: 읽은 범위에서는 확인하지 못했다.
- 반대 증거: Wu, Pinsky (2026), Journal of Risk and Financial Management 19(9), 692 (본문 일부). 시간봉 BTC·ETH, 2016 ~ 2025. 12시간 구간 사이에서는 반전이 나오고, 규칙의 이득은 부트스트랩에서 유의하지 않다. 비용은 0 ~ 2bp만 시험했다. https://www.mdpi.com/1911-8074/19/9/692
- 판단: 등록하지 않는다. 근거가 BTC·ETH에 한정되고 알트코인 적용은 미확인이다. 24시간 시장에서 "첫 30분"의 정의도 임의적이다.

## 제외한 것

| 가설 | 사유 |
|---|---|
| MAX 효과(최근 최대 일수익률) | Li, Urquhart, Wang, Zhang (2021, 초록)은 양의 효과를 보고하나 반대 부호의 보고가 있다(미확인). 비용 시험을 찾지 못했다 |
| 봉 전환 시점 효과 | Shanaev, Vasenin, Stepanov (2023). BTC만 다루고 효과가 분당 1bp 미만이다(미확인) |
| 미결제약정, 롱·숏 비율, 청산으로 종목 정렬 | 수익률을 시험한 논문을 찾지 못했다 |

## 일반적인 주의

Fieberg, Liedtke, Zaremba (2024), International Review of Financial Analysis 94 (초록): 암호화폐 모멘텀은 거래 비용이 크고 알파의 대부분이 공매도 쪽에서 나온다고 보고한다. https://ideas.repec.org/a/eee/finana/v94y2024ics1057521924001509.html

지금까지의 자체 실험 결과와 같은 방향이다. 매수만 하는 현물에서, 0.10% 왕복 비용으로, 짧은 보유의 알트코인 규칙이 남는다는 근거는 문헌에서도 찾지 못했다.

## 한계

- 출판사와 저장소 여러 곳이 자동 조회를 막아 전문을 읽은 것은 두 편이다.
- 미확인으로 남은 것: Guo, Sang, Tu, Wang (2024, Journal of Economic Dynamics and Control 163)의 "비용 차감 후 일 2.16%" 보고. 비용 수준과 매수 쪽만의 성과를 확인하지 못했다. 원문을 구하면 다시 본다.
