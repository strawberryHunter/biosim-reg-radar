"""범위 밖 규칙(watchlist [scope]): 의약품이 아닌 공지는 유형을 기타로 내린다. 숨기지 않고, 성분·바이오시밀러 언급이 있으면 그대로 둔다."""
from __future__ import annotations

import os

import pytest

from radar.classify import classify, load_watchlist, out_of_scope, watchlist_problems
from radar.models import Announcement

WL = load_watchlist(os.environ["RADAR_WATCHLIST"])
DEVICE_URL = "http://www.fda.gov/medical-devices/medical-device-recalls-and-early-alerts/x"


def ann(title: str, region: str = "KR", url: str = "https://example.org/x") -> Announcement:
    return Announcement(id=title, agency="X", region=region, published="2026-11-24", title=title, summary="", url=url)


@pytest.mark.parametrize("title,url,expected", [
    ("[보도참고] 제조일자 없는 한식메주 회수 조치", "", True),
    ("「건강기능식품에 관한 법률 시행규칙」 일부개정령(안) 입법예고", "", True),
    ("「위생용품 관리법 시행규칙」 일부개정령안 입법예고", "", True),
    ("Transfer of a Premarket Notification (510(k)) Clearance", "", True),
    ("Breathing Systems Recall: Intersurgical Inc. Removes Tubes", DEVICE_URL, True),
    ("「조직은행 허가 규정」 일부개정고시안 행정예고(식품의약품안전처 공고 제2026-540호)", "", False),   # 기관 이름의 "식품" 은 아님
    ("Voluntary Nationwide Recall of Ibuprofen 800mg Tablets", "http://www.fda.gov/safety/recalls/x", False),
    ("Recall notice: SYN-2 prefilled syringe lot (particulate matter)", "https://example.org/fda/1", False),
])
def test_out_of_scope(title, url, expected):
    assert out_of_scope(title, url, WL["scope"]) is expected


def test_out_of_scope_notice_drops_to_other_and_low_but_is_kept():
    food = classify(ann("[보도참고] 제조일자 없는 한식메주 회수 조치"), WL)
    assert (food.topic, food.score, food.priority) == ("other", 3, "low")           # 기타 1 + 한국 2 (전에는 안전성 5 + 2 = 보통)
    device = classify(ann("Breathing Systems Recall: Intersurgical Inc. Removes Tubes", "US", DEVICE_URL), WL)
    assert (device.topic, device.score, device.priority) == ("other", 4, "low")
    drug = classify(ann("Voluntary Nationwide Recall of Ibuprofen 800mg Tablets", "US", "http://www.fda.gov/safety/recalls/x"), WL)
    assert (drug.topic, drug.score) == ("safety", 8)


def test_portfolio_molecule_or_biosimilar_mention_is_never_dropped():
    a = classify(ann("Recall: adalimumab autoinjector, medical device component", "US", DEVICE_URL), WL)
    assert a.topic == "safety" and a.molecules == ["adalimumab"] and a.priority == "high"
    b = classify(ann("Recall of biosimilar prefilled pen (medical device)", "US", DEVICE_URL), WL)
    assert b.topic == "safety" and b.biosimilar


def test_scope_section_is_optional_and_checked():
    wl = {k: v for k, v in WL.items() if k != "scope"}
    assert watchlist_problems(wl) == [] and classify(ann("[보도참고] 제조일자 없는 한식메주 회수 조치"), wl).topic == "safety"
    assert any("정규식 오류" in p for p in watchlist_problems(WL | {"scope": {"exclude_title": ["(식품"]}}))
    assert any("[scope] exclude_url" in p for p in watchlist_problems(WL | {"scope": {"exclude_url": "/food/"}}))
