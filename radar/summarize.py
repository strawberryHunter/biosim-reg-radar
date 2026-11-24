"""Optional one-line Korean summary per item using an LLM.

Off by default. When ANTHROPIC_API_KEY is not set, the original title is
kept, so the pipeline runs fully offline. Only public announcement text is
sent; never pass internal documents through this function.
"""
from __future__ import annotations

import json
import os
import urllib.request

from .models import Announcement

PROMPT = (
    "다음은 의약품 규제기관 공지입니다. 바이오시밀러 RA 담당자가 읽을 한 줄 한국어 요약을 "
    "40자 이내로 쓰세요. 공지에 없는 내용은 추가하지 마세요.\n\n제목: {title}\n본문: {summary}"
)


def summarize(items: list[Announcement], model: str = "claude-haiku-4-5") -> dict[str, str]:
    key = os.getenv("ANTHROPIC_API_KEY")
    if not key:
        return {}
    out = {}
    for a in items:
        body = json.dumps({
            "model": model,
            "max_tokens": 120,
            "messages": [{"role": "user", "content": PROMPT.format(title=a.title, summary=a.summary)}],
        }).encode()
        req = urllib.request.Request(
            "https://api.anthropic.com/v1/messages",
            data=body,
            headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310
                out[a.id] = json.loads(r.read())["content"][0]["text"].strip()
        except Exception:  # keep the run alive; fall back to title
            continue
    return out
