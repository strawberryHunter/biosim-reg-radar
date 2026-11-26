# biosim-reg-radar — 작업 규칙

이 파일은 이 저장소에서 작업할 때 매번 적용되는 규칙이다. 사용자가 명시적으로 뒤집지 않는 한 따른다.

## 1. 이 프로젝트가 무엇인가

바이오시밀러를 여러 나라에서 허가받는 회사의 **RA(허가)·사업개발 팀**이 매일 아침 받아보는
규제기관 공지 모니터링 도구다.

- 읽는 사람: RA 담당자, 사업개발 담당자. 코드를 읽지 않는다.
- 쓰이는 시점: 출근 직후 5분. 길면 안 읽는다.
- 판단의 주체: 사람. 이 도구는 "무엇을 먼저 볼지" 만 정한다.

## 2. 구조와 각 모듈의 책임

```
radar/
  models.py      Announcement 데이터 구조. 로직 없음
  sources.py     피드 수집. FixtureSource(합성) / RSSSource(다운로드) / sources.toml 로드 / 기관별 실패 격리
  fetch.py       HTTP 다운로드: 일시적 오류 재시도·조건부 요청(ETag). RSSSource 만 부른다
  feedparse.py   피드 바이트 → Announcement. 날짜·인코딩·HTML 정규화. 네트워크 접근 없음
  purplebook.py  FDA Purple Book 월간 CSV 의 변경 구역(N/R/U) → Announcement. sources.toml type = "purplebook"
  ema.py         EMA JSON → Announcement. type = "ema_medicines"(의견·허가·철회 날짜) / "ema_dhpc" / "ema_shortages"
  classify.py    유형 판정, 성분 매칭, 점수 계산, 담당·조치 매핑. 점수와 별개로 주제 묶음([subjects])·본문 날짜(의견 마감·시행)도 찾는다.
                 의약품이 아닌 공지([scope] 범위 밖)는 유형을 기타로 내린다
  dedupe.py      id 키·제목+게시일 키 중복 제거 + 실행 간 상태(seen.json, 보존기간)
  health.py      피드 연속 0건·건수 급변 감지(<state>.health.json). 로직만, 렌더링 없음
  summarize.py   선택적 LLM 한 줄 요약. 순위에 관여하지 않음
  evaluate.py    RA 라벨 CSV 로 분류기 정확도 측정. 결과는 화면에만, 라벨 파일은 eval/(gitignore)
  shadow.py      병행 운영 점검. items_*.json 과 RA 목록 대조, [cutover] 기준 충족 여부만 표시. 결정은 사람이
  digest.py      Markdown / HTML / Slack 렌더링
  site.py        여러 실행의 items_*.json → 홈페이지 한 장(앱 화면: 사이드바·카드·상세 서랍·소식 추가·주간 브리핑). daily.sh 가 상태 폴더에 기록을 쌓아 만든다
                 스크립트의 ==RULES== 구역은 classify.py 와 같은 답을 내야 한다 (tests/test_site_rules.py 가 node 로 대조)
                 쌓인 기록은 페이지를 만들 때의 watchlist 로 다시 계산한다 (apply_rules. 달라지면 수집 당시 값을 was 로 남김)
  cli.py         실행 진입점
  errors.py      사용자가 고칠 수 있는 오류(없는 파일·설정 형식)를 한국어 안내 + 종료 코드 2 로. RADAR_DEBUG=1 이면 traceback
config/watchlist.toml   팀이 직접 고치는 유일한 파일
config/sources.toml     실제 피드 목록. 운영 담당이 고침. --source live 일 때만 읽음
assets/fonts/           홈페이지 글꼴 Pretendard (SIL OFL). site.py 가 페이지 옆 fonts/ 로 복사
data/synthetic/feeds/   합성 공지 데이터
scripts/make_synthetic_feeds.py
scripts/tutorial_demo.py   docs/tutorial_output/ 재생성 (tests/test_tutorial.py 가 일치 확인)
scripts/trial_monitor.py   실제 피드 시험 모니터링 1회 + 현황판 CSV(reports/trial/board/). 수동·정기 점검용, 기본 경로 아님
docs/TUTORIAL.md           사용자 튜토리얼. 출력 예시는 합성 데이터만
scripts/site_shots.js      README 의 홈페이지 화면 docs/img/regradar-*.png 다시 찍기 (합성 데이터만, 개발 도구)
docs/manual/manual.html    사용 매뉴얼 원본 → docs/MANUAL.pdf (node scripts/build_manual.js, 개발 도구. tests/test_manual.py 가 수치·옵션 확인)
tests/
```

모듈 경계를 지킨다. 분류 로직을 digest에 넣거나, 렌더링을 classify에 넣지 않는다.

## 3. 바꾸면 안 되는 설계 원칙

**(1) 순위는 규칙 기반으로만 정한다.**
RA 담당자가 "왜 이 공지가 맨 위에 있는지" 를 `watchlist.toml` 과 `classify.py` 만 보고
따라갈 수 있어야 한다. 점수에 LLM, 임베딩, 학습 모델을 끌어들이지 않는다.
설명 가능성이 정확도보다 우선이다.

**(2) LLM은 요약에만, 그것도 선택 기능이다.**
`ANTHROPIC_API_KEY` 가 없으면 전체 파이프라인이 그대로 동작해야 한다.
LLM 호출이 실패해도 원래 제목으로 떨어지고 실행은 계속된다.

**(3) 공개 공지 텍스트 외에는 밖으로 나가지 않는다.**
사내 문서, 파이프라인 정보, 포트폴리오 전략을 LLM 프롬프트에 넣지 않는다.
`watchlist.toml` 의 성분 목록도 전송 대상이 아니다.

**(4) 전부 합성 데이터로 동작해야 한다.**
실제 기관 사이트에 접속하는 코드를 기본 경로에 두지 않는다.
`RSSSource` 는 운영 전환 예시일 뿐, 테스트와 샘플 출력은 `data/synthetic/feeds/` 로만 돈다.

**(5) 팀이 코드 없이 조정할 수 있어야 한다.**
관심 성분, 시장 가중치, 유형별 담당·조치, 임계값 — 전부 `config/watchlist.toml`.
새 조정 항목이 생기면 코드 상수가 아니라 이 파일에 추가한다.

## 4. 코딩 규칙

- Python 3.11+ / 런타임은 **표준 라이브러리만**. 새 런타임 의존성은 추가 전에 반드시 묻는다.
  (pytest 는 개발 의존성이라 예외)
- 타입 힌트 사용. `from __future__ import annotations` 를 파일 상단에 둔다.
- 함수는 한 가지 일만. 20줄 넘어가면 쪼갤 수 있는지 본다.
- 예외를 삼키지 않는다. 단, `summarize.py` 의 LLM 호출만 예외 — 실패해도 실행이 이어져야 한다.
- 주석과 docstring 은 한글. 변수·함수명은 영문.
- 날짜는 `YYYY-MM-DD` 문자열 또는 `datetime.date`. 로케일 의존 포맷 금지.

## 5. 분류 규칙을 건드릴 때

`classify.py` 의 `TOPIC_RULES` 는 **위에서부터 먼저 맞는 것이 이긴다.** 순서가 의미를 가진다.
예: 초안 문서는 주제와 무관하게 "기한 내 의견 제출" 이 조치라서 `guidance_draft` 가
`interchangeability` 보다 위에 있다.

규칙을 추가·수정하면:
1. `tests/test_radar.py::test_topic_rules` 에 케이스를 추가한다
2. `test_classifier_matches_ground_truth_labels` 가 통과하는지 확인한다
   (합성 데이터의 숨은 `_label` 과 전부 일치해야 한다)
3. 순서를 바꿨으면 왜 바꿨는지 코드에 한 줄 주석을 남긴다

한글 규제 용어와 영문을 같은 패턴에 함께 둔다. MFDS 공지는 한글이다.

## 6. 테스트 규칙

- 기능을 추가하면 테스트도 같이 추가한다. 커밋 전 `python -m pytest -q` 통과 필수.
- 합성 데이터의 `_label` 은 정답 라벨이다. 분류기를 고치고 테스트가 깨지면,
  **테스트를 고치기 전에 분류기가 틀린 게 아닌지 먼저 본다.**
- 출력 포맷을 바꾸면 `sample_output/` 을 다시 생성해서 함께 커밋한다.
- 테스트·샘플 출력은 고정된 기준 설정 `tests/fixtures/watchlist.toml` 로 돈다(`tests/conftest.py` 가 `RADAR_WATCHLIST` 지정).
  팀이 `config/watchlist.toml` 을 고쳐도 테스트가 깨지지 않게 하기 위해서다. 실제 설정은 형식 검사만 받는다.
  분류·점수 로직을 바꿔 기준 설정의 결과가 달라지면 fixture 가 아니라 로직이 맞는지 먼저 본다.

## 7. 보안 / 데이터 취급

- 비밀값은 환경변수로만 읽는다: `ANTHROPIC_API_KEY`, `SLACK_WEBHOOK_URL`.
  코드·설정·테스트에 하드코딩하지 않는다. `.env` 는 커밋하지 않는다.
- `reports/`, `seen.json` 은 `.gitignore`. 실제 운영 산출물이 저장소에 들어가지 않게 한다.
- 실제 기관 공지 원문을 저장소에 복사해 넣지 않는다 (저작권·출처 문제).
- 실제 운영으로 전환할 때는 각 기관 사이트의 이용 약관과 RSS/API 제공 여부를 먼저 확인한다.
  확인 없이 스크레이핑 코드를 작성하지 않는다.

## 8. 자주 쓰는 명령

```bash
python scripts/make_synthetic_feeds.py --end 2026-11-24 --days 14 --seed 7
python -m radar.cli --since 2026-11-18 --date 2026-11-24 --watchlist tests/fixtures/watchlist.toml --out sample_output
python -m radar.cli --since 2026-11-18 --state seen.json --out reports   # 실행 간 중복 제거
python -m pytest -q
```

## 9. 커밋

- 한 커밋 = 한 가지 변경. 포맷팅과 로직 변경을 섞지 않는다.
- 커밋 메시지는 영문 한 줄 요약 + 필요 시 한글 본문.
- 커밋 전 `python -m pytest -q` 와 샘플 실행이 모두 통과해야 한다.

## 10. 하지 말 것

- 웹 프레임워크, DB, 작업 큐 도입 (현재 규모에 과하다)
- 점수 계산에 LLM 끌어들이기
- 실제 기관 사이트 접속을 기본 동작으로 만들기
- 다이제스트에 "이 공지는 중요합니다" 같은 생성된 코멘트 넣기 — 사실과 조치만 적는다
- 테스트를 통과시키려고 합성 데이터의 `_label` 을 고치기
