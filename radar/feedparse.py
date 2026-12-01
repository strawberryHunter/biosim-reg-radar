"""피드 바이트를 Announcement 목록으로 바꾼다. 네트워크 접근은 하지 않는다.

RSS 2.0, RSS 1.0(RDF), Atom 을 같은 방식으로 읽는다. 태그는 네임스페이스를 떼고
로컬 이름으로 비교하므로 dc:date 같은 확장 요소도 함께 처리된다.
날짜는 모두 KST 기준 YYYY-MM-DD 로 정규화한다 (DECISIONS.md 참고).
"""
from __future__ import annotations

import codecs
import hashlib
import html
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from .models import Announcement

# 독자가 KST 아침에 읽으므로 날짜 경계를 KST 로 맞춘다. 한국은 일광절약시간이 없어 고정 오프셋으로 충분하다.
KST = timezone(timedelta(hours=9), "KST")
SUMMARY_MAX_CHARS = 500
SECTION_MAX_CHARS = 80
NO_TITLE = "(제목 없음)"

# expat 이 직접 읽을 수 있는 인코딩. 이 밖의 인코딩(EUC-KR 등)은 파이썬 코덱으로 먼저 디코드한다.
_EXPAT_NATIVE = {"utf-8", "utf-16", "iso8859-1", "ascii"}
_SUPERSETS = {"euc_kr": "cp949"}
_XML_DECL_RE = re.compile(rb"^\s*<\?xml[^>]*?encoding\s*=\s*[\"']([A-Za-z0-9._-]+)[\"'][^>]*\?>")
_TAG_RE = re.compile(r"<[^>]+>")
_NUMERIC_DATE_RE = re.compile(r"(\d{4})[-./](\d{1,2})[-./](\d{1,2})")


# ---------- 인코딩 ----------

def _declared_encoding(data: bytes) -> str | None:
    m = _XML_DECL_RE.match(data)
    return m.group(1).decode("ascii") if m else None


def to_utf8(data: bytes, charset_hint: str | None = None) -> bytes:
    """XML 선언 → HTTP charset 힌트 → UTF-8 순서로 인코딩을 정하고, 필요하면 UTF-8 로 바꿔 돌려준다.

    모르는 인코딩이면 LookupError, 디코드가 안 되면 UnicodeDecodeError 를 그대로 올린다.
    """
    if data.startswith(codecs.BOM_UTF8) or data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data
    declared = _declared_encoding(data)
    name = declared or charset_hint or "utf-8"
    codec = codecs.lookup(name).name
    # EUC-KR 로 선언한 국내 사이트가 실제로는 확장 완성형(CP949) 글자를 쓰는 일이 흔하다. 상위 집합으로 읽는다.
    codec = _SUPERSETS.get(codec, codec)
    if codec in _EXPAT_NATIVE and declared:
        return data
    text = data.decode(codec)
    if declared:
        text = re.sub(r"encoding\s*=\s*[\"'][^\"']+[\"']", 'encoding="utf-8"', text, count=1)
    return text.encode("utf-8")


# ---------- 텍스트 ----------

def clip_text(text: str, limit: int = SUMMARY_MAX_CHARS) -> str:
    """limit 자를 넘는 글은 마지막 낱말 경계에서 자르고 "…" 를 붙인다 (낱말 가운데에서 끊지 않는다). 결과는 limit 자를 넘지 않는다.

    뒤쪽 절반에 공백이 없는 글(일본어 등)은 limit 자에 맞춰 자른다."""
    if len(text) <= limit:
        return text
    cut = text[:limit - 1]
    if text[limit - 1] != " " and " " in cut[limit // 2:]:   # 낱말 가운데에서 끊겼으면 그 낱말을 뺀다
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:") + "…"


def clean_text(raw: str | None) -> str:
    """HTML 태그·엔티티를 걷어내고 공백을 한 칸으로 줄인다. 이중 이스케이프(&amp;amp;)까지 푼다."""
    text = html.unescape(raw or "")
    text = _TAG_RE.sub(" ", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


# ---------- 날짜 ----------

def _to_kst_date(dt: datetime) -> date:
    """시간대가 있으면 KST 로 바꾼 날짜, 없으면 적힌 날짜 그대로."""
    return dt.astimezone(KST).date() if dt.tzinfo else dt.date()


def _parse_datetime(raw: str) -> datetime | None:
    for parse in (parsedate_to_datetime, datetime.fromisoformat):
        try:
            return parse(raw)
        except (TypeError, ValueError, IndexError):
            continue
    return None


def normalize_date(raw: str | None) -> str | None:
    """RFC 822 / ISO 8601 / YYYY.MM.DD 류를 KST 기준 YYYY-MM-DD 로. 해석할 수 없으면 None."""
    raw = (raw or "").strip()
    if not raw:
        return None
    dt = _parse_datetime(raw)
    if dt is not None:
        return _to_kst_date(dt).isoformat()
    m = _NUMERIC_DATE_RE.search(raw)
    if m:
        try:
            return date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        except ValueError:
            return None
    return None


# ---------- XML 요소 ----------

def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(el: ET.Element, *names: str) -> ET.Element | None:
    """주어진 로컬 이름 순서대로 처음 있는 자식 요소."""
    for name in names:
        for c in el:
            if _local(c.tag) == name:
                return c
    return None


def _child_text(el: ET.Element, *names: str) -> str:
    c = _child(el, *names)
    return "".join(c.itertext()).strip() if c is not None else ""


def _entry_link(el: ET.Element) -> str:
    """Atom 은 rel=alternate(또는 rel 없음) 의 href, RSS 는 link 텍스트."""
    links = [c for c in el if _local(c.tag) == "link"]
    for c in links:
        if c.get("href") and c.get("rel", "alternate") == "alternate":
            return c.get("href", "").strip()
    for c in links:
        if c.get("href"):
            return c.get("href", "").strip()
    return "".join(links[0].itertext()).strip() if links else ""


# ---------- 항목 → Announcement ----------

def _fallback_id(agency: str, title: str, published: str) -> str:
    return hashlib.sha1(f"{agency}|{title}|{published}".encode()).hexdigest()[:16]


def _entry_date(el: ET.Element) -> str | None:
    return normalize_date(_child_text(el, "pubDate", "published", "date", "issued", "updated"))


def _to_announcement(el: ET.Element, agency: str, region: str, language: str, fetched_on: str) -> Announcement:
    title = clean_text(_child_text(el, "title")) or NO_TITLE
    link = _entry_link(el)
    published = _entry_date(el)
    summary = clip_text(clean_text(_child_text(el, "description", "summary", "content")))
    raw_id = _child_text(el, "guid", "id") or link or _fallback_id(agency, title, published or fetched_on)
    return Announcement(
        id=raw_id, agency=agency, region=region, published=published or fetched_on,
        title=title, summary=summary, url=link, language=language,
        date_estimated=published is None,
        section=clean_text(_child_text(el, "category", "creator"))[:SECTION_MAX_CHARS],
    )


def parse_feed(data: bytes, agency: str, region: str, language: str = "en",
               fetched_on: str | None = None, charset_hint: str | None = None) -> list[Announcement]:
    """피드 바이트를 파싱한다. 형식이 깨졌으면 ET.ParseError 를 그대로 올린다.

    fetched_on: 날짜를 읽지 못한 항목에 대신 쓸 수집일 (기본값: 오늘, KST).
    """
    fetched_on = fetched_on or datetime.now(KST).date().isoformat()
    root = ET.fromstring(to_utf8(data, charset_hint))
    entries = [el for el in root.iter() if _local(el.tag) in ("item", "entry")]
    return [_to_announcement(el, agency, region, language, fetched_on) for el in entries]
