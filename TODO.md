# TODO — 실제 RSS 피드 전환 계획

합성 데이터(`data/synthetic/feeds/`)로만 돌던 수집 단계를 실제 규제기관 피드로 옮기기 위한 계획이다.
**이 문서는 계획일 뿐 구현이 아니다.** 각 단계는 앞 단계의 확인이 끝난 뒤에 시작한다.

전환 후에도 바뀌지 않는 원칙 (CLAUDE.md 3항):

- 기본 실행 경로는 계속 합성 데이터다. 실제 피드는 명시적인 옵션을 줄 때만 쓴다.
- 테스트와 `sample_output/` 은 네트워크 없이 돈다.
- 순위는 규칙 기반으로만 정한다. 수집 방식이 바뀌어도 점수 계산은 그대로다.
- 런타임은 표준 라이브러리만 쓴다 (`urllib`, `xml.etree`, `email.utils`, `html`).
- 실제 공지 원문은 저장소에 커밋하지 않는다.

---

## 0단계 — 확인 (코드 작성 전, 사람이 한다)

기관마다 아래 표를 채운다. **"이용 약관 확인" 칸이 비어 있는 기관은 1단계 이후로 넘어가지 않는다.**
피드가 없는 기관의 HTML 스크레이핑은 이 계획의 범위 밖이다. 따로 승인을 받는다.

| 기관 | 지역 | 피드 URL (RSS/Atom/API) | 형식 | 언어 | 이용 약관·재배포 조건 확인 | 확인자·날짜 |
|---|---|---|---|---|---|---|
| FDA | US | 후보 있음 (아래 "0단계 후보 조사") | RSS | en | | |
| EMA | EU | 후보 있음 | RSS | en | | |
| MFDS | KR | 후보 있음 | RSS | ko | | |
| PMDA | JP | 후보 있음 | RSS | ja / en | ⚠ 약관에 자동 다운로드 금지 문구 — 문의 필요 | |
| Health Canada | CA | 후보 있음 (안전성·회수만) | RSS | en / fr | ⚠ 상업적 재배포 금지 문구 — 사내 사용 해당 여부 확인 | |
| TGA | AU | 미확인 (사이트 503) | RSS? | en | | |
| 연방관보 (FDA 문서) | US | `federalregister.gov/api/v1/documents.json` + 기관 조건 | API (JSON) | en | ⚠ 사이트가 자동 접근을 API 로만 받는다고 응답(2026-11-30). 법적 지위 · 재사용 안내 페이지는 자동으로 못 읽음 — 사람이 브라우저로 확인 | 사용자 결정 2026-11-30 (시험용 설정에서 켬) |

> "이용 약관·재배포 조건 확인" 과 "확인자·날짜" 칸은 **사람이** 약관을 읽고 채운다. 아래 조사는 판단 자료일 뿐이다.

### 0단계 후보 조사 (2026-11-24, 각 기관 공식 피드 목록·약관 페이지 기준)

조사 방법: 각 기관의 공식 RSS 목록 페이지와 이용 약관 페이지를 열어 피드 제목·주소와 약관 문구를 옮겼다.
피드 파일 자체는 PMDA 4개만 열어 보았고, 나머지는 목록 페이지에 적힌 주소다. **`config/sources.toml` 에는 아직 넣지 않았다** (약관 확인 전).

#### FDA (미국) — 목록: https://www.fda.gov/about-fda/contact-fda/subscribe-podcasts-and-news-feeds

| 용도 | 피드 제목 | 주소 |
|---|---|---|
| 허가·가이던스(초안·최종) | What's New: Drugs | https://www.fda.gov/about-fda/contact-fda/stay-informed/rss-feeds/drugs/rss.xml |
| 생물의약품 | What's New: Vaccines, Blood and Biologics | https://www.fda.gov/about-fda/contact-fda/stay-informed/rss-feeds/biologics/rss.xml |
| 안전성 | MedWatch Safety Alerts (human medical products) | https://www.fda.gov/about-fda/contact-fda/stay-informed/rss-feeds/medwatch/rss.xml |
| 회수 | Recalls | https://www.fda.gov/about-fda/contact-fda/stay-informed/rss-feeds/recalls/rss.xml |
| 보도자료 | Press Releases | https://www.fda.gov/about-fda/contact-fda/stay-informed/rss-feeds/press-releases/rss.xml |

- 약관: https://www.fda.gov/about-fda/about-website/website-policies
  - "Unless otherwise noted, the contents of the FDA website (www.fda.gov) — both text and graphics — are not copyrighted."
  - "may be republished, reprinted and otherwise used freely by anyone without the need to obtain permission from FDA"
  - 자동 수집·RSS 이용에 관한 문구는 찾지 못함
- 메모: "What's New: Drugs" 페이지 안의 링크는 옛 주소(`/AboutFDA/ContactFDA/StayInformed/RSSFeeds/Drugs/rss.xml`)로 되어 있음. 목록 페이지의 새 주소를 우선 확인. 목록 페이지 갱신일 표기는 2025-01-22

#### EMA (EU) — 목록: https://www.ema.europa.eu/en/news-events/rss-feeds

| 용도 | 피드 제목 | 주소 |
|---|---|---|
| 허가 | New medicines: human | https://www.ema.europa.eu/en/new-human-medicine-new.xml |
| 허가·CHMP 의견 | Human medicines: EPARs and summaries of opinion | https://www.ema.europa.eu/en/human-medicine-new.xml |
| 가이드라인 | Scientific guidelines (human and veterinary) | https://www.ema.europa.eu/en/scientific-guidelines.xml |
| 가이드라인 | Regulatory and procedural guidelines | https://www.ema.europa.eu/en/regulatory-and-procedural-guideline.xml |
| 의견수렴(초안) | Public consultations | https://www.ema.europa.eu/en/public-consultations.xml |
| 보도자료 | News and press releases | https://www.ema.europa.eu/en/news.xml |
| 전체 | What's new | https://www.ema.europa.eu/en/whats-new.xml |

- 약관: https://www.ema.europa.eu/en/about-us/legal-notice
  - "may be reproduced and / or distributed, totally or in part, irrespective of the means and / or the formats used" … "for non-commercial and commercial purposes, provided that EMA is always acknowledged as the source of the material"
  - "Linked information must not be changed in any way."
- 메모: 안전성(PRAC 등) 전용 피드는 목록에 없음 → "What's new" 또는 보도자료로 잡히는지 확인. "Fees" 피드는 EMA 수수료라 약가와 무관

#### MFDS (한국) — 목록: https://mfds.go.kr/www/rss/list.do

주소 형식: `http://www.mfds.go.kr/www/rss/brd.do?brdId=<게시판 ID>` (목록 표기가 http — https 동작 여부 확인)

| 용도 | 게시판 | brdId |
|---|---|---|
| 초안 | 행정예고 | data0009 |
| 공지 | 공지 / 공고 | ntc0003 / ntc0004 |
| 보도자료 | 보도자료 | ntc0021 |
| 안전성 | 안전성 서한 | seohan001 |
| 회수 | 회수/판매중지 (목록상 의료기기·바이오 항목) | plc0139 |
| 행정처분 | 의약품 행정처분 / 바이오 행정처분 | plc0117 / plc0138 |
| 해외 위해 | 외국 위해의약품 | plc0018 |
| 최종 규정 | 고시전문 / 훈령전문 / 예규전문 | data0005 / data0006 / data0007 |
| 법령 | 최근 개정 법령 / 법률 제·개정 현황 | data0008 / relaw0001 |

- 약관(저작권정책): https://mfds.go.kr/wpge/m_34/de010803l001.do
  - "「저작권법」제24조의2(공공저작물의 자유이용)에 따라 식품의약품안전처가 업무상 작성하여 공표한 저작물이나 계약에 따라 저작재산권의 전부를 보유한 저작물의 경우에는 별도의 허락 없이 이용이 가능합니다."
  - "공공누리가 부착되지 않은 자료들을 사용하고자 할 경우에는 게시물 등록 부서의 담당자와 사전에 협의한 이후에 이용하여 주시기 바랍니다."
  - 자동 수집·RSS 이용에 관한 문구는 찾지 못함
- 메모: **의약품 품목허가 전용 피드가 목록에 없음** — 허가 소식이 보도자료·공지로만 나오는지 확인 필요. 의약품 전용 회수 피드도 없음(plc0139 가 의약품을 포함하는지 확인)

#### PMDA (일본) — 목록 페이지 없음, 홈페이지의 RSS 아이콘이 각 피드로 바로 연결

| 언어 | 피드 제목 | 주소 |
|---|---|---|
| en | PMDA：Top All (허가·가이던스·초안 포함) | https://www.pmda.go.jp/rss_008.xml |
| en | PMDA：Top Safety Measures | https://www.pmda.go.jp/rss_013.xml |
| ja | PMDA：トップ すべて (保険適用 항목도 포함) | https://www.pmda.go.jp/rss_015.xml |
| ja | PMDA：トップ 安全対策 | https://www.pmda.go.jp/rss_018.xml |

- 약관(サイトポリシー): https://www.pmda.go.jp/0048.html / 영문 https://www.pmda.go.jp/english/0013.html
  - "自動的に巡回ダウンロードする類のアプリケーションについても一切認めておりません。"
  - "Automated crawling or download applications are also not permitted."
  - "Bulk, excessive, or frequent downloads that place excessive load on the server are strictly prohibited."
  - "The user must cite the source when using the Content."
- ⚠ **하루 1회 RSS 수집이 "자동 다운로드 애플리케이션" 에 해당하는지 약관만으로는 판단할 수 없다.** 사이트가 RSS 를 직접 제공하고 있지만, 켜기 전에 PMDA 에 문의해 서면으로 확인하는 것을 권한다
- 메모: 이 4개 외 피드(rss_011, rss_021 심사 관련 등)는 제목을 확인하지 못함

#### Health Canada (캐나다) — 목록: https://recalls-rappels.canada.ca/en/rss-feeds , https://www.canada.ca/en/health-canada/services/drugs-health-products/medeffect-canada/stay-informed-medeffect-canada/medeffect-canada-rss-feeds.html

| 용도 | 피드 제목 | 주소 |
|---|---|---|
| 안전성·회수 | Health products | https://recalls-rappels.canada.ca/en/feed/health-products-alerts-recalls |
| 안전성·회수 | Advisories and Recalls - MedEffect Canada | http://www.healthycanadians.gc.ca/recall-alert-rappel-avis/rss/feed-33-eng.xml (표기 http) |

- 약관: https://www.canada.ca/en/transparency/terms.html
  - "Unless otherwise specified you may reproduce the materials in whole or in part for non-commercial purposes"
  - "you may not reproduce materials on this site, in whole or in part, for the purposes of commercial redistribution"
- ⚠ 사내 RA 팀용 다이제스트가 "commercial redistribution" 에 해당하는지는 법무 판단 필요
- 메모: **허가·가이던스·의견수렴 피드는 찾지 못함** (안전성·회수만). canada.ca 의 RSS 안내 페이지 하나는 404(삭제된 것으로 보임)

#### TGA (호주) — 미확인

- 공식 목록 https://www.tga.gov.au/news/subscribe-updates/rss-feeds 와 저작권 페이지가 조사 시점에 HTTP 503 (3회). 나중에 다시 확인
- 검색 결과에만 보인 후보(공식 페이지에서 확인 안 됨): `https://www.tga.gov.au/feeds/alert.xml`(All alerts), `https://www.tga.gov.au/feeds/article/news.xml`(News)

#### 공식 데이터 API·다운로드 후보 (RSS 보완용, 2026-11-24 조사)

RSS 는 "공지" 를 주지만, 허가 목록·회수 기록 같은 **데이터** 는 기관이 따로 API·파일로 내놓는 경우가 많다.
형식이 문서화되어 있어 RSS·HTML 보다 덜 깨진다. 다만 공지가 아니라 표(목록)라서, 쓰려면 **지난번 파일과 비교해 새로 생긴 행을 공지로 바꾸는 별도 Source** 가 필요하다 (아직 없음).
각 항목은 문서 페이지만 읽었고 API 를 호출하지는 않았다.

| 기관 | 채널 | 문서·위치 | 다루는 것 | 갱신 | 조건 (원문 발췌) |
|---|---|---|---|---|---|
| FDA | **Purple Book** 데이터 다운로드 (CSV/XLSX) | https://purplebooksearch.fda.gov/index.cfm?event=downloads | 허가된 생물의약품 전체, **바이오시밀러·상호교체 지정 포함** | 월 1회 | 페이지에 이용 조건 문구 없음 (확인 필요) |
| FDA | openFDA API | https://open.fda.gov/apis/drug/ | 회수(`/drug/enforcement`, 주 1회), 라벨, Drugs@FDA, 공급 부족. 생물의약품 전용 엔드포인트는 없음 | 엔드포인트별 | "public domain" … "even for commercial purposes, all without asking permission." / 무료 API 키 필요 (키당 하루 120,000회) / 회수 데이터: "This data should not be used as a method to collect data to issue alerts to the public." |
| EMA | 의약품 데이터 다운로드 (XLSX, 웹사이트 JSON) | https://www.ema.europa.eu/en/medicines/download-medicine-data | 허가 의약품, 철회 신청, 허가 후 절차, PSUSA, **DHPC**, **공급 부족** 등 | 매일 밤 자동 갱신 | 페이지에 별도 문구 없음 → EMA legal notice 적용으로 보임 (확인 필요). 바이오시밀러 표시 열 여부 미확인 |
| Health Canada | Recalls and Safety Alerts 공개 데이터 (JSON/CSV, Atom) | https://open.canada.ca/data/en/dataset/d38de914-c94c-429b-8ab1-8776c31643e3 | 회수·안전성 경보 (의약품·생물의약품 범주 포함) | "Updated daily" (메타데이터 수정일은 2025-09-15 — 불일치, 확인 필요) | Open Government Licence – Canada (사이트 약관의 "상업적 재배포 금지" 보다 이 라이선스가 적용되는지 법무 확인) |
| PMDA | 新医薬品の承認品目一覧 (연도별 PDF·Excel) | https://www.pmda.go.jp/review-services/drug-reviews/review-information/p-drugs/0010.html | 신약 승인 목록. 바이오시밀러 포함 여부 미확인 | 회계연도별 | API 없음. 사이트 정책의 자동 다운로드 금지 문구 적용 (위 PMDA 참고) |
| MFDS | 공공데이터포털(data.go.kr) API | https://www.data.go.kr | 미확인 — 검색 화면이 스크립트라 데이터셋 페이지에 접근하지 못함 | 미확인 | 사람이 포털에서 "식품의약품안전처 의약품 허가" 로 검색해 확인 |
| TGA | ARTG 데이터 | 미확인 — 사이트 503 | | | |

- 바이오시밀러 모니터링에 가장 직접적인 것은 **FDA Purple Book**(바이오시밀러·상호교체 지정이 열로 들어 있음)이다. 이용 조건 문구를 먼저 확인한다
- Health Canada 상세 의약품 DB(DPD) API 안내 페이지는 404 (주소가 바뀐 것으로 보임, 재조사)

#### 전체 메모

- **약가·급여 피드는 6개 기관 어디에도 없다.** 약가는 규제기관이 아니라 보험 당국이 정하는 곳이 많다(예: 한국 보건복지부·건강보험심사평가원, 일본 후생노동성). 필요하면 이들 기관을 별도 후보로 조사해야 한다 (확인 필요)
- 6개 약관 어디에도 RSS 소비를 직접 다룬 문구는 없었다. 재사용 조건은 기관마다 다르다: FDA 저작권 없음 / EMA 상업적 이용 허용(출처 표시) / MFDS 공공저작물 자유이용(공공누리 외 자료는 협의) / Health Canada 상업적 재배포 금지 / PMDA 자동 다운로드 금지 문구
- 다이제스트는 제목·링크만 사내에 옮기고 본문을 복사하지 않는다(CLAUDE.md 7항). 출처 표시가 필요한 기관(EMA·PMDA)은 기관명이 다이제스트에 이미 나온다

기관마다 확인할 것:

- [ ] 공식 RSS·Atom·API를 제공하는가. 제공한다면 어느 범위인가 (보도자료 / 안전성 정보 / 가이드라인 / 허가 목록).
- [ ] 이용 약관에서 자동 수집, 사내 재배포(Slack 게시), 제목·링크 인용을 허용하는가.
- [ ] 요청 빈도 제한이나 User-Agent 요구 사항이 있는가.
- [ ] 바이오시밀러 관련 공지가 실제로 어느 피드에 실리는가. 피드 하나로 부족하면 기관당 피드를 여러 개 둔다.
- [ ] 영문 피드가 원어 피드보다 늦게 올라오는가. PMDA는 일본어 원문과 영문판의 시차가 있을 수 있다.
- [ ] 하루 평균 몇 건이 올라오는가. 식품·의료기기까지 섞인 전체 피드라면 양이 수십 배가 될 수 있다.

## 1단계 — 파서 보강 (오프라인, 합성 XML로 테스트)

> 1단계 완료 (브랜치 `claude/rss-parser-hardening`). 판단 기록은 `DECISIONS.md`.

현재 `radar/sources.py` 의 `RSSSource` 는 예시 수준이다. 실제 피드에 붙이면 아래 문제가 생긴다.

### 1-1. 날짜 형식 ⚠ 가장 먼저
- [x] `pubDate[:16]` 를 쓰면 `"Mon, 24 Nov 2026"` 형식이 저장된다. `cli.run()` 의 `a.published >= since` 는 문자열 비교라서 `'M' > '2'` 가 되고, 결과는 항상 True다. **`--since` 필터가 에러 없이 꺼진다.**
- [x] `email.utils.parsedate_to_datetime()`(RSS)과 `datetime.fromisoformat()`(Atom)으로 파싱해서 `YYYY-MM-DD` 로 정규화한다.
- [x] 시간대 기준을 정한다. 공지 날짜를 KST 기준으로 볼지 기관 현지 시각으로 볼지 결정한다. 미국 오후 공지가 한국 다음 날 아침에 들어오는 경계 사례도 다룬다. → KST 로 구현 (DECISIONS.md, 확인 필요 D4)
- [x] 날짜를 파싱하지 못한 항목은 버리지 않는다. 수집 날짜로 대체하고 다이제스트에 "날짜 불명" 표시를 남긴다. → 표시 문구는 "(수집일 기준)"

### 1-2. 형식 지원
- [x] Atom(`<entry>`, `<updated>`, `<link href>`)을 지원한다. 지금은 RSS 2.0의 `<item>` 만 읽는다.
- [x] XML 네임스페이스(`dc:date` 등)를 처리한다.
- [x] `description` 의 HTML 태그와 엔티티를 제거한다(`html.unescape` + 태그 제거). 지금은 태그가 섞인 채로 `summary` 와 분류 대상 텍스트에 들어간다.
- [x] 인코딩을 처리한다. 국내 기관 피드는 EUC-KR일 수 있다. XML 선언의 인코딩을 따르게 하고, 깨진 경우를 테스트한다.

### 1-3. 식별자
- [x] `id` 우선순위를 `guid` → `link` → `기관+제목+날짜` 순으로 정한다. → `guid` → Atom `id` → `link` → 해시
- [x] 같은 기관이 피드를 여러 개 두면 같은 공지가 여러 피드에 중복으로 실릴 수 있다. 1-4의 중복 제거로 처리한다.

### 1-4. 중복 제거 (`radar/dedupe.py`)
- [x] 지금 지문은 `기관 + 정규화한 제목` 이다. 그래서 "Recall notice: …", "연차 보고서" 처럼 매번 같은 제목으로 나오는 **새 공지가 `seen.json` 에 걸려 영구히 빠진다.**
- [x] 지문에 `guid`/`link` 를 우선 쓰고, 둘 다 없을 때만 제목 지문으로 대체한다. → id 키와 제목+게시일 키 둘 중 하나라도 보면 중복으로 구현 (DECISIONS.md)
- [x] 재게시를 잡는 기존 동작(같은 날 같은 제목)은 유지한다. 테스트 `test_dedupe_within_batch_and_across_runs` 를 통과해야 한다.
- [x] `seen.json` 이 무한히 커지지 않게 지문에 날짜를 붙이고 N일(예: 90일)이 지나면 정리한다. N은 `watchlist.toml` 에 둔다.
- [x] 기존 `seen.json` 의 형식(지문 문자열 목록)을 새 형식으로 옮기는 방법을 정한다.

### 1-5. 테스트
- [x] `tests/fixtures/` 에 **합성** RSS 2.0, Atom, EUC-KR, HTML 섞인 description, 날짜 형식 이상 사례 XML을 만든다. 실제 피드 내용을 복사하지 않는다.
- [x] `RSSSource` 가 URL 대신 파일 경로나 바이트를 받을 수 있게 해서 네트워크 없이 테스트한다. → 파싱을 `radar/feedparse.parse_feed(bytes)` 로 분리, `RSSSource` 는 `file://` 로 테스트
- [x] 날짜 정규화, `--since` 필터, guid 기반 중복 제거, HTML 제거를 각각 단위 테스트로 만든다.

## 2단계 — 설정과 실행 옵션

> 2단계 완료 (브랜치 `claude/live-sources`). 실제 URL 은 0단계 확인 전이라 비어 있고 전부 `enabled = false`.

### 2-1. 피드 목록 설정
- [x] 피드 목록을 코드가 아니라 설정 파일에 둔다. 항목은 기관, 지역, URL, 언어, 사용 여부다.
- [x] **결정 필요:** `watchlist.toml` 에 `[[sources]]` 로 넣을지, `config/sources.toml` 로 분리할지 정한다. → `config/sources.toml` 로 분리 (DECISIONS.md)
  - `watchlist.toml` 은 RA 팀이 고치는 파일이고, 피드 URL은 운영 담당이 고친다.
  - 분리하는 쪽을 권장한다.
- [x] `enabled = false` 를 기본값으로 둔다. 0단계 표의 약관 확인이 끝난 기관만 켠다.

### 2-2. CLI
- [x] `--source synthetic|live` 옵션을 추가한다. 기본값은 `synthetic` 이다.
- [x] `live` 일 때 다이제스트 상단의 "데모용 합성 데이터입니다" 문구를 "실제 피드: 기관 목록" 으로 바꾼다. 합성과 실제 출력이 절대 섞이지 않게 한다.
- [x] 요청마다 timeout(현재 20초)을 두고, 피드 간에 간격을 둔다. → `timeout_seconds = 20`, `delay_seconds = 2`
- [x] User-Agent는 일반적인 도구 이름만 쓴다. 개인 정보와 연락처는 넣지 않는다.

### 2-3. 수집 실패 처리
- [x] 기관 하나가 실패해도 나머지는 계속 돌린다.
- [x] 실패를 삼키지는 않는다 (CLAUDE.md 4항). 다이제스트 하단에 "수집 실패: PMDA (timeout)" 처럼 사실만 적는다.
- [x] 모든 피드가 실패하면 종료 코드를 0이 아닌 값으로 반환한다. 빈 다이제스트가 "오늘은 공지 없음" 으로 오해되면 안 된다. → 종료 코드 2. 켜진 피드가 없을 때도 2
- [x] **조용한 고장 감지:** 기관 하나가 연속 N일 0건이면 다이제스트에 표시한다. 피드 URL이나 형식이 바뀐 신호다. → "N일" 대신 "N회 연속 실행 0건", `stale_after_runs = 3` (DECISIONS.md, 확인 필요)

## 2단계 보강 — 수집 견고성 (브랜치 `claude/fetch-robustness`)

> 완료. 설정은 `config/sources.toml [settings]`.

- [x] 일시적 오류 재시도: 연결 실패·시간 초과·DNS·HTTP 429/5xx 만, 기본 2회(5초 → 10초), Retry-After(초) 존중(상한 60초). 404·형식 오류는 재시도 안 함
- [x] 조건부 요청: `--state` 가 있으면 ETag/Last-Modified 를 `<state>.http.json` 에 기억해 보냄. 304 는 "그대로" 로 처리(0건·실패로 세지 않음)
- [x] 건수 급변 감지: 최근 원본 건수 중앙값의 5배 이상·1/5 이하면 다이제스트 "수집 상태" 에 표시
- [x] FDA Purple Book 월간 파일 Source (`type = "purplebook"`, 브랜치 `claude/purplebook-source`). 파일 맨 위 변경 구역(N/R/U)을 그대로 쓰므로 전월 비교가 필요 없었다. `sources.toml` 항목은 꺼져 있음 — 이용 조건 확인 후 url 을 넣고 켠다
- [x] EMA 의약품 데이터 JSON Source (`type = "ema_medicines"`, 브랜치 `claude/ema-source`). 사건 날짜 열로 최근 사건만 공지로. `sources.toml` 항목은 꺼져 있음
- [x] EMA DHPC·공급 부족 JSON Source (`type = "ema_dhpc"`·`"ema_shortages"`, 브랜치 `claude/ema-dhpc-shortages`). 꺼져 있음
- [ ] 나머지 공식 데이터(openFDA·Health Canada 공개 데이터, EMA post-authorisation JSON 등)용 Source. 이용 조건 확인 후
- [ ] 공급(supply) 유형 신설 여부 — 지금 공급 부족 공지는 FYI 로 분류된다 (④, RA 결정)

## 실제 데이터 시험 실행 결과 (2026-11-25, `docs/examples/sources.real-trial.toml`)

> 실제 피드 14개로 1회 실행. 결과는 저장소에 넣지 않음. 튜토리얼 11장 참고.

- [x] Purple Book N 행 오해석 수정 (새 제형 ≠ 신규 허가, 제형별 중복 합치기)
- [x] 사이트 갱신 알림 피드(FDA What's New) 대응: 피드별 `skip_title_patterns` + 뺀 건수 표시 (66건 → 42건, 잘못된 높음 4건 제거)
- [x] 실행 간 중복 제거·조건부 요청이 실제 서버에서 동작 확인 (두 번째 실행 0건, 11개 피드 ETag/Last-Modified 기억)
- [ ] **의료기기·일반 소비재 회수**(MedWatch, Health Canada)가 안전성 보통으로 나옴 — 뺄지·낮출지 (RA 결정). 2026-11-27: 의료기기는 범위 밖 규칙으로 "기타 · 낮음" 이 됨(FDA 는 주소 구역, 캐나다는 피드 분류 칸). 숨기지는 않음. 2026-12-02: 회수는 "회수" 유형으로 뗌(가중치 5 = 안전성과 같아 등급은 그대로). 낮추려면 `[topics] recall` 의 숫자 하나
- [ ] FDA 경고장이 제목에 단서가 없어 참고로 나옴 — URL(`/warning-letters/`) 기반 실사 분류 규칙을 둘지 (RA 결정, classify.py 변경 필요)
- [ ] 포트폴리오 성분이 든 FYI(정보 갱신·새 제형)가 가산점으로 높음까지 올라옴 — FYI 유형에도 가산할지 (RA 결정)
- [ ] MFDS 는 이 실행 환경(해외 클라우드)에서 연결이 끊김(`ws_closed_mid_exchange`). 국내 망에서 다시 확인

## 3단계 — 분류기를 실제 표현에 맞추기

> 3단계 구현 완료 (브랜치 `claude/classifier-ja`, PR #1 의 분류 보강 포함). 정확도 측정은 도구만 준비 — 실제 제목과 RA 라벨이 있어야 잴 수 있다.

실제 피드가 들어오면 분류 규칙이 합성 템플릿 밖의 표현을 대량으로 만나게 된다.
PR #1에서 일부를 보강했지만 실제 데이터로 측정한 적은 없다.

- [x] **일본어 패턴:** PMDA를 일본어 피드로 받으면 `TOPIC_RULES` 에 일본어 패턴이 필요하다. 지금은 한 줄도 없다. → 유형별 일본어 패턴·가타카나 성분 별칭 추가 (DECISIONS.md, 성분명 표기는 확인 필요)
  - 예: バイオ後続品, 承認, 添付文書改訂, 回収
  - 성분 별칭(`molecules.aliases`)에도 일본어 성분명을 넣는다.
  - **결정 필요:** PMDA를 일본어 원문으로 받을지 영문판으로 받을지. → 둘 다 분류 가능하게 구현, 기본값은 영문 유지 (확인 필요 D3)
- [x] 바이오시밀러 표현을 보강한다: follow-on biologic, biocomparable, バイオ後続品 등. → follow-on biologic, biocomparable, similar biological medicinal product, subsequent entry biologic, バイオ後続品, バイオシミラー, 後続+숫자, 가타카나 뒤 BS
- [x] **양 조절:** 전체 피드에는 식품·의료기기·인사 공지가 섞인다. 지금은 전부 점수를 매기고 낮음은 "참고" 섹션에 나열한다. → `[digest] low_items_max = 10`
  - **결정 필요:** 낮음 항목 표시 상한을 둘지(예: 10건), 아예 숨기고 건수만 적을지. → Markdown 은 점수순 상위 10건 + "외 N건", HTML 은 전체 (확인 필요 D5)
- [ ] 정확도 측정: → **도구 준비 완료** (`python -m radar.evaluate`). 실제 측정은 RA 라벨 대기
  - 1~2주치 실제 제목을 **저장소 밖**(`reports/` 등 gitignore 경로)에 모은다.
  - RA 담당자가 유형 라벨을 붙인다.
  - 분류기 결과와 비교해 유형별로 빠진 것과 잘못 잡힌 것을 센다.
  - 결과 수치와 빠진 표현 패턴만 기록한다. 원문 제목은 커밋하지 않는다.

## 4단계 — 운영 실행 (`.github/workflows/daily.yml`)

> 4단계 완료 (브랜치 `claude/daily-workflow`). 함께 고친 것: 실행일 기본값이 러너(UTC) 날짜라 KST 아침 실행이 전날로 찍히던 문제.

지금 워크플로 상태:

- [x] `--state` 가 없다. 실행 간 중복 제거가 꺼져 있어서 `--since 7일 전` 범위의 공지가 최대 7일 동안 매일 반복된다. → `scripts/daily.sh` 가 항상 `--state .radar-state/seen-<모드>.json` 사용
- [x] `--post` 가 없다. Slack 발송이 실제로 일어나지 않는다. → 저장소 변수 `RADAR_POST=true` 일 때만 `--post` (기본 꺼짐)
- [x] **`seen.json` 보관 위치 결정 필요.** GitHub Actions 러너는 실행마다 새로 만들어지고, CLAUDE.md는 DB 도입을 금지한다. → **후보 1 `actions/cache`** 로 결정 (DECISIONS.md, 확인 필요)
  - 후보 1: `actions/cache` 로 유지한다. 단, 캐시가 사라지면 그날 다이제스트에 모든 공지가 "신규" 로 다시 나온다.
  - 후보 2: 별도 브랜치에 커밋한다.
  - 후보 3: 사내 서버에서 cron으로 실행한다.
  - 각 방식이 실패했을 때의 동작(전부 재발송 / 누락)을 비교해서 고른다. 누락보다는 재발송이 낫다.
- [x] `--source live` 와 `--post` 는 2주 병행 운영(5단계)이 끝난 뒤에 켠다. → 기본값 synthetic·발송 안 함. 저장소 변수 `RADAR_SOURCE`·`RADAR_POST` 로 코드 수정 없이 전환
- [x] `--llm` 을 켜면 `ANTHROPIC_API_KEY` 를 저장소 secret으로 설정한다. 보내는 것은 공개 공지 텍스트뿐이다. → 시크릿이 있으면 자동으로 `--llm`

## 5단계 — 병행 운영과 전환 판단

> 도구 준비 완료 (브랜치 `claude/shadow-review`). **실행은 사람이 한다** — 0단계(약관·URL 확인)가 끝나야 시작할 수 있다.
> 절차는 README 의 "병행 운영과 전환 판단" 절, 점검은 `python -m radar.shadow`.
> 아래 체크박스는 실제로 병행 운영을 하면서 RA 팀이 채운다.

- [ ] 2주 동안 실제 피드로 다이제스트를 만들되, Slack에는 보내지 않고 RA 담당자 1~2명만 본다.
  - 준비됨: 저장소 변수 `RADAR_SOURCE=live`, `RADAR_POST` 비움 → 다이제스트가 실행 요약·artifact 에만 남는다
- [ ] 같은 기간에 RA 팀이 평소 방식(직접 사이트 확인)으로 찾은 중요 공지 목록과 비교한다.
  - **놓친 공지**(팀은 찾았는데 다이제스트에는 없거나 낮음)를 기관·유형별로 센다. 전환 판단의 핵심 지표다.
  - **헛된 높음**(높음인데 팀이 볼 필요 없다고 판단)을 센다.
  - 5분 안에 읽을 수 있는 분량이었는지 확인한다.
  - 준비됨: 다이제스트마다 `items_<날짜>.json` 이 함께 남고, `radar.shadow` 가 RA 목록(`eval/manual.csv`)·판정(`eval/review.csv`)과 대조해 위 세 가지를 센다. "5분 분량" 은 하루 높음+보통 건수로 대신 보여 주며, 실제로 읽을 만했는지는 RA 담당자가 판단한다
- [ ] 전환 기준을 RA 팀과 미리 합의한다. 예: "높음으로 와야 할 공지를 놓친 건수 0건".
  - 준비됨: `watchlist.toml [cutover]` 에 기본값(놓친 높음 0, 놓친 전체 ≤ 2, 헛된 높음 ≤ 30%, 하루 ≤ 15건). 합의 후 RA 팀이 값을 고친다 (확인 필요 D7)
- [ ] 전환 후에도 한 달 동안은 주 1회 놓친 공지를 점검한다.
  - 준비됨: 같은 도구를 지난 1주치 artifact 로 돌린다 (README 절차 7번)

---

## 결정이 필요한 항목 요약

| # | 질문 | 결정할 사람 |
|---|---|---|
| D1 | 기관별 피드 사용 가능 여부와 이용 약관 (0단계 표) | 운영 담당 + 법무 |
| D2 | ~~피드 목록 위치~~ → `config/sources.toml` 로 결정 (DECISIONS.md) | 개발 |
| D3 | PMDA 일본어 원문 대 영문판 → 둘 다 분류 가능, 기본 영문 (DECISIONS.md, 확인 필요) | RA |
| D4 | 날짜 기준 시간대 (KST 대 현지) | RA |
| D5 | ~~낮음 항목 표시 상한~~ → 10건 + "외 N건" (DECISIONS.md, 확인 필요) | RA |
| D6 | ~~`seen.json` 보관 방식~~ → `actions/cache` 로 결정 (DECISIONS.md) | 개발 |
| D7 | 병행 운영 후 전환 기준 → 기본값만 `watchlist.toml [cutover]` 에 (DECISIONS.md, 확인 필요) | RA 팀장 |
