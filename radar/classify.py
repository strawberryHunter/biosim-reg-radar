"""Rule-based tagging and scoring.

Rules are kept deliberately simple and readable so RA staff can audit
why an item was ranked the way it was. An LLM summary step can be added
on top (see radar/summarize.py), but ranking never depends on it.
"""
from __future__ import annotations

import re
import tomllib
from pathlib import Path

from .models import Announcement

# Ordered: first match wins. Korean and English patterns side by side.
# Draft documents go first: the action ("comment before the deadline") is the
# same whatever the subject, e.g. a draft paper on switching studies.
TOPIC_RULES: list[tuple[str, str]] = [
    ("guidance_draft", r"draft (guidance|reflection|guideline)|comments open|consultation on .*guid|개정안|의견조회"),
    ("interchangeability", r"interchangeab|switching stud|상호교체"),
    ("safety", r"safety|recall|labell?ing|허가사항 변경|안전성|회수"),
    ("guidance_final", r"final guidance|revised guideline|guideline.*(final|revised)|최종 개정|가이드라인 .*공고"),
    ("approval", r"authori[sz]ation granted|approved|approval|품목허가|허가 승인"),
    ("inspection", r"inspection|warning letter|gmp|실태조사"),
    ("pricing", r"reimburse|pricing|price|listing|약가"),
    ("consultation", r"consultation|의견 수렴"),
]
BIOSIMILAR_RE = re.compile(r"biosimilar|바이오시밀러|동등생물의약품", re.I)


def load_watchlist(path: str | Path) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


def detect_topic(text: str) -> str:
    for topic, pat in TOPIC_RULES:
        if re.search(pat, text, re.I):
            return topic
    return "other"


def detect_molecules(text: str, portfolio: list[str]) -> list[str]:
    low = text.lower()
    return [m for m in portfolio if m.lower() in low]


def classify(a: Announcement, wl: dict) -> Announcement:
    text = f"{a.title} {a.summary}"
    a.topic = detect_topic(a.title) if detect_topic(a.title) != "other" else detect_topic(text)
    a.molecules = detect_molecules(a.title, wl["molecules"]["portfolio"])
    a.biosimilar = bool(BIOSIMILAR_RE.search(text))

    t_weight, owner, action = wl["topics"].get(a.topic, wl["topics"]["other"])
    r_weight = wl["regions"]["weights"].get(a.region, 1)
    score = t_weight + r_weight
    if a.molecules:
        score += 3
    if a.biosimilar:
        score += 2
    a.score = score
    th = wl["thresholds"]
    a.priority = "high" if score >= th["high"] else "medium" if score >= th["medium"] else "low"
    a.owner, a.action = owner, action
    return a
