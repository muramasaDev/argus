# 기록기 상시 실행

EXP-004와 EXP-008은 호가·체결 기록이 7일 이상 필요하다. 기록기는 업비트 공개 데이터만 받는다. API 키를 쓰지 않고 주문을 보내지 않는다.

## 1. 이 PC (Windows 작업 스케줄러)

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install-recorder-task.ps1
```

- 작업 이름: `ARGUS Recorder`. 로그인할 때 시작하고, 기록기가 끝나면 10초 뒤 다시 켠다.
- 기록 대상: KRW-BTC, KRW-ETH, KRW-ICNT, KRW-HOME, KRW-TRUST, KRW-ZRX, KRW-POD. `scripts\record.ps1`의 `$Market`에서 바꾼다.
- 로그: `data\logs\recorder.log`. 데이터: `data\raw\upbit\stream`.
- 상태 확인: `Get-ScheduledTask -TaskName "ARGUS Recorder"`.
- 제거: `Unregister-ScheduledTask -TaskName "ARGUS Recorder" -Confirm:$false`.
- **이 작업이 도는 동안 터미널은 `uv run argus live --no-record --no-auto`로 켠다.** 둘 다 기록하면 같은 데이터가 두 번 저장된다.
- PC가 꺼지거나 절전에 들어가면 그 시간은 기록되지 않는다. 전원 설정은 이 스크립트가 바꾸지 않는다.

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
