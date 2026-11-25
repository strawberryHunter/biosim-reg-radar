"""병행 운영 점검 도구(radar.shadow) 테스트. fixture 는 전부 합성 (tests/fixtures/shadow).

fixture 구성 (3일, live):
  12-01: A 높음, D 높음, B 보통, C 낮음      12-02: A 높음(재등장), E 높음, HC 수집 실패
  12-03: F 보통, G 낮음(URL 없음), TGA 0건 3회 연속
RA 목록(manual.csv): A(높음 기대, URL 끝 /), B(높음 기대), C(높음 기대, http·소문자 기관),
  X(보통 기대, 다이제스트에 없음), G(높음 기대, URL 없이 제목만·문장부호 다름), E(높음 기대, #조각)
RA 판정(review.csv): A needed, D not_needed, E 미판정
"""
from __future__ import annotations

from pathlib import Path

import pytest

from radar.classify import load_watchlist
from radar.shadow import (check_criteria, load_manual, load_review, load_runs, main, render, review_runs,
                          title_match_key, url_key)

ROOT = Path(__file__).resolve().parents[1]
FX = Path(__file__).resolve().parent / "fixtures" / "shadow"
CUTOVER = load_watchlist(ROOT / "tests/fixtures/watchlist.toml")["cutover"]


@pytest.fixture
def runs():
    return load_runs(FX)


@pytest.fixture
def manual():
    return load_manual(FX / "manual.csv")


# ---------- 대조 키 ----------

@pytest.mark.parametrize("a,b", [
    ("https://example.org/syn/a/", "https://example.org/syn/a"),
    ("http://Example.org/syn/a", "https://example.org/syn/a"),
    ("https://example.org/syn/e#top", "https://example.org/syn/e"),
])
def test_url_key_ignores_scheme_case_slash_fragment(a, b):
    assert url_key(a) == url_key(b)


def test_title_key_ignores_punctuation_and_agency_case():
    assert title_match_key("mfds", "합성 공지 G — 안전성 정보") == title_match_key("MFDS", "합성 공지 G: 안전성 정보")
    assert url_key("") == ""


# ---------- 집계 ----------

def test_runs_are_found_recursively_and_sorted(runs):
    assert [r["run_date"] for r in runs] == ["2026-12-01", "2026-12-02", "2026-12-03"]


def test_missed_announcements(runs, manual):
    rep = review_runs(runs, manual)
    assert rep.manual_total == 6
    assert rep.found == {"absent": 1, "low": 2, "medium": 1, "high": 2}
    assert sorted((m.agency, m.got) for m in rep.missed) == [("HC", "absent"), ("MFDS", "low"), ("MFDS", "low")]
    assert rep.missed_high == 3  # B(보통으로 옴), C·G(낮음). X 는 보통 기대라 제외
    assert [(m.agency, m.got) for m in rep.downgraded] == [("EMA", "medium")]
    assert {m.topic for m in rep.missed if m.agency == "HC"} == {"safety"}  # 없음이면 RA 의 expected_topic


def test_false_high_without_review_is_only_a_candidate(runs, manual):
    rep = review_runs(runs, manual)
    assert rep.high_total == 3  # A 는 두 번 실렸지만 한 번만 센다
    assert rep.false_high is None
    assert rep.false_high_candidates == ["Synthetic approval D for SYN-D"]


def test_false_high_with_review(runs, manual):
    rep = review_runs(runs, manual, load_review(FX / "review.csv"))
    assert (rep.false_high, rep.unjudged_high) == (1, 1)


def test_volume_and_collection(runs, manual):
    rep = review_runs(runs, manual)
    assert rep.per_day == [("2026-12-01", 2, 1), ("2026-12-02", 2, 0), ("2026-12-03", 0, 1)]
    assert rep.collection == [("2026-12-02", {"HC": "timeout"}, {}, {}), ("2026-12-03", {}, {"TGA": 3}, {})]


# ---------- 합의 기준 ----------

def test_criteria_with_review(runs, manual):
    rep = review_runs(runs, manual, load_review(FX / "review.csv"))
    assert [r for _, _, r in check_criteria(rep, CUTOVER)] == ["미충족", "미충족", "미충족", "충족"]
    assert check_criteria(rep, CUTOVER)[2][1] == "50%"


def test_ratio_needs_review(runs, manual):
    rows = check_criteria(review_runs(runs, manual), CUTOVER)
    assert rows[2] == ("헛된 높음 비율 ≤ 30%", "-", "판정 필요 (review.csv)")


def test_criteria_can_be_relaxed_or_removed(runs, manual):
    rep = review_runs(runs, manual)
    relaxed = {"max_missed_high": 3, "max_items_per_day": 2}
    assert check_criteria(rep, relaxed) == [
        ("높음으로 와야 할 공지를 놓친 건수 ≤ 3", "3", "충족"),
        ("하루 최대 높음+보통 건수 ≤ 2", "3", "미충족"),
    ]
    assert check_criteria(rep, {}) == []


# ---------- 출력 ----------

def test_render_hides_titles_by_default_and_makes_no_recommendation(runs, manual):
    rep = review_runs(runs, manual)
    plain, full = render(rep, CUTOVER), render(rep, CUTOVER, show_titles=True)
    assert "합성 공지 C 약가" not in plain and "합성 공지 C 약가" in full
    assert "Synthetic approval D" not in plain and "Synthetic approval D" in full
    for word in ("전환하", "권장", "추천", "중요합니다"):  # 사실과 기준 충족 여부만 적는다
        assert word not in full


def test_synthetic_runs_are_flagged(tmp_path, manual):
    rep = review_runs([{"run_date": "2026-11-24", "mode": "synthetic", "items": []}], manual)
    assert "합성 데이터 실행이 포함되어 있습니다" in render(rep, CUTOVER)


def test_works_on_real_cli_output(tmp_path):
    """cli 가 쓴 items_*.json 을 그대로 읽는다 (합성 데이터 실행)."""
    from radar.cli import run

    run(ROOT / "data/synthetic/feeds", ROOT / "tests/fixtures/watchlist.toml", tmp_path, "2026-11-18", None, "2026-11-24")
    manual = tmp_path / "m.csv"
    manual.write_text("agency,title\nFDA,Interchangeable designation granted for denosumab biosimilar SYN-766\n",
                      encoding="utf-8")
    rep = review_runs(load_runs(tmp_path), load_manual(manual))
    assert rep.found["high"] == 1 and rep.missed_high == 0


# ---------- 입력 검사 ----------

def test_no_items_files_is_an_error(tmp_path):
    with pytest.raises(ValueError, match="no items_"):
        load_runs(tmp_path)


@pytest.mark.parametrize("text,match", [
    ("agency,url\nFDA,x\n", "missing columns"),
    ("agency,title,expected_priority\nFDA,x,urgent\n", r"manual\.csv:2: expected_priority"),
])
def test_bad_manual_csv_is_rejected(tmp_path, text, match):
    p = tmp_path / "manual.csv"
    p.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match=match):
        load_manual(p)


@pytest.mark.parametrize("text,match", [
    ("url,verdict\nhttps://example.org/a,maybe\n", "verdict must be"),
    ("url,title,verdict\n,,needed\n", "url or title is required"),
])
def test_bad_review_csv_is_rejected(tmp_path, text, match):
    p = tmp_path / "review.csv"
    p.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match=match):
        load_review(p)


def test_cli_prints_only(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["--reports", str(FX), "--manual", str(FX / "manual.csv"), "--review", str(FX / "review.csv")]) == 0
    assert capsys.readouterr().out.startswith("# 병행 운영 점검 — 2026-12-01 ~ 2026-12-03")
    assert list(tmp_path.iterdir()) == []
