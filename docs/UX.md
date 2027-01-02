# 터미널 화면 설계 근거

터미널(`src/argus/live/static/`)의 배치와 조작 방식을 왜 이렇게 했는지 적는다. 각 결정에 근거 문헌을 붙였다.
문헌의 서지와 요지는 2026-12-30에 초록 또는 본문을 직접 열어 확인했다. 확인하지 못한 부분은 "미확인"으로 표시했다.
문헌은 일반 원리의 근거일 뿐이다. **이 화면으로 사용자 실험을 한 적은 없다.** 아래 결정이 이 화면에서 실제로 효과가 있는지는 검증하지 않았다.

## 시각 방향

- 요구: 검은 배경, 해커 터미널 같은 화면.
- 순수 검정(`#000`) 바탕, 흰색·회색 글자, 산세리프 글꼴 하나(Pretendard, 숫자는 고정폭 숫자). 2026-12-30 인광 초록과 고정폭 글꼴을 걷어냈다. 색과 글꼴의 참고는 hancolab.com(검정 바탕, 흰 글자, Pretendard, 남색 기운의 면과 경계선)이다. 고정폭 글꼴은 명령줄과 키 표시에만 남겼다. 장식 효과(주사선, 번짐, 글자 비)는 넣지 않았다. 읽는 속도를 떨어뜨리기 때문이다.
- 색은 한 규칙이다: 상승·매수·수익은 초록(`#3ddc84`), 하락·매도·손실은 빨강(`#ff5a52`). 손익에는 부호를 항상 붙인다. 호박색은 경고와 모의투자, 정상 상태 표시는 옅은 초록(`#57d9a3`), 선택은 흰색으로 나타낸다.
- 간격과 굵기(2026-12-30 정리): 여백, 간격, 행 높이는 4px의 배수로 둔다(작은 컨트롤 안의 미세 조정만 2px). 패널 안쪽 여백은 12px, 표와 호가의 행 높이는 20px, 명령 줄은 32px. 글자 굵기는 400·500을 기본으로 하고 강조는 600까지만 쓴다. 위계는 굵기가 아니라 크기와 밝기로 나눈다. 모서리는 4px 하나, 그림자는 떠 있는 도움말 창에만 쓴다. 움직임은 가격이 바뀔 때의 짧은 깜박임뿐이고 반복되는 애니메이션은 없다.

## 결정과 근거

| # | 결정 | 근거 | 근거가 말하는 것 |
|---|---|---|---|
| 1 | 비상 정지 버튼을 화면 오른쪽 위 모서리에 붙이고 넓게 만들었다. 단축키 K는 유지 | Fitts (1954) | 목표가 가깝고 넓을수록 조준 동작이 빨라진다. 모서리 목표는 포인터가 지나칠 수 없다는 것은 이 법칙의 통상적 응용이며, 이 논문에 직접 나오는 말은 아니다 |
| 2 | 상단에 모든 종목의 가격과 등락률을 항상 보이고, 선택한 종목만 호가·차트·체결로 펼친다 | Shneiderman (1996), Cockburn 외 (2009) | "전체 먼저, 확대와 거르기, 필요할 때 상세". 개요와 상세를 공간으로 나누는 방식은 검토된 네 가지 중 하나다 |
| 3 | 체결 목록을 호가 바로 아래, 같은 열에 두어 가격 열이 세로로 이어지게 했다. 계좌와 위험 한도는 오른쪽 한 열에 모았다 | Wickens & Carswell (1995) | 같은 판단에 함께 쓰는 정보는 가까이 둔다 |
| 4 | 연결 상태, 수신 지연, 호가가 갱신된 지 몇 초인지, 모의/실거래 여부를 항상 표시한다. 호가가 1초 넘게 멈추면 호박색, 3초면 흐리게 하고 경고 줄을 띄운다 | Nielsen (1994) 시스템 상태의 가시성; Card 외 (1991) | 시스템이 지금 무슨 상태인지 계속 알려야 한다. 0.1초, 1초, 10초가 지각·즉시 응답·단위 작업의 시간 기준이다 |
| 5 | 현재가가 바뀌면 방향 색으로 0.5초 깜박인다. 새 체결 줄도 잠깐 밝아진다 | Rensink 외 (1997) | 주의가 가 있지 않으면 큰 변화도 놓친다 |
| 6 | 색은 의미에만 쓴다(방향, 경고, 정상). 실거래 모드에서는 상단 테두리와 배지, 하단 문구가 빨강으로 바뀐다 | Healey & Enns (2012) | 주의와 시각 기억 연구의 개관. 색상이 전주의적으로 처리된다는 내용은 본문에 있으나 본문은 열지 않았다(미확인) |
| 7 | 모든 조작을 하단 명령 줄에서도 할 수 있다. 입력하면 후보가 줄어들며 표시되고 Tab으로 완성한다 | Hick (1952); Nielsen (1994) 기억보다 인식 | 선택지가 많을수록 선택 시간이 길어진다(선택지 수의 로그에 비례). 외우게 하지 말고 보여 준다 |
| 8 | 버튼에 단축키를 표기하고, `?`로 단축키·명령 목록을 연다 | Nielsen (1994) 기억보다 인식 | 위와 같음 |
| 9 | 현물 전량 매도는 두 번 눌러야(또는 두 번 입력해야) 실행된다. 자동 진입(A)과 비상 정지 해제(K)도 3초 안에 두 번 눌러야 하고, 비상 정지를 거는 K는 한 번이다. 한 글자 단축키는 주지 않았다. 없는 명령을 치면 비슷한 명령을 알려 준다 | Nielsen (1994) 오류 예방 | 오류가 나기 전에 막는다 |
| 10 | 글자 크기를 12px에서 13px로 키우고, 가장 흐린 글자도 대비 5.7:1 이상으로 맞췄다 | WCAG 2.2 SC 1.4.3; Piepenbrock 외 (2013) | 본문 글자는 대비 4.5:1 이상. **밝은 바탕에 어두운 글자가 그 반대보다 읽기 성적이 좋다** |
| 11 | 상황 인식 순서로 읽히게 했다: 위에서 상태(무엇이 일어나는가), 가운데 시장과 계좌(무슨 뜻인가), 아래 판단 기록(왜 그렇게 했는가) | Endsley (1995) | 동적 환경의 상황 인식 이론. 지각·이해·예측 3단계는 초록에 없어 이 문서에서는 확인하지 못했다(미확인) |

## 근거와 어긋나는 선택

검은 배경은 10번 근거(Piepenbrock 외)와 반대 방향이다. 그 연구는 밝은 바탕을 권한다. 사용자가 검은 배경을 지정했으므로 따랐고, 글자 크기와 대비를 올려 손실을 줄였다. 줄였다는 것은 설계 의도이며 측정한 결과가 아니다.

## 조작

| 키 | 동작 |
|---|---|
| `/` | 명령 줄로 이동. `Esc`로 나옴 |
| `1`–`9` | 종목 전환 |
| `A` | 자동 진입 켜기 / 끄기 (두 번) |
| `K` | 비상 정지 (한 번) / 해제 (두 번) |
| `?` | 도움말 |

명령: `btc`·`eth`·번호(종목), `auto on`/`auto off`, `kill`/`kill off`, `flat`(5초 안에 두 번), `trades`/`research`/`ready`, `help`.

## 문헌

1. Fitts, P. M. (1954). The information capacity of the human motor system in controlling the amplitude of movement. *Journal of Experimental Psychology*, 47(6), 381–391. doi:10.1037/h0055392
2. Hick, W. E. (1952). On the rate of gain of information. *Quarterly Journal of Experimental Psychology*, 4(1), 11–26. doi:10.1080/17470215208416600
3. Shneiderman, B. (1996). The eyes have it: a task by data type taxonomy for information visualizations. *Proc. IEEE Symposium on Visual Languages*, 336–343. doi:10.1109/VL.1996.545307
4. Wickens, C. D., & Carswell, C. M. (1995). The proximity compatibility principle: its psychological foundation and relevance to display design. *Human Factors*, 37(3), 473–494. doi:10.1518/001872095779049408
5. Endsley, M. R. (1995). Toward a theory of situation awareness in dynamic systems. *Human Factors*, 37(1), 32–64. doi:10.1518/001872095779049543
6. Nielsen, J. (1994). 10 usability heuristics for user interface design. Nielsen Norman Group. https://www.nngroup.com/articles/ten-usability-heuristics/ (원 출처: Nielsen, J. (1994). Enhancing the explanatory power of usability heuristics. *Proc. CHI '94*, 152–158. doi:10.1145/191666.191729)
7. Healey, C. G., & Enns, J. T. (2012). Attention and visual memory in visualization and computer graphics. *IEEE TVCG*, 18(7), 1170–1188. doi:10.1109/TVCG.2011.127
8. Card, S. K., Robertson, G. G., & Mackinlay, J. D. (1991). The information visualizer, an information workspace. *Proc. CHI '91*, 181–186. doi:10.1145/108844.108874
9. Rensink, R. A., O'Regan, J. K., & Clark, J. J. (1997). To see or not to see: the need for attention to perceive changes in scenes. *Psychological Science*, 8(5), 368–373. doi:10.1111/j.1467-9280.1997.tb00427.x
10. Piepenbrock, C., Mayr, S., Mund, I., & Buchner, A. (2013). Positive display polarity is advantageous for both younger and older adults. *Ergonomics*, 56(7), 1116–1124. doi:10.1080/00140139.2013.790485
11. W3C (2024). Web Content Accessibility Guidelines (WCAG) 2.2, SC 1.4.3 Contrast (Minimum). https://www.w3.org/TR/WCAG22/#contrast-minimum
12. Cockburn, A., Karlson, A., & Bederson, B. B. (2009). A review of overview+detail, zooming, and focus+context interfaces. *ACM Computing Surveys*, 41(1). doi:10.1145/1456650.1456652
