<p>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="src/argus/live/static/brand/svg/argus-original-dark.svg">
    <img src="src/argus/live/static/brand/svg/argus-original-light.svg" width="252" height="60" alt="ARGUS">
  </picture>
</p>

# argus
Argus(아르고스)는 업비트 기반의 24시간 가상자산 자동매매 시스템입니다. 실시간 시장 분석, 다중 전략, AI 기반 지속 학습과 동적 리스크 관리를 통해 변화하는 시장 환경에 스스로 적응하며 장기적인 자산 성장을 추구합니다.

## 현재 상태

연구 단계입니다. 주문을 보내는 코드는 없습니다.

- 연구 문서: [docs/research](docs/research) (근거, 전략, 실험, 업비트 명세)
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
uv run argus live             # 모의투자 터미널, http://127.0.0.1:8787
```

모의투자 터미널 설명은 [docs/TERMINAL.md](docs/TERMINAL.md)에 있습니다. 실제 주문은 전송되지 않습니다.

데이터는 `data/`에 저장되며 저장소에 올리지 않습니다.
