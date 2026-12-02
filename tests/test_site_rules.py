"""홈페이지 스크립트의 규칙 구역(==RULES==)을 node 로 실행한다.

"소식 추가" 는 브라우저에서 분류하므로 파이썬 분류(radar/classify.py)와 같은 답을 내야 한다. 합성 데이터만 쓴다.
node 가 없으면 건너뛴다 (GitHub Actions 에는 있다).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from radar import site
from radar.classify import classify, extract_dates, load_watchlist, out_of_scope, rules_for_page
from radar.models import Announcement

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="node not installed")
WL = load_watchlist(os.environ["RADAR_WATCHLIST"])
FIELDS = ("topic", "molecules", "biosimilar", "score", "priority", "owner", "action", "subjects", "comment_due", "effective")
HARNESS = r"""
const fs = require('fs');
const block = fs.readFileSync(process.argv[2], 'utf8'), input = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const names = 'dayDiff addDays ddayText weekRange makeRules nextDue archived staleText datesPatch isSoon heroKey tailTitles pickHero foldSame splitLows scoreParts csvText tsvText icsText calendarUrl briefText parsePaste clipText emptyNext countLabel briefSort storeChip deadlineOpen stepPlace reviewOpen';
const T = new Function(block + '\nreturn {' + names.split(' ').join(',') + '};')();
const rx = T.makeRules(input.rules);
const arg = a => (a && a.__fn__ === 'all') ? (() => true) : a;
console.log(JSON.stringify(input.calls.map(c => (c[0].startsWith('rx.') ? rx[c[0].slice(3)] : T[c[0]]).apply(null, c.slice(1).map(arg)))));
"""


def js(tmp_path: Path, *calls: list) -> list:
    """규칙 구역의 함수를 차례로 부르고 결과 목록을 돌려준다. 예: js(tmp, ["dayDiff", "2026-11-26", "2026-12-08"])"""
    script = site.PAGE_SCRIPT
    block = script[script.index("// ==RULES=="):script.index("// ==/RULES==")]
    (tmp_path / "rules.js").write_text(block, encoding="utf-8")
    (tmp_path / "harness.js").write_text(HARNESS, encoding="utf-8")
    (tmp_path / "in.json").write_text(json.dumps({"rules": rules_for_page(WL), "calls": list(calls)}), encoding="utf-8")
    r = subprocess.run([NODE, str(tmp_path / "harness.js"), str(tmp_path / "rules.js"), str(tmp_path / "in.json")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def feed_items() -> list[dict]:
    rows = [i for f in sorted((ROOT / "data/synthetic/feeds").glob("*.json")) for i in json.loads(f.read_text(encoding="utf-8"))["items"]]
    extra = [("アダリムマブBS皮下注の効能追加", "", "JP"), ("바이오의약품 제조소 GMP 실태조사 결과 공개", "", "KR"),
             ("「동등생물의약품 평가 가이드라인」 일부개정고시(안) 행정예고", "의견제출기간: 2026. 11. 24. ~ 2026. 12. 14.", "KR"),
             ("Final guidance: interchangeability", "This guidance takes effect on 1 February 2027.", "US"),
             ("Updated fee schedule", "Comments due by December 7, 2026", "AU"), ("WHO guideline on biosimilars", "", "INT"),
             ("무허가 의약품 판매 일당 적발", "", "KR"), ("바이오의약품 허가사항 변경 안내", "", "KR"),
             ("How to Request SYN-7 for Expanded Access Use", "", "US"), ("New formulary rules to improve patient access to medicines", "", "US")]
    scope = [("식약처, 식품.의약품 등 시험.검사기관 기획 점검 실시", "KR", ""), ("식품·의약품 분야 회수 절차 안내", "KR", ""),
             ("[보도참고] 제조일자 없는 한식메주 회수 조치", "KR", ""), ("「건강기능식품에 관한 법률 시행규칙」 일부개정령(안) 입법예고", "KR", ""),
             ("「조직은행 허가 규정」 일부개정고시안 행정예고(식품의약품안전처 공고 제2026-540호)", "KR", ""),
             ("Breathing Systems Recall: Intersurgical Inc. Removes Tubes", "US", "http://www.fda.gov/medical-devices/medical-device-recalls/x"),
             ("Recall: adalimumab biosimilar autoinjector, medical device component", "US", "http://www.fda.gov/medical-devices/x"),
             ("Voluntary Nationwide Recall of Ibuprofen 800mg Tablets", "US", "http://www.fda.gov/safety/recalls/x")]
    return (rows + [{"title": t, "summary": s, "region": r} for t, s, r in extra]
            + [{"title": t, "summary": "", "region": r, "url": u} for t, r, u in scope])


def test_page_classifier_matches_python_on_every_synthetic_item(tmp_path):
    items = feed_items()
    got = js(tmp_path, *[["rx.classify", i["title"], i.get("summary", ""), i["region"], i.get("url", "")] for i in items])
    for i, g in zip(items, got):
        a = classify(Announcement(id="x", agency="", region=i["region"], published="2026-11-24", title=i["title"],
                                  summary=i.get("summary", ""), url=i.get("url", "")), WL)
        assert g == {k: getattr(a, k) for k in FIELDS}, i["title"]
    assert len(items) > 50


def test_page_date_finder_matches_python(tmp_path):
    cases = json.loads((ROOT / "tests/fixtures/dates/cases.json").read_text(encoding="utf-8"))
    got = js(tmp_path, *[["rx.extractDates", c["text"]] for c in cases])
    assert [tuple(g) for g in got] == [extract_dates(c["text"]) for c in cases] == [(c["comment_due"], c["effective"]) for c in cases]


def test_day_math(tmp_path):
    got = js(tmp_path, ["dayDiff", "2026-11-26", "2026-12-08"], ["dayDiff", "2026-12-31", "2027-01-01"], ["addDays", "2026-12-31", 1],
             ["ddayText", "2026-12-08", "2026-11-26"], ["ddayText", "2026-11-26", "2026-11-26"], ["ddayText", "2026-11-20", "2026-11-26"],
             ["weekRange", "2026-11-26"], ["weekRange", "2026-11-29"], ["weekRange", "2026-11-30"])
    assert got == [12, 1, "2027-01-01", "D-12", "D-day", "D+6", ["2026-11-23", "2026-11-29"], ["2026-11-23", "2026-11-29"], ["2026-11-30", "2026-12-06"]]


def test_next_due_ignores_past_dates_and_soon_uses_each_window(tmp_path):
    cfg = {"effective_soon_days": 30, "comment_soon_days": 14}
    got = js(tmp_path, ["nextDue", "2026-12-08", "2026-12-01", "2026-11-26"], ["nextDue", "2026-11-20", "2027-01-15", "2026-11-26"],
             ["nextDue", "2026-11-20", "", "2026-11-26"], ["isSoon", {"kind": "comment", "left": 14}, cfg], ["isSoon", {"kind": "comment", "left": 15}, cfg],
             ["isSoon", {"kind": "effective", "left": 30}, cfg], ["isSoon", None, cfg])
    assert got == [{"kind": "effective", "date": "2026-12-01", "left": 5}, {"kind": "effective", "date": "2027-01-15", "left": 50}, None,
                   True, False, True, False]


def test_hero_order_is_high_soon_then_high_then_medium_soon(tmp_path):
    def it(key, prio, score, cd="", ed=""):
        return {"key": key, "priority": prio, "score": score, "cd": cd, "ed": ed, "found": "2026-11-25"}
    items = [it("med-soon", "medium", 8, cd="2026-11-28"), it("high-12", "high", 12), it("high-soon", "high", 9, ed="2026-12-10"),
             it("low-soon", "low", 4, cd="2026-11-27"), it("high-10", "high", 10), it("med-late", "medium", 8, ed="2027-06-01")]
    (rows,) = js(tmp_path, ["pickHero", items, "2026-11-26", {"effective_soon_days": 30, "comment_soon_days": 14}, {"__fn__": "all"}])
    assert [r["item"]["key"] for r in rows] == ["high-soon", "high-12", "high-10"]
    assert rows[0]["due"] == {"kind": "effective", "date": "2026-12-10", "left": 14} and rows[1]["due"] is None
    (rows,) = js(tmp_path, ["pickHero", items[:1] + items[3:4], "2026-11-26", {"effective_soon_days": 30, "comment_soon_days": 14}, {"__fn__": "all"}])
    assert [r["item"]["key"] for r in rows] == ["med-soon"]                     # 낮음은 임박해도 맨 위 카드에 오지 않는다


def test_pasted_dates_only_overwrite_what_was_found(tmp_path):
    text = "의견제출기간: 2026. 11. 24. ~ 2026. 12. 8.\n이 고시는 2027년 1월 1일부터 시행한다."
    found, none = js(tmp_path, ["rx.extractDates", text], ["rx.extractDates", "날짜가 없는 글"])
    assert found == ["2026-12-08", "2027-01-01"] and none == ["", ""]
    got = js(tmp_path, ["datesPatch", found, None], ["datesPatch", ["", "2027-01-01"], {"comment_due": "2026-12-01"}],
             ["datesPatch", ["2026-12-08", ""], {"comment_due": "2026-12-01", "effective": "2027-03-01"}], ["datesPatch", ["", ""], {"effective": "2027-03-01"}])
    assert got == [{"comment_due": "2026-12-08", "effective": "2027-01-01"}, {"comment_due": "2026-12-01", "effective": "2027-01-01"},
                   {"comment_due": "2026-12-08", "effective": "2027-03-01"}, {"effective": "2027-03-01"}]


def test_hero_folds_the_same_event_into_one_card(tmp_path):
    """같은 기관 · 유형 · 성분 · 발행일은 한 장으로 묶고 나머지는 more 에 남긴다. 성분이 없으면 묶지 않는다."""
    def it(key, mols, topic="interchangeability", agency="FDA", published="2026-11-25", prio="high", score=12, ed=""):
        return {"key": key, "priority": prio, "score": score, "cd": "", "ed": ed, "found": "2026-11-25",
                "agency": agency, "topic": topic, "molecules": mols, "published": published}
    cfg = {"effective_soon_days": 30, "comment_soon_days": 14}
    items = [it("afl-1", ["aflibercept"]), it("afl-2", ["aflibercept"]), it("afl-3", ["aflibercept"]), it("afl-4", ["aflibercept"]),
             it("ada", ["adalimumab"], topic="other", score=9), it("afl-ema", ["aflibercept"], agency="EMA", score=11),
             it("afl-old", ["aflibercept"], published="2026-11-20", score=10),
             it("guide-1", [], topic="guidance_final", score=9), it("guide-2", [], topic="guidance_final", score=9)]
    (rows,) = js(tmp_path, ["pickHero", items, "2026-11-26", cfg, {"__fn__": "all"}])
    assert [r["item"]["key"] for r in rows] == ["afl-1", "afl-ema", "afl-old"]      # 기관이나 발행일이 다르면 다른 사건
    assert [m["key"] for m in rows[0]["more"]] == ["afl-2", "afl-3", "afl-4"] and rows[1]["more"] == []
    (rows,) = js(tmp_path, ["pickHero", items[:5] + items[7:], "2026-11-26", cfg, {"__fn__": "all"}])
    assert [r["item"]["key"] for r in rows] == ["afl-1", "ada", "guide-1"]          # 묶인 자리에 다른 일이 올라온다
    (rows,) = js(tmp_path, ["pickHero", items[7:], "2026-11-26", cfg, {"__fn__": "all"}])
    assert [r["item"]["key"] for r in rows] == ["guide-1", "guide-2"]               # 성분 없는 공지는 서로 다른 문서일 수 있어 묶지 않는다
    got = js(tmp_path, ["heroKey", items[0]], ["heroKey", items[7]], ["heroKey", it("x", ["b", "a"], ed="2026-12-01")])
    assert got == ["FDA|interchangeability|aflibercept|2026-11-25||", "", "FDA|interchangeability|a+b|2026-11-25||2026-12-01"]


def test_grouped_titles_drop_the_part_they_share_with_the_lead(tmp_path):
    lead = "FDA Purple Book: interchangeable designation on 2026-10-22 — Ahzantive (aflibercept-mrbb), reference Eylea"
    others = ["FDA Purple Book: interchangeable designation on 2026-10-22 — Enzeevu (aflibercept-abzv), reference Eylea",
              "FDA Purple Book: interchangeable designation on 2026-10-22 — Pavblu (aflibercept-ayyh), reference Eylea"]
    got = js(tmp_path, ["tailTitles", lead, others], ["tailTitles", "Approval of A", ["Approval of B"]],
             ["tailTitles", "FDA approves adalimumab-aaty", ["EMA recommends adalimumab"]],
             ["tailTitles", "Same title for both notices", ["Same title for both notices"]],
             ["tailTitles", "아달리무맙 바이오시밀러 품목허가 (가나제약)", ["아달리무맙 바이오시밀러 품목허가 (다라제약)"]])
    assert got == [["Enzeevu (aflibercept-abzv), reference Eylea", "Pavblu (aflibercept-ayyh), reference Eylea"],
                   ["Approval of B"],                       # 겹침이 16자보다 짧으면 그대로
                   ["EMA recommends adalimumab"],           # 겹치는 앞부분이 없으면 그대로
                   ["Same title for both notices"],         # 제목이 똑같으면 빈 줄을 만들지 않는다
                   ["(다라제약)"]]


def test_score_parts_split_only_when_weights_still_add_up(tmp_path):
    rules, bonus = rules_for_page(WL), {"molecule": 3, "biosimilar": 2}
    item = {"topic": "interchangeability", "region": "US", "score": 12, "molecules": ["denosumab"], "biosimilar": True}
    got = js(tmp_path, ["scoreParts", rules, bonus, item], ["scoreParts", rules, bonus, item | {"score": 13}], ["scoreParts", None, bonus, item])
    assert got[0] == [["topic", 4], ["region", 3], ["molecule", 3], ["biosimilar", 2]]
    assert got[1] == [["base", 8], ["molecule", 3], ["biosimilar", 2]]   # 가중치가 바뀐 뒤의 옛 점수는 합쳐서 보여 준다
    assert got[2] == [["base", 7], ["molecule", 3], ["biosimilar", 2]]


def test_exports_are_safe_for_excel_and_calendars(tmp_path):
    rows = [["기관", "제목"], ["FDA", 'He said "hi", ok'], ["EMA", "=SUM(A1)\n둘째 줄"]]
    ev = {"uid": "k-comment@regradar", "date": "2026-12-31", "title": "[의견 마감] FDA · Draft guidance; biosimilars, 2026", "url": "https://example.org/a?b=1&c=2"}
    csv, tsv, ics, g, o = js(tmp_path, ["csvText", rows], ["tsvText", rows], ["icsText", [ev], "20261126T000000Z"],
                             ["calendarUrl", "google", ev], ["calendarUrl", "outlook", ev])
    assert csv == '﻿기관,제목\r\nFDA,"He said ""hi"", ok"\r\nEMA,"\'=SUM(A1)\n둘째 줄"\r\n'
    assert tsv == "기관\t제목\nFDA\tHe said \"hi\", ok\nEMA\t'=SUM(A1) 둘째 줄"
    unfolded = ics.replace("\r\n ", "")
    assert "DTSTART;VALUE=DATE:20261231\r\nDTEND;VALUE=DATE:20270101\r\n" in unfolded and ics.endswith("END:VCALENDAR\r\n")
    assert "SUMMARY:[의견 마감] FDA · Draft guidance\\; biosimilars\\, 2026\r\n" in unfolded
    assert all(len(line.encode("utf-8")) <= 75 for line in ics.split("\r\n"))
    assert g.startswith("https://calendar.google.com/") and "dates=20261231/20270101" in g and "details=https%3A%2F%2Fexample.org" in g
    assert o.startswith("https://outlook.office.com/") and "startdt=2026-12-31&enddt=2027-01-01" in o


def test_brief_text_and_paste_parsing(tmp_path):
    groups = [{"name": "FDA", "rows": [{"title": "T1", "meta": "상호교체 · 영향도 높음 12점", "summary": "첫 줄\n둘째 줄", "todo": "RA · 검토", "url": "https://example.org/1"}]}]
    text, one, many, mixed = js(tmp_path, ["briefText", "[브리핑] 1건", ["핵심 하나"], groups],
                                ["parsePaste", "https://www.fda.gov/a\n"], ["parsePaste", "Draft guidance - https://www.fda.gov/a\nhttps://www.ema.europa.eu/b"],
                                ["parsePaste", "제목 줄\n본문 줄 https://example.org/x 참고\n셋째 줄"])
    assert text == "[브리핑] 1건\n\n■ 핵심\n1. 핵심 하나\n\n■ FDA (1건)\n- T1\n  상호교체 · 영향도 높음 12점\n  요약: 첫 줄 / 둘째 줄\n  할 일: RA · 검토\n  https://example.org/1\n"
    assert one == {"urls": [{"url": "https://www.fda.gov/a", "title": ""}], "body": "", "bulk": False}
    assert many["bulk"] and many["urls"] == [{"url": "https://www.fda.gov/a", "title": "Draft guidance"}, {"url": "https://www.ema.europa.eu/b", "title": ""}]
    assert not mixed["bulk"] and mixed["urls"] == [] and mixed["body"] == "제목 줄\n본문 줄 https://example.org/x 참고\n셋째 줄"


def test_address_inside_a_pasted_document_is_not_the_notice_address(tmp_path):
    """원문 안의 문장에 든 주소(의견 제출처 등)는 본문이다. 예전: 그 줄이 소식의 제목 · 주소가 됐다."""
    doc = ("Draft Guidance for Industry; Availability\nAGENCY: Example Agency.\n"
           "Federal eRulemaking Portal: https://www.regulations.gov. Follow the instructions for submitting comments.")
    inside, own_line, first_line, kr = js(
        tmp_path, ["parsePaste", doc], ["parsePaste", "제목 줄\nhttps://www.fda.gov/a\n본문 줄"],
        ["parsePaste", "Draft guidance - https://www.fda.gov/a\n본문 줄 https://example.org/x 참고\n셋째 줄"],
        ["parsePaste", "일부개정고시(안) 행정예고\n2027년 1월 30일까지 통합입법예고시스템(http://opinion.lawmaking.go.kr)을 통하여 의견 제출"])
    assert inside["urls"] == [] and inside["body"] == doc and not inside["bulk"]
    assert own_line["urls"] == [{"url": "https://www.fda.gov/a", "title": ""}] and own_line["body"] == "제목 줄\n본문 줄"
    assert first_line["urls"] == [{"url": "https://www.fda.gov/a", "title": "Draft guidance"}] and first_line["body"] == "본문 줄 https://example.org/x 참고\n셋째 줄"
    assert kr["urls"] == [] and kr["body"].startswith("일부개정고시(안) 행정예고\n2027년 1월 30일까지")


def test_title_lines_followed_by_address_lines_are_several_notices(tmp_path):
    """목록에서 복사한 "제목 줄 + 주소 줄" 묶음. 예전: 첫 주소 한 건만 들어가고 나머지 제목이 그 소식의 본문이 됐다."""
    pairs, bare, doc, tail = js(
        tmp_path, ["parsePaste", "Draft guidance A\nhttps://www.fda.gov/a\n\nGuideline B\nhttps://www.ema.europa.eu/b\nhttps://www.fda.gov/c"],
        ["parsePaste", "제목\nhttps://www.fda.gov/a"], ["parsePaste", "제목\n본문 줄\nhttps://www.fda.gov/a\nhttps://www.fda.gov/b"],
        ["parsePaste", "제목 A\nhttps://www.fda.gov/a\n제목 B\nhttps://www.fda.gov/b\n맺음말"])
    assert pairs == {"urls": [{"url": "https://www.fda.gov/a", "title": "Draft guidance A"}, {"url": "https://www.ema.europa.eu/b", "title": "Guideline B"},
                              {"url": "https://www.fda.gov/c", "title": ""}], "body": "", "bulk": True}
    assert not bare["bulk"] and bare["urls"] == [{"url": "https://www.fda.gov/a", "title": ""}] and bare["body"] == "제목"      # 주소 한 개는 한 건
    assert not doc["bulk"] and doc["body"] == "제목\n본문 줄"                                                                   # 글 줄이 연달아 오면 원문
    assert not tail["bulk"] and tail["body"] == "제목 A\n제목 B\n맺음말"                                                        # 맨 끝이 글이면 원문


def test_agency_from_pasted_text(tmp_path):
    """주소 없이 원문만 붙여넣어도 글에서 가장 먼저 나오는 기관을 고른다. 예전: 기관을 손으로 고르거나, 지난번 기관이 그대로 들어갔다."""
    got = js(tmp_path, ["rx.agencyFromText", "Draft Guidance\nAGENCY: Food and Drug Administration, HHS."],
             ["rx.agencyFromText", "At its monthly meeting, EMA’s safety committee (PRAC) reviewed the ICH guideline"],
             ["rx.agencyFromText", "식품의약품안전처 공고 제2026-000호"], ["rx.agencyFromText", "식약처는 개정안을 행정예고함"],
             ["rx.agencyFromText", "Health Canada has completed a safety review"], ["rx.agencyFromText", "The FDA and the EMA agreed"],
             ["rx.agencyFromText", "people who attended, which was held"], ["rx.agencyFromText", "World Health Organization prequalification"],
             ["rx.agencyFromText", ""])
    assert got == ["FDA", "EMA", "MFDS", "MFDS", "HC", "FDA", "", "WHO", ""]


def test_page_clips_text_like_python(tmp_path):
    from radar.feedparse import clip_text
    texts = ["short", "alpha, beta gamma", "alpha, beta gamma delta", "nospacesatallinthisverylongword", "one two  three four five six", "가나다 라마바 사아자 차카타 파하"]
    got = js(tmp_path, *[["clipText", t, n] for t in texts for n in (12, 17, 20)])
    assert got == [clip_text(t, n) for t in texts for n in (12, 17, 20)]
    assert got[texts.index("alpha, beta gamma delta") * 3] == "alpha, beta…"


def test_pasted_body_keeps_dates_found_after_the_cut(tmp_path):
    """예전: 앞 600자만 남겨서, 미리보기에 뜬 의견 마감일 · 시행일이 저장한 뒤 사라졌다."""
    title, filler = "Draft Guidance for Industry; Availability", "The agency is announcing the availability of a draft guidance for industry. " * 9
    long = (f"{title}\nSUMMARY: {filler}\nDATES: Submit either electronic or written comments on the draft guidance by January 19, 2027.\n"
            "The guidance is effective March 1, 2027.")
    at_cut = "가" * 580 + " 의견 제출 기한 2027. 1. 30.까지\n" + "나" * 40          # 600자 한도가 날짜 가운데에 걸린다
    short = f"{title}\nComments are due by January 19, 2027."
    kept, kept_cut, kept_short, dates, dates_cut, cls = js(
        tmp_path, ["rx.keepBody", title, long, 600], ["rx.keepBody", "제목", at_cut, 600], ["rx.keepBody", title, short, 600],
        ["rx.extractDates", f"{title} {long}"], ["rx.extractDates", f"제목 {at_cut}"], ["rx.classify", title, long, "US", ""])
    assert len(long) > 600 and extract_dates(f"{title} {long}") == ("2027-01-19", "2027-03-01") == tuple(dates)
    assert kept.endswith("…\n의견 마감 2027-01-19 · 시행 2027-03-01") and len(kept.split("\n의견 마감")[0]) <= 600
    assert extract_dates(f"{title} {kept}") == ("2027-01-19", "2027-03-01")          # 남긴 글을 파이썬이 다시 읽어도 같다
    assert tuple(dates_cut) == ("2027-01-30", "") == extract_dates(f"제목 {kept_cut}")
    assert kept_short == short                                                       # 한도 안의 글은 그대로
    again = js(tmp_path, ["rx.classify", title, kept, "US", ""])[0]
    assert (again["comment_due"], again["effective"]) == (cls["comment_due"], cls["effective"])


def test_agency_from_url(tmp_path):
    got = js(tmp_path, ["rx.agencyFromUrl", "https://www.fda.gov/drugs/x"], ["rx.agencyFromUrl", "https://recalls-rappels.canada.ca/en/a"],
             ["rx.agencyFromUrl", "https://www.mfds.go.kr/brd/m_99/view.do?seq=1"], ["rx.agencyFromUrl", "https://notfda.gov.example.org/"],
             ["rx.agencyFromUrl", "not a url"], ["rx.agencyFromUrl", "https://database.ich.org/sites/x.pdf"])
    assert got == ["FDA", "HC", "MFDS", "", "", "ICH"]


def test_page_scope_by_feed_section_matches_python(tmp_path):
    """피드의 분류 칸으로 가리는 범위 밖 판정도 페이지와 파이썬이 같은 답을 낸다."""
    body, url = "Recall due to a risk of leakage.", "https://example.org/alert-recall/x"
    cases = [("SYN infusion pump", "Medical devices"), ("SYN infusion pump", "Drugs"), ("SYN infusion pump", ""),
             ("SYN adalimumab autoinjector", "Medical devices")]
    got = js(tmp_path, *[["rx.classify", t, body, "CA", url, s] for t, s in cases], *[["rx.outOfScope", t, url, s] for t, s in cases],
             ["rx.sectionOut", "Medical devices"], ["rx.sectionOut", ""])
    for (t, s), g in zip(cases, got):
        a = classify(Announcement(id="x", agency="HC", region="CA", published="2026-11-25", title=t, summary=body, url=url, section=s), WL)
        assert g == {k: getattr(a, k) for k in FIELDS}, (t, s)
    assert got[len(cases):] == [out_of_scope(t, url, WL["scope"], s) for t, s in cases] + [True, False]
    assert got[0]["priority"] == "low" and got[1]["priority"] == "medium"


def test_list_folds_the_same_event_into_one_card(tmp_path):
    """목록도 같은 기관 · 유형 · 성분 · 발행일을 한 장으로 묶는다. 순서는 먼저 나온 소식 기준이고, 성분 없는 소식은 묶지 않으며 빠지는 소식은 없다."""
    def it(key, mols, agency="FDA", topic="interchangeability", published="2026-11-25"):
        return {"key": key, "agency": agency, "topic": topic, "molecules": mols, "published": published, "cd": "", "ed": ""}
    rows = [it("afl-1", ["aflibercept"]), it("n-1", []), it("afl-2", ["aflibercept"]), it("ada", ["adalimumab"]), it("n-2", []),
            it("afl-ema", ["aflibercept"], agency="EMA"), it("afl-3", ["aflibercept"]), it("afl-old", ["aflibercept"], published="2026-11-20")]
    (groups,) = js(tmp_path, ["foldSame", rows])
    assert [(g["item"]["key"], [m["key"] for m in g["more"]]) for g in groups] == [
        ("afl-1", ["afl-2", "afl-3"]), ("n-1", []), ("ada", []), ("n-2", []), ("afl-ema", []), ("afl-old", [])]
    assert sum(1 + len(g["more"]) for g in groups) == len(rows)
    assert js(tmp_path, ["foldSame", []]) == [[]]


def test_stale_text_flags_a_stopped_collection(tmp_path):
    """마지막 수집이 기준 시간보다 오래되면 "수집 지연" 을 띄운다: 48시간 전까지는 시간, 그 뒤는 일. 기준이 0 이거나 시각을 못 읽으면 띄우지 않는다."""
    built = "2026-11-27 23:39 UTC"
    def at(day, hour, minute=0):
        return int(datetime(2026, 11, day, hour, minute, tzinfo=timezone.utc).timestamp() * 1000)
    got = js(tmp_path, ["staleText", built, at(28, 17, 39), 26], ["staleText", built, at(29, 1, 39), 26], ["staleText", built, at(29, 2, 39), 26],
             ["staleText", built, at(29, 23, 38), 26], ["staleText", built, at(29, 23, 39), 26], ["staleText", built, at(30, 2, 54), 26],
             ["staleText", built, at(30, 2, 54), 0], ["staleText", "", at(30, 2, 54), 26], ["staleText", built, at(27, 20, 0), 26])
    assert got == ["", "", "수집 지연 27시간", "수집 지연 47시간", "수집 지연 2일", "수집 지연 2일", "", "", ""]


def test_page_recall_type_matches_python(tmp_path):
    """회수 유형: 제목의 회수 표현 · 본문의 회수 표현 · 안전성 경보 · 범위 밖(의료기기) 모두 페이지("소식 추가")와 파이썬이 같은 답을 낸다."""
    url = "https://example.org/alert-recall/x"
    cases = [("SYN Senna: Affected lot may contain foreign matter", "Affected lot may contain foreign matter.", "", "safety"),
             ("SYN Holdings, LLC Issues Recall and Consumer Safety Alert", "", "", ""),
             ("SYN-12 Powder USP: Deficiencies in Good Manufacturing Practices", "Quality concerns of affected lots.", "", ""),
             ("Health agency warns of rare risk of vision loss with SYN drugs", "", "", "safety"),
             ("SYN infusion pump recall", "", "Medical devices", "safety")]
    got = js(tmp_path, *[["rx.classify", t, body, "CA", url, s, dt] for t, body, s, dt in cases])
    for (t, body, s, dt), g in zip(cases, got):
        a = classify(Announcement(id="x", agency="HC", region="CA", published="2026-12-01", title=t, summary=body, url=url,
                                  section=s, default_topic=dt), WL)
        assert g == {k: getattr(a, k) for k in FIELDS}, t
    assert [g["topic"] for g in got] == ["recall", "recall", "recall", "safety", "other"]
    assert (got[0]["owner"], got[0]["action"]) == tuple(WL["topics"]["recall"][1:]) and got[0]["score"] == got[3]["score"]


def test_page_feed_default_topic_matches_python(tmp_path):
    """피드 기본 유형(유형 단어가 없을 때만, 범위 밖 규칙보다 먼저)도 페이지와 파이썬이 같은 답을 낸다."""
    body, url = "Quality concerns were reported.", "https://example.org/alert-recall/x"
    cases = [("SYN-12 Crystalline Powder USP: quality concerns", "", "safety"), ("SYN-12 Crystalline Powder USP: quality concerns", "", ""),
             ("Health agency approves SYN-9 for a new indication", "", "safety"), ("SYN infusion pump", "Medical devices", "safety")]
    got = js(tmp_path, *[["rx.classify", t, body, "CA", url, s, dt] for t, s, dt in cases])
    for (t, s, dt), g in zip(cases, got):
        a = classify(Announcement(id="x", agency="HC", region="CA", published="2026-11-27", title=t, summary=body, url=url,
                                  section=s, default_topic=dt), WL)
        assert g == {k: getattr(a, k) for k in FIELDS}, (t, s, dt)
    assert [g["topic"] for g in got] == ["safety", "other", got[2]["topic"], "other"] and got[2]["topic"] != "safety"


def test_page_reads_feed_type_before_body_like_python(tmp_path):
    """제목 → 피드 · 문서 종류 → 본문 순서, 기본 유형 "other", "request for information" 도 페이지와 파이썬이 같은 답을 낸다."""
    url, safe, appr = "https://example.org/doc", "The amendments do not change safety requirements.", "Conduct relating to an approved drug product."
    cases = [("SYN Testing Terminology", safe, "guidance_final", "guidance_final"),                                 # 전: safety
             ("SYN Testing Terminology", safe, "", "safety"),                                                       # 기본 유형이 없으면 본문
             ("SYN Person; Final Debarment Order", appr, "other", "other"),                                         # 전: approval
             ("SYN Framework; Public Meeting; Request for Information and Comments", "", "", "guidance_draft"),     # 전: other
             ("SYN Design and Safety Considerations; Request for Information", "", "other", "guidance_draft")]      # 전: safety
    got = js(tmp_path, *[["rx.classify", t, body, "US", url, "", dt] for t, body, dt, _ in cases])
    for (t, body, dt, topic), g in zip(cases, got):
        a = classify(Announcement(id="x", agency="FDA", region="US", published="2026-12-01", title=t, summary=body, url=url, default_topic=dt), WL)
        assert a.topic == topic, t
        assert g == {k: getattr(a, k) for k in FIELDS}, t


def test_briefing_order_is_grade_then_deadline_then_score(tmp_path):
    """브리핑 순서(맨 앞 3건이 "핵심"): 등급이 먼저다. 같은 등급 안에서는 임박한 일정, 그다음 점수. 임박하지 않은 일정은 순서에 영향이 없다."""
    cfg = {"comment_soon_days": 14, "effective_soon_days": 30}
    due = lambda left: {"kind": "comment", "left": left, "date": "2026-12-08"}
    low_soon = {"priority": "low", "score": 4, "due": due(7)}
    mid_late = {"priority": "medium", "score": 7, "due": due(30)}
    mid_soon = {"priority": "medium", "score": 6, "due": due(10)}
    mid_none = {"priority": "medium", "score": 8, "due": None}
    high_none = {"priority": "high", "score": 12, "due": None}
    got = js(tmp_path, ["briefSort", low_soon, mid_late, cfg], ["briefSort", mid_soon, mid_late, cfg], ["briefSort", mid_none, mid_late, cfg],
             ["briefSort", high_none, mid_soon, cfg], ["briefSort", mid_late, mid_late, cfg])
    assert got[0] > 0                 # 전: 마감이 가까운 낮음 고시가 보통 초안보다 앞 (핵심에 실림)
    assert got[1] < 0                 # 같은 등급이면 임박한 일정이 먼저
    assert got[2] < 0                 # 둘 다 임박하지 않으면 점수
    assert got[3] < 0 and got[4] == 0


def test_consult_count_also_says_how_many_close_soon(tmp_path):
    """첫 화면 숫자 "의견 마감 임박 4" 를 누르면 "의견수렴 중" 16건이 열린다. 건수 옆에 그 4건을 같이 적는다. 다른 화면과 0건일 때는 건수만."""
    got = js(tmp_path, ["countLabel", 16, "consult", 4, 14], ["countLabel", 16, "consult", 0, 14], ["countLabel", 54, "new", 4, 14],
             ["countLabel", 0, "consult", 0, 14], ["countLabel", 3, "consult", 3, 7])
    assert got == ["16건 · 14일 안 마감 4건", "16건", "54건", "0건", "3건 · 7일 안 마감 3건"]


def test_archived_moves_only_old_notices_with_nothing_pending(tmp_path):
    """보관: 확인한 지 정한 일수가 지난 소식만. 새 소식 · 일정이 남은 소식 · "조치 필요" 는 그대로 두고, 0 이면 아무것도 내리지 않는다."""
    today = "2027-01-10"
    def it(found, fresh=False, due=None):
        return {"found": found, "fresh": fresh, "due": due}
    got = js(tmp_path, ["archived", it("2026-12-10"), today, 30, "new"],                     # 31일 지남
             ["archived", it("2026-12-11"), today, 30, "new"],                               # 딱 30일: 아직
             ["archived", it("2026-11-25"), today, 30, "seen"], ["archived", it("2026-11-25"), today, 30, "na"],
             ["archived", it("2026-11-25"), today, 30, "action"],                            # 조치 필요는 남긴다
             ["archived", it("2026-11-25", due={"kind": "effective", "date": "2027-03-01", "left": 50}), today, 30, "new"],   # 일정이 남음
             ["archived", it("2026-11-25", fresh=True), today, 30, "new"],                   # 새 소식
             ["archived", it("2026-11-25"), today, 0, "new"], ["archived", it("2026-11-25"), today, 60, "new"])
    assert got == [True, False, True, True, False, False, False, False, False]
    high = {"found": "2026-11-25", "fresh": False, "due": None, "priority": "high"}
    got = js(tmp_path, ["archived", high, today, 30, "new", True],      # 검토 기록을 쓰는데 아무도 확인하지 않은 높음: 남긴다
             ["archived", high, today, 30, "seen", True], ["archived", high, today, 30, "new", False],   # 확인했거나, 검토 기록이 없는 화면이면 날짜대로
             ["archived", dict(high, priority="medium"), today, 30, "new", True])
    assert got == [False, True, True, True]


def test_first_screen_folds_low_notices_into_one_row(tmp_path):
    """첫 화면: 보통 이상은 카드, 낮음은 "낮음 n건" 한 줄. 전부 낮음이거나 낮음이 없거나 거르기 중이면 나누지 않는다. 묶인 소식도 건수에 센다."""
    def g(key, prio, scoped=False, more=()):
        return {"item": {"key": key, "priority": prio, "scoped": scoped}, "more": [{"key": m, "priority": prio, "scoped": scoped} for m in more]}
    mixed = [g("h", "high"), g("l1", "low", True, more=("l1b",)), g("m", "medium"), g("l2", "low")]
    on, off, lows_only, none_low = js(tmp_path, ["splitLows", mixed, True], ["splitLows", mixed, False],
                                      ["splitLows", [g("a", "low"), g("b", "low")], True], ["splitLows", [g("a", "high")], True])
    assert [x["item"]["key"] for x in on["main"]] == ["h", "m"] and [x["item"]["key"] for x in on["lows"]] == ["l1", "l2"]
    assert (on["n"], on["scoped"]) == (3, 2)
    assert len(off["main"]) == 4 and off["lows"] == []                 # 거르기 · 검색 중이거나 첫 화면이 아니면 그대로
    assert len(lows_only["main"]) == 2 and lows_only["lows"] == []     # 전부 낮음이면 카드로 보여 준다 (첫 화면이 비지 않게)
    assert len(none_low["main"]) == 1 and none_low["lows"] == []



def test_empty_new_view_points_to_past_notices(tmp_path):
    """새 소식이 0건인 날: 지난 소식이 있으면 그리로 가는 버튼 이름을 준다. 다른 화면이거나 지난 소식도 없으면 주지 않는다."""
    got = js(tmp_path, ["emptyNext", "new", 127], ["emptyNext", "new", 0], ["emptyNext", "past", 127], ["emptyNext", "soon", 3])
    assert got == ["지난 소식 127건 보기", "", "", ""]


def test_store_chip_says_where_records_go(tmp_path):
    """기록 위치 표시: 팀 기록을 볼 수만 있는 사람에게 "팀 공유" 라고만 하지 않는다 (그 사람의 저장은 브라우저에 남는다)."""
    got = js(tmp_path, ["storeChip", False, True, True], ["storeChip", True, False, True], ["storeChip", True, True, True],
             ["storeChip", True, True, False])
    assert got == ["불러오는 중", "이 브라우저 기록", "팀 공유", "팀 공유 · 보기"]


def test_guidance_titles_without_a_state_word_are_guidance(tmp_path):
    """문서 이름만 있는 가이던스 제목도 가이던스로 잡는다 (실제 수집에서 "가이드라인 2종 제정" 이 기타 · 낮음이었다).
    초안은 초안으로, 대체된 옛 판과 범위 밖(의료기기)은 기타로 남는다. 페이지와 파이썬이 같은 답을 낸다."""
    cases = [("KR", "[보도참고] 식약처, 합성의약품 GMP 이행지원 가이드라인 2종 제정", "guidance_final", "medium"),
             ("KR", "식약처, 합성바이오의약품 품질평가 가이드라인 발간", "guidance_final", "medium"),
             ("KR", "식약처, 합성의약품 심사 가이드라인 마련", "guidance_final", "medium"),
             ("KR", "식약처, 합성의약품 품질평가 가이드라인 개정안 마련", "guidance_draft", "medium"),       # 초안이 먼저
             ("KR", "[보도참고] 식약처, 합성초음파자극시스템 심사 가이드라인 마련", "other", "low"),          # 범위 밖(의료기기)
             ("EU", "Guideline on synthetic quality requirements for SYN products", "guidance_final", "medium"),
             ("EU", "Implementation of the SYN voucher - Guidance on scientific considerations", "guidance_final", "medium"),
             ("EU", "Reflection paper on a tailored approach for SYN development", "guidance_final", "medium"),
             ("EU", "Draft guideline on synthetic quality requirements for SYN products", "guidance_draft", "medium"),
             ("EU", "Guideline on synthetic signal management: Module IX (superseded)", "other", "low")]
    url = "https://example.org/doc"
    got = js(tmp_path, *[["rx.classify", t, "", r, url, "", ""] for r, t, _, _ in cases])
    for (r, t, topic, priority), g in zip(cases, got):
        a = classify(Announcement(id="x", agency="MFDS" if r == "KR" else "EMA", region=r, published="2026-11-30", title=t, summary="", url=url), WL)
        assert (a.topic, a.priority) == (topic, priority), t
        assert g == {k: getattr(a, k) for k in FIELDS}, t


def test_page_reads_federal_register_dates_and_document_type_like_python(tmp_path):
    """연방관보 문서: 요약 끝의 날짜 문장과 문서 종류가 준 기본 유형을 페이지와 파이썬이 똑같이 읽는다."""
    url = "https://example.org/documents/2026-90005"
    cases = [("SYN Presentation Requirements for Biological Products", "Synthetic abstract. Comments close on 2027-02-22.", "Proposed Rule", "guidance_draft"),
             ("SYN Records Amendments for Biological Products", "Effective on 2026-12-21.", "Rule", "guidance_final"),
             ("SYN-101 Biosimilar Development Considerations; Draft Guidance for Industry; Availability",
              "Synthetic abstract. Comments close on 2027-01-26. Effective on 2027-03-01.", "Notice", ""),
             ("Medical Devices; SYN Devices; Classification of the SYN Imaging System", "Effective on 2026-12-28.", "Rule", "guidance_final")]
    got = js(tmp_path, *[["rx.classify", t, s, "US", url, sec, dt] for t, s, sec, dt in cases])
    for (t, s, sec, dt), g in zip(cases, got):
        a = classify(Announcement(id="x", agency="FDA", region="US", published="2026-11-27", title=t, summary=s, url=url,
                                  section=sec, default_topic=dt), WL)
        assert g == {k: getattr(a, k) for k in FIELDS}, t
    assert [(g["topic"], g["comment_due"], g["effective"]) for g in got] == [
        ("guidance_draft", "2027-02-22", ""), ("guidance_final", "", "2026-12-21"),
        ("guidance_draft", "2027-01-26", "2027-03-01"), ("other", "", "2026-12-28")]


def test_deadline_menus_count_open_dates_in_scope_only(tmp_path):
    """날짜 메뉴 · 첫 화면 숫자: 날짜가 남았고(기간이 있으면 그 안) 범위 밖이 아닌 소식만 센다."""
    today = "2026-11-30"
    got = js(tmp_path, ["deadlineOpen", "2026-12-07", today, 14, False], ["deadlineOpen", "2026-12-07", today, 14, True],   # 범위 밖
             ["deadlineOpen", "2026-11-30", today, 14, False], ["deadlineOpen", "2026-11-29", today, 14, False],              # 오늘 / 어제
             ["deadlineOpen", "2026-12-15", today, 14, False], ["deadlineOpen", "2027-03-08", today, None, False],            # 기간 밖 / 기간 없음
             ["deadlineOpen", "", today, None, False])
    assert got == [True, False, True, False, False, True, False]


def test_draft_only_feed_makes_final_looking_guidance_a_draft(tmp_path):
    """초안만 싣는 피드(의견수렴 목록 · 규칙안): 제목이 최종 가이던스로 읽혀도 초안이다. 다른 유형과 범위 밖은 그대로. 페이지와 파이썬이 같다."""
    url = "https://example.org/doc"
    cases = [("Implementation of the SYN voucher - Guidance on scientific considerations", "guidance_draft", "guidance_draft"),
             ("Implementation of the SYN voucher - Guidance on scientific considerations", "", "guidance_final"),
             ("SYN outline of information on capacity to supply", "guidance_draft", "guidance_draft"),          # 유형 단어 없음 → 기본 유형
             ("Draft guideline on SYN risk assessment", "guidance_draft", "guidance_draft"),
             ("SYN Pharma recalls one lot of SYN-12 injection", "guidance_draft", "recall"),                    # 다른 유형은 그대로
             ("Guideline on veterinary SYN residue studies", "guidance_draft", "other"),                        # 범위 밖
             ("SYN Records Amendments; Guidance for Industry", "guidance_final", "guidance_final")]
    got = js(tmp_path, *[["rx.classify", t, "", "EU", url, "", dt] for t, dt, _ in cases])
    for (t, dt, topic), g in zip(cases, got):
        a = classify(Announcement(id="x", agency="EMA", region="EU", published="2026-12-01", title=t, summary="", url=url, default_topic=dt), WL)
        assert a.topic == topic, t
        assert g == {k: getattr(a, k) for k in FIELDS}, t


def test_step_place_keeps_going_after_the_open_notice_leaves_the_list(tmp_path):
    """서랍의 이전 · 다음: 열린 소식이 검토 표시로 목록에서 빠지면, 빠진 자리로 올라온 소식이 "다음" 이다 (닫고 다시 열지 않는다)."""
    keys = ["a", "b", "c", "d"]
    got = js(tmp_path, ["stepPlace", keys, "a", None], ["stepPlace", keys, "c", None], ["stepPlace", keys, "d", None],
             ["stepPlace", ["b", "c", "d"], "a", {"key": "a", "at": 0}],      # 첫 소식이 빠짐: 다음 = 새 첫 소식, 이전 없음
             ["stepPlace", ["a", "b", "d"], "c", {"key": "c", "at": 2}],      # 가운데가 빠짐: 다음 = 그 자리로 올라온 d, 이전 = b
             ["stepPlace", ["a", "b", "c"], "d", {"key": "d", "at": 3}],      # 마지막이 빠짐: 다음 없음, 이전 = c
             ["stepPlace", [], "a", {"key": "a", "at": 0}],                   # 하나 남은 소식이 빠짐: 갈 곳 없음
             ["stepPlace", keys, "x", {"key": "a", "at": 0}],                 # 목록에 있던 적 없는 소식(맨 위 카드로 연 것): 꺼 둔다
             ["stepPlace", keys, "x", None])
    assert got[:3] == [{"at": 0, "prev": -1, "next": 1, "gone": False}, {"at": 2, "prev": 1, "next": 3, "gone": False},
                       {"at": 3, "prev": 2, "next": -1, "gone": False}]
    assert got[3:7] == [{"at": -1, "prev": -1, "next": 0, "gone": True}, {"at": -1, "prev": 1, "next": 2, "gone": True},
                        {"at": -1, "prev": 2, "next": -1, "gone": True}, {"at": -1, "prev": -1, "next": -1, "gone": True}]
    assert got[7] == got[8] == {"at": -1, "prev": -1, "next": -1, "gone": False}


def test_review_open_is_medium_or_higher_with_no_review_mark(tmp_path):
    """"미확인" 화면 · 숫자: 보통 이상이고 검토 표시가 아직 없는 소식만. 낮음과 표시한 소식(확인함 · 조치 필요 · 해당 없음)은 아니다."""
    got = js(tmp_path, ["reviewOpen", "high", "new"], ["reviewOpen", "medium", "new"], ["reviewOpen", "low", "new"],
             ["reviewOpen", "high", "seen"], ["reviewOpen", "medium", "action"], ["reviewOpen", "medium", "na"])
    assert got == [True, True, False, False, False, False]
