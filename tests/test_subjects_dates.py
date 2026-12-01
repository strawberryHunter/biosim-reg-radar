"""주제 묶음·본문 날짜 찾기와, 이를 정하는 watchlist 절([subjects] [checklists] [agencies] [deadlines]) 검사."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from radar.classify import (classify, detect_subjects, extract_dates, load_watchlist, rules_for_page, watchlist_problems)
from radar.models import Announcement

ROOT = Path(__file__).resolve().parents[1]
WL = load_watchlist(os.environ["RADAR_WATCHLIST"])
CASES = json.loads((ROOT / "tests/fixtures/dates/cases.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", CASES, ids=[c["text"][:24] or "empty" for c in CASES])
def test_extract_dates(case):
    assert extract_dates(case["text"]) == (case["comment_due"], case["effective"])


def test_comment_deadline_is_the_end_of_the_period_and_effective_the_first_date():
    assert extract_dates("의견제출기간: 2026. 11. 18. ~ 2026. 12. 8.")[0] == "2026-12-08"
    assert extract_dates("시행일 2027-03-02, 일부 조항 시행 2027-09-01")[1] == "2027-03-02"


@pytest.mark.parametrize("text,expected", [
    ("Draft guidance on biosimilar switching studies", ["바이오시밀러·상호교환성"]),
    ("GMP inspection outcome published for biologics fill-finish site", ["GMP·CMC"]),
    ("바이오시밀러 약가 산정 결과 고시", ["바이오시밀러·상호교환성", "약가·접근성"]),
    ("Agency annual report on review performance published", []),
    ("바이오의약품 허가사항 변경 안내", ["라벨링·허가변경"]),
    ("허가 심사 수수료 안내", ["라벨링·허가변경"]),
    ("무허가 의약품 판매 일당 적발", []),                      # "무허가"·"미허가" 는 허가 변경이 아니다
    ("미허가 원료 사용 업체 점검 결과", []),
    ("Drug shortage notice and reimbursement price update", ["약가·접근성"]),
    ("New formulary rules to improve patient access to medicines", ["약가·접근성"]),
    ("FDA Purple Book: listing updated — SYN-9 (synmab-abcd)", []),   # "listing" · "access" 단독은 약가·접근성이 아니다
    ("How to Request SYN-7 for Expanded Access Use", []),
])
def test_detect_subjects(text, expected):
    assert detect_subjects(text, WL["subjects"]) == expected


def test_classify_fills_subjects_and_dates_without_changing_the_score():
    a = Announcement(id="x", agency="MFDS", region="KR", published="2026-11-24", url="https://example.org",
                     title="바이오시밀러 동등성 평가 가이드라인 개정안 의견조회", summary="의견제출기간: 2026. 11. 24. ~ 2026. 12. 14.")
    classify(a, WL)
    assert (a.topic, a.score, a.priority) == ("guidance_draft", 8, "medium")       # 점수는 유형 4 + 한국 2 + 바이오시밀러 2 그대로
    assert a.subjects == ["바이오시밀러·상호교환성"] and a.comment_due == "2026-12-14" and a.effective == ""


def test_rules_for_page_carries_what_the_page_classifier_needs():
    r = rules_for_page(WL)
    assert r["topics"] == WL["topics"] and r["regions"] == WL["regions"]["weights"] and r["thresholds"] == WL["thresholds"]
    assert r["agencies"]["MFDS"] == ["KR", "식약처", "mfds.go.kr"] and r["dates"]["window"] == 60
    assert r["agency_names"]["MFDS"][0] == "식품의약품안전처" and set(r["agency_names"]) <= set(r["agencies"])
    assert set(r["checklists"]) == set(WL["topics"])                               # 유형마다 할 일 목록이 있다


@pytest.mark.parametrize("patch,expected", [
    ({"subjects": {"임상": ["(clinical"]}}, "정규식 오류"),
    ({"subjects": {"임상": "clinical"}}, "[subjects] 임상"),
    ({"checklists": {"approval": "RA: 확인"}}, "[checklists] approval"),
    ({"agencies": {"FDA": ["US"]}}, "[agencies] FDA"),
    ({"agency_names": {"FDA": "Food and Drug Administration"}}, "[agency_names] FDA"),
    ({"agency_names": {"XYZ": ["Some Agency"]}}, "[agency_names] XYZ"),
    ({"deadlines": {"effective_soon_days": "30"}}, "[deadlines] effective_soon_days"),
])
def test_watchlist_problems_in_new_sections_are_explained(patch, expected):
    assert any(expected in p for p in watchlist_problems(WL | patch))


def test_sections_are_optional():
    wl = {k: v for k, v in WL.items() if k not in ("subjects", "checklists", "agencies", "agency_names", "deadlines")}
    assert watchlist_problems(wl) == []
    a = classify(Announcement(id="x", agency="FDA", region="US", published="2026-11-24", title="Draft guidance", summary="", url=""), wl)
    assert a.subjects == []
