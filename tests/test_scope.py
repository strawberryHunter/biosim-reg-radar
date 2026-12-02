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
    ("「의약품 품목허가 규정」 일부개정고시안 행정예고(식품의약품안전처 공고 제2026-540호)", "", False),   # 기관 이름의 "식품" 은 아님
    ("「조직은행 허가 규정」 일부개정고시안 행정예고(식품의약품안전처 공고 제2026-540호)", "", True),     # 인체조직은 의약품이 아님
    ("[보도참고] 인체조직 관리 규정 행정예고", "", True),
    ("식약처, 식품.의약품 등 시험.검사기관 기획 점검 실시", "", False),                                  # 의약품이 바로 이어지면 식품 공지가 아님
    ("식품·의약품 분야 시험·검사 발전 계획", "", False),
    ("식품, 의약품 안전관리 합동 점검", "", False),
    ("수입식품 행정규제 정비", "", True),
    ("Over-the-Counter Monograph Order Requests: Format and Content", "", True),                      # 일반의약품 모노그래프는 생물의약품과 무관
    ("OTC Monograph Drug User Fee Rates", "", True),
    ("Nonprescription Drug Product With an Additional Condition for Nonprescription Use", "", False),   # 모노그래프가 아닌 일반의약품 공지는 그대로
    ("SYN Salt Substitutes To Reduce the Sodium Content in Standardized Foods", "", True),              # 연방관보에서 보통으로 새던 식품 · 기기 문서
    ("SYN Notifications for a New Dietary Ingredient; Guidance for Industry; Availability", "", True),
    ("Validation of SYN In Vitro Diagnostic Devices; Guidance for Industry; Availability", "", True),
    ("SYN Robotically-Assisted Surgical Devices-Premarket Submissions; Draft Guidance; Availability", "", True),
    ("2027 SYN Biological Device Application Approvals", "", True),                                      # 기기 승인 목록 페이지가 "허가 · 보통" 으로 새던 것
    ("2027 SYN Biological License Application Approvals", "", False),                                    # 생물의약품 허가 목록은 그대로
    ("SYN Delivery Performance for Devices Intended To Deliver Drugs and Biological Products; Draft Guidance", "", False),   # 약물 전달 기기(자동주사기)는 그대로
    ("Food and Drug Administration SYN User Fee Rates for Fiscal Year 2027", "", False),               # 기관 이름의 Food 는 아님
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
    assert (drug.topic, drug.score) == ("recall", 8)                               # 회수 5 + 미국 3


def test_portfolio_molecule_or_biosimilar_mention_is_never_dropped():
    a = classify(ann("Recall: adalimumab autoinjector, medical device component", "US", DEVICE_URL), WL)
    assert a.topic == "recall" and a.molecules == ["adalimumab"] and a.priority == "high"
    b = classify(ann("Recall of biosimilar prefilled pen (medical device)", "US", DEVICE_URL), WL)
    assert b.topic == "recall" and b.biosimilar


def test_scope_section_is_optional_and_checked():
    wl = {k: v for k, v in WL.items() if k != "scope"}
    assert watchlist_problems(wl) == [] and classify(ann("[보도참고] 제조일자 없는 한식메주 회수 조치"), wl).topic == "recall"
    assert any("정규식 오류" in p for p in watchlist_problems(WL | {"scope": {"exclude_title": ["(식품"]}}))
    assert any("[scope] exclude_url" in p for p in watchlist_problems(WL | {"scope": {"exclude_url": "/food/"}}))


def hc(title: str, section: str) -> Announcement:
    return classify(Announcement(id=title, agency="HC", region="CA", published="2026-11-25", title=title,
                                 summary="Recall due to a risk of leakage.", url="https://example.org/alert-recall/x", section=section), WL)


def test_feed_section_marks_a_notice_out_of_scope():
    """피드의 분류 칸(캐나다 회수 피드의 "Medical devices")으로 가린다: 제목·주소로는 가릴 수 없는 공지."""
    url = "https://example.org/alert-recall/x"
    assert out_of_scope("SYN infusion pump", url, WL["scope"], "Medical devices") is True
    assert out_of_scope("SYN infusion pump", url, WL["scope"], "Drugs") is False
    assert out_of_scope("SYN infusion pump", url, WL["scope"]) is False                 # 분류 칸이 없는 피드는 전과 같다
    assert out_of_scope("SYN infusion pump", url, WL["scope"] | {"exclude_section": [".*"]}, "") is False   # 빈 칸은 어떤 단어에도 안 맞는다
    drug, device = hc("SYN infusion pump", "Drugs"), hc("SYN infusion pump", "Medical devices")
    assert (drug.topic, drug.score, drug.priority) == ("recall", 6, "medium")           # 회수 5 + 캐나다 1 (본문의 "Recall")
    assert (device.topic, device.score, device.priority) == ("other", 2, "low")
    kept = hc("SYN adalimumab autoinjector", "Medical devices")                         # 우리 성분은 내리지 않는다
    assert kept.topic == "recall" and kept.molecules == ["adalimumab"]


def test_exclude_section_is_checked():
    assert any("exclude_section" in p and "정규식 오류" in p for p in watchlist_problems(WL | {"scope": {"exclude_section": ["(device"]}}))
    assert any("[scope] exclude_section" in p for p in watchlist_problems(WL | {"scope": {"exclude_section": "device"}}))


def test_out_of_scope_notice_is_left_out_of_subject_groups():
    """범위 밖 공지는 주제 묶음에 넣지 않는다: 식품·의료기기 회수가 "라벨링·허가변경" 메뉴에 섞이지 않게. 의약품 공지와 우리 성분 공지는 그대로."""
    assert classify(ann("[보도참고] 제조일자 없는 한식메주 회수 조치"), WL).subjects == []
    assert classify(ann("Breathing Systems Recall: Intersurgical Inc. Removes Tubes", "US", DEVICE_URL), WL).subjects == []
    assert hc("SYN infusion pump", "Medical devices").subjects == []
    assert "라벨링·허가변경" in classify(ann("Voluntary Nationwide Recall of Ibuprofen 800mg Tablets", "US", "http://www.fda.gov/safety/recalls/x"), WL).subjects
    assert "라벨링·허가변경" in classify(ann("Recall: adalimumab autoinjector, medical device component", "US", DEVICE_URL), WL).subjects


def test_archive_section_is_optional_and_checked():
    """[archive] after_days: 없으면 그대로 통과, 음수나 글자는 알린다. 값은 홈페이지로 넘어간다."""
    from radar.classify import rules_for_page
    assert watchlist_problems({k: v for k, v in WL.items() if k != "archive"}) == []
    assert rules_for_page(WL)["archive"] == {"after_days": 30}
    assert watchlist_problems(WL | {"archive": {"after_days": 0}}) == []
    for bad in ({"after_days": -1}, {"after_days": "30"}, {"after_days": True}, "30"):
        assert any("[archive] after_days" in p for p in watchlist_problems(WL | {"archive": bad})), bad

