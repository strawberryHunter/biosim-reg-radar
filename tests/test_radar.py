import json
from pathlib import Path

import pytest

from radar.classify import classify, detect_topic, load_watchlist
from radar.cli import run
from radar.dedupe import SeenStore
from radar.models import Announcement
from radar.sources import FixtureSource

ROOT = Path(__file__).resolve().parents[1]
FEEDS = ROOT / "data/synthetic/feeds"
WL = load_watchlist(ROOT / "config/watchlist.toml")


def ann(title, region="US", summary=""):
    return Announcement(id=title, agency="FDA", region=region, published="2026-11-24",
                        title=title, summary=summary, url="https://example.org")


@pytest.mark.parametrize("title,topic", [
    ("Interchangeable designation granted for adalimumab biosimilar SYN-1", "interchangeability"),
    ("Recall notice: SYN-2 prefilled syringe lot", "safety"),
    ("Draft guidance: comparative efficacy studies - comments open", "guidance_draft"),
    ("Final guidance: quality considerations for demonstrating biosimilarity", "guidance_final"),
    ("Marketing authorisation granted for rituximab biosimilar SYN-3", "approval"),
    ("Warning letter issued to drug substance manufacturer", "inspection"),
    ("바이오시밀러 약가 산정 결과 고시", "pricing"),
    ("민원 처리 안내서 개정 안내", "other"),
])
def test_topic_rules(title, topic):
    assert detect_topic(title) == topic


def test_portfolio_molecule_raises_priority():
    hit = classify(ann("Marketing authorisation granted for adalimumab biosimilar SYN-9"), WL)
    miss = classify(ann("Marketing authorisation granted for pembrolizumab biosimilar SYN-9"), WL)
    assert hit.molecules == ["adalimumab"]
    assert hit.score == miss.score + 3
    assert hit.priority == "high"


def test_low_value_item_stays_low():
    a = classify(ann("Updated fee schedule for scientific advice meetings", region="AU"), WL)
    assert a.priority == "low"


def test_classifier_matches_ground_truth_labels():
    """Synthetic records carry a hidden _label; rules should agree on all of them."""
    wrong = []
    for f in FEEDS.glob("*.json"):
        for item in json.loads(f.read_text(encoding="utf-8"))["items"]:
            got = detect_topic(item["title"])
            if got != item["_label"]:
                wrong.append((item["title"], item["_label"], got))
    assert not wrong, wrong


def test_dedupe_within_batch_and_across_runs(tmp_path):
    items = FixtureSource(FEEDS).fetch()
    store = SeenStore(tmp_path / "seen.json")
    first = store.filter_new(items)
    assert len(first) < len(items)  # re-posts removed
    store.commit()
    assert SeenStore(tmp_path / "seen.json").filter_new(items) == []


def test_end_to_end_writes_reports(tmp_path):
    items = run(FEEDS, ROOT / "config/watchlist.toml", tmp_path, "2026-11-18", None, "2026-11-24")
    assert items
    md = (tmp_path / "digest_2026-11-24.md").read_text(encoding="utf-8")
    assert "합성 데이터" in md
    slack = json.loads((tmp_path / "slack_2026-11-24.json").read_text(encoding="utf-8"))
    assert slack["blocks"]
    assert (tmp_path / "digest_2026-11-24.html").exists()
