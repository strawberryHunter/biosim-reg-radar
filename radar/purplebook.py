"""FDA Purple Book 월간 데이터 파일 수집 (바이오시밀러·상호교체 지정 포함).

Purple Book 은 FDA 가 허가한 생물의약품 목록이다. 매달 CSV 하나를 내놓는데, 파일 맨 위에
"이번 달 바뀐 것" 구역이 있고(N 신규 허가 / R 목록 추가 / U 정보 갱신) 그 아래에 전체 목록이 있다.
이 모듈은 **위쪽 변경 구역만** 공지로 바꾼다. 전체 목록을 지난달과 비교할 필요가 없다.

파일 구조 (2026-10 파일 기준으로 확인):
    1행 "Purple Book Monthly Historical Data Changes Report - October 2026"
    2행 빈 줄 / 3행 범례 / 4행 머리글(28열, 첫 열 "N/R/U") / 변경 구역 / 빈 줄 / 머리글 반복 / 전체 목록
    UTF-8, CRLF, 날짜는 "June 28, 2024" 형식

열은 순서가 아니라 **머리글 이름**으로 찾는다. 필요한 열이 없으면 ValueError (조용히 틀리지 않게).
네트워크 접근은 PurpleBookSource.fetch 에서만 일어난다. parse_purplebook 은 바이트만 다룬다.
"""
from __future__ import annotations

import csv
import io
import re
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from typing import Callable

from .fetch import RetryPolicy, ValidatorCache, download
from .models import Announcement

CODE_COL = "N/R/U"
REQUIRED = ("Applicant", "BLA Number", "Proprietary Name", "Proper Name", "License Type", "Approval Date",
            "Inter. Approval Date", "Ref. Product Proper Name", "Ref. Product Proprietary Name", "Product Number")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")
REPORT_RE = re.compile(r"Report\s*-\s*(" + "|".join(MONTHS) + r")\s+(\d{4})", re.I)


# ---------- 값 정리 ----------

def parse_us_date(raw: str) -> str | None:
    """"June 28, 2024" → "2024-06-28". 비었거나 형식이 다르면 None."""
    raw = (raw or "").strip()
    try:
        return datetime.strptime(raw, "%B %d, %Y").date().isoformat() if raw else None
    except ValueError:
        return None


def report_month(rows: list[list[str]]) -> str | None:
    """1행의 "… Report - October 2026" → "2026-10"."""
    for row in rows[:3]:
        m = REPORT_RE.search(" ".join(row))
        if m:
            return f"{m.group(2)}-{MONTHS.index(m.group(1).capitalize()) + 1:02d}"
    return None


def _name(prop: str, proper: str) -> str:
    prop, proper = prop.strip(), proper.strip()
    if prop and prop.upper() != "N/A":
        return f"{prop} ({proper})" if proper else prop
    return proper or "(이름 없음)"


# ---------- 구역 찾기 ----------

def _decode(data: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))


def changes_section(rows: list[list[str]]) -> tuple[dict[str, int], list[list[str]]]:
    """첫 머리글의 열 위치와, 그 아래 빈 줄 전까지의 변경 행들."""
    starts = [i for i, r in enumerate(rows) if r and r[0].strip() == CODE_COL]
    if not starts:
        raise ValueError("Purple Book file: header row starting with 'N/R/U' not found")
    header = [h.strip() for h in rows[starts[0]]]
    missing = [c for c in REQUIRED if c not in header]
    if missing:
        raise ValueError(f"Purple Book file: missing columns {missing}")
    out = []
    for r in rows[starts[0] + 1:]:
        if not any(c.strip() for c in r) or (r and r[0].strip() == CODE_COL):
            break
        out.append(r)
    return {h: i for i, h in enumerate(header)}, out


# ---------- 행 → 공지 ----------

def recent_cutoff(month: str | None, fetched_on: str) -> str:
    """"최근 허가" 로 볼 가장 이른 날: 보고 월의 전달 1일 (보고 월을 모르면 수집일 62일 전)."""
    if month:
        y, m = int(month[:4]), int(month[5:7])
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
        return f"{y}-{m:02d}-01"
    return (date.fromisoformat(fetched_on) - timedelta(days=62)).isoformat()


def _event(code: str, lic: str, approved: str | None, inter: str | None, month: str | None, cutoff: str) -> str:
    """행이 뜻하는 사건.

    - 상호교체 지정: 지정일이 이번 보고 월에 속할 때만 (N·U 모두). 처음부터 상호교체로 허가된 신규 제품 포함
    - N 은 "신규 허가" 만이 아니라 **기존 제품의 새 제형·포장(presentation) 추가**에도 쓰인다
      (2026-10 실제 파일: 2024년 허가 제품의 프리필드 시린지가 N). 허가일이 최근(cutoff 이후)일 때만 허가로 본다
    """
    if lic.startswith("351(k) Interchangeable") and inter and month and inter.startswith(month):
        return "interchangeable"
    if code == "N":
        if not approved or approved < cutoff:
            return "presentation"
        return "biosimilar" if lic.startswith("351(k)") else "originator"
    return "added" if code == "R" else "updated"


def _title(event: str, name: str, ref: str, applicant: str, when: str | None) -> str:
    """사실만 담은 제목. 분류 규칙이 유형을 정하도록 사건에 맞는 단어를 쓰고, 갱신·추가 행에는 유형 단어를 넣지 않는다."""
    on = f" on {when}" if when else ""
    ref_part = f", reference {ref}" if ref else ""
    return {
        "biosimilar": f"FDA Purple Book: biosimilar approved{on} — {name}{ref_part}, {applicant}",
        "interchangeable": f"FDA Purple Book: interchangeable designation{on} — {name}{ref_part}, {applicant}",
        "originator": f"FDA Purple Book: new biologic approved{on} (351(a)) — {name}, {applicant}",
        "added": f"FDA Purple Book: product added to list — {name}, {applicant}",
        "presentation": f"FDA Purple Book: new presentation listed — {name}, {applicant}",
        "updated": f"FDA Purple Book: listing updated — {name}, {applicant}",
    }[event]


def _summary(bla: str, product: str, lic: str, center: str) -> str:
    """요약도 분류에 쓰이므로(제목이 other 일 때) 유형을 바꾸는 단어 없이 식별 정보만."""
    kind = "351(k) biosimilar" if lic.startswith("351(k)") else lic
    return f"BLA {bla}, product {product}, {kind}, {center}".strip(", ")


def row_to_announcement(r: list[str], col: dict[str, int], month: str | None, file_url: str,
                        fetched_on: str) -> Announcement:
    get = lambda name: r[col[name]].strip() if col.get(name) is not None and col[name] < len(r) else ""
    code, lic, bla, product = get(CODE_COL), get("License Type"), get("BLA Number"), get("Product Number")
    approved, inter = parse_us_date(get("Approval Date")), parse_us_date(get("Inter. Approval Date"))
    event = _event(code, lic, approved, inter, month, recent_cutoff(month, fetched_on))
    when = inter if event == "interchangeable" else approved if event in ("biosimilar", "originator") else None
    ref = _name(get("Ref. Product Proprietary Name"), get("Ref. Product Proper Name"))
    ref = "" if ref == "(이름 없음)" else ref
    title = _title(event, _name(get("Proprietary Name"), get("Proper Name")), ref, get("Applicant"), when)
    return Announcement(
        # 허가·지정은 제품(BLA) 단위 사건이라 제형마다 행이 여러 개여도 id 를 하나로 모은다 (중복 제거가 합친다).
        id=(f"purplebook:{bla}:{event}:{when}" if when else f"purplebook:{bla}:{product}:{code}:{month or fetched_on}"),
        agency="FDA", region="US",
        # 게시일은 우리가 이 월간 파일에서 처음 본 날로 둔다. 허가일은 제목에 있다.
        # (파일이 다음 달 초에 나오므로 허가일로 두면 --since 기간 밖으로 밀려 빠질 수 있다)
        published=fetched_on, date_estimated=True,
        title=title, summary=_summary(bla, product, lic, get("Center")),
        url=f"{file_url}?bla={bla}&product={product}", language="en",
    )


def parse_purplebook(data: bytes, file_url: str, fetched_on: str) -> list[Announcement]:
    """월간 CSV 바이트 → 변경 구역의 공지 목록 (N/R/U 코드가 있는 행만)."""
    rows = _decode(data)
    col, changes = changes_section(rows)
    month = report_month(rows)
    return [row_to_announcement(r, col, month, file_url, fetched_on)
            for r in changes if r[col[CODE_COL]].strip() in ("N", "R", "U")]


# ---------- 수집 ----------

MONTHS_BACK = 2   # 한 달 치 파일은 다음 달 중에 올라온다. 월초에는 지난달 파일도 아직 없어 두 달 전 파일이 가장 새 것이다


def candidate_urls(template: str, run_date: str) -> list[str]:
    """이번 달 → 지난달 → 두 달 전 순서로, 월 이름 대·소문자 두 가지(FDA 파일명이 섞여 있다)를 시도할 주소들."""
    d = date.fromisoformat(run_date)
    months = []
    for back in range(MONTHS_BACK + 1):
        n = d.year * 12 + (d.month - 1) - back
        months.append((n // 12, n % 12 + 1))
    out = []
    for y, m in months:
        for name in (MONTHS[m - 1], MONTHS[m - 1].lower()):
            url = template.format(year=y, month=name)
            if url not in out:
                out.append(url)
    return out


def is_not_found(e: urllib.error.URLError) -> bool:
    """아직 올라오지 않은 월 파일: HTTP 404, 또는 (테스트용 file://) 파일 없음."""
    if isinstance(e, urllib.error.HTTPError):
        return e.code == 404
    return isinstance(e.reason, FileNotFoundError)


class PurpleBookSource:
    """sources.toml 의 type = "purplebook" 항목. url 은 {year}·{month} 가 들어간 파일 주소 틀이다."""

    kind = "purplebook"

    def __init__(self, url_template: str, timeout: float = 20, user_agent: str = "biosim-reg-radar/0.1",
                 policy: RetryPolicy | None = None, cache: ValidatorCache | None = None,
                 sleep: Callable[[float], None] = time.sleep, opener: Callable = urllib.request.urlopen):
        self.agency, self.region, self.url = "FDA", "US", url_template
        self.timeout, self.user_agent = timeout, user_agent
        self.policy, self.cache = policy or RetryPolicy(), cache or ValidatorCache(None)
        self.sleep, self.opener = sleep, opener
        self.last_status = ""

    def _get(self, url: str):
        return download(url, timeout=self.timeout, user_agent=self.user_agent, validators=self.cache.get(url),
                        policy=self.policy, sleep=self.sleep, opener=self.opener)

    def fetch(self, fetched_on: str | None = None) -> list[Announcement]:
        """가장 최근 월 파일을 찾아 변경 구역을 읽는다. 후보가 모두 없으면(404) 마지막 오류를 올린다."""
        fetched_on = fetched_on or date.today().isoformat()
        last_404: urllib.error.URLError | None = None
        for url in candidate_urls(self.url, fetched_on):
            try:
                resp = self._get(url)
            except urllib.error.URLError as e:
                if not is_not_found(e):
                    raise
                last_404 = e
                continue
            self.last_status = resp.status
            if resp.status == "not_modified":
                return []
            items = parse_purplebook(resp.body, url, fetched_on)
            self.cache.remember(url, resp)
            return items
        raise last_404 or ValueError("Purple Book: no candidate URL")
