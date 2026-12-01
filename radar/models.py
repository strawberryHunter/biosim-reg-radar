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
    # 피드가 항목에 붙인 분류 칸 (RSS category, 없으면 dc:creator). 범위 밖 판정(watchlist [scope] exclude_section)에만 쓴다
    section: str = ""
    # 피드 설정(sources.toml 의 default_topic): 제목에서 유형을 못 정했을 때 쓸 유형 (본문보다 먼저). 회수 전용 피드처럼 피드 자체가 유형을 말해 주는 경우
    default_topic: str = ""

    # filled by the classifier
    topic: str = "other"
    molecules: list[str] = field(default_factory=list)
    biosimilar: bool = False
    score: int = 0
    priority: str = "low"
    owner: str = ""
    action: str = ""
    subjects: list[str] = field(default_factory=list)   # watchlist [subjects] 주제 묶음 (여러 개 가능)
    comment_due: str = ""   # 본문에서 찾은 의견 제출 마감일 (YYYY-MM-DD, 없으면 "")
    effective: str = ""     # 본문에서 찾은 시행일 (YYYY-MM-DD, 없으면 "")

    @classmethod
    def from_dict(cls, d: dict) -> "Announcement":
        keys = {"id", "agency", "region", "published", "title", "summary", "url", "language", "synthetic"}
        return cls(**{k: v for k, v in d.items() if k in keys})


@dataclass
class DigestMeta:
    """다이제스트 머리말·수집 상태에 쓰는 실행 정보. 로직 없음."""
    mode: str = "synthetic"                                    # "synthetic" | "live"
    agencies: list[str] = field(default_factory=list)          # live: 켜진 피드의 기관
    failures: dict[str, str] = field(default_factory=dict)     # 기관 → 실패 사유
    stale: dict[str, int] = field(default_factory=dict)        # 기관 → 연속 0건 실행 횟수
    volume: dict[str, tuple[int, float]] = field(default_factory=dict)  # 기관 → (이번 원본 건수, 최근 중앙값)
    skipped: dict[str, int] = field(default_factory=dict)      # 기관 → skip_title_patterns 로 뺀 건수
    feeds: list[dict] = field(default_factory=list)            # 피드별 결과 (agency, kind, url, status, items, skipped, error)
