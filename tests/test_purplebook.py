"""FDA Purple Book 월간 파일 수집 테스트.

fixture(tests/fixtures/purplebook/)는 실제 파일의 **구조**(머리말 3줄, 28열 머리글, 변경 구역,
빈 줄, 머리글 반복, 전체 목록, CRLF)만 따라 만든 합성 데이터다. 제품·회사·BLA 번호는 지어낸 것이다.
네트워크에 접속하지 않는다 (file:// 와 가짜 opener 만 사용).
"""
from __future__ import annotations

import io
import urllib.error
from email.message import Message
from pathlib import Path

import pytest

from radar.classify import classify, load_watchlist
from radar.fetch import RetryPolicy
from radar.purplebook import (PurpleBookSource, candidate_urls, changes_section, parse_purplebook, parse_us_date,
                              report_month)
from radar.sources import load_sources

ROOT = Path(__file__).resolve().parents[1]
FX = Path(__file__).resolve().parent / "fixtures" / "purplebook"
CSV = (FX / "purplebook_2026_October.csv").read_bytes()
WL = load_watchlist(ROOT / "tests/fixtures/watchlist.toml")
FILE_URL = "https://example.org/purplebook-search-October-data-download.csv"
TODAY = "2026-11-05"


def items():
    return parse_purplebook(CSV, FILE_URL, TODAY)


def by_bla(bla: str, product: str = "001"):
    return next(a for a in items() if f"bla={bla}&product={product}" in a.url)


# ---------- 파일 구조 ----------

def test_only_change_section_is_read():
    """변경 구역 8행만 읽는다. 아래 전체 목록(머리글 반복 뒤)은 읽지 않는다."""
    got = items()
    assert len(got) == 8
    assert not any("allergen" in a.title for a in got)


def test_report_month_and_dates():
    rows = [["Purple Book Monthly Historical Data Changes Report - October 2026", ""]]
    assert report_month(rows) == "2026-10"
    assert report_month([["no title"]]) is None
    assert parse_us_date("June 28, 2024") == "2024-06-28"
    assert parse_us_date(" February 13, 1936 ") == "1936-02-13"
    assert parse_us_date("") is None and parse_us_date("2024-06-28") is None


def test_missing_column_fails_loudly():
    """FDA 가 열 이름을 바꾸면 조용히 틀리지 않고 실패한다 (수집 실패로 다이제스트에 표시됨)."""
    with pytest.raises(ValueError, match="missing columns"):
        parse_purplebook((FX / "purplebook_missing_column.csv").read_bytes(), FILE_URL, TODAY)


def test_no_header_fails_loudly():
    with pytest.raises(ValueError, match="header row"):
        changes_section([["something else"], ["a", "b"]])


def test_columns_found_by_name_not_position():
    """열 순서가 바뀌어도 이름으로 찾는다."""
    text = CSV.decode("utf-8").replace("Strength,Dosage Form", "Dosage Form,Strength")
    assert [a.title for a in parse_purplebook(text.encode(), FILE_URL, TODAY)] == [a.title for a in items()]


# ---------- 행 → 공지 ----------

@pytest.mark.parametrize("bla,topic,priority,biosimilar,molecules", [
    ("769001", "approval", "high", True, ["adalimumab"]),                  # N 바이오시밀러 신규 허가
    ("769002", "interchangeability", "high", True, ["denosumab"]),         # N 처음부터 상호교체로 허가
    ("769003", "interchangeability", "high", True, ["aflibercept"]),       # U 이번 달 상호교체 지정
    ("769004", "other", "medium", True, []),                               # U 정보 갱신 (지정일이 지난달 이전)
    ("769005", "approval", "medium", False, []),                           # N 351(a) 신규 생물의약품
    ("769006", "other", "low", False, []),                                 # R 목록 추가
])
def test_rows_are_classified_by_existing_rules(bla, topic, priority, biosimilar, molecules):
    a = classify(by_bla(bla), WL)
    assert (a.topic, a.priority, a.biosimilar, a.molecules) == (topic, priority, biosimilar, molecules)


def test_titles_are_facts_only():
    assert by_bla("769001").title == ("FDA Purple Book: biosimilar approved on 2026-10-21 — Synvera (adalimumab-syna), "
                                      "reference Refmira (adalimumab), Contoso Biologics, Inc.")
    assert by_bla("769003").title.startswith("FDA Purple Book: interchangeable designation on 2026-10-09 — Aflisyn")
    assert by_bla("769004").title == "FDA Purple Book: listing updated — Pertusyn (pertuzumab-synd), Tailspin Therapeutics"
    assert by_bla("769006").title.startswith("FDA Purple Book: product added to list — Synthetic antitoxin (equine)")


def test_update_rows_do_not_carry_topic_words():
    """갱신 행은 제목이 other 라 요약으로 다시 분류된다. 요약에 'Interchangeable' 이 있으면 상호교체로 잘못 잡힌다."""
    a = by_bla("769004")
    assert "nterchangeab" not in a.title + a.summary
    assert a.summary == "BLA 769004, product 001, 351(k) biosimilar, CDER"


def test_ids_urls_and_dates():
    a = by_bla("769001")
    assert a.id == "purplebook:769001:biosimilar:2026-10-21"  # 허가·지정은 제품 단위 사건 id (다음 날에도 같음)
    assert by_bla("769004").id == "purplebook:769004:001:U:2026-10"  # 갱신은 제형·코드·보고 월 단위
    assert a.url == FILE_URL + "?bla=769001&product=001"       # 제품마다 다른 주소 (병행 운영 대조용)
    assert (a.published, a.date_estimated) == (TODAY, True)    # 우리가 처음 본 날. 허가일은 제목에
    assert (a.agency, a.region) == ("FDA", "US")


# ---------- 최신 파일 찾기 ----------

def test_candidate_urls_try_this_month_then_two_months_back_in_both_cases():
    t = "https://example.org/{year}/purplebook-search-{month}-data-download.csv"
    assert candidate_urls(t, "2026-11-05") == [
        "https://example.org/2026/purplebook-search-November-data-download.csv",
        "https://example.org/2026/purplebook-search-november-data-download.csv",
        "https://example.org/2026/purplebook-search-October-data-download.csv",
        "https://example.org/2026/purplebook-search-october-data-download.csv",
        "https://example.org/2026/purplebook-search-September-data-download.csv",
        "https://example.org/2026/purplebook-search-september-data-download.csv",
    ]
    january = candidate_urls(t, "2027-01-03")                    # 해가 바뀌는 달
    assert january[0] == "https://example.org/2027/purplebook-search-January-data-download.csv"
    assert january[2] == "https://example.org/2026/purplebook-search-December-data-download.csv"
    assert january[4] == "https://example.org/2026/purplebook-search-November-data-download.csv"
    assert candidate_urls(t, "2027-02-01")[4] == "https://example.org/2026/purplebook-search-December-data-download.csv"


class Server:
    """주소별 응답: 바이트면 200, 정수면 그 HTTP 코드."""

    def __init__(self, routes: dict[str, bytes | int]):
        self.routes, self.seen = routes, []

    def __call__(self, req, timeout):
        url = req.full_url
        self.seen.append(url)
        out = self.routes.get(url, 404)
        if isinstance(out, int):
            raise urllib.error.HTTPError(url, out, "synthetic", Message(), None)
        resp = io.BytesIO(out)
        resp.headers = Message()
        resp.headers["ETag"] = '"oct"'
        return resp


TEMPLATE = "https://example.org/{year}/purplebook-search-{month}-data-download.csv"
OCT = "https://example.org/2026/purplebook-search-October-data-download.csv"


def source(server: Server) -> PurpleBookSource:
    return PurpleBookSource(TEMPLATE, policy=RetryPolicy(retries=0), sleep=lambda _: None, opener=server)


def test_falls_back_to_last_month_when_this_month_not_published():
    server = Server({OCT: CSV})
    got = source(server).fetch(fetched_on=TODAY)
    assert len(got) == 8 and server.seen[-1] == OCT
    assert got[0].url.startswith(OCT + "?bla=")


def test_falls_back_to_lowercase_month_file_name():
    """FDA 파일명은 월 이름 대·소문자가 섞여 있다. 대문자 이름이 없으면 소문자 이름을 받는다."""
    low = OCT.replace("October", "october")
    server = Server({low: CSV})
    got = source(server).fetch(fetched_on=TODAY)
    assert len(got) == 8 and server.seen == candidate_urls(TEMPLATE, TODAY)[:4]      # 찾으면 더 오래된 달은 묻지 않는다
    assert got[0].url.startswith(low + "?bla=")


def test_month_start_finds_the_file_from_two_months_back():
    """월초: 이번 달 · 지난달 파일이 아직 없으면 두 달 전 파일을 받는다 (2026-12-01 실제 수집에서 404 로 실패했다)."""
    server = Server({OCT: CSV})
    got = source(server).fetch(fetched_on="2026-12-01")
    assert len(got) == 8 and server.seen[-1] == OCT and len(server.seen) == 5
    assert [u.rsplit("-search-", 1)[1].split("-")[0] for u in server.seen] == ["December", "december", "November", "november", "October"]


def test_all_candidates_missing_raises_404():
    with pytest.raises(urllib.error.HTTPError) as exc:
        source(Server({})).fetch(fetched_on=TODAY)
    assert exc.value.code == 404


def test_server_error_is_not_treated_as_missing():
    """503 은 '아직 없음' 이 아니라 수집 실패다. 다음 후보로 넘어가지 않는다."""
    server = Server({"https://example.org/2026/purplebook-search-November-data-download.csv": 503})
    with pytest.raises(urllib.error.HTTPError) as exc:
        source(server).fetch(fetched_on=TODAY)
    assert exc.value.code == 503 and len(server.seen) == 1


def test_second_day_gets_304_and_returns_nothing():
    src = source(Server({OCT: CSV}))
    assert len(src.fetch(fetched_on=TODAY)) == 8
    src.opener = Server({OCT: 304})
    assert src.fetch(fetched_on="2026-11-06") == [] and src.last_status == "not_modified"


# ---------- 설정·전체 실행 ----------

def write_cfg(tmp_path: Path, url: str, enabled: bool = True) -> Path:
    p = tmp_path / "s.toml"
    p.write_text(f'[settings]\ndelay_seconds = 0\nretries = 0\n[[sources]]\ntype = "purplebook"\nagency = "FDA"\n'
                 f'region = "US"\nlanguage = "en"\nurl = "{url}"\nenabled = {str(enabled).lower()}\n', encoding="utf-8")
    return p


def test_sources_toml_builds_purplebook_source(tmp_path):
    _, (src,) = load_sources(write_cfg(tmp_path, TEMPLATE))
    assert isinstance(src, PurpleBookSource) and src.url == TEMPLATE


def test_template_without_placeholders_is_rejected(tmp_path):
    with pytest.raises(ValueError, match=r"\{year\} and \{month\}"):
        load_sources(write_cfg(tmp_path, "https://example.org/purplebook.csv"))


def test_unknown_type_is_rejected(tmp_path):
    p = write_cfg(tmp_path, TEMPLATE)
    p.write_text(p.read_text(encoding="utf-8").replace('"purplebook"', '"scraper"'), encoding="utf-8")
    with pytest.raises(ValueError, match="type must be"):
        load_sources(p)


def test_fixture_file_name_is_the_first_candidate_spelling():
    """대소문자를 가리지 않는 디스크(macOS · Windows)에서도 같은 주소가 나오게, fixture 이름은 먼저 시도하는 철자다."""
    template = (FX / "purplebook_{year}_{month}.csv").as_uri().replace("%7B", "{").replace("%7D", "}")
    first_for_october = candidate_urls(template, TODAY)[2]
    assert first_for_october.rsplit("/", 1)[1] in {p.name for p in FX.iterdir()}


def test_live_run_end_to_end_with_local_file(tmp_path):
    """file:// 틀로 전체 실행: 11월 파일이 없으면 10월 파일로 넘어가 다이제스트를 만든다."""
    from radar.cli import run_live

    template = (FX / "purplebook_{year}_{month}.csv").as_uri().replace("%7B", "{").replace("%7D", "}")
    items, meta = run_live(write_cfg(tmp_path, template), ROOT / "tests/fixtures/watchlist.toml", tmp_path / "out",
                           None, tmp_path / "seen.json", TODAY)
    assert len(items) == 7 and meta.failures == {}  # 같은 제품의 지정 행 2개는 하나로 합쳐진다
    md = (tmp_path / "out" / f"digest_{TODAY}.md").read_text(encoding="utf-8")
    assert "interchangeable designation on 2026-10-09" in md and "> 실제 피드: FDA" in md
    assert "purplebook_2026_October.csv?bla=" in md
    again, _ = run_live(write_cfg(tmp_path, template), ROOT / "tests/fixtures/watchlist.toml", tmp_path / "out2",
                        None, tmp_path / "seen.json", "2026-11-06")
    assert again == []  # 다음 날 같은 파일: 이미 보낸 공지


# ---------- 실제 파일에서 발견한 경우 (2026-10 파일) ----------

def test_new_presentation_of_old_product_is_not_an_approval():
    """N 은 기존 제품의 새 제형 추가에도 쓰인다. 2024년 허가 제품의 새 제형은 '허가' 가 아니다."""
    a = by_bla("769007", "002")
    assert a.title == "FDA Purple Book: new presentation listed — Oldsyn (infliximab-syne), Contoso Biologics, Inc."
    assert classify(a, WL).topic == "other"


def test_designation_on_several_presentations_becomes_one_announcement():
    """같은 제품의 바이알(U)·시린지(N) 행이 같은 지정일로 나오면 공지는 하나."""
    from radar.dedupe import SeenStore

    vial, syringe = by_bla("769003", "001"), by_bla("769003", "003")
    assert vial.id == syringe.id == "purplebook:769003:interchangeable:2026-10-09"
    assert vial.title == syringe.title
    assert len(SeenStore(None).filter_new([vial, syringe])) == 1


def test_recent_cutoff():
    from radar.purplebook import recent_cutoff

    assert recent_cutoff("2026-10", TODAY) == "2026-09-01"   # 보고 월의 전달 1일부터 '최근'
    assert recent_cutoff("2026-01", TODAY) == "2025-12-01"
    assert recent_cutoff(None, "2026-11-05") == "2026-09-04"  # 보고 월을 모르면 62일
