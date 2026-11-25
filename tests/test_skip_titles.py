"""sources.toml 의 skip_title_patterns (기관 사이트 '갱신 알림' 같은 반복 항목 제외) 테스트.

배경: 실제 FDA "What's New: Drugs" 피드는 공지가 아니라 사이트 갱신 알림이라
"2024 First Generic Drug Approvals" 같은 목록 페이지가 고쳐질 때마다 새 날짜로 다시 올라온다.
제목+날짜가 매번 달라 중복 제거로도 걸러지지 않으므로, 피드별로 제목 패턴을 빼는 설정을 둔다.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from radar.digest import status_lines, to_markdown
from radar.models import Announcement, DigestMeta
from radar.sources import RSSSource, collect, load_sources, skip_titles

FX = Path(__file__).resolve().parent / "fixtures" / "feeds"
ROOT = Path(__file__).resolve().parents[1]


def ann(title: str) -> Announcement:
    return Announcement(id=title, agency="FDA", region="US", published="2026-11-24", title=title, summary="", url="")


def write_cfg(tmp_path: Path, patterns: str) -> Path:
    p = tmp_path / "s.toml"
    p.write_text(f'[settings]\ndelay_seconds = 0\n[[sources]]\nagency = "FDA"\nregion = "US"\nlanguage = "en"\n'
                 f'url = "{(FX / "rss2_basic.xml").as_uri()}"\nenabled = true\nskip_title_patterns = {patterns}\n',
                 encoding="utf-8")
    return p


def test_patterns_are_case_insensitive_regexes():
    import re

    pats = [re.compile(r"^\d{4} First Generic Drug Approvals$", re.I), re.compile("novel drug approvals for", re.I)]
    kept = skip_titles([ann("2024 First Generic Drug Approvals"), ann("Novel Drug Approvals for 2026"),
                        ann("FDA approves bezuclastinib")], pats)
    assert [a.title for a in kept] == ["FDA approves bezuclastinib"]


def test_skipped_items_are_counted_not_hidden(tmp_path):
    _, (src,) = load_sources(write_cfg(tmp_path, '["annual report"]'))
    got = collect([src], 0, "2026-11-24", sleep=lambda _: None)
    assert len(got.items) == 2 and got.skipped == {"FDA": 1}
    assert got.counts == {"FDA": 3}  # 고장 감지(연속 0건·건수 급변)는 필터 전 원본 건수로 본다


def test_skip_count_is_shown_in_digest():
    meta = DigestMeta("live", ["FDA"], skipped={"FDA": 9})
    assert "제목 필터로 제외: FDA 9건 (공지가 아닌 안내 페이지 · sources.toml skip_title_patterns)" in status_lines(meta)
    assert "## 수집 상태" in to_markdown([], "2026-11-24", meta=meta)


def test_no_patterns_means_nothing_skipped():
    got = collect([RSSSource("FDA", "US", (FX / "rss2_basic.xml").as_uri())], 0, "2026-11-24", sleep=lambda _: None)
    assert got.skipped == {} and len(got.items) == 3


def test_bad_pattern_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="bad skip_title_patterns"):
        load_sources(write_cfg(tmp_path, '["(unclosed"]'))


def test_trial_example_config_loads_and_has_fda_whats_new_filter():
    """docs/examples/sources.real-trial.toml 이 깨지지 않았는지 (네트워크 접속 없음, 읽기만)."""
    settings, sources = load_sources(ROOT / "docs" / "examples" / "sources.real-trial.toml")
    whats_new = next(s for s in sources if s.url.endswith("/rss-feeds/drugs/rss.xml"))
    assert any(p.search("2024 First Generic Drug Approvals") for p in whats_new.skip_patterns)
    assert not any(p.search("FDA approves bezuclastinib in combination with sunitinib") for p in whats_new.skip_patterns)
    assert not any(s.agency == "PMDA" for s in sources)  # 자동 다운로드 금지 약관
