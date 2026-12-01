"""미국 연방관보(Federal Register) API 수집.

한 기관이 관보에 낸 문서(고시 · 규칙안 · 규칙)를 받는다. RSS 와 달리 의견 마감일(comments_close_on)과
시행일(effective_on)이 칸으로 온다. 한 번 수집에 두 번 묻는다:

  1) 최근 며칠 사이 게시된 문서
  2) 지금 의견을 받고 있는 문서 (게시일이 오래됐어도 마감 전이면 놓치지 않게)

받은 날짜는 요약 끝에 정해진 문장("Comments close on 2026-12-30.")으로 적는다. 날짜 찾기 규칙
(radar/classify.py extract_dates)이 그 문장을 읽으므로, 규칙을 고친 뒤 다시 계산해도 같은 값이 나온다.

의견 마감일 칸이 게시일보다 이르면 그 문서의 마감일이 아니다. 의견 기간 연장 · 재개 고시에서 API 가 연장 전 고시의
게시일을 줄 때가 있다(2024-01 ~ 2026-11 FDA 연장 · 재개 고시 40건 중 5건). 그때는 DATES 문장(dates 칸)에서 다시 읽는다.

federalregister.gov 의 웹 페이지(HTML)는 읽지 않는다. 사이트가 자동 접근을 API 로만 받는다
(2026-11-30 응답: "programmatic access to these sites is limited to access to our extensive developer APIs").
"""
from __future__ import annotations

import json
import re
import time
import urllib.request
from datetime import date, timedelta
from typing import Callable

from .classify import extract_dates
from .feedparse import SECTION_MAX_CHARS, clip_text
from .fetch import RetryPolicy, ValidatorCache, download
from .models import Announcement

FIELDS = ("document_number", "title", "type", "abstract", "html_url", "publication_date",
          "comments_close_on", "effective_on", "dates")
PER_PAGE = 100
MAX_PAGES = 5              # 한 물음에 500건. 넘으면 조용히 자르지 않고 멈춘다
# 문서 종류가 유형을 말해 준다: 제목에서 유형을 못 정했을 때 쓴다 (radar/classify.py default_topic)
DEFAULT_TOPIC_BY_TYPE = {"Proposed Rule": "guidance_draft", "Rule": "guidance_final"}
ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def query_urls(base: str, run_date: str, lookback_days: int) -> list[str]:
    """기관 조건이 든 주소(base)에 날짜 조건 · 받을 칸을 붙인 두 주소: [최근 게시, 의견 받는 중]."""
    since = (date.fromisoformat(run_date) - timedelta(days=lookback_days)).isoformat()
    tail = f"&per_page={PER_PAGE}&order=newest" + "".join(f"&fields%5B%5D={f}" for f in FIELDS)
    joiner = "&" if "?" in base else "?"
    return [f"{base}{joiner}conditions%5Bpublication_date%5D%5Bgte%5D={since}{tail}",
            f"{base}{joiner}conditions%5Bcomment_date%5D%5Bgte%5D={run_date}{tail}"]


def dates_sentence(comments_close_on: str, effective_on: str) -> str:
    """API 의 날짜 칸 → 날짜 찾기 규칙이 읽는 문장. 없는 날짜는 적지 않는다."""
    parts = []
    if comments_close_on:
        parts.append(f"Comments close on {comments_close_on}.")
    if effective_on:
        parts.append(f"Effective on {effective_on}.")
    return " ".join(parts)


def comment_close(api_close: str, published: str, dates_text: str) -> str:
    """의견 마감일. API 칸이 게시일 이후면 그대로. 게시일보다 이르면 DATES 문장을 날짜 찾기 규칙으로 다시 읽고,
    거기서도 게시일 이후 날짜를 못 찾으면 "" (틀린 날짜를 싣지 않는다)."""
    if not api_close or api_close >= published:
        return api_close
    found = extract_dates(dates_text)[0]
    return found if found >= published else ""


def _date_field(row: dict, key: str) -> str:
    """날짜 칸: 없으면 "", 있으면 YYYY-MM-DD 여야 한다. 다른 모양이면 응답 형식이 바뀐 것이라 멈춘다."""
    v = row.get(key)
    if v in (None, ""):
        return ""
    if not (isinstance(v, str) and ISO_DATE.fullmatch(v)):
        raise ValueError(f"연방관보 응답 형식이 다릅니다: 문서 {row.get('document_number')} 의 {key} = {v!r} (YYYY-MM-DD 가 아님)")
    return v


def doc_to_announcement(row: dict, agency: str, region: str) -> Announcement:
    """문서 한 건 → 공지. 꼭 있어야 하는 칸이 없으면 어느 문서의 어느 칸인지 알리고 멈춘다."""
    missing = [k for k in ("document_number", "title", "html_url", "publication_date") if not row.get(k)]
    if missing:
        raise ValueError(f"연방관보 응답 형식이 다릅니다: 문서 {row.get('document_number') or '(번호 없음)'} 에 {missing} 없음")
    published, effective = _date_field(row, "publication_date"), _date_field(row, "effective_on")
    close = comment_close(_date_field(row, "comments_close_on"), published, " ".join(str(row.get("dates") or "").split()))
    kind = str(row.get("type") or "")
    abstract = clip_text(" ".join(str(row.get("abstract") or "").split()))
    return Announcement(
        id=f"FR-{row['document_number']}", agency=agency, region=region,
        published=published, title=" ".join(str(row["title"]).split()),
        summary=" ".join(p for p in (abstract, dates_sentence(close, effective)) if p),
        url=row["html_url"], language="en", section=kind[:SECTION_MAX_CHARS],
        default_topic=DEFAULT_TOPIC_BY_TYPE.get(kind, ""), comment_due=close, effective=effective,
    )


def parse_documents(data: bytes, agency: str, region: str) -> tuple[list[Announcement], str]:
    """API 응답 한 쪽 → (공지 목록, 다음 쪽 주소 또는 "")."""
    try:
        doc = json.loads(data)
    except json.JSONDecodeError as e:
        raise ValueError(f"연방관보 응답이 JSON 이 아닙니다 ({e.msg})") from e
    if not isinstance(doc, dict) or not isinstance(doc.get("results", []), list):
        raise ValueError("연방관보 응답 형식이 다릅니다: results 목록이 없음")
    items = [doc_to_announcement(r, agency, region) for r in doc.get("results", [])]
    return items, str(doc.get("next_page_url") or "")


class FederalRegisterSource:
    """sources.toml 의 type = "federalregister" 항목. url 은 기관 조건이 든 documents.json 주소."""

    kind = "federalregister"
    # 문서 종류가 유형을 주지 않는 문서(고시)는 제목에 유형 단어가 없으면 기타로 둔다 (sources.toml 의 default_topic 으로 바꿀 수 있다).
    # 관보 초록은 "safety" · "approved" 같은 단어를 늘 담아서 초록으로는 유형을 정하지 않는다
    # (2026-08-20 ~ 11-30 FDA 문서 중 범위 안 74건: 초록 단어로 유형이 정해진 11건 가운데 맞는 것이 없었다)
    default_topic = "other"

    def __init__(self, agency: str, region: str, url: str, lookback_days: int = 14, timeout: float = 20,
                 user_agent: str = "biosim-reg-radar/0.1", policy: RetryPolicy | None = None,
                 cache: ValidatorCache | None = None, sleep: Callable[[float], None] = time.sleep,
                 opener: Callable = urllib.request.urlopen):
        self.agency, self.region, self.url, self.lookback_days = agency, region, url, lookback_days
        self.timeout, self.user_agent = timeout, user_agent
        self.policy, self.cache = policy or RetryPolicy(), cache or ValidatorCache(None)
        self.sleep, self.opener = sleep, opener
        self.last_status = ""

    def _pages(self, url: str) -> list[Announcement]:
        """한 물음의 모든 쪽. MAX_PAGES 를 넘으면 잘라서 돌려주지 않고 멈춘다."""
        out: list[Announcement] = []
        for _ in range(MAX_PAGES):
            resp = download(url, timeout=self.timeout, user_agent=self.user_agent, policy=self.policy,
                            sleep=self.sleep, opener=self.opener)
            items, url = parse_documents(resp.body, self.agency, self.region)
            out.extend(items)
            if not url:
                return out
        raise ValueError(f"연방관보: 한 물음의 결과가 {MAX_PAGES * PER_PAGE}건을 넘습니다. 기관 조건을 좁히세요")

    def fetch(self, fetched_on: str | None = None) -> list[Announcement]:
        """최근 게시 + 의견 받는 중을 합친다. 같은 문서는 한 번만, 게시일이 새로운 순서."""
        fetched_on = fetched_on or date.today().isoformat()
        seen: dict[str, Announcement] = {}
        for url in query_urls(self.url, fetched_on, self.lookback_days):
            for a in self._pages(url):
                seen.setdefault(a.id, a)
        self.last_status = "ok"
        return sorted(seen.values(), key=lambda a: (a.published, a.id), reverse=True)
