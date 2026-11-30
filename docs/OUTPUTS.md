# 결과는 어디에 나오나

실행 방법마다 결과가 나오는 곳이 다릅니다. 내용(다이제스트 4종)은 어디서 돌려도 같습니다.
아래 경로·파일명은 2026-11-25 에 실제로 돌려 확인한 것입니다 (예시 수치는 합성 데이터).

## 한 장 요약

| 어떻게 돌렸나 | 결과가 나오는 곳 | 사람이 보는 곳 |
|---|---|---|
| 내 컴퓨터에서 직접 (`python -m radar.cli …`) | `--out` 폴더 (기본 `reports/`) | `reports/digest_날짜.html` 을 브라우저로 열기 |
| 내 컴퓨터에서 매일 스크립트 (`scripts/daily.sh`) | `reports/` + 상태 `.radar-state/` | 위와 같음 |
| **GitHub Actions 매일 실행** (평일 08:37 KST) | 실행 기록의 Summary + 첨부 파일 `digest`, `site` | Actions 탭 → daily-digest → 최근 실행 |
| **홈페이지** (`radar.site`) | `reports/site/index.html` — 지금까지 찾은 공지를 쌓아 먼저 볼 것·거르기·검색·상세·주간 브리핑 (글꼴은 옆 `fonts/`) | 브라우저로 열기 (매일 스크립트·Actions 가 자동으로 만듦) |
| Slack 발송 켬 (`RADAR_POST=true` + 웹훅) | Slack 채널 | 채널 메시지 (높음만) |

## 1. 내 컴퓨터에서 직접 실행

```bash
python -m radar.cli --since 2026-11-18 --date 2026-11-24 --out reports
```

화면에 `17 new items, 9 high priority -> reports` 가 찍히고, `reports/` 에 네 파일이 생깁니다.

| 파일 | 크기(예) | 무엇 | 여는 방법 |
|---|---|---|---|
| `digest_2026-11-24.html` | 6.5 KB | **전체 목록** + 점수·성분 열 | 브라우저로 더블클릭 |
| `digest_2026-11-24.md` | 5 KB | 아침 5분용 요약 (높음·보통 표, 낮음 상위 10건) | 메모장 / GitHub 에서 미리보기 |
| `slack_2026-11-24.json` | 2.6 KB | Slack 으로 보낼 메시지 (높음만) | `--post` 일 때 이 내용이 채널로 감 |
| `items_2026-11-24.json` | 10 KB | 실린 공지 전체 + 수집 상태 (기계용) | 병행 운영 점검 `python -m radar.shadow` 가 읽음 |

`--state seen.json` 을 주면 이미 보낸 공지를 기억하는 파일이 함께 생기고, 다음 실행에서는 새 공지만 나옵니다.

| 상태 파일 | 언제 생기나 | 무엇 |
|---|---|---|
| `seen.json` | `--state` 를 줄 때 | 이미 보낸 공지 (90일 보존) |
| `seen.health.json` | 실제 피드 모드 | 기관별 최근 건수, 연속 0건 |
| `seen.http.json` | 실제 피드 모드 | 피드별 ETag (바뀐 게 없으면 다시 받지 않음) |

`reports/` 와 `seen*.json` 은 `.gitignore` 라 저장소에 올라가지 않습니다.

## 2. 매일 스크립트 (`scripts/daily.sh`)

GitHub Actions 가 부르는 것과 같은 스크립트입니다. 내 컴퓨터나 사내 서버의 cron 에서도 그대로 돌릴 수 있습니다.

```bash
scripts/daily.sh
```

| 결과 | 위치 |
|---|---|
| 다이제스트 4종 | `reports/` (`RADAR_OUT` 으로 바꿀 수 있음) |
| 이미 보낸 공지 | `.radar-state/seen-synthetic.json` (실제 모드는 `seen-live.json`) |
| 홈페이지 | `reports/site/index.html` — 실행마다 `.radar-state/history-<모드>/` 에 쌓인 기록(최근 90회)으로 다시 만듦 |

같은 날 두 번 돌리면 두 번째는 `0 new items` 입니다 — 정상입니다.

## 3. GitHub Actions 매일 실행

평일 08:37 KST 에 자동으로 돕니다. 수동 실행: **Actions → daily-digest → Run workflow**.

1. 저장소의 **Actions** 탭 → 왼쪽 **daily-digest** → 맨 위 실행을 누릅니다.
2. **Summary** 화면 아래쪽에 그날 다이제스트(Markdown)가 그대로 보입니다. ← 매일 보는 곳
3. 같은 화면 맨 아래 **Artifacts → digest** 를 누르면 네 파일(zip)을 내려받을 수 있습니다. HTML 전체 목록은 여기서.
4. **Artifacts → site** 는 홈페이지 한 장(`index.html`)입니다. 내려받아 브라우저로 열면 지금까지 찾은 공지를
   우선순위·기관·유형·우리 성분으로 거르고 검색할 수 있습니다.
5. 실행이 실패해도(예: 모든 피드 수집 실패) 다이제스트와 실패 사유는 남습니다.

이미 보낸 공지 기록은 GitHub Actions 캐시(`radar-state-<모드>-…`)에 실행 사이로 이어집니다.
그래서 처음 실행은 최근 7일치가, 그 뒤로는 새 공지만 나옵니다.

## 4. Slack

저장소 **Settings → Secrets and variables → Actions** 에 시크릿 `SLACK_WEBHOOK_URL`, 변수 `RADAR_POST=true` 를 넣으면
매일 실행 끝에 `slack_날짜.json` 내용이 채널로 갑니다.

```
규제 동향 2026-11-24 — 신규 17건, 높음 9건
• FDA  Interchangeable designation granted for denosumab biosimilar SYN-766
  담당 RA / BD · 대체조제 전략 영향 검토
…
```

웹훅이 없으면 실행 기록에 `SLACK_WEBHOOK_URL not set; skipped posting (dry run).` 이 찍히고 나머지는 정상으로 끝납니다.
보내지 않았으므로 보낸 공지 기록(`--state`)도 그대로 둡니다. 웹훅을 넣고 다시 실행하면 같은 공지가 채널로 갑니다.

Slack 전송이 실패하면 실행이 실패로 끝나고(종료 코드 2) 기록도 그대로 둡니다. 다시 실행하면 같은 공지를 다시 보냅니다.

높음 공지는 모두 실립니다. `watchlist.toml` 의 `[slack] max_items`(기본 40, Slack 한 메시지는 50블록까지)를 넘는 날에는 넘은 건수가 메시지 끝에 적힙니다.

## 5. 실제 피드 시험 모니터링 (`scripts/trial_monitor.py`)

약관 확인 전 시험용입니다. `docs/examples/sources.real-trial.toml` 의 실제 기관 피드를 읽습니다.

```bash
python scripts/trial_monitor.py
```

| 결과 | 위치 |
|---|---|
| 실행마다 다이제스트 4종 | `reports/trial/runs/<UTC 시각>/` |
| 이미 본 공지·피드 건강·ETag | `reports/trial/state/seen*.json` |
| 현황판 CSV | `reports/trial/board/runs.csv` (실행 기록) · `feeds_latest.csv` (피드별 마지막 결과) · `found.csv` (찾은 공지 누적) · `health.csv` (기관별 건수) |
| 화면 요약 | 한 줄 JSON — 새 공지 수, 높음 제목, 피드 정상·변경 없음·실패 수 |
| 홈페이지 | `reports/trial/site/index.html` (Claude 아티팩트로 올리는 조각) |

실제 공지 제목이 들어가므로 `reports/` 는 저장소에 올라가지 않습니다. 현황판 CSV 는 대시보드에 올려 볼 수 있습니다.

## 6. 홈페이지를 GitHub Pages 로 (선택)

매일 실행이 만든 홈페이지를 `https://<계정>.github.io/biosim-reg-radar/` 주소로 띄울 수 있습니다.

1. 저장소 **Settings → Pages → Build and deployment → Source** 를 **GitHub Actions** 로 바꿉니다.
2. **Settings → Secrets and variables → Actions → Variables** 에 `RADAR_PAGES` = `true` 를 추가합니다.
3. Actions → daily-digest → Run workflow. 끝나면 실행 화면의 `pages` 작업에 사이트 주소가 나옵니다.

> ⚠️ **Pages 사이트는 저장소가 비공개여도 인터넷에 공개됩니다.** 홈페이지에는 "우리 성분" 표시와 점수가 들어가므로
> `config/watchlist.toml` 에 실제 포트폴리오를 넣었다면 켜지 마세요 (포트폴리오가 드러남). 그때는 Actions 첨부 `site` 를 씁니다.
> 비공개 저장소에서 Pages 를 쓰려면 GitHub 유료 플랜이 필요할 수 있습니다.

## 7. 홈페이지만 다시 만들기

```bash
python -m radar.site --reports reports --out reports/site/index.html
```

`--reports` 폴더 아래(하위 폴더 포함)의 `items_*.json` 을 모두 읽어, 같은 공지는 처음 찾은 날 기준으로 한 번만 싣습니다.

## 8. 결과가 이상할 때

| 보이는 것 | 뜻 |
|---|---|
| `0 new items` | 새 공지 없음. 이미 보낸 공지는 다시 세지 않음 |
| 다이제스트 맨 위 "데모용 합성 데이터입니다" | 합성 모드(`RADAR_SOURCE` 없음 또는 `synthetic`) |
| "실제 피드: FDA, EMA, …" | 실제 모드 |
| "수집 상태" 절 | 기관별 실패·연속 0건·건수 급변·제목 필터 제외 건수 |
| `(수집일 기준)` | 원본에 날짜가 없어 처음 본 날을 적음 |

더 자세한 사용법: [TUTORIAL.md](TUTORIAL.md) · 인쇄용 요약: [MANUAL.pdf](MANUAL.pdf)
