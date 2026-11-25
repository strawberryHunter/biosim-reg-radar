from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Announcement:
    id: str
    agency: str
    region: str
    published: str
    title: str
    summary: str
    url: str
    language: str = "en"
    synthetic: bool = False
    # 원본에서 날짜를 읽지 못해 수집일로 대신 채웠으면 True
    date_estimated: bool = False

    # filled by the classifier
    topic: str = "other"
    molecules: list[str] = field(default_factory=list)
    biosimilar: bool = False
    score: int = 0
    priority: str = "low"
    owner: str = ""
    action: str = ""

    @classmethod
    def from_dict(cls, d: dict) -> "Announcement":
        keys = {"id", "agency", "region", "published", "title", "summary", "url", "language", "synthetic"}
        return cls(**{k: v for k, v in d.items() if k in keys})
