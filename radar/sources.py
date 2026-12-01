"""Feed sources.

FixtureSource reads the synthetic JSON files in data/synthetic/feeds.
RSSSource shows how a real feed would plug in (parsing lives in feedparse.py); it is not used by the demo
and each agency's terms of use should be checked before enabling it.
"""
from __future__ import annotations

import json
import re
import time
import tomllib
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable, Iterable, Protocol
from urllib.parse import urlsplit, urlunsplit

from .classify import TOPIC_IDS
from .feedparse import parse_feed
from .fetch import RetryPolicy, ValidatorCache, download
from .models import Announcement
from .ema import EmaJsonSource
from .fedreg import FederalRegisterSource
from .purplebook import PurpleBookSource

DEFAULT_USER_AGENT = "biosim-reg-radar/0.1"
SOURCE_KEYS = ("agency", "region", "language", "url", "enabled")
SOURCE_TYPES = ("rss", "purplebook", "ema_medicines", "ema_dhpc", "ema_shortages", "federalregister")  # type 을 생략하면 rss
# file 은 테스트(로컬 fixture)용. 운영 설정에는 http(s) 만 쓴다.
ALLOWED_SCHEMES = {"http", "https", "file"}
# 기관 하나의 실패로 간주해 기록하고 다음 기관으로 넘어가는 예외. 그 밖의 예외(코드 버그)는 그대로 올린다.
FETCH_ERRORS = (urllib.error.URLError, TimeoutError, OSError, ET.ParseError, UnicodeDecodeError, LookupError, ValueError)


class Source(Protocol):
    def fetch(self) -> Iterable[Announcement]: ...


class FixtureSource:
    def __init__(self, folder: str | Path):
        self.folder = Path(folder)

    def fetch(self) -> list[Announcement]:
        out: list[Announcement] = []
        for f in self.files():
            out.extend(read_fixture(f))
        return out

    def files(self) -> list[Path]:
        """폴더가 없거나 비어 있으면 조용히 0건이 되지 않게 멈춘다."""
        if not self.folder.is_dir():
            raise ValueError(f"피드 폴더가 없습니다: {self.folder}")
        found = sorted(self.folder.glob("*.json"))
        if not found:
            raise ValueError(f"피드 폴더에 .json 파일이 없습니다: {self.folder}")
        return found


def read_fixture(path: Path) -> list[Announcement]:
    """합성 피드 파일 하나. 형식이 틀리면 어느 파일의 어디인지 알려 준다."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ValueError(f"{path}: JSON 형식 오류 ({e.lineno}행 {e.colno}열) — {e.msg}") from e
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise ValueError(f"{path}: \"items\" 목록이 없습니다")
    try:
        items = [Announcement.from_dict(item) for item in data["items"]]
    except TypeError as e:
        raise ValueError(f"{path}: 공지에 필수 항목이 빠졌습니다 ({e})") from e
    bad = [a.id for a in items if not is_iso_date(a.published)]
    if bad:
        raise ValueError(f"{path}: 게시일(published)이 YYYY-MM-DD 형식이 아닙니다 (id {', '.join(bad[:3])})")
    return items


def is_iso_date(text: object) -> bool:
    """YYYY-MM-DD 형식의 실제 날짜인지. 기간 거르기가 문자열 비교라 형식이 틀리면 조용히 틀린 결과가 된다."""
    if not (isinstance(text, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", text)):
        return False
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


class RSSSource:
    """RSS 2.0 / RSS 1.0 / Atom 피드 수집 (표준 라이브러리만). 파싱은 feedparse 가 맡는다.

    데모와 테스트의 기본 경로에서는 쓰지 않는다. 테스트는 file:// URL 로만 돌린다.
    """

    kind = "rss"

    def __init__(self, agency: str, region: str, url: str, language: str = "en",
                 timeout: float = 20, user_agent: str = DEFAULT_USER_AGENT,
                 policy: RetryPolicy | None = None, cache: ValidatorCache | None = None,
                 sleep: Callable[[float], None] = time.sleep, opener: Callable = urllib.request.urlopen):
        self.agency, self.region, self.url, self.language = agency, region, url, language
        self.timeout, self.user_agent = timeout, user_agent
        self.policy, self.cache = policy or RetryPolicy(), cache or ValidatorCache(None)
        self.sleep, self.opener = sleep, opener
        self.last_status = ""  # 마지막 fetch 결과: "ok" | "not_modified"

    def request(self) -> urllib.request.Request:
        return urllib.request.Request(self.url, headers={"User-Agent": self.user_agent})

    def fetch(self, fetched_on: str | None = None) -> list[Announcement]:
        """피드를 받아 파싱한다. 지난번 이후 바뀐 것이 없으면(304) 빈 목록, last_status="not_modified"."""
        resp = download(self.url, timeout=self.timeout, user_agent=self.user_agent,
                        validators=self.cache.get(self.url), policy=self.policy,
                        sleep=self.sleep, opener=self.opener)
        self.last_status = resp.status
        if resp.status == "not_modified":
            return []
        items = parse_feed(resp.body, self.agency, self.region, self.language,
                           fetched_on=fetched_on, charset_hint=resp.charset)
        self.cache.remember(self.url, resp)  # 파싱까지 성공했을 때만 기억한다
        return items


# ---------- 실제 피드 설정 (config/sources.toml) ----------

@dataclass
class LiveSettings:
    timeout_seconds: float = 20
    delay_seconds: float = 2
    user_agent: str = DEFAULT_USER_AGENT
    stale_after_runs: int = 3
    retries: int = 2
    backoff_seconds: float = 5
    retry_after_max_seconds: float = 60
    volume_change_factor: float = 5
    volume_min_history: int = 5
    data_lookback_days: int = 14

    def policy(self) -> RetryPolicy:
        return RetryPolicy(self.retries, self.backoff_seconds, self.retry_after_max_seconds)


def _check_source(i: int, s: dict) -> None:
    """설정 한 줄을 검사한다. 잘못되면 몇 번째 [[sources]] 인지 알려 주는 ValueError."""
    missing = [k for k in SOURCE_KEYS if k not in s]
    if missing:
        raise ValueError(f"sources.toml [[sources]] #{i + 1}: missing {missing}")
    if s.get("type", "rss") not in SOURCE_TYPES:
        raise ValueError(f"sources.toml [[sources]] #{i + 1}: type must be one of {SOURCE_TYPES}")
    if s.get("enabled") and urlsplit(s["url"]).scheme not in ALLOWED_SCHEMES:
        raise ValueError(f"sources.toml [[sources]] #{i + 1} ({s['agency']}): enabled but url is empty or not http(s)/file")
    if s.get("type") == "purplebook" and s.get("enabled") and not {"{year}", "{month}"} <= set(re.findall(r"\{\w+\}", s["url"])):
        raise ValueError(f"sources.toml [[sources]] #{i + 1}: purplebook url must contain {{year}} and {{month}}")
    if s.get("type") == "federalregister" and s.get("enabled") and "conditions" not in s["url"]:
        raise ValueError(f"sources.toml [[sources]] #{i + 1}: federalregister url 에 기관 조건이 필요합니다 "
                         "(예: …/documents.json?conditions[agencies][]=food-and-drug-administration)")
    if "default_topic" in s and s["default_topic"] not in TOPIC_IDS:
        raise ValueError(f"sources.toml [[sources]] #{i + 1} ({s['agency']}): default_topic {s['default_topic']!r} 는 없는 유형입니다. "
                         f"쓸 수 있는 값: {', '.join(TOPIC_IDS)}")
    for pat in s.get("skip_title_patterns", []):
        try:
            re.compile(pat)
        except re.error as e:
            raise ValueError(f"sources.toml [[sources]] #{i + 1}: bad skip_title_patterns {pat!r}: {e}") from e


def load_sources(path: str | Path, cache: ValidatorCache | None = None) -> tuple[LiveSettings, list[RSSSource]]:
    """sources.toml 을 읽어 설정과 **켜진** 피드만 돌려준다. cache 는 조건부 요청용 ETag 저장소."""
    with open(path, "rb") as f:
        try:
            cfg = tomllib.load(f)
        except tomllib.TOMLDecodeError as e:
            raise ValueError(f"{path}: 형식 오류 — {e}. 따옴표·대괄호·'=' 뒤 값을 확인하세요") from e
    settings = _settings(path, cfg.get("settings", {}))
    entries = cfg.get("sources", [])
    for i, s in enumerate(entries):
        _check_source(i, s)
    return settings, [_build(s, settings, cache) for s in entries if s["enabled"]]


def _settings(path: str | Path, raw: dict) -> LiveSettings:
    """[settings] 의 모르는 키는 오타일 가능성이 높아 이름을 들어 알려 준다."""
    known = set(LiveSettings.__dataclass_fields__)
    unknown = sorted(set(raw) - known)
    if unknown:
        raise ValueError(f"{path}: [settings] 에 모르는 항목 {unknown}. 쓸 수 있는 항목: {sorted(known)}")
    return LiveSettings(**raw)


def _build(s: dict, settings: LiveSettings, cache: ValidatorCache | None):
    src = _build_source(s, settings, cache)
    src.skip_patterns = [re.compile(p, re.I) for p in s.get("skip_title_patterns", [])]
    src.default_topic = s.get("default_topic", getattr(src, "default_topic", ""))   # 설정이 없으면 출처 종류의 기본값
    return src


def _build_source(s: dict, settings: LiveSettings, cache: ValidatorCache | None):
    common = dict(timeout=settings.timeout_seconds, user_agent=settings.user_agent, policy=settings.policy(), cache=cache)
    if s.get("type") == "purplebook":
        return PurpleBookSource(s["url"], **common)
    if s.get("type", "").startswith("ema_"):
        return EmaJsonSource(s["url"], lookback_days=settings.data_lookback_days, kind=s["type"], **common)
    if s.get("type") == "federalregister":
        return FederalRegisterSource(s["agency"], s["region"], s["url"], lookback_days=settings.data_lookback_days, **common)
    return RSSSource(s["agency"], s["region"], s["url"], s["language"], **common)


# ---------- 수집 (기관 단위 실패 격리) ----------

@dataclass
class Collected:
    items: list[Announcement] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)      # 기관별 피드 원본 건수 (성공한 피드만)
    failures: dict[str, str] = field(default_factory=dict)    # 기관별 실패 사유
    unchanged: set[str] = field(default_factory=set)          # 지난번 이후 바뀐 것이 없는(304) 기관
    skipped: dict[str, int] = field(default_factory=dict)     # 기관별 skip_title_patterns 로 뺀 건수
    feeds: list[dict] = field(default_factory=list)           # 피드별 결과 (운영자가 "무엇을 어떻게 읽었나" 볼 수 있게)

    @property
    def all_failed(self) -> bool:
        return not self.counts and not self.unchanged and bool(self.failures)


def _reason(e: Exception) -> str:
    """다이제스트에 적을 짧은 실패 사유. 사실만 적는다."""
    if isinstance(e, TimeoutError) or "timed out" in str(e):
        return "timeout"
    if isinstance(e, urllib.error.HTTPError):
        return f"HTTP {e.code}"
    return f"{type(e).__name__}: {e}"[:120]


def collect(sources: list[RSSSource], delay_seconds: float, fetched_on: str,
            sleep: Callable[[float], None] = time.sleep) -> Collected:
    """피드를 차례로 읽는다. 한 피드가 실패해도 나머지는 계속 읽고, 실패 사유를 기록한다."""
    out = Collected()
    for i, src in enumerate(sources):
        if i:
            sleep(delay_seconds)
        try:
            got = src.fetch(fetched_on=fetched_on)
        except FETCH_ERRORS as e:
            prev = out.failures.get(src.agency)
            out.failures[src.agency] = f"{prev}; {_reason(e)}" if prev else _reason(e)
            out.feeds.append(_feed_row(src, "failed", error=_reason(e)))
            continue
        if src.last_status == "not_modified":
            # 304 는 "0건" 이 아니라 "그대로" 다. 연속 0건 감지·건수 급변 계산에 넣지 않는다.
            out.unchanged.add(src.agency)
            out.feeds.append(_feed_row(src, "unchanged"))
            continue
        out.counts[src.agency] = out.counts.get(src.agency, 0) + len(got)  # 원본 건수 (고장 감지용)
        for a in got:
            a.url = public_link(a.url, src.url)
            a.default_topic = a.default_topic or getattr(src, "default_topic", "")   # 출처가 문서마다 준 값이 먼저
        kept = skip_titles(got, getattr(src, "skip_patterns", []))
        if len(kept) < len(got):
            out.skipped[src.agency] = out.skipped.get(src.agency, 0) + len(got) - len(kept)
        out.feeds.append(_feed_row(src, "ok", items=len(got), skipped=len(got) - len(kept)))
        out.items.extend(kept)
    return out


def _feed_row(src, status: str, items: int = 0, skipped: int = 0, error: str = "") -> dict:
    """피드 한 개의 수집 결과. status: ok | unchanged(304) | failed."""
    return {"agency": src.agency, "kind": src.kind, "url": src.url,
            "status": status, "items": items, "skipped": skipped, "error": error}


def public_link(link: str, feed_url: str) -> str:
    """피드가 밖에서 열리지 않는 내부 주소(점 없는 호스트, 예: http://rsams-drupal-nginx/…)를 줄 때 피드 주소의 사이트로 바꾼다.
    정상 주소이거나, 피드가 http(s) 가 아니라 사이트를 알 수 없으면 그대로 둔다."""
    p, f = urlsplit(link), urlsplit(feed_url)
    if p.scheme not in ("http", "https") or "." in (p.hostname or "") or f.scheme not in ("http", "https") or not f.hostname:
        return link
    return urlunsplit((f.scheme, f.netloc, p.path, p.query, p.fragment))


def skip_titles(items: list[Announcement], patterns: list[re.Pattern]) -> list[Announcement]:
    """sources.toml 의 skip_title_patterns 에 맞는 제목을 뺀다. 뺀 건수는 다이제스트 "수집 상태" 에 표시된다."""
    return [a for a in items if not any(p.search(a.title) for p in patterns)]
