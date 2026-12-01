"""RSS/Atom 파서 테스트. 모든 피드는 tests/fixtures/feeds 의 합성 XML 이며 네트워크에 접속하지 않는다."""
from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from radar.cli import run
from radar.feedparse import SECTION_MAX_CHARS, SUMMARY_MAX_CHARS, clean_text, clip_text, normalize_date, parse_feed, to_utf8
from radar.sources import RSSSource

ROOT = Path(__file__).resolve().parents[1]
FX = Path(__file__).resolve().parent / "fixtures" / "feeds"
TODAY = "2026-11-24"


def parse(name: str, **kw):
    return parse_feed((FX / name).read_bytes(), "SYN", "US", fetched_on=TODAY, **kw)


# ---------- 1-1 날짜 ----------

@pytest.mark.parametrize("raw,expected", [
    ("Wed, 18 Nov 2026 09:00:00 GMT", "2026-11-18"),
    # 미국 동부 11-23 22:30 = KST 11-24 12:30. 독자 기준(KST) 날짜로 맞춘다.
    ("Mon, 23 Nov 2026 22:30:00 -0500", "2026-11-24"),
    ("2026-11-23T16:30:00+01:00", "2026-11-24"),
    ("2026-11-20T23:30:00Z", "2026-11-21"),
    ("2026-11-22T10:00:00+09:00", "2026-11-22"),
    ("2026-11-21 14:00:00", "2026-11-21"),  # 시간대 없음: 적힌 날짜 그대로
    ("2026.11.19", "2026-11-19"),
    ("2026/11/9", "2026-11-09"),
    ("sometime next week", None),
    ("2026.13.45", None),
    ("", None),
    (None, None),
])
def test_normalize_date(raw, expected):
    assert normalize_date(raw) == expected


def test_unparseable_date_falls_back_to_fetch_date_and_is_flagged():
    items = {a.title: a for a in parse("bad_dates.xml")}
    for title in ("Garbage date notice", "Missing date notice"):
        assert items[title].published == TODAY
        assert items[title].date_estimated is True
    assert items["Dotted date notice"].published == "2026-11-19"
    assert items["Dotted date notice"].date_estimated is False


def test_published_is_always_iso():
    for f in FX.glob("*.xml"):
        if f.name == "broken.xml":  # 실패 격리 테스트용으로 일부러 깨뜨린 파일
            continue
        hint = "euc-kr" if "no_decl" in f.name else None
        for a in parse(f.name, charset_hint=hint):
            assert normalize_date(a.published) == a.published, (f.name, a.published)


# ---------- 1-2 형식 ----------

def test_rss2_fields():
    a = parse("rss2_basic.xml")[0]
    assert a.title == "Marketing authorisation granted for adalimumab biosimilar SYN-901"
    assert a.url == "https://example.org/syn/901"
    assert a.summary == "[SYNTHETIC] Fictional approval notice."
    assert (a.agency, a.region) == ("SYN", "US")


def test_atom_link_prefers_alternate_and_html_summary_is_cleaned():
    first, second = parse("atom_basic.xml")
    assert first.url == "https://example.org/syn/801"
    assert first.summary == "[SYNTHETIC] Fictional draft paper."
    assert first.published == "2026-11-24"  # published 가 updated 보다 우선
    assert second.url == "https://example.org/syn/802"
    assert second.published == "2026-11-21"  # published 가 없으면 updated


def test_rss1_rdf_with_dc_date():
    (a,) = parse("rss1_rdf_dc_date.xml")
    assert a.title == "Recall notice: SYN-701 prefilled syringe lot"
    assert a.published == "2026-11-22"
    assert a.url == "https://example.org/syn/701"


def test_html_and_double_escaped_entities_are_removed():
    a, long_item = parse("html_description.xml")
    assert a.title == "Safety communication: updated labeling & warnings for SYN-601"
    assert a.summary == "[SYNTHETIC] Fictional safety notice & update."
    assert "<" not in a.summary and "&nbsp;" not in a.summary
    assert len(long_item.summary) == SUMMARY_MAX_CHARS


def test_clean_text_collapses_whitespace():
    assert clean_text("<p>a&nbsp;&nbsp;b</p>\n\n<br>c") == "a b c"
    assert clean_text(None) == ""


def test_clip_text_ends_at_a_word_and_says_it_was_cut():
    """긴 글은 낱말 가운데가 아니라 낱말 사이에서 끊고 "…" 를 붙인다. 짧은 글은 그대로, 결과는 길이 한도를 넘지 않는다."""
    assert clip_text("short text", 20) == "short text"
    assert clip_text("the agency is issuing a rule", 20) == "the agency is…"                 # 전: "the agency is issuin"
    assert clip_text("alpha, beta gamma", 12) == "alpha, beta…" and clip_text("alpha, beta gamma", 8) == "alpha…"
    long = "word " * 400
    assert len(clip_text(long)) <= SUMMARY_MAX_CHARS and clip_text(long).endswith("word…")
    assert clip_text("가" * 30, 10) == "가" * 9 + "…"                                          # 공백이 없는 글은 한도에 맞춰 자른다


def test_item_without_title_is_kept():
    titles = [a.title for a in parse("bad_dates.xml")]
    assert "(제목 없음)" in titles


@pytest.mark.parametrize("name,hint", [("euc_kr.xml", None), ("euc_kr_no_decl.xml", "euc-kr")])
def test_euc_kr_feed(name, hint):
    (a,) = parse(name, charset_hint=hint)
    assert a.title == "트라스투주맙 제제 허가사항 변경 지시 (합성 SYN-401)"
    assert a.summary == "[SYNTHETIC] 가상의 안전성 공지입니다."


def test_euc_kr_declared_feed_with_cp949_only_char():
    """EUC-KR 로 선언했지만 CP949 확장 글자(예: 똠)가 섞인 피드도 읽는다."""
    xml = '<?xml version="1.0" encoding="EUC-KR"?><rss><channel><item><title>똠양 합성 공지</title></item></channel></rss>'
    data = xml.encode("cp949")
    with pytest.raises(UnicodeDecodeError):
        data.decode("euc-kr")  # 엄격한 EUC-KR 로는 깨지는 바이트임을 먼저 확인
    (a,) = parse_feed(data, "MFDS", "KR", fetched_on=TODAY)
    assert a.title == "똠양 합성 공지"


def test_euc_kr_without_declaration_or_hint_raises():
    """인코딩을 알 수 없으면 조용히 깨진 글자를 만들지 않고 실패한다."""
    with pytest.raises(UnicodeDecodeError):
        parse("euc_kr_no_decl.xml")


def test_unknown_encoding_raises():
    with pytest.raises(LookupError):
        to_utf8(b'<?xml version="1.0" encoding="no-such-codec"?><rss/>')


def test_utf8_passthrough_is_unchanged():
    data = (FX / "rss2_basic.xml").read_bytes()
    assert to_utf8(data) is data


def test_malformed_xml_raises():
    with pytest.raises(ET.ParseError):
        parse_feed(b"<rss><channel><item><title>broken", "SYN", "US", fetched_on=TODAY)


# ---------- 1-3 식별자 ----------

def test_id_priority_guid_then_link_then_hash():
    guid_item, link_item, bare_item = parse("rss2_basic.xml")
    assert guid_item.id == "syn-guid-901"
    assert link_item.id == "https://example.org/syn/902"
    assert len(bare_item.id) == 16 and bare_item.url == ""
    assert parse("rss2_basic.xml")[2].id == bare_item.id  # 해시는 결정적
    assert parse("atom_basic.xml")[0].id == "urn:example:entry:801"


# ---------- RSSSource (file:// 로만, 외부 네트워크 없음) ----------

def test_rss_source_reads_file_url():
    src = RSSSource("MFDS", "KR", (FX / "euc_kr.xml").as_uri(), language="ko")
    (a,) = src.fetch(fetched_on=TODAY)
    assert (a.agency, a.region, a.language) == ("MFDS", "KR", "ko")
    assert a.title.startswith("트라스투주맙")


# ---------- --since 필터가 RSS 날짜에서도 동작 ----------

def test_since_filter_works_on_parsed_rss_dates():
    items = parse("rss2_basic.xml")
    kept = [a.title for a in items if a.published >= "2026-11-18"]
    assert "Older synthetic notice outside the window" not in kept
    assert len(kept) == 2


def test_default_cli_path_is_still_synthetic(tmp_path):
    """기본 실행 경로는 합성 JSON 만 읽는다 (RSSSource 미사용)."""
    items = run(ROOT / "data/synthetic/feeds", ROOT / "tests/fixtures/watchlist.toml", tmp_path,
                "2026-11-18", None, TODAY)
    assert items and all(a.url.startswith("https://example.org/") for a in items)
    assert not any(a.date_estimated for a in items)


# ---------- 날짜를 못 읽은 항목의 다이제스트 표시 ----------

def test_digest_marks_estimated_dates():
    from radar.classify import classify, load_watchlist
    from radar.digest import to_html, to_markdown

    wl = load_watchlist(ROOT / "tests/fixtures/watchlist.toml")
    items = [classify(a, wl) for a in parse("bad_dates.xml")]
    md, page = to_markdown(items, TODAY), to_html(items, TODAY)
    assert md.count("(수집일 기준)") == 2
    assert page.count("(수집일 기준)") == 2
    assert "2026-11-19 (수집일 기준)" not in md


def test_feed_section_is_read_from_category_or_creator():
    """피드가 항목에 붙인 분류 칸: RSS category, 없으면 dc:creator. 둘 다 없으면 빈 값."""
    xml = ('<?xml version="1.0" encoding="UTF-8"?><rss xmlns:dc="http://purl.org/dc/elements/1.1/"><channel>'
           '<item><title>SYN pump lot recall</title><dc:creator>Medical devices</dc:creator></item>'
           '<item><title>SYN tablet lot recall</title><category> Drugs </category><dc:creator>Someone</dc:creator></item>'
           '<item><title>SYN notice</title></item></channel></rss>')
    a, b, c = parse_feed(xml.encode("utf-8"), "SYN", "CA", fetched_on=TODAY)
    assert (a.section, b.section, c.section) == ("Medical devices", "Drugs", "")
    (long, *_) = parse_feed(xml.replace("Medical devices", "M" * 200).encode("utf-8"), "SYN", "CA", fetched_on=TODAY)
    assert len(long.section) == SECTION_MAX_CHARS
