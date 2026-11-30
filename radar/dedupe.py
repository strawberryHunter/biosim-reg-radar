"""재게시 공지와 지난 실행에서 이미 보낸 공지를 걸러낸다.

공지마다 키를 두 개 만든다.
- id 키: 기관 + 원본 id (RSS guid / Atom id / link). 피드에 며칠씩 남아 있는 같은 공지를 잡는다.
- 제목 키: 기관 + 정규화한 제목 + 게시일. id 가 다른 재게시(같은 날 같은 제목)를 잡는다.
둘 중 하나라도 이미 본 것이면 중복이다. 제목 키에 게시일이 들어가므로
다른 날 같은 제목으로 올라온 새 공지(정기 보고서, 정형화된 회수 공지)는 빠지지 않는다.

seen.json 형식: {"키": "처음 본 날짜(YYYY-MM-DD)"}. 보존기간이 지난 키는 commit 때 지운다.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, timedelta
from pathlib import Path

from .models import Announcement


def _digest(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()[:16]


def id_key(a: Announcement) -> str:
    return "id:" + _digest(f"{a.agency}|{a.id}")


def normalize_title(title: str) -> str:
    """대소문자·문장부호·공백 차이를 없앤 제목. 중복 판정과 병행 운영 대조에 같이 쓴다."""
    return re.sub(r"\W+", " ", title.lower()).strip()


def title_key(a: Announcement) -> str:
    return "title:" + _digest(f"{a.agency}|{normalize_title(a.title)}|{a.published}")


def keys(a: Announcement) -> tuple[str, str]:
    return id_key(a), title_key(a)


def _load(path: Path | None, today: str) -> dict[str, str]:
    """seen.json 을 읽는다. 예전 형식(지문 문자열 목록)은 오늘 처음 본 것으로 옮긴다."""
    if path is None or not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
    except json.JSONDecodeError as e:
        raise ValueError(f"{path}: 보낸 공지 기록이 손상됐습니다 ({e.msg}). "
                         "파일을 지우고 다시 실행하면 기간 안의 공지를 처음부터 다시 보냅니다") from e
    if isinstance(data, list):
        return {k: today for k in data}
    if not isinstance(data, dict):
        raise ValueError(f"{path}: 보낸 공지 기록의 형식이 다릅니다 (JSON 객체여야 함)")
    return dict(data)


class SeenStore:
    """path 가 None 이면 실행 안에서만 기억한다 (실행 간 중복 제거 없음)."""

    def __init__(self, path: str | Path | None, retention_days: int = 90, today: str | None = None):
        self.path = Path(path) if path is not None else None
        self.retention_days = retention_days
        self.today = today or date.today().isoformat()
        self.seen: dict[str, str] = _load(self.path, self.today)
        self._pending: set[str] = set()

    def filter_new(self, items: list[Announcement]) -> list[Announcement]:
        out, batch = [], set()
        for a in items:
            ks = keys(a)
            if any(k in self.seen or k in batch for k in ks):
                continue
            batch.update(ks)
            out.append(a)
        self._pending = batch
        return out

    def _prune(self) -> None:
        cutoff = (date.fromisoformat(self.today) - timedelta(days=self.retention_days)).isoformat()
        self.seen = {k: d for k, d in self.seen.items() if d >= cutoff}

    def commit(self) -> None:
        for k in self._pending:
            self.seen.setdefault(k, self.today)
        self._prune()
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(dict(sorted(self.seen.items())), indent=0))
