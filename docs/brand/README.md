# ARGUS | Panoptes

light는 밝은 배경용, dark는 어두운 배경용입니다. SVG의 글자와 심볼은 모두 벡터 경로입니다. 테마에 맞춰 파일을 전환하세요.

| SVG 이름 | 권장 사용처 |
|---|---|
| original | 폭 168px 이상, 공식 가로 로고 |
| compact | 폭 100~167px, 제품 헤더 |
| symbol | 40px 이상, 독립 심볼 |
| small | 16~39px, 접힌 사이드바와 브라우저 탭 |
| stacked | 세로 배치 |
| wordmark | 이름 단독 표기 |
| mono | 단색 인쇄 |
| app | 배경이 있는 정사각형 타일 |

기본 여백은 심볼 너비의 1/4 이상을 권장합니다. 눈동자의 위치와 위아래 곡선의 간격을 유지하세요. 포인트 색상은 라이트 #ED4523, 다크 #FF6847입니다. 본체는 #131619와 #F7F7F4입니다.

svg와 web 폴더를 /brand 아래에 배치한 예시입니다.

```html
<link rel="icon" href="/brand/web/favicon.ico">
<link rel="icon" type="image/svg+xml" href="/brand/svg/argus-small-light.svg" media="(prefers-color-scheme: light)">
<link rel="icon" type="image/svg+xml" href="/brand/svg/argus-small-dark.svg" media="(prefers-color-scheme: dark)">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="/brand/svg/argus-compact-dark.svg">
  <img src="/brand/svg/argus-compact-light.svg" width="126" height="30" alt="ARGUS">
</picture>
```

앱 내 별도 테마가 있다면 실제 헤더 배경에 맞춰 src를 지정하세요. 아이콘 단독 버튼에는 기능을 설명하는 접근성 이름을 제공합니다.
