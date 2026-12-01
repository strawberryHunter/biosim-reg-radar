"""연방관보(Federal Register) API 수집 테스트.

fixture(tests/fixtures/federalregister/)는 실제 응답의 **구조**만 따라 만든 합성 데이터다. 문서 · 번호 · 주소는 지어낸 것이다.
네트워크에 접속하지 않는다 (가짜 opener 만 사용).
"""
from __future__ import annotations

import io
import json
import urllib.error
from email.message import Message
from pathlib import Path

import pytest

from radar import cli
from radar.classify import classify, load_watchlist
from radar.fedreg import (MAX_PAGES, FederalRegisterSource, comment_close, dates_sentence, doc_to_announcement, parse_documents,
                          query_urls)
from radar.fetch import RetryPolicy
from radar.models import Announcement, DigestMeta
from radar.sources import collect, load_sources

ROOT = Path(__file__).resolve().parents[1]
FX = Path(__file__).resolve().parent / "fixtures" / "federalregister"
WL = load_watchlist(ROOT / "tests/fixtures/watchlist.toml")
BASE = "https://example.org/api/v1/documents.json?conditions[agencies][]=synthetic-agency"
TODAY = "2026-11-30"
RECENT, OPEN = "conditions%5Bpublication_date%5D", "conditions%5Bcomment_date%5D"   # 두 물음을 가르는 조건 (받을 칸 목록에도 publication_date 가 있다)
SKIP = ['^Agency Information Collection Activities', '^Determination That .+ Not Withdrawn From Sale']


class Server:
    """주소에 든 조건으로 응답을 고른다: 최근 게시 → recent.json, 의견 받는 중 → open.json. 맞는 것이 없으면 404."""

    def __init__(self, pages: dict[str, bytes] | None = None):
        self.pages = {RECENT: (FX / "recent.json").read_bytes(), OPEN: (FX / "open.json").read_bytes()} if pages is None else pages
        self.seen: list[str] = []

    def __call__(self, req, timeout):
        url = req.full_url
        self.seen.append(url)
        for key, body in self.pages.items():
            if key in url:
                resp = io.BytesIO(body)
                resp.headers = Message()
                return resp
        raise urllib.error.HTTPError(url, 404, "synthetic", Message(), None)


def source(server: Server, lookback: int = 14) -> FederalRegisterSource:
    return FederalRegisterSource("FDA", "US", BASE, lookback_days=lookback, policy=RetryPolicy(retries=0), sleep=lambda _: None, opener=server)


def by_number(items, n: int) -> Announcement:
    return next(a for a in items if a.id == f"FR-2026-9{n:04d}")


# ---------- 물음 만들기 ----------

def test_query_urls_ask_for_recent_and_for_open_comment_periods():
    recent, open_ = query_urls(BASE, TODAY, 14)
    assert recent.startswith(BASE + "&conditions%5Bpublication_date%5D%5Bgte%5D=2026-11-16&per_page=100&order=newest")
    assert open_.startswith(BASE + "&conditions%5Bcomment_date%5D%5Bgte%5D=2026-11-30&")
    for f in ("comments_close_on", "effective_on", "document_number", "abstract", "dates"):
        assert f"&fields%5B%5D={f}" in recent and f"&fields%5B%5D={f}" in open_
    assert query_urls("https://example.org/d.json", TODAY, 7)[0].startswith("https://example.org/d.json?conditions")


# ---------- 문서 → 공지 ----------

def test_document_becomes_an_announcement_with_dates_from_the_api_fields():
    items, nxt = parse_documents((FX / "recent.json").read_bytes(), "FDA", "US")
    assert nxt == "" and len(items) == 6
    a = by_number(items, 1)
    assert (a.agency, a.region, a.language, a.published, a.section) == ("FDA", "US", "en", "2026-11-27", "Notice")
    assert a.url == "https://example.org/documents/2026-90001" and a.comment_due == "2027-01-26" and a.effective == ""
    assert a.summary.endswith("Comments close on 2027-01-26.")
    rule = by_number(items, 6)                                   # 요약(abstract)이 없는 문서
    assert rule.summary == "Effective on 2026-12-21." and rule.effective == "2026-12-21"


def test_dates_sentence_is_read_back_by_the_date_rules():
    """요약에 적은 문장을 날짜 찾기 규칙이 그대로 읽는다 (규칙을 고친 뒤 다시 계산해도 같은 값)."""
    assert dates_sentence("2026-12-30", "") == "Comments close on 2026-12-30."
    assert dates_sentence("2026-12-30", "2027-01-15") == "Comments close on 2026-12-30. Effective on 2027-01-15."
    assert dates_sentence("", "") == ""
    for a in parse_documents((FX / "recent.json").read_bytes(), "FDA", "US")[0]:
        api = (a.comment_due, a.effective)
        fresh = classify(Announcement(id=a.id, agency=a.agency, region=a.region, published=a.published, title=a.title,
                                      summary=a.summary, url=a.url), WL)
        assert (fresh.comment_due, fresh.effective) == api, a.title


def test_comment_close_before_publication_is_read_from_the_dates_text():
    """의견 기간 연장 고시: API 의 마감일 칸이 연장 전 고시의 게시일(이 문서의 게시일보다 이름)이면 DATES 문장에서 다시 읽는다."""
    row = json.loads((FX / "recent.json").read_text(encoding="utf-8"))["results"][0] | {
        "publication_date": "2026-11-27", "comments_close_on": "2026-10-28",
        "dates": "The agency is extending the comment period on the draft published October 28, 2026.\n"
                 "Either electronic or written comments must be submitted by December 28, 2026."}
    a = doc_to_announcement(row, "FDA", "US")
    assert a.comment_due == "2026-12-28" and a.summary.endswith("Comments close on 2026-12-28.")
    fresh = classify(Announcement(id=a.id, agency=a.agency, region=a.region, published=a.published, title=a.title,
                                  summary=a.summary, url=a.url), WL)
    assert fresh.comment_due == "2026-12-28"                     # 요약에 적은 문장으로 다시 계산해도 같은 날짜
    for dates in (None, "", "The draft was published October 28, 2026."):   # 다시 읽을 글이 없거나 게시일 이후 날짜가 없으면 틀린 날짜를 싣지 않는다
        b = doc_to_announcement(row | {"dates": dates}, "FDA", "US")
        assert b.comment_due == "" and "Comments close" not in b.summary
    later = doc_to_announcement(row | {"comments_close_on": "2026-12-15"}, "FDA", "US")
    assert later.comment_due == "2026-12-15"                     # 게시일 이후의 마감일은 DATES 문장에 다른 날짜가 있어도 API 값 그대로
    assert comment_close("2026-11-27", "2026-11-27", "") == "2026-11-27"   # 게시일 당일은 그대로
    assert comment_close("", "2026-11-27", "Comments must be submitted by December 28, 2026.") == ""   # 칸이 비어 있으면 글에서 지어내지 않는다


def test_long_abstract_is_cut_but_the_dates_stay():
    row = json.loads((FX / "recent.json").read_text(encoding="utf-8"))["results"][0] | {"abstract": "word " * 400}
    a = doc_to_announcement(row, "FDA", "US")
    assert len(a.summary) < 560 and a.summary.endswith("word… Comments close on 2027-01-26.")   # 초록은 낱말 사이에서 끊고 "…", 날짜 문장은 그 뒤


def test_document_type_gives_the_topic_only_when_the_title_does_not():
    items = [classify(a, WL) for a in parse_documents((FX / "recent.json").read_bytes(), "FDA", "US")[0]]
    assert by_number(items, 1).topic == "guidance_draft"                       # 제목이 말해 준다
    proposed, rule = by_number(items, 5), by_number(items, 6)
    assert (proposed.default_topic, proposed.topic, proposed.priority) == ("guidance_draft", "guidance_draft", "medium")
    assert (rule.default_topic, rule.topic) == ("guidance_final", "guidance_final")
    device = by_number(items, 3)                                               # 범위 밖은 문서 종류가 있어도 기타
    assert (device.topic, device.priority) == ("other", "low")


@pytest.mark.parametrize("change,expect", [
    (lambda r: r.pop("title"), "2026-90001 에 ['title'] 없음"),
    (lambda r: r.update(comments_close_on="January 26, 2027"), "comments_close_on = 'January 26, 2027'"),
    (lambda r: r.update(publication_date="11/27/2026"), "publication_date = '11/27/2026'"),
])
def test_unexpected_document_shape_stops_with_the_document_number(change, expect):
    doc = json.loads((FX / "recent.json").read_text(encoding="utf-8"))
    change(doc["results"][0])
    with pytest.raises(ValueError, match="연방관보 응답 형식이 다릅니다") as exc:
        parse_documents(json.dumps(doc).encode(), "FDA", "US")
    assert expect in str(exc.value)


def test_unexpected_response_shape_is_an_error():
    with pytest.raises(ValueError, match="JSON 이 아닙니다"):
        parse_documents(b"<html>Request Access</html>", "FDA", "US")
    with pytest.raises(ValueError, match="results 목록이 없음"):
        parse_documents(b'{"results": "none"}', "FDA", "US")
    assert parse_documents(b'{"count": 0}', "FDA", "US") == ([], "")           # 결과 0건은 results 칸이 없다


# ---------- 수집 ----------

def test_fetch_merges_both_questions_without_duplicates():
    server = Server()
    got = source(server).fetch(fetched_on=TODAY)
    assert len(server.seen) == 2 and [a.id for a in got] == sorted({a.id for a in got}, key=lambda i: by_id(got, i), reverse=True)
    assert len(got) == 8                                                       # 최근 6 + 의견 받는 중 4 − 겹침 2
    assert by_number(got, 7).published == "2026-09-02" and by_number(got, 7).comment_due == "2026-12-01"


def by_id(items, i: str):
    a = next(x for x in items if x.id == i)
    return (a.published, a.id)


def test_fetch_follows_pages_and_refuses_to_cut_silently():
    one = json.loads((FX / "recent.json").read_text(encoding="utf-8"))
    first = dict(one, next_page_url="https://example.org/api/v1/documents.json?page=2")
    second = dict(one, results=[dict(one["results"][0], document_number="2026-99999")])
    server = Server({"page=2": json.dumps(second).encode(), RECENT: json.dumps(first).encode(), OPEN: b'{"count": 0}'})
    got = source(server).fetch(fetched_on=TODAY)
    assert len(server.seen) == 3 and any(a.id == "FR-2026-99999" for a in got)

    endless = dict(one, next_page_url=f"https://example.org/api/v1/documents.json?{RECENT}=again")
    with pytest.raises(ValueError, match=f"{MAX_PAGES * 100}건을 넘습니다"):
        source(Server({RECENT: json.dumps(endless).encode()})).fetch(fetched_on=TODAY)


def test_server_error_is_raised_not_hidden():
    with pytest.raises(urllib.error.HTTPError):
        source(Server({})).fetch(fetched_on=TODAY)


# ---------- 설정 · 전체 흐름 ----------

def write_cfg(tmp_path: Path, url: str = BASE, extra: str = "") -> Path:
    p = tmp_path / "s.toml"
    p.write_text('[settings]\ndelay_seconds = 0\nretries = 0\ndata_lookback_days = 14\n[[sources]]\ntype = "federalregister"\n'
                 f'agency = "FDA"\nregion = "US"\nlanguage = "en"\nurl = "{url}"\nenabled = true\n{extra}', encoding="utf-8")
    return p


def test_sources_toml_accepts_the_type_and_needs_an_agency_condition(tmp_path):
    _, sources = load_sources(write_cfg(tmp_path))
    assert isinstance(sources[0], FederalRegisterSource) and sources[0].lookback_days == 14 and sources[0].kind == "federalregister"
    with pytest.raises(ValueError, match="기관 조건이 필요"):
        load_sources(write_cfg(tmp_path, url="https://example.org/api/v1/documents.json"))


def test_collect_skips_paperwork_notices_and_keeps_per_document_topics(tmp_path):
    skip = "skip_title_patterns = [" + ", ".join(repr(p) for p in SKIP) + ']\ndefault_topic = "safety"\n'
    _, sources = load_sources(write_cfg(tmp_path, extra=skip))
    sources[0].opener = Server()
    got = collect(sources, 0, fetched_on=TODAY)
    assert got.failures == {} and got.skipped == {"FDA": 2} and len(got.items) == 6
    assert got.feeds[0]["kind"] == "federalregister" and got.feeds[0]["items"] == 8 and got.feeds[0]["skipped"] == 2
    topics = {a.id[-1]: a.default_topic for a in got.items}
    assert topics["5"] == "guidance_draft" and topics["6"] == "guidance_final"   # 문서 종류가 준 값은 피드 설정이 덮지 않는다
    assert topics["1"] == "safety"                                              # 문서가 주지 않으면 피드 설정


def test_abstract_words_do_not_decide_the_topic(tmp_path):
    """관보 초록의 단어("approved" · "safety")는 유형을 정하지 않는다: 제목 → 문서 종류 → 고시는 기타. 피드 설정이 없을 때의 기본값이다."""
    rows = json.loads((FX / "recent.json").read_text(encoding="utf-8"))["results"]
    notice, rule = rows[0], rows[5]
    docs = [notice | {"document_number": "2026-91001", "title": "SYN Person; Final Debarment Order",
                      "abstract": "Synthetic. Conduct relating to an approved drug product."},
            rule | {"document_number": "2026-91002", "title": "SYN Testing Terminology",
                    "abstract": "Synthetic. The amendments do not change safety requirements."},
            notice | {"document_number": "2026-91003", "abstract": "Synthetic.",
                      "title": "SYN Framework Initiative; Public Meeting; Request for Information and Comments"}]
    assert (notice["type"], rule["type"]) == ("Notice", "Rule")
    _, sources = load_sources(write_cfg(tmp_path))
    sources[0].opener = Server({RECENT: json.dumps({"results": docs}).encode(), OPEN: b'{"results": []}'})
    got = {a.id[-1]: classify(a, WL) for a in collect(sources, 0, fetched_on=TODAY).items}
    assert (got["1"].default_topic, got["1"].topic, got["1"].priority) == ("other", "other", "low")   # 전: approval · 보통
    assert (got["2"].default_topic, got["2"].topic) == ("guidance_final", "guidance_final")            # 전: safety (담당 PV)
    assert got["3"].topic == "guidance_draft"                                                           # 전: 기타. "Request for Comments" 와 같은 종류


def test_document_still_open_for_comment_is_kept_past_the_window(tmp_path):
    """의견을 아직 받고 있으면 게시일이 기간(--since)보다 오래돼도 싣는다. 마감이 지난 오래된 문서는 싣지 않는다."""
    def item(n, published, close):
        return Announcement(id=f"x{n}", agency="FDA", region="US", published=published, title=f"SYN notice {n}",
                            summary=dates_sentence(close, ""), url=f"https://example.org/{n}", comment_due=close)
    items = [item(1, "2026-09-02", "2026-12-01"), item(2, "2026-09-02", "2026-10-01"), item(3, "2026-11-27", ""),
             item(4, "2026-09-02", TODAY)]
    kept, delivered = cli._pipeline(items, WL, tmp_path / "out", "2026-11-23", None, TODAY, False, DigestMeta())
    assert delivered and sorted(a.id for a in kept) == ["x1", "x3", "x4"]
