# 튜토리얼 — biosim-reg-radar 처음 써 보기

이 문서는 RA·사업개발 담당자와 운영 담당자가 **코드를 읽지 않고** 이 도구를 돌려 보고, 결과를 읽고,
설정을 고쳐 보는 순서를 따라갑니다. 30분 정도 걸립니다.

> 이 문서의 모든 출력은 **합성(가짜) 데이터**로 만든 것입니다. 실제 규제기관 공지가 아닙니다.
> 1~4장은 인터넷 없이 돌아갑니다.

목차
1. [준비](#1-준비)
2. [첫 실행: 오늘의 다이제스트 만들기](#2-첫-실행-오늘의-다이제스트-만들기)
3. [결과 읽기: 왜 이 공지가 맨 위에 있나](#3-결과-읽기-왜-이-공지가-맨-위에-있나)
4. [설정 바꿔 보기: watchlist.toml](#4-설정-바꿔-보기-watchlisttoml)
5. [실제 피드 모드 체험 (네트워크 없이)](#5-실제-피드-모드-체험-네트워크-없이)
6. [같은 공지를 두 번 보내지 않기](#6-같은-공지를-두-번-보내지-않기)
7. [분류기가 잘 맞히는지 재기](#7-분류기가-잘-맞히는지-재기)
8. [병행 운영 점검: 전환해도 되는지 보기](#8-병행-운영-점검-전환해도-되는지-보기)
9. [실제 운영으로 가는 길](#9-실제-운영으로-가는-길)
10. [문제가 생겼을 때](#10-문제가-생겼을-때)
11. [실제 기관 데이터로 한 번 돌려 보기](#11-실제-기관-데이터로-한-번-돌려-보기)

---

## 1. 준비

Python 3.11 이상만 있으면 됩니다. 외부 라이브러리는 쓰지 않습니다(테스트용 `pytest` 만 예외).

**① Python 버전 확인** — `Python 3.11` 이상이 나와야 합니다.

```bash
python3 --version
```

3.10 이하이거나 명령이 없으면 설치합니다. (macOS 에 기본으로 깔린 Python 은 3.9 라서 안 됩니다.)
- macOS: `brew install python@3.12` → 아래 ②의 `python3` 대신 `python3.12` 를 씁니다
- Windows: https://www.python.org/downloads/ 에서 3.12 설치 (설치 화면에서 "Add python.exe to PATH" 체크) → `python3` 대신 `py -3.12`

**② 저장소 받기** — 비공개 저장소라 GitHub 로그인이 필요합니다.

```bash
git clone https://github.com/strawberryHunter/biosim-reg-radar.git
```

비밀번호를 물으면 GitHub 비밀번호가 아니라 토큰을 넣어야 합니다. 더 쉬운 방법은 둘 중 하나입니다.
- GitHub CLI: `gh auth login` 한 번 한 뒤 위 명령
- 웹: 저장소 페이지 → 초록색 **Code** → **Download ZIP** → 압축을 풀고 그 폴더에서 계속

```bash
cd biosim-reg-radar
```

**③ 가상환경 만들기** — 이 폴더 전용 Python 을 만듭니다. 켜 두면 이후 명령의 `python`·`pip` 가 이 Python 을 가리켜서
macOS·Windows 어디서나 아래 명령을 그대로 쓸 수 있습니다.

```bash
python3 -m venv .venv
```

```bash
source .venv/bin/activate
```

Windows(PowerShell)는 `.venv\Scripts\Activate.ps1`. 프롬프트 앞에 `(.venv)` 가 붙으면 켜진 것입니다.
**터미널을 새로 열 때마다 이 activate 명령을 다시** 실행합니다.

**④ 테스트로 확인** — 마지막 줄에 `passed` 가 나오면 됩니다.

```bash
pip install pytest
```

```bash
python -m pytest -q
```

---

## 2. 첫 실행: 오늘의 다이제스트 만들기

합성 데이터로 2026-11-24 아침 다이제스트를 만듭니다.

```bash
python -m radar.cli --since 2026-11-18 --date 2026-11-24 --out reports
```

화면에는 한 줄만 나옵니다.

```
17 new items, 9 high priority -> reports
```

`reports/` 폴더에 파일 네 개가 생깁니다.

| 파일 | 누가 보나 | 내용 |
|---|---|---|
| `digest_2026-11-24.md` | RA·BD 담당자 | 아침 5분용 다이제스트. 높음·보통은 표, 낮음은 목록 |
| `digest_2026-11-24.html` | 브라우저로 볼 때 | 같은 내용 + 점수 열. **낮음 전체**가 들어 있음 |
| `slack_2026-11-24.json` | Slack 발송용 | 높음 전부 (`[slack] max_items` 초과분은 건수만) |
| `items_2026-11-24.json` | 프로그램용 | 실린 공지 전체(유형·점수·성분 포함). 8장의 점검 도구가 읽음 |

`digest_2026-11-24.md` 앞부분은 이렇게 생겼습니다 (전체는 [`sample_output/`](../sample_output/)):

```markdown
# 규제 동향 다이제스트 — 2026-11-24

신규 17건 · 높음 9 · 보통 6 · 낮음 2

> 데모용 합성 데이터입니다. 실제 규제기관 공지가 아닙니다.

## 우선순위 높음

| 기관 | 게시일 | 내용 | 분류 | 담당 | 권장 조치 |
|---|---|---|---|---|---|
| FDA | 2026-11-24 | [Interchangeable designation granted for denosumab biosimilar SYN-766](…) `denosumab` | interchangeability | RA / BD | 대체조제 전략 영향 검토 |
| FDA | 2026-11-20 | [New indication approved for ustekinumab biosimilar SYN-696](…) `ustekinumab` | approval | RA / BD | 경쟁 제품 출시 시점과 라벨 차이 확인 |
| MFDS | 2026-11-24 | [trastuzumab 제제 허가사항 변경 지시 (안전성 정보 반영)](…) `trastuzumab` | safety | PV / RA | 같은 계열 표시 변경이 우리 제품에 해당하는지 확인 |
…
```

- **분류**: 공지 유형 (허가 approval, 상호교체 interchangeability, 안전성 safety, 회수 recall, 가이드라인 초안·최종, 실사, 약가 …)
- **담당·권장 조치**: 유형별로 `config/watchlist.toml` 에 적어 둔 그대로입니다. 도구가 지어낸 말이 아닙니다
- **`성분`**: 제목에서 우리 포트폴리오 성분이 발견되면 회색 글씨로 붙습니다

---

## 3. 결과 읽기: 왜 이 공지가 맨 위에 있나

순위는 **규칙으로만** 정합니다 (AI 가 정하지 않습니다). 점수는 네 가지를 더한 값입니다.

```
점수 = 유형 가중치 + 시장 가중치 + (포트폴리오 성분이면 +3) + (바이오시밀러 언급이면 +2)
높음: 9점 이상 · 보통: 6점 이상 · 낮음: 그 아래
```

맨 위 공지를 직접 계산해 봅니다 — *Interchangeable designation granted for denosumab biosimilar SYN-766* (FDA)

| 항목 | 값 | 어디서 |
|---|---|---|
| 유형: interchangeability | 4 | `watchlist.toml [topics]` |
| 시장: US | 3 | `watchlist.toml [regions]` |
| 포트폴리오 성분 denosumab | +3 | `watchlist.toml [molecules]` |
| "biosimilar" 언급 | +2 | |
| **합계** | **12 → 높음** | `[thresholds] high = 9` |

점수는 HTML 다이제스트의 "점수" 열에서도 볼 수 있습니다.
유형을 정하는 단어 규칙은 [`radar/classify.py`](../radar/classify.py) 의 `TOPIC_RULES` 에 한글·영어·일본어로 적혀 있습니다.

---

## 4. 설정 바꿔 보기: watchlist.toml

팀이 고치는 파일은 [`config/watchlist.toml`](../config/watchlist.toml) **하나뿐**입니다. 코드는 건드리지 않습니다.

| 바꾸고 싶은 것 | 고칠 곳 |
|---|---|
| 관심 성분 추가·삭제 | `[molecules] portfolio` |
| 한글·일본어 성분명, 제품명 | `[molecules.aliases]` (예: `adalimumab = ["아달리무맙", "アダリムマブ"]`) |
| 시장 중요도 | `[regions] weights` (예: 한국을 3으로) |
| 유형별 가중치·담당·권장 조치 문구 | `[topics]` |
| 높음·보통 기준 점수 | `[thresholds]` |
| Markdown 에 적을 낮음 최대 건수 | `[digest] low_items_max` |

**해 보기**: 일본(JP) 시장 가중치를 2 → 3 으로 올리고 2장의 명령을 다시 돌려 보세요.
PMDA 공지들의 점수가 1점씩 오르고, 경계에 있던 공지가 보통 → 높음으로 올라가는 것을 볼 수 있습니다.
확인한 뒤에는 원래대로 되돌립니다.

잘못 고치면(예: `high = "9"` 처럼 숫자에 따옴표, 대괄호 빠짐, 유형 줄 삭제) 다이제스트를 만들지 않고
`오류: … (at line 39 …)` 처럼 **어느 줄·어느 항목**이 틀렸는지 알려 줍니다. 테스트는 고정된 기준 설정으로 돌기 때문에
성분·가중치를 바꿔도 깨지지 않고, GitHub 에 올리면 형식 검사만 자동으로 받습니다.

```bash
git checkout config/watchlist.toml
```

---

## 5. 실제 피드 모드 체험 (네트워크 없이)

운영에서는 `--source live` 로 각 기관의 실제 피드를 읽습니다. 지금 저장소의 실제 피드 설정
[`config/sources.toml`](../config/sources.toml)은 **전부 꺼져 있습니다** (기관 이용 약관 확인 전).
대신 합성 피드 파일로 같은 경로를 체험해 볼 수 있습니다.

```bash
python scripts/tutorial_demo.py --out reports/demo
```

```
fetch failed: PMDA (ParseError: no element found: line 4, column 0)
24 new items, 14 high priority -> reports/demo
```

이 데모는 일곱 가지 수집원을 한 번에 읽습니다.

| 수집원 | 종류 (`type`) | 무엇을 보여 주나 |
|---|---|---|
| FDA 공지 | `rss` | 일반 RSS 피드 |
| MFDS 공지 | `rss` | EUC-KR 한글 피드, 한글 성분명(트라스투주맙) 매칭 |
| PMDA 공지 | `rss` | **일부러 깨진 피드** → 나머지는 계속 돌고 하단에 "수집 실패" 로 표시 |
| FDA Purple Book | `purplebook` | 월간 CSV 의 "이번 달 바뀐 것" 구역 → 바이오시밀러 허가·상호교체 지정 |
| 미국 연방관보 | `federalregister` | 공개 API 의 고시 · 규칙안 · 규칙 → 의견 마감일 · 시행일이 칸으로 옴 |
| EMA 의약품 데이터 | `ema_medicines` | 의약품 표의 CHMP 의견·허가·신청 철회·거부·허가 종료 날짜 → 공지 |
| EMA DHPC | `ema_dhpc` | 의료 전문가 대상 안전성 서한 → **안전성**으로 분류 |
| EMA 공급 부족 | `ema_shortages` | 부족 보고·해소·단종 → 참고 (공급 유형은 아직 없음) |

결과 다이제스트 (전체: [`docs/tutorial_output/digest_2026-11-24.md`](tutorial_output/digest_2026-11-24.md)):

```markdown
신규 24건 · 높음 14 · 보통 6 · 낮음 4

> 실제 피드: FDA, MFDS, PMDA, EMA

## 우선순위 높음

| 기관 | 게시일 | 내용 | 분류 | … |
|---|---|---|---|---|
| FDA | 2026-11-24 (수집일 기준) | FDA Purple Book: interchangeable designation on 2026-10-14 — Denosyn (denosumab-synb), reference Refbone (denosumab), Northwind Bio `denosumab` | interchangeability | … |
| EMA | 2026-11-12 | EMA: CHMP positive opinion on 2026-11-12 — Synmira (adalimumab), biosimilar, Contoso Biologics `adalimumab` | approval | … |
| EMA | 2026-11-20 | EMA: refusal of marketing authorisation on 2026-11-20 — Rejectimab (rituximab), biosimilar, Fabrikam Pharma `rituximab` | approval | … |
| MFDS | 2026-11-24 | 트라스투주맙 제제 허가사항 변경 지시 (합성 SYN-401) `trastuzumab` | safety | … |
| EMA | 2026-11-18 | EMA DHPC on 2026-11-18 (medication error; quality defect) — Tocisyn (tocilizumab) `tocilizumab` | safety | … |
…

## 우선순위 보통
…
| EMA | 2026-11-20 | EMA: medicine shortage reported on 2026-11-20 — Refmira (adalimumab), status: ongoing, alternatives: yes `adalimumab` | other | … |
…

## 수집 상태

- 수집 실패: PMDA — 피드 형식 오류 · ParseError: no element found: line 4, column 0
```

읽는 법:
- **머리말**이 "데모용 합성 데이터" 대신 "실제 피드: 기관 목록" 으로 바뀝니다. 합성과 실제 출력은 섞이지 않습니다
- **"(수집일 기준)"**: Purple Book 은 월간 파일이라 다음 달 초에 나옵니다. 게시일 칸에는 우리가 처음 본 날을, 허가·지정일은 제목에 적습니다
- **"수집 상태"**: 실패한 기관, 며칠째 0건인 피드, 건수가 평소와 크게 달라진 피드를 사실만 적습니다. 문제가 없으면 이 칸은 나오지 않습니다

---

## 6. 같은 공지를 두 번 보내지 않기

매일 아침 "최근 7일" 을 보면 같은 공지가 여러 날 겹칩니다. `--state` 로 이미 보낸 공지를 기억합니다.

```bash
python -m radar.cli --since 2026-11-18 --date 2026-11-24 --state reports/seen.json --out reports/day1
```

```
17 new items, 9 high priority -> reports/day1
```

같은 명령을 다시 돌리면:

```bash
python -m radar.cli --since 2026-11-18 --date 2026-11-24 --state reports/seen.json --out reports/day2
```

```
0 new items, 0 high priority -> reports/day2
```

- 같은 날 같은 제목으로 다시 올라온 공지(재게시)도 걸러집니다
- 다른 날 같은 제목으로 올라온 **새** 공지(정기 보고서 등)는 통과합니다
- 실제 피드 모드에서는 같은 폴더에 `seen.health.json`(피드 상태)과 `seen.http.json`(바뀐 것만 받기 위한 기록)도 생깁니다

---

## 7. 분류기가 잘 맞히는지 재기

실제 공지 제목에 RA 담당자가 정답 유형을 붙인 CSV 로, 규칙이 무엇을 놓치는지 셉니다.
형식 예시(합성): [`tests/fixtures/eval_labels_example.csv`](../tests/fixtures/eval_labels_example.csv)

```bash
python -m radar.evaluate --labels tests/fixtures/eval_labels_example.csv
```

```markdown
# 분류기 정확도

전체 10건 · 맞힘 8건 (80%)

| 유형 | 라벨 | 맞힘 | 놓침(→other) | 다른 유형으로 | 잘못 잡힘 | 재현율 |
|---|---|---|---|---|---|---|
| approval | 2 | 2 | 0 | 0 | 0 | 100% |
| guidance_final | 1 | 0 | 0 | 1 | 0 | 0% |
| safety | 2 | 1 | 1 | 0 | 1 | 50% |
…
```

실제로 잴 때는 제목 CSV 를 저장소 밖 `eval/labels.csv` 에 둡니다(`eval/` 은 git 에 올라가지 않습니다).
틀린 제목까지 보려면 `--show-titles` 를 붙입니다(화면에만 나오고 파일로 저장되지 않습니다).

---

## 8. 병행 운영 점검: 전환해도 되는지 보기

실제 운영 전 2주 동안 다이제스트를 만들되 Slack 으로는 보내지 않고, RA 팀이 평소처럼 직접 찾은
공지 목록과 비교합니다. 형식 예시(합성): [`tests/fixtures/shadow/`](../tests/fixtures/shadow/)

```bash
python -m radar.shadow --reports tests/fixtures/shadow --manual tests/fixtures/shadow/manual.csv --review tests/fixtures/shadow/review.csv
```

출력 마지막 부분:

```markdown
## 합의한 전환 기준 (watchlist.toml [cutover])

| 기준 | 실제 | 결과 |
|---|---|---|
| 높음으로 와야 할 공지를 놓친 건수 ≤ 0 | 3 | 미충족 |
| 놓친 공지 (없음 또는 낮음) ≤ 2 | 3 | 미충족 |
| 헛된 높음 비율 ≤ 30% | 50% | 미충족 |
| 하루 최대 높음+보통 건수 ≤ 15 | 3 | 충족 |
```

도구는 **건수와 기준 충족 여부만** 보여 줍니다. 전환 여부는 RA 팀이 결정합니다.
기준값은 `watchlist.toml [cutover]` 에서 팀이 합의해 고칩니다. 실제 절차는 [README](../README.md) 의 "병행 운영과 전환 판단" 절에 있습니다.

---

## 9. 실제 운영으로 가는 길

```
0단계 기관 약관·피드 확인 (사람)  →  sources.toml 에 URL 넣고 켜기
   →  2주 병행 운영 (RADAR_SOURCE=live, Slack 끔)  →  8장 점검  →  RA 팀 결정
   →  Slack 켜기 (RADAR_POST=true)  →  한 달간 주 1회 점검
```

| 할 일 | 누가 | 어디서 |
|---|---|---|
| 기관별 이용 약관 확인 | 법무·운영 | [`TODO.md`](../TODO.md) 0단계 표 (후보 피드·약관 발췌가 정리되어 있음) |
| 피드 켜기 | 운영 | [`config/sources.toml`](../config/sources.toml) — `url` 넣고 `enabled = true` |
| 매일 자동 실행·전환 스위치 | 운영 | GitHub 저장소 Settings → Secrets and variables → Actions (`RADAR_SOURCE`, `RADAR_POST`) |
| 전환 기준 합의 | RA 팀장 | `watchlist.toml [cutover]` |

작업 중 내린 판단과 아직 확인이 필요한 항목은 [`DECISIONS.md`](../DECISIONS.md) 에 모여 있습니다 ("확인 필요" 로 검색).

---

## 10. 문제가 생겼을 때

| 증상 | 원인과 할 일 |
|---|---|
| `live run failed: … no enabled sources` | `sources.toml` 에 켜진 피드가 없음. 약관 확인 후 `url`·`enabled` 설정 |
| `live run failed: all sources failed` (종료 코드 2) | 모든 피드 수집 실패. 다이제스트 하단 "수집 상태" 에 기관별 사유가 있음 |
| "수집 실패: 기관 — 응답 시간 초과 / 연결 끊김 / HTTP 503 …" | 그 기관만 실패, 나머지는 정상. 일시적 오류는 자동으로 2번 다시 시도한 뒤의 결과 |
| "피드 0건 N회 연속" | 피드 주소나 형식이 바뀌었을 가능성. 기관 사이트에서 피드 주소 확인 |
| "피드 건수 급변" | 피드 범위가 바뀌었거나 일부만 나옴. 다이제스트가 평소와 다른지 확인 |
| "(수집일 기준)" 표시 | 원본에 날짜가 없거나(또는 Purple Book 처럼 월간 파일) 우리가 처음 본 날을 대신 적은 것 |
| 다이제스트가 너무 김 | `watchlist.toml [digest] low_items_max` 를 줄이기 (HTML 에는 전체가 남음) |
| 우리 성분인데 성분 표시가 안 붙음 | 한글·일본어·제품명이 `[molecules.aliases]` 에 없는 것. 추가 |
| `오류: …watchlist.toml: 형식 오류 — … (at line N …)` | 고친 설정의 N번째 줄 확인 (따옴표·대괄호·`=` 뒤 값). 다이제스트는 만들지 않음 |
| `오류: …: 설정 확인 필요` + 항목 목록 | 적힌 항목을 고침 (예: `high = "9"` → `high = 9`, 지운 유형 되살리기) |
| `오류: 파일을 찾을 수 없습니다: …` | 경로 오타. 저장소 폴더 안에서 실행했는지 확인 |
| `Python 3.x 으로 실행했습니다. Python 3.11 이상이 필요합니다` | 1장 준비의 ① 참고. 가상환경을 켰는지(`(.venv)` 표시) 확인 |
| `daily.sh: RADAR_SOURCE must be …` (종료 코드 64) | 저장소 변수 오타. `synthetic` 또는 `live` 만 가능 |

---

## 11. 실제 기관 데이터로 한 번 돌려 보기

운영 전환 전에 **실제 피드를 한 번 읽어 보고** 결과가 어떻게 나오는지 보고 싶을 때 씁니다.
인터넷이 필요하고, 결과(`reports/`)에는 실제 공지 제목이 들어가므로 커밋하지 않습니다.

```bash
python -m radar.cli --source live --sources docs/examples/sources.real-trial.toml --since 2026-11-18 --state reports/trial/seen.json --out reports/trial
```

`--since` 는 보고 싶은 기간의 시작일로 바꿉니다. 2~3분 걸립니다 (피드 사이 2초 간격, 실패 시 재시도).

예시 설정 [`docs/examples/sources.real-trial.toml`](examples/sources.real-trial.toml) 이 읽는 것:

| 기관 | 수집원 |
|---|---|
| FDA | What's New: Drugs, What's New: Biologics, MedWatch, **Purple Book** 월간 파일 |
| EMA | 뉴스, 공개 의견수렴, 과학 가이드라인 (RSS) + **의약품·DHPC·공급 부족** (JSON) |
| MFDS | 행정예고, 안전성 서한, 보도자료 |
| Health Canada | 건강제품 회수·경보 |

넣지 않은 곳: **PMDA**(사이트 정책이 자동 다운로드를 금지), **TGA**(공식 피드 목록 미확인).

2026-11-25 에 실제로 돌렸을 때 알게 된 것 (이 저장소의 설정·코드에 반영됨):

- **FDA "What's New" 피드는 공지가 아니라 사이트 갱신 알림**입니다. 연도별 승인 목록 같은 안내 페이지가 고쳐질 때마다
  새 날짜로 다시 올라와, 승인·안전성으로 잘못 분류되고 매일 반복됩니다. 그래서 예시 설정에 피드별 `skip_title_patterns`
  (뺄 제목 패턴)를 넣었습니다. 뺀 건수는 하단 "수집 상태" 에 **"제목 필터로 제외: FDA N건"** 으로 남습니다
- **Purple Book 의 N(신규) 표시는 기존 제품의 새 제형 추가에도 쓰입니다.** 허가일이 최근인 것만 "허가" 로 보고,
  나머지는 "new presentation listed" 로 적습니다. 같은 제품의 제형별 행은 공지 하나로 합칩니다
- 같은 날 두 번째 실행은 **0건**입니다 (중복 제거 + 바뀐 피드만 다시 받기)
- 접속 환경에 따라 특정 기관이 막힐 수 있습니다. 그 기관은 "수집 실패" 로 표시되고 나머지는 정상으로 돌아갑니다

결과에서 **아직 팀이 정해야 할 것** (지금은 규칙을 바꾸지 않았습니다):

| 보인 현상 | 정할 것 |
|---|---|
| MedWatch·Health Canada 의 **의료기기·일반 소비재 회수**가 안전성(보통)으로 나옴 (2026-12-02 부터 유형은 "회수", 점수는 그대로) | 의료기기 공지를 뺄지, 낮출지 (`skip_title_patterns` 로 뺄 수 있음). 회수 전체를 낮추려면 `[topics] recall` 의 가중치 하나 |
| FDA 경고장(warning letter)이 제목에 단서가 없어 참고(낮음)로 나옴 | 주소(`/warning-letters/`)로 실사 유형을 붙일지 |
| 우리 성분이 들어간 "정보 갱신"·"새 제형" 같은 FYI 가 점수상 높음까지 올라옴 | FYI 유형에도 성분·바이오시밀러 가산을 줄지 |
