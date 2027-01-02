# 기록기 상시 실행

EXP-004와 EXP-008은 호가·체결 기록이 7일 이상 필요하다. 기록기는 업비트 공개 데이터만 받는다. API 키를 쓰지 않고 주문을 보내지 않는다.

## 1. 이 PC (Windows 작업 스케줄러)

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install-recorder-task.ps1
```

- 작업 두 개를 등록한다. `ARGUS Recorder`(기록기)와 `ARGUS Terminal`(모의투자 터미널, http://127.0.0.1:8787). 로그인할 때 시작하고, 끝나면 10초 뒤 다시 켠다.
- 기록 대상: KRW-BTC, KRW-ETH, KRW-ICNT, KRW-HOME, KRW-TRUST, KRW-ZRX, KRW-POD. `scripts\record.ps1`의 `$Market`에서 바꾼다.
- 터미널 작업은 기록하지 않고(`--no-record`) 모의 자동 진입을 켠 채 시작한다(2026-12-31부터, 사용자 결정. 실주문 옵션은 없다). 기록은 기록기 작업만 한다.
- 기록기가 도는 동안 Windows에 절전하지 않도록 요청한다(전원 설정은 바꾸지 않는다. 기록기가 끝나면 요청도 끝난다). 노트북 덮개를 닫거나 전원 버튼으로 절전하면 막지 못한다.
- 로그: `data\logs\recorder.log`, `data\logs\terminal.log`. 데이터: `data\raw\upbit\stream`.
- 상태 확인: `Get-ScheduledTask -TaskName "ARGUS *"`.
- 제거: `"ARGUS Recorder","ARGUS Terminal" | ForEach-Object { Unregister-ScheduledTask -TaskName $_ -Confirm:$false }`. 그 뒤 남은 `python.exe`, `uv.exe` 프로세스를 끝낸다.
- `ARGUS Report` 작업이 매시간 `uv run argus exp008`, `exp004`, `ready`를 다시 실행해 보고서를 최신으로 둔다. 보고서 파일만 고치며 커밋하지 않는다. 그래서 작업 폴더에 변경된 보고서가 남는다. 점검 결과는 `data\logs\ready.txt`.
- 설치 스크립트를 다시 실행하면 이 프로젝트의 기록기·터미널 프로세스를 끝내고 새로 켠다.
- PC가 꺼져 있거나 로그인하지 않은 동안은 기록되지 않는다.
- 2026-12-29 16:43~16:50(UTC)에는 설치 과정에서 기록기 두 개가 겹쳐 돌아 같은 메시지가 두 번 저장됐다. EXP-004와 EXP-008은 거래소 시각과 체결 번호를 키로 읽어 중복을 하나로 합친다(코드 확인).

## 2. 서버 (Ubuntu, systemd)

메모리 1GB 서버면 충분하다. 서버 계정 생성과 결제 수단 등록은 직접 한다.

```bash
curl -LO https://raw.githubusercontent.com/muramasaDev/argus/feat/research-foundation/deploy/recorder-setup.sh
bash recorder-setup.sh
```

- 저장소를 받고, `uv`로 의존성을 설치하고, `argus-recorder` 서비스를 등록해 켠다. 시계 동기화(chrony)도 켠다.
- 종목 변경: `ARGUS_MARKETS="KRW-BTC KRW-ETH" bash recorder-setup.sh`.
- 로그: `journalctl -u argus-recorder -f`. 중지: `sudo systemctl disable --now argus-recorder`.
- 이 스크립트는 실제 서버에서 실행해 보지 않았다(미검증). 문법 검사만 했다.

### 데이터 가져오기

PC에서 실행한다. 서버 주소와 키 파일은 본인 것으로 바꾼다.

```bash
mkdir -p data-server/raw/upbit
scp -r -i <키 파일> ubuntu@<서버 주소>:argus/data/raw/upbit/stream/ data-server/raw/upbit/
```

서버와 PC가 같은 시간대를 기록했다면 파일 이름이 겹친다. 서버 데이터는 별도 데이터 폴더에 받고(예: `data-server/raw/upbit/`), 실험은 한쪽만 가리켜 실행한다: `uv run argus --data data-server exp008`. 두 기록을 합쳐 쓰지 않는다(수신 시각 기준이 다르다).

### 용량

실측: BTC·ETH 약 3시간과 5개 종목 약 1.5시간에 19MB(압축). 7개 종목 기준 하루 100~200MB로 추정한다(추정값, 며칠 뒤 실측으로 바꾼다).

## 3. 시계

PC 시계는 NTP보다 약 2.2초 늦다(2026-12-30 측정). Windows 시계를 맞추려면 관리자 권한이 필요하다. 대신 두 가지를 한다.

- **프로그램 안 보정.** `src/argus/clock.py`가 NTP 서버 네 곳(time.google.com, time.cloudflare.com, time.windows.com, pool.ntp.org)에 10분마다 물어 중앙값을 쓴다. 두 곳 이상이 답하고 서로 1초 안에서 일치할 때만 받아들인다. 터미널의 수신 지연과 판단 시각이 이 보정을 쓴다.
- **기록 데이터.** `recv_ts`는 보정하지 않은 PC 시각 그대로 저장한다. 측정한 오차는 `data/raw/upbit/clock/날짜.jsonl`에 남겨 나중에 적용할 수 있다. 실험은 거래소 시각을 쓰므로 영향이 작다.
- **Windows 시계 자체를 맞추려면** 관리자 PowerShell에서 `scripts\enable-time-sync.ps1`을 한 번 실행한다(선택).

## 감시 (자동 재시작)

`ARGUS Recorder`와 `ARGUS Terminal` 작업은 트리거가 둘이다: 로그온 시, 그리고 5분마다.
작업이 돌고 있으면 5분 트리거는 무시된다(결과 코드 `0x800710E0`, 정상). 작업이 죽어 있으면 5분 안에 다시 시작한다.

2026-12-30 13:29 KST에 세 작업이 동시에 종료 코드 `0xC000013A`(콘솔 종료)로 끝났고, 로그온 트리거만 있어 다시 시작되지 않았다.
13:29:47~13:31:33 구간(약 2분)의 호가·체결 기록이 비어 있다. 종료 원인은 이벤트 로그에서 확인하지 못했다(미확인).

2026-12-30 19:23 KST 무렵 기록기와 터미널을 수동으로 멈췄다가 다시 켰다(약 7초, 재접속 시간 별도). `pyproject.toml`을 고친 뒤 `uv`가 실행 파일을 다시 설치하려 했는데, 돌고 있는 기록기와 터미널이 그 파일을 잡고 있어 실패했기 때문이다. 이 구간의 호가·체결 기록은 비어 있고 채우지 않는다.
교훈: 기록기가 도는 동안에는 `pyproject.toml`을 바꾸지 않는다. 바꿔야 하면 두 작업을 멈추고 `uv sync`를 한 뒤 다시 켠다. 그러지 않으면 감시 트리거의 재시작도 같은 이유로 실패한다.
