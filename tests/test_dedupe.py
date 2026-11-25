"""중복 제거 테스트: id 키·제목+게시일 키, 보존기간, 예전 seen.json 형식."""
from __future__ import annotations

import json
from pathlib import Path

from radar.cli import run
from radar.dedupe import SeenStore, id_key, title_key
from radar.models import Announcement

ROOT = Path(__file__).resolve().parents[1]


def ann(id_: str, title: str = "Recall notice: SYN-1 prefilled syringe lot", published: str = "2026-11-24",
        agency: str = "FDA") -> Announcement:
    return Announcement(id=id_, agency=agency, region="US", published=published,
                        title=title, summary="", url="https://example.org")


def test_same_id_is_duplicate_even_if_title_changes():
    """피드에 남아 있던 공지의 제목이 다듬어져도 id 가 같으면 다시 보내지 않는다."""
    store = SeenStore(None, today="2026-11-24")
    first = store.filter_new([ann("guid-1", title="Draft title")])
    store.commit()
    assert first
    assert store.filter_new([ann("guid-1", title="Final title")]) == []


def test_repost_same_day_same_title_is_duplicate():
    store = SeenStore(None)
    out = store.filter_new([ann("guid-1"), ann("guid-1-repost")])
    assert [a.id for a in out] == ["guid-1"]


def test_same_title_on_another_day_is_new():
    """정형화된 제목(정기 보고서·회수 공지)이 다른 날 다시 나오면 새 공지로 통과한다."""
    store = SeenStore(None, today="2026-11-10")
    store.filter_new([ann("guid-1", published="2026-11-10")])
    store.commit()
    later = SeenStore(None, today="2026-11-24")
    later.seen = store.seen
    assert later.filter_new([ann("guid-2", published="2026-11-24")])


def test_same_title_different_agency_is_new():
    store = SeenStore(None)
    out = store.filter_new([ann("a", agency="FDA"), ann("b", agency="PMDA")])
    assert len(out) == 2


def test_keys_are_stable():
    a = ann("guid-1")
    assert id_key(a) == id_key(ann("guid-1", title="other"))
    assert title_key(a) == title_key(ann("guid-2", title="RECALL notice — SYN-1 prefilled syringe lot!"))


def test_cross_run_state_and_retention(tmp_path):
    path = tmp_path / "seen.json"
    s1 = SeenStore(path, retention_days=30, today="2026-10-01")
    s1.filter_new([ann("old", published="2026-10-01")])
    s1.commit()
    s2 = SeenStore(path, retention_days=30, today="2026-11-24")
    s2.filter_new([ann("new")])
    s2.commit()
    saved = json.loads(path.read_text())
    assert set(saved.values()) == {"2026-11-24"}  # 10-01 항목은 보존기간(30일)이 지나 정리됨
    assert len(saved) == 2  # 새 공지의 id 키 + 제목 키


def test_legacy_list_format_is_migrated(tmp_path):
    path = tmp_path / "seen.json"
    path.write_text(json.dumps(["0123456789abcdef", "fedcba9876543210"]))
    store = SeenStore(path, today="2026-11-24")
    assert store.seen == {"0123456789abcdef": "2026-11-24", "fedcba9876543210": "2026-11-24"}
    store.filter_new([ann("x")])
    store.commit()
    assert isinstance(json.loads(path.read_text()), dict)


def test_memory_store_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    store = SeenStore(None)
    store.filter_new([ann("x")])
    store.commit()
    assert list(tmp_path.iterdir()) == []


def test_cli_cross_run_dedupe_with_state(tmp_path):
    feeds, wl = ROOT / "data/synthetic/feeds", ROOT / "tests/fixtures/watchlist.toml"
    state = tmp_path / "seen.json"
    first = run(feeds, wl, tmp_path / "r1", "2026-11-18", state, "2026-11-24")
    second = run(feeds, wl, tmp_path / "r2", "2026-11-18", state, "2026-11-24")
    assert first and second == []
