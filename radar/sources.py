"""Feed sources.

FixtureSource reads the synthetic JSON files in data/synthetic/feeds.
RSSSource shows how a real feed would plug in; it is not used by the demo
and each agency's terms of use should be checked before enabling it.
"""
from __future__ import annotations

import json
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Iterable, Protocol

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
    """Minimal RSS 2.0 reader (stdlib only)."""

    def __init__(self, agency: str, region: str, url: str, language: str = "en"):
        self.agency, self.region, self.url, self.language = agency, region, url, language

    def fetch(self) -> list[Announcement]:
        with urllib.request.urlopen(self.url, timeout=20) as r:  # noqa: S310
            root = ET.fromstring(r.read())
        items = []
        for i, it in enumerate(root.iter("item")):
            link = (it.findtext("link") or "").strip()
            items.append(
                Announcement(
                    id=link or f"{self.agency}-{i}",
                    agency=self.agency,
                    region=self.region,
                    published=(it.findtext("pubDate") or "")[:16],
                    title=(it.findtext("title") or "").strip(),
                    summary=(it.findtext("description") or "").strip()[:500],
                    url=link,
                    language=self.language,
                )
            )
        return items
