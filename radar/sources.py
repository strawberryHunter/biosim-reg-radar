"""Feed sources.

FixtureSource reads the synthetic JSON files in data/synthetic/feeds.
RSSSource shows how a real feed would plug in (parsing lives in feedparse.py); it is not used by the demo
and each agency's terms of use should be checked before enabling it.
"""
from __future__ import annotations

import json
import urllib.request
from pathlib import Path
from typing import Iterable, Protocol

from .feedparse import parse_feed
from .models import Announcement


class Source(Protocol):
    def fetch(self) -> Iterable[Announcement]: ...


class FixtureSource:
    def __init__(self, folder: str | Path):
        self.folder = Path(folder)

    def fetch(self) -> list[Announcement]:
        out: list[Announcement] = []
        for f in sorted(self.folder.glob("*.json")):
            data = json.loads(f.read_text(encoding="utf-8"))
            out.extend(Announcement.from_dict(item) for item in data["items"])
        return out


class RSSSource:
    """RSS 2.0 / RSS 1.0 / Atom 피드 수집 (표준 라이브러리만). 파싱은 feedparse 가 맡는다.

    데모와 테스트의 기본 경로에서는 쓰지 않는다. 테스트는 file:// URL 로만 돌린다.
    """

    def __init__(self, agency: str, region: str, url: str, language: str = "en", timeout: float = 20):
        self.agency, self.region, self.url, self.language = agency, region, url, language
        self.timeout = timeout

    def _download(self) -> tuple[bytes, str | None]:
        """본문 바이트와 Content-Type 헤더의 charset(있으면)을 돌려준다."""
        with urllib.request.urlopen(self.url, timeout=self.timeout) as r:  # noqa: S310
            return r.read(), r.headers.get_content_charset()

    def fetch(self, fetched_on: str | None = None) -> list[Announcement]:
        data, charset = self._download()
        return parse_feed(data, self.agency, self.region, self.language,
                          fetched_on=fetched_on, charset_hint=charset)
