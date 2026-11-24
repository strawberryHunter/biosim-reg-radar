"""Drop re-posts and items already sent in an earlier run."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from .models import Announcement


def fingerprint(a: Announcement) -> str:
    norm = re.sub(r"\W+", " ", a.title.lower()).strip()
    return hashlib.sha1(f"{a.agency}|{norm}".encode()).hexdigest()[:16]


class SeenStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.seen: set[str] = set()
        if self.path.exists():
            self.seen = set(json.loads(self.path.read_text()))

    def filter_new(self, items: list[Announcement]) -> list[Announcement]:
        out, batch = [], set()
        for a in items:
            fp = fingerprint(a)
            if fp in self.seen or fp in batch:
                continue
            batch.add(fp)
            out.append(a)
        self._pending = batch
        return out

    def commit(self) -> None:
        self.seen |= getattr(self, "_pending", set())
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(sorted(self.seen), indent=0))
