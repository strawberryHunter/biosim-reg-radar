# biosim-reg-radar

[![tests](https://github.com/strawberryHunter/biosim-reg-radar/actions/workflows/tests.yml/badge.svg)](https://github.com/strawberryHunter/biosim-reg-radar/actions/workflows/tests.yml)

**설치 없이 보기:** [브라우저 화면 (RegRadar)](https://claude.ai/artifact/XxPJJN3vWQfPwv7ArARNta) — 각 기관 공개 피드를 하루 두 번 모은 결과 (수집 결과는 이 저장소에 넣지 않음)

바이오시밀러를 여러 국가에서 허가받는 회사의 RA·사업개발 팀을 위한 **규제기관 공지 모니터링 봇**입니다.
매일 아침 각국 규제기관 발표를 모아 분류하고, 우리 포트폴리오와 관련 있는 것부터 담당 팀과 권장 조치를 붙여 다이제스트로 보냅니다.

> **이 저장소의 모든 데이터는 합성(가짜) 데이터입니다.** 기관 코드(FDA, EMA, MFDS 등)는 라우팅 라벨로만 쓰였고,
> 제목·제품 코드(`SYN-xxx`)·회사명·URL은 모두 지어낸 것입니다. 실제 공지가 아닙니다.

> **처음이라면 [튜토리얼](docs/TUTORIAL.md)부터 보세요.** 실행 → 결과 읽기 → 설정 바꾸기 → 실제 피드 모드 체험까지 출력 예시와 함께 따라갈 수 있습니다.
> 지금까지 찾은 공지를 쌓아 거르고 검색하는 **홈페이지**는 `python -m radar.site` (매일 실행이 `reports/site/index.html` 로 자동 생성, 원하면 GitHub Pages 로 — [OUTPUTS.md 6장](docs/OUTPUTS.md)).
> 결과 파일이 **어디에 나오는지**(내 컴퓨터 · GitHub Actions · Slack)는 [docs/OUTPUTS.md](docs/OUTPUTS.md).
> 인쇄해서 돌려 볼 요약본은 **[사용 매뉴얼 PDF](docs/MANUAL.pdf)** (9쪽: 입력 · 출력과 나오는 곳 · 역할별 사용법 · 문제 해결).

## 하는 일

```
수집(sources) → 중복 제거(dedupe) → 분류·점수(classify) → 다이제스트(digest) → Slack 알림
```

| 단계 | 내용 |
|---|---|
| 수집 | 기관별 피드를 읽음. 데모는 `data/synthetic/feeds/*.json`, 실제 운영은 `RSSSource`로 교체 |
| 중복 제거 | 재게시 공지와 지난 실행에서 이미 보낸 공지를 제외 (`--state`) |
| 분류 | 허가·상호교체·가이드라인(초안/최종)·안전성·회수·실사·약가·의견수렴 8개 유형, 한/영 규칙 |
| 점수 | 유형 가중치 + 시장 가중치 + 포트폴리오 성분 일치(+3) + 바이오시밀러 언급(+2) |
| 출력 | Markdown·HTML 다이제스트, Slack 메시지(높음 우선순위만) |

분류와 점수는 **규칙 기반**이라 RA 담당자가 "왜 이 공지가 위에 있는지"를 그대로 따라갈 수 있습니다.
LLM은 선택 사항으로, 한 줄 한국어 요약에만 쓰고 순위에는 관여하지 않습니다.

## 홈페이지 — RegRadar

매일 실행이 쌓은 공지로 한 장짜리 홈페이지를 만듭니다. 아침에 맨 위 카드부터 훑고, 상세에서 날짜와 할 일을 챙기고,
책갈피한 소식으로 주간 브리핑을 복사해 메일에 붙입니다. 순위는 다이제스트와 같은 규칙으로 계산하고, 화면은 사실과 조치만 보여 줍니다.

![RegRadar 38초 데모: 맨 위 카드, 영향 높음만 거르기, 상세의 날짜와 할 일, 브리핑에 넣기, 주간 브리핑, Excel용 복사](docs/demo.gif)

같은 영상의 1920×1080 판: [docs/demo.mp4](docs/demo.mp4). 합성 데이터(`sample_output/`)로 만든 페이지를 헤드리스 Chrome에서 조작해 찍었습니다.

![새 소식 화면: 맨 위 카드, 숫자 줄, 거르기, 카드 목록](docs/img/regradar-home.png)

| 상세 (요약 · 날짜 · 할 일 · 영향도 근거) | 주간 브리핑 (메일용 복사) | 폰 |
|---|---|---|
| ![상세 서랍](docs/img/regradar-detail.png) | ![주간 브리핑](docs/img/regradar-brief.png) | ![폰 화면](docs/img/regradar-phone.png) |

위 화면은 모두 합성 데이터(`sample_output/`)입니다. 직접 열어 보려면:

```bash
python -m radar.site --reports sample_output --out reports/site/index.html   # 만든 파일을 브라우저로 열기
```

| 업무 | 전 (손으로) | 후 (홈페이지) |
|---|---|---|
| 새 문서 찾기 | 기관 사이트 4곳 이상을 열고 목록 훑기 (8단계 이상) | 페이지 열기 1. 같은 사건은 맨 위 카드와 목록에서 한 장에 "외 n건" 으로 묶임 |
| 요약 | 원문을 읽고 직접 작성 | 상세 열기 1 + [요약 만들기] 1 (Claude 아티팩트로 열었을 때. 아니면 직접 입력) |
| 일정 등록 | 원문에서 날짜 찾기 → 캘린더 열기 → 제목 · 날짜 · 링크 입력 (5단계 이상) | 상세 열기 1 + 캘린더 링크 1 + 저장 1. 본문이 없는 피드(식약처)는 원문 붙여넣기 +1 로 날짜를 찾음 |
| 영향 검토 | 성분 · 시장 · 유형을 따져 판단 | 카드에 영향도 표시 0, 근거와 부서별 할 일은 상세 열기 1 |
| 주간 보고 메일 | 한 주 문서 모으기 + 정리 + 작성 | 카드 책갈피 건당 1 + 주간 브리핑 1 + [메일용 복사] 1 |
| 기록 · 공유 | Excel 에 행 입력 | [Excel용 복사] 1 + 붙여넣기 1 |
| 규칙을 고친 뒤 예전 소식 다시 따져 보기 | 건마다 손으로 | 0 — 다음 수집 때 쌓인 소식 전체를 지금 규칙으로 다시 계산, 달라진 소식은 상세에 수집 당시 값 표시 |

- 맨 위 카드(먼저 볼 것)는 높음 · 임박 → 높음 → 보통 · 임박 순서로 최대 3장입니다. "임박" 기간은 `watchlist.toml [deadlines]` 에서 고칩니다 (점수에는 쓰지 않음).
- 직접 찾은 공지는 [소식 추가] 에 주소나 원문을 붙여넣으면 같은 규칙으로 분류됩니다. 원문만 붙여넣어도 기관 · 의견 마감일 · 시행일을 글에서 읽습니다.
- 검토 상태 · 요약 · 할 일 체크는 Claude 아티팩트로 열면 팀 공용 기록, 파일로 열면 그 브라우저에만 남습니다. 저장소 · Slack 으로는 나가지 않습니다.
- 화면별 변경 이력과 다음 후보는 [CHANGELOG.md](CHANGELOG.md), 만들어지는 위치는 [docs/OUTPUTS.md](docs/OUTPUTS.md), 화면 다시 찍기는 `node scripts/site_shots.js`.

## 빠르게 실행

Python 3.11 이상이 필요합니다 (macOS 기본 Python 3.9 는 안 됩니다). 처음 한 번 가상환경을 만들고 켭니다 —
자세한 설치·로그인 방법은 [튜토리얼 1장](docs/TUTORIAL.md#1-준비).

```bash
python3 -m venv .venv && source .venv/bin/activate
```

```bash
python -m radar.cli --since 2026-11-18 --date 2026-11-24 --out reports
```

결과 예시는 [`sample_output/`](sample_output/)에 있습니다.

| 옵션 | 설명 |
|---|---|
| `--source synthetic\|live` | 기본 `synthetic`(합성 데이터). `live` 는 `config/sources.toml` 의 켜진 피드만 읽음 |
| `--sources 경로` | `live` 일 때 피드 목록 파일 (기본 `config/sources.toml`) |
| `--since YYYY-MM-DD` | 이 날짜 이후 게시분만 |
| `--state seen.json` | 실행 간 중복 제거 (이미 보낸 공지 기억). `live` 에서는 옆에 `seen.health.json`(피드 연속 0건 기록)도 씀 |
| `--llm` | 한 줄 요약 추가 (`ANTHROPIC_API_KEY` 필요, 공개 공지 텍스트만 전송) |
| `--post` | Slack 전송 (`SLACK_WEBHOOK_URL` 필요, 없으면 dry run) |

`--source live` 는 기관 하나가 실패해도 나머지로 다이제스트를 만들고, 하단 "수집 상태" 에 실패 기관,
연속 0건 피드, 건수가 평소와 크게 달라진 피드를 적습니다. 켜진 피드가 없거나 전부 실패하면 종료 코드 2 로 끝납니다.

수집은 일시적 오류(연결 실패·시간 초과·HTTP 429/5xx)를 간격을 늘려 가며 다시 시도하고,
`--state` 를 주면 지난번 응답의 ETag 로 조건부 요청을 보내 바뀐 것이 없는 피드는 본문을 다시 받지 않습니다.
설정은 `config/sources.toml [settings]` 에 있습니다.

## 운영 담당이 고치는 곳

[`config/sources.toml`](config/sources.toml) — 실제 피드 목록(기관·지역·언어·URL·사용 여부)과 요청 제한 시간·간격·User-Agent·연속 0건 임계값.
**각 기관의 이용 약관을 확인하기 전에는 URL 을 채우거나 `enabled` 를 켜지 않습니다.** 지금은 전부 꺼져 있습니다.

RSS 외에 `type = "ema_medicines"` 항목으로 **EMA 의약품 데이터(JSON)** 에서 CHMP 의견·허가·신청 철회·거부·허가 종료 사건을,
`type = "ema_dhpc"`·`"ema_shortages"` 로 EMA 안전성 서한(DHPC)·공급 부족을,
`type = "purplebook"` 항목으로 **FDA Purple Book 월간 파일**을 읽을 수 있습니다. 파일 맨 위 "이번 달 바뀐 것" 구역에서
바이오시밀러 신규 허가, 상호교체 지정, 신규 생물의약품을 공지로 만듭니다. 주소 틀은 `sources.toml` 주석에 있습니다.

`type = "federalregister"` 항목으로 **미국 연방관보 API**를 읽을 수 있습니다. 기관이 관보에 낸 고시 · 규칙안 · 규칙을 받고, API 가 칸으로 주는 의견 마감일 · 시행일을 그대로 씁니다. 최근 게시된 문서와 지금 의견을 받고 있는 문서를 함께 받습니다.

## 팀이 직접 고치는 곳

코드를 건드리지 않고 [`config/watchlist.toml`](config/watchlist.toml)만 수정합니다.

- `molecules.portfolio` — 관심 성분 목록
- `molecules.aliases` — 성분별 다른 이름(한글·일본어 성분명, 제품명). 제목에 하나라도 있으면 해당 성분으로 일치
- `regions.weights` — 시장별 중요도
- `topics` — 유형별 가중치, 담당 팀, 권장 조치 문구
- `thresholds` — 높음/보통 기준 점수
- `digest.low_items_max` — Markdown 다이제스트 "참고 (낮음)" 에 적을 최대 건수 (넘으면 "외 N건", HTML 에는 전체)
- `dedupe.retention_days` — 이미 보낸 공지를 기억하는 기간(일, `--state` 사용 시)

## 합성 데이터 다시 만들기

```bash
python scripts/make_synthetic_feeds.py --end 2026-11-24 --days 14 --seed 7
```

6개 기관 × 2주, 평일 기준. 기관마다 재게시 1건을 일부러 넣어 중복 제거를 검증합니다.
각 레코드의 `_label`은 테스트용 정답 라벨입니다.

## 테스트

```bash
pip install pytest
python -m pytest -q
```

분류 규칙이 합성 데이터 정답 라벨과 모두 일치하는지, 실행 간 중복 제거, 전체 파이프라인 출력을 확인합니다.

## 실제 운영으로 옮길 때

- 각 기관 사이트의 이용 약관과 RSS/API 제공 여부를 먼저 확인
- `RSSSource`는 RSS 2.0·RSS 1.0·Atom 을 읽음. 기관별로 HTML 파싱이 필요한 곳은 별도 Source 클래스 추가
- 사내 문서는 절대 `--llm` 경로로 보내지 않음 (공개 공지 텍스트만 대상)
- 전환 계획 전체는 [`TODO.md`](TODO.md), 작업 중 내린 판단은 [`DECISIONS.md`](DECISIONS.md)

## 분류기 정확도 재기

실제 공지 제목에 RA 담당자가 유형을 붙인 CSV(`agency,region,title,expected_topic`)를
저장소 밖 `eval/` 폴더(gitignore)에 두고 실행합니다. 결과는 화면에만 나오고 파일로 저장되지 않습니다.

```bash
python -m radar.evaluate --labels eval/labels.csv                # 유형별 맞힘·놓침·잘못 잡힘 표
python -m radar.evaluate --labels eval/labels.csv --show-titles  # 틀린 제목까지 (화면 확인용)
```

형식 예시는 [`tests/fixtures/eval_labels_example.csv`](tests/fixtures/eval_labels_example.csv)(합성)입니다.
실제 제목은 커밋하지 말고, 수치와 "빠진 표현 패턴" 만 기록합니다.

## 매일 실행 (GitHub Actions)

[`.github/workflows/daily.yml`](.github/workflows/daily.yml)이 평일 08:37 KST(23:37 UTC — 미국 동부 업무 마감·EMA 18:00 CET 갱신 이후)에 [`scripts/daily.sh`](scripts/daily.sh)를 실행합니다.
최근 7일치를 보되, 이미 보낸 공지는 실행 사이에 유지되는 상태(`actions/cache`)로 걸러서 같은 공지를 매일 반복하지 않습니다.
실행이 실패해도 다이제스트는 실행 요약(Summary)과 artifact 에 남습니다.

운영 전환은 코드가 아니라 저장소 설정(Settings → Secrets and variables → Actions)으로 합니다.

| 이름 | 종류 | 기본 | 의미 |
|---|---|---|---|
| `RADAR_SOURCE` | 변수 | `synthetic` | `live` 로 바꾸면 `config/sources.toml` 의 실제 피드 (0단계 후, 병행 운영부터) |
| `RADAR_POST` | 변수 | 없음 | `true` 일 때만 Slack 발송 (병행 운영 후 전환을 결정했을 때) |
| `SLACK_WEBHOOK_URL` | 시크릿 | — | Slack 발송 주소 |
| `ANTHROPIC_API_KEY` | 시크릿 | — | 있으면 한 줄 요약(`--llm`). 없어도 정상 실행 |

수동 실행(Actions → daily-digest → Run workflow)에서 고른 값은 저장소 변수보다 우선합니다.
같은 방식으로 로컬에서도 실행할 수 있습니다.

```bash
RADAR_DRY_RUN=1 scripts/daily.sh       # 실행할 명령만 확인
scripts/daily.sh                        # 합성 데이터, 상태는 .radar-state/
```

## 병행 운영과 전환 판단 (TODO 5단계)

실제 운영으로 넘어가기 전 2주 동안, 실제 피드로 다이제스트를 만들되 Slack 으로는 보내지 않고
RA 팀이 평소 방식으로 찾은 공지와 비교합니다. **전환 여부는 RA 팀이 결정합니다.** 도구는 건수와 기준 충족 여부만 보여 줍니다.

1. **시작 조건**: 0단계(이용 약관·피드 URL 확인)를 마치고 `config/sources.toml` 에 URL 을 넣어 `enabled = true` 로 켭니다.
2. **병행 운영 켜기**: 저장소 변수 `RADAR_SOURCE=live`, `RADAR_POST` 는 비워 둡니다. 매일 다이제스트가 실행 요약과 artifact 에만 남습니다.
3. **매일**: RA 담당자 1~2명이 Actions 실행 요약의 다이제스트를 읽습니다. 같은 기간 RA 팀이 직접 찾은 중요 공지는 `eval/manual.csv` 에 적습니다.

   | 열 | 필수 | 내용 |
   |---|---|---|
   | `agency`, `title` | ✅ | 기관 코드(FDA, EMA, MFDS …)와 공지 제목 |
   | `url` | | 있으면 URL 로 먼저 대조 (가장 정확) |
   | `published` | | 참고용 |
   | `expected_priority` | | `high`(기본) 또는 `medium` |
   | `expected_topic` | | 다이제스트에 없었을 때 유형별 집계에 사용 |

4. **2주 뒤**: 실행 결과(artifact)를 한 폴더에 내려받습니다.

   ```bash
   mkdir -p shadow
   for id in $(gh run list --workflow daily.yml --limit 10 --json databaseId --jq '.[].databaseId'); do
     gh run download "$id" --name digest --dir "shadow/$id"
   done
   ```

5. **점검**: 먼저 높음 항목을 확인하고, 필요하면 판정 파일 `eval/review.csv`(`url` 또는 `title`, `verdict` = `needed`|`not_needed`)를 만든 뒤 다시 실행합니다.

   ```bash
   python -m radar.shadow --reports shadow --manual eval/manual.csv --show-titles   # 화면 확인용
   python -m radar.shadow --reports shadow --manual eval/manual.csv --review eval/review.csv
   ```

   놓친 공지(없음·낮음), 높음이어야 했는데 높음이 아닌 건수, 헛된 높음, 하루 분량, 수집 실패,
   그리고 `watchlist.toml [cutover]` 기준별 충족 여부가 나옵니다. 기준값은 RA 팀이 미리 합의해 고칩니다.
6. **전환**: RA 팀이 결정하면 `RADAR_POST=true` 로 바꿉니다.
7. **전환 후 한 달**: 주 1회 지난 1주치로 4~5번을 반복해 놓친 공지를 점검합니다.

`shadow/`, `eval/` 은 gitignore 되어 있습니다. 실제 공지 제목·내려받은 다이제스트는 커밋하지 않습니다.
형식 예시는 [`tests/fixtures/shadow/`](tests/fixtures/shadow/)(합성)에 있습니다.

## 구조

```
radar/
  models.py      공지 데이터 구조
  sources.py     FixtureSource(데모), RSSSource(다운로드), sources.toml 로드, 기관별 실패 격리 수집
  fetch.py       HTTP 다운로드: 일시적 오류 재시도, 조건부 요청(ETag/Last-Modified)
  feedparse.py   RSS 2.0/1.0·Atom 파싱, 날짜(KST)·인코딩·HTML 정규화. 네트워크 없음
  purplebook.py  FDA Purple Book 월간 파일(바이오시밀러·상호교체 변경) 수집
  fedreg.py      미국 연방관보 API(고시 · 규칙안 · 규칙, 의견 마감일 · 시행일) 수집
  ema.py         EMA 공개 데이터 JSON 수집: 의약품(의견·허가·철회 사건), DHPC, 공급 부족
  classify.py    유형·성분 탐지, 점수, 담당/조치 매핑
  dedupe.py      id 키·제목+게시일 키 기반 중복 제거, seen.json 보존기간 정리
  health.py      피드 연속 0건·건수 급변(조용한 고장) 감지
  summarize.py   선택적 LLM 한 줄 요약
  evaluate.py    RA 라벨 CSV 로 분류기 정확도 측정 (결과는 화면에만)
  shadow.py      병행 운영 점검: 다이제스트(items_*.json)와 RA 목록 대조 (결과는 화면에만)
  digest.py      Markdown / HTML / Slack 렌더링
  site.py        쌓인 items_*.json → 홈페이지 한 장 (RegRadar). 쌓인 기록은 지금 규칙으로 다시 계산
  cli.py         실행 진입점
config/watchlist.toml   RA 팀 조정 항목
config/sources.toml     실제 피드 목록 (운영 담당)
data/synthetic/feeds/
scripts/make_synthetic_feeds.py
scripts/daily.sh        매일 실행 스크립트 (워크플로·로컬 공용)
scripts/tutorial_demo.py  튜토리얼 5장 데모 (합성 피드로 실제 피드 모드 체험)
scripts/site_shots.js   README 의 홈페이지 화면(docs/img/) 다시 찍기 (합성 데이터, 개발 도구)
assets/fonts/           홈페이지 글꼴 Pretendard (SIL OFL)
CHANGELOG.md            홈페이지 버전별 변경 이력 · 업무별 전 → 후 단계 수
docs/TUTORIAL.md        튜토리얼, docs/tutorial_output/ 은 데모 출력
docs/MANUAL.pdf         사용 매뉴얼. 원본 docs/manual/manual.html, node scripts/build_manual.js 로 재생성
tests/
  fixtures/feeds/   파서 테스트용 합성 RSS/Atom XML
```

## 라이선스

[MIT](LICENSE). 홈페이지 글꼴 Pretendard 는 SIL OFL ([assets/fonts/LICENSE.txt](assets/fonts/LICENSE.txt)).
