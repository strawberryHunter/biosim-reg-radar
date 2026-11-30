"""sources.toml 의 default_topic: 제목·본문에 유형 단어가 없는 공지에 피드가 정해 주는 유형.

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
QUIET = "SYN-12 Crystalline Powder USP: affected lots"      # 유형 단어가 없는 제목


def write_cfg(tmp_path: Path, extra: str) -> Path:
    p = tmp_path / "s.toml"
    p.write_text(f'[settings]\ndelay_seconds = 0\n[[sources]]\nagency = "HC"\nregion = "CA"\nlanguage = "en"\n'
                 f'url = "{(FX / "rss2_basic.xml").as_uri()}"\nenabled = true\n{extra}\n', encoding="utf-8")
    return p


def ann(title: str, default_topic: str = "", section: str = "", summary: str = "Quality concerns of affected lots.") -> Announcement:
    return Announcement(id=title, agency="HC", region="CA", published="2026-11-27", title=title, summary=summary,
                        url="https://example.org/alert-recall/x", section=section, default_topic=default_topic)


def test_feed_default_topic_is_checked_and_stamped_on_every_item(tmp_path):
    _, (src,) = load_sources(write_cfg(tmp_path, 'default_topic = "safety"'))
    got = collect([src], 0, "2026-11-24", sleep=lambda _: None)
    assert got.items and {a.default_topic for a in got.items} == {"safety"}
    _, (plain,) = load_sources(write_cfg(tmp_path, ""))
    assert {a.default_topic for a in collect([plain], 0, "2026-11-24", sleep=lambda _: None).items} == {""}   # 설정이 없으면 전과 같다
    with pytest.raises(ValueError, match="default_topic 'recall' 는 없는 유형"):
        load_sources(write_cfg(tmp_path, 'default_topic = "recall"'))                                          # 오타는 읽을 때 알린다
    assert {"safety", "other"} <= set(TOPIC_IDS)


def test_default_topic_applies_only_when_no_topic_word_matches():
    assert (classify(ann(QUIET), WL).topic, classify(ann(QUIET), WL).priority) == ("other", "low")             # 전: 기타 1 + 캐나다 1
    quiet = classify(ann(QUIET, "safety"), WL)
    assert (quiet.topic, quiet.score, quiet.priority) == ("safety", 6, "medium")                               # 후: 안전성 5 + 캐나다 1
    worded = "Health agency approves SYN-9 for a new indication"
    assert classify(ann(worded, "safety"), WL).topic == classify(ann(worded), WL).topic != "safety"            # 유형 단어가 있으면 그 유형
    device = classify(ann("SYN infusion pump", "safety", section="Medical devices", summary="Delayed notifications may occur."), WL)
    assert (device.topic, device.priority, device.subjects) == ("other", "low", [])                            # 범위 밖 규칙은 그대로 내린다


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
