"""다이제스트 분량 조절: Markdown "참고 (낮음)" 상한."""
from __future__ import annotations

from pathlib import Path

from radar.classify import classify, load_watchlist
from radar.digest import low_lines, to_html, to_markdown
from radar.models import Announcement

ROOT = Path(__file__).resolve().parents[1]
WL = load_watchlist(ROOT / "tests/fixtures/watchlist.toml")


def low_items(n: int) -> list[Announcement]:
    """낮음으로 분류되는 합성 공지 n 건 (기관 HC, 유형 other)."""
    return [classify(Announcement(id=f"x{i}", agency="HC", region="CA", published="2026-11-24",
                                  title=f"Synthetic notice {i:02d}", summary="", url="https://example.org"), WL)
            for i in range(n)]


def test_default_cap_comes_from_watchlist():
    assert WL["digest"]["low_items_max"] == 10


def test_low_list_is_capped_with_omitted_count():
    items = low_items(13)
    assert all(a.priority == "low" for a in items)
    md = to_markdown(items, "2026-11-24", low_max=10)
    section = md.split("## 참고 (낮음)")[1].split("## 기관별 건수")[0]
    assert section.count("- HC ") == 10
    assert "- 외 3건 (HTML 다이제스트에 전체 목록)" in section
    assert "신규 13건" in md  # 머리말 건수는 전체 기준


def test_html_keeps_every_item():
    page = to_html(low_items(13), "2026-11-24")
    assert page.count("Synthetic notice") == 13


def test_under_cap_or_no_cap_lists_everything():
    items = low_items(3)
    assert low_lines(items, 10) == low_lines(items, None)
    assert len(low_lines(items, None)) == 3
    assert not any("외" in line for line in low_lines(low_items(12), None))


def test_zero_cap_shows_only_count():
    assert low_lines(low_items(4), 0) == ["- 외 4건 (HTML 다이제스트에 전체 목록)"]
