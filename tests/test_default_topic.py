"""sources.toml 의 default_topic: 제목에 유형 단어가 없는 공지에 피드가 정해 주는 유형 (본문보다 먼저).

배경: 캐나다 회수 피드는 회수·안전성 경보만 싣는데, 제목과 본문에 "recall" 같은 단어가 없는 의약품 회수가
"기타 · 낮음" 으로 들어왔다. 피드 자체가 유형을 말해 주므로 피드 설정으로 기본 유형을 준다. 합성 제목만 쓴다.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from radar import site
from radar.classify import TOPIC_IDS, classify, load_watchlist
from radar.digest import ITEM_FIELDS, to_items_json
from radar.models import Announcement
from radar.sources import collect, load_sources

FX = Path(__file__).resolve().parent / "fixtures" / "feeds"
WL = load_watchlist(os.environ["RADAR_WATCHLIST"])
QUIET = "SYN-12 Crystalline Powder USP: quality concerns"   # 유형 단어가 없는 제목


def write_cfg(tmp_path: Path, extra: str) -> Path:
    p = tmp_path / "s.toml"
    p.write_text(f'[settings]\ndelay_seconds = 0\n[[sources]]\nagency = "HC"\nregion = "CA"\nlanguage = "en"\n'
                 f'url = "{(FX / "rss2_basic.xml").as_uri()}"\nenabled = true\n{extra}\n', encoding="utf-8")
    return p


def ann(title: str, default_topic: str = "", section: str = "", summary: str = "Quality concerns were reported.") -> Announcement:
    return Announcement(id=title, agency="HC", region="CA", published="2026-11-27", title=title, summary=summary,
                        url="https://example.org/alert-recall/x", section=section, default_topic=default_topic)


def test_feed_default_topic_is_checked_and_stamped_on_every_item(tmp_path):
    _, (src,) = load_sources(write_cfg(tmp_path, 'default_topic = "safety"'))
    got = collect([src], 0, "2026-11-24", sleep=lambda _: None)
    assert got.items and {a.default_topic for a in got.items} == {"safety"}
    _, (plain,) = load_sources(write_cfg(tmp_path, ""))
    assert {a.default_topic for a in collect([plain], 0, "2026-11-24", sleep=lambda _: None).items} == {""}   # 설정이 없으면 전과 같다
    with pytest.raises(ValueError, match="default_topic 'advisory' 는 없는 유형"):
        load_sources(write_cfg(tmp_path, 'default_topic = "advisory"'))                                          # 오타는 읽을 때 알린다
    assert {"safety", "recall", "other"} <= set(TOPIC_IDS)


def test_default_topic_applies_only_when_no_topic_word_matches():
    assert (classify(ann(QUIET), WL).topic, classify(ann(QUIET), WL).priority) == ("other", "low")             # 전: 기타 1 + 캐나다 1
    quiet = classify(ann(QUIET, "safety"), WL)
    assert (quiet.topic, quiet.score, quiet.priority) == ("safety", 6, "medium")                               # 후: 안전성 5 + 캐나다 1
    worded = "Health agency approves SYN-9 for a new indication"
    assert classify(ann(worded, "safety"), WL).topic == classify(ann(worded), WL).topic != "safety"            # 유형 단어가 있으면 그 유형
    device = classify(ann("SYN infusion pump", "safety", section="Medical devices", summary="Delayed notifications may occur."), WL)
    assert (device.topic, device.priority, device.subjects) == ("other", "low", [])                            # 범위 밖 규칙은 그대로 내린다


def test_feed_type_comes_before_words_in_the_body():
    """제목에 유형 단어가 없으면 피드의 기본 유형이 먼저다. 본문은 기본 유형이 없을 때만 읽고, 기본 유형 "other" 는 본문을 읽지 않고 기타."""
    body = "The product was approved in 2020."
    assert classify(ann(QUIET, summary=body), WL).topic == "approval"                                          # 기본 유형이 없으면 전처럼 본문에서 찾는다
    assert classify(ann(QUIET, "safety", summary=body), WL).topic == "safety"                                  # 전: approval (본문 단어가 먼저였다)
    plain = classify(ann(QUIET, "other", summary=body), WL)
    assert (plain.topic, plain.priority) == ("other", "low")


def test_old_record_without_text_follows_the_feed_type():
    """본문이 남지 않은 옛 기록: 기본 유형이 있으면 본문이 유형을 바꿀 수 없으니 지금 규칙의 답을 쓴다. 없으면 수집 당시 값을 둔다."""
    row = {"id": "x", "agency": "HC", "region": "CA", "published": "2026-11-27", "title": QUIET, "url": "https://example.org/alert-recall/x",
           "topic": "approval", "score": 4, "priority": "low", "biosimilar": False, "default_topic": "safety"}
    assert site.apply_rules(dict(row), None, WL)["topic"] == "safety"
    assert site.apply_rules(dict(row, default_topic=""), None, WL)["topic"] == "approval"


def test_old_recall_record_moves_to_the_recall_type_at_the_same_level():
    """회수 유형이 생기기 전에 "안전성" 으로 쌓인 회수 공지: 제목으로 정해지므로 본문이 남지 않았어도 회수로 바뀐다. 점수 · 등급은 그대로."""
    row = {"id": "x", "agency": "FDA", "region": "US", "published": "2026-11-25", "url": "https://example.org/safety/recalls/x",
           "title": "SYN Pharma Issues Voluntary Nationwide Recall of One Lot of SYN-12 Capsules",
           "topic": "safety", "score": 8, "priority": "medium", "biosimilar": False}
    got = site.apply_rules(dict(row), None, WL)
    assert (got["topic"], got["score"], got["priority"]) == ("recall", 8, "medium") and got["was"]["topic"] == "safety"
    assert (got["owner"], got["action"]) == tuple(WL["topics"]["recall"][1:])
    quiet = site.apply_rules(dict(row, title="SYN Implantable Ports"), None, WL)       # 제목에 유형 단어가 없는 옛 기록은 수집 당시 값
    assert quiet["topic"] == "safety" and "was" not in quiet
    assert classify(ann("SYN-12 Crystalline Powder USP: affected lots", "safety"), WL).topic == "recall"   # 회수 표현이 있으면 피드 기본 유형보다 먼저


def test_default_topic_travels_with_the_record_and_survives_rescoring(tmp_path):
    a, b = classify(ann(QUIET, "safety"), WL), classify(ann("SYN notice"), WL)
    rows = {i["title"]: i for i in to_items_json([a, b], "2026-11-30")["items"]}
    assert rows[QUIET]["default_topic"] == "safety" and set(rows["SYN notice"]) == set(ITEM_FIELDS)            # 있을 때만 싣는다
    body = {"run_date": "2026-11-30", "mode": "live", "agencies": ["HC"], "failures": {}, "stale": {}, "volume": {}, "skipped": {},
            "feeds": [], "items": list(rows.values())}
    (tmp_path / "items_2026-11-30.json").write_text(json.dumps(body), encoding="utf-8")
    page = {r["title"]: r for r in site.site_data(site.load_runs(tmp_path), "t", wl=WL)["items"]}
    assert (page[QUIET]["default_topic"], page[QUIET]["topic"], page[QUIET]["priority"]) == ("safety", "safety", "medium")
    assert "was" not in page[QUIET] and "default_topic" not in page["SYN notice"]                              # 다시 계산해도 같은 답
