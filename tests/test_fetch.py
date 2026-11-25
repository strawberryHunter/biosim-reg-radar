"""HTTP 다운로드(재시도·조건부 요청)와 건수 급변 감지 테스트.

네트워크에 접속하지 않는다. urlopen 대신 가짜 opener 를 끼워 서버 응답을 흉내 낸다.
"""
from __future__ import annotations

import io
import socket
import urllib.error
from email.message import Message
from pathlib import Path

import pytest

from radar.digest import status_lines
from radar.fetch import RetryPolicy, ValidatorCache, download, is_transient, retry_delay, validators_path_for
from radar.health import SourceHealth
from radar.models import DigestMeta
from radar.sources import RSSSource, collect

FX = Path(__file__).resolve().parent / "fixtures" / "feeds"
RSS = (FX / "rss2_basic.xml").read_bytes()
URL = "https://example.org/feed.xml"


def headers(**h: str) -> Message:
    m = Message()
    for k, v in h.items():
        m[k.replace("_", "-")] = v
    return m


class FakeResponse(io.BytesIO):
    def __init__(self, body: bytes, hdrs: Message):
        super().__init__(body)
        self.headers = hdrs


def http_error(code: int, **h: str) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(URL, code, "synthetic", headers(**h), None)


class FakeServer:
    """미리 정한 응답(바이트 또는 예외)을 차례로 돌려주고, 받은 요청을 기록한다."""

    def __init__(self, *steps):
        self.steps, self.requests = list(steps), []

    def __call__(self, req, timeout):
        self.requests.append(req)
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return FakeResponse(step, headers(Content_Type="application/rss+xml; charset=utf-8",
                                          ETag='"v1"', Last_Modified="Mon, 23 Nov 2026 10:00:00 GMT"))


def fast(retries: int = 2) -> RetryPolicy:
    return RetryPolicy(retries=retries, backoff_seconds=5, retry_after_max_seconds=60)


# ---------- 재시도 ----------

@pytest.mark.parametrize("err,expected", [
    (http_error(503), True), (http_error(429), True), (http_error(500), True),
    (http_error(404), False), (http_error(403), False),
    (urllib.error.URLError(TimeoutError("timed out")), True),
    (urllib.error.URLError(ConnectionRefusedError()), True),
    (urllib.error.URLError(socket.gaierror("dns")), True),
    (urllib.error.URLError(FileNotFoundError("missing")), False),  # file:// 파일 없음은 다시 해도 같다
    (urllib.error.URLError("unknown url type: ftp"), False),
    (TimeoutError(), True),
    (ValueError("bad"), False),
])
def test_is_transient(err, expected):
    assert is_transient(err) is expected


def test_transient_errors_are_retried_with_backoff():
    slept = []
    server = FakeServer(http_error(503), urllib.error.URLError(TimeoutError()), RSS)
    resp = download(URL, timeout=5, user_agent="t", policy=fast(), sleep=slept.append, opener=server)
    assert resp.status == "ok" and resp.body == RSS
    assert slept == [5, 10]  # 5초 → 두 배
    assert len(server.requests) == 3


def test_gives_up_after_retries_and_raises_last_error():
    slept = []
    server = FakeServer(http_error(503), http_error(503), http_error(502))
    with pytest.raises(urllib.error.HTTPError) as exc:
        download(URL, timeout=5, user_agent="t", policy=fast(), sleep=slept.append, opener=server)
    assert exc.value.code == 502 and slept == [5, 10]


def test_permanent_errors_are_not_retried():
    slept = []
    server = FakeServer(http_error(404), RSS)
    with pytest.raises(urllib.error.HTTPError):
        download(URL, timeout=5, user_agent="t", policy=fast(), sleep=slept.append, opener=server)
    assert slept == [] and len(server.requests) == 1


@pytest.mark.parametrize("value,expected", [("7", 7), ("600", 60), ("Wed, 25 Nov 2026 07:00:00 GMT", 5)])
def test_retry_after_is_honoured_but_capped(value, expected):
    """Retry-After 초 값은 따르되 상한을 넘지 않는다. 날짜 형식은 무시하고 기본 간격을 쓴다."""
    assert retry_delay(http_error(429, Retry_After=value), 0, fast()) == expected


def test_zero_retries_means_single_attempt():
    server = FakeServer(http_error(503), RSS)
    with pytest.raises(urllib.error.HTTPError):
        download(URL, timeout=5, user_agent="t", policy=fast(retries=0), sleep=lambda _: None, opener=server)


# ---------- 조건부 요청 ----------

def test_validators_are_sent_and_304_means_not_modified():
    server = FakeServer(http_error(304))
    resp = download(URL, timeout=5, user_agent="ua-x", validators={"etag": '"v1"', "last_modified": "Mon, 23 Nov 2026"},
                    policy=fast(), sleep=lambda _: None, opener=server)
    req = server.requests[0]
    assert resp.status == "not_modified" and resp.body == b""
    assert (req.get_header("If-none-match"), req.get_header("If-modified-since")) == ('"v1"', "Mon, 23 Nov 2026")
    assert req.get_header("User-agent") == "ua-x"


def test_first_request_has_no_validators():
    server = FakeServer(RSS)
    download(URL, timeout=5, user_agent="t", policy=fast(), sleep=lambda _: None, opener=server)
    assert server.requests[0].get_header("If-none-match") is None


def test_rss_source_remembers_etag_and_then_gets_304(tmp_path):
    cache = ValidatorCache(tmp_path / "seen.http.json")
    server = FakeServer(RSS, http_error(304))
    src = RSSSource("FDA", "US", URL, cache=cache, policy=fast(), sleep=lambda _: None, opener=server)
    first = src.fetch(fetched_on="2026-11-24")
    assert len(first) == 3 and src.last_status == "ok"
    assert cache.get(URL) == {"etag": '"v1"', "last_modified": "Mon, 23 Nov 2026 10:00:00 GMT"}
    second = src.fetch(fetched_on="2026-11-25")
    assert second == [] and src.last_status == "not_modified"
    assert server.requests[1].get_header("If-none-match") == '"v1"'
    cache.save()
    assert ValidatorCache(tmp_path / "seen.http.json").get(URL)["etag"] == '"v1"'


def test_etag_not_remembered_when_parsing_fails():
    """깨진 응답의 ETag 를 기억하면 다음 날 304 를 받아 고장이 가려진다. 파싱이 성공할 때만 기억한다."""
    cache = ValidatorCache(None)
    src = RSSSource("FDA", "US", URL, cache=cache, policy=fast(), sleep=lambda _: None,
                    opener=FakeServer(b"<rss><channel><item>broken"))
    with pytest.raises(Exception):
        src.fetch(fetched_on="2026-11-24")
    assert cache.get(URL) == {}


def test_not_modified_is_unchanged_not_zero_and_not_failure():
    sources = [RSSSource("FDA", "US", URL, policy=fast(), sleep=lambda _: None, opener=FakeServer(http_error(304))),
               RSSSource("EMA", "EU", URL, policy=fast(), sleep=lambda _: None, opener=FakeServer(http_error(404)))]
    got = collect(sources, 0, "2026-11-24", sleep=lambda _: None)
    assert got.unchanged == {"FDA"} and got.counts == {} and set(got.failures) == {"EMA"}
    assert not got.all_failed  # FDA 는 실패가 아니라 "그대로"


def test_validators_path_next_to_state(tmp_path):
    assert validators_path_for(tmp_path / "seen.json") == tmp_path / "seen.http.json"
    assert validators_path_for(None) is None


def test_live_run_writes_validator_cache_next_to_state(tmp_path):
    from radar.cli import run_live

    cfg = tmp_path / "s.toml"
    cfg.write_text(f'[settings]\ndelay_seconds = 0\n[[sources]]\nagency = "FDA"\nregion = "US"\nlanguage = "en"\n'
                   f'url = "{(FX / "rss2_basic.xml").as_uri()}"\nenabled = true\n', encoding="utf-8")
    run_live(cfg, Path(__file__).resolve().parents[1] / "tests/fixtures/watchlist.toml", tmp_path / "o", None,
             tmp_path / "seen.json", "2026-11-24")
    assert (tmp_path / "seen.http.json").exists()  # file:// 은 ETag 가 없어 내용은 비어 있다


# ---------- 건수 급변 ----------

def feed_history(h: SourceHealth, agency: str, counts: list[int]) -> None:
    for i, n in enumerate(counts):
        h.update({agency: n}, f"2026-11-{i + 1:02d}")


@pytest.mark.parametrize("counts,expected", [
    ([20, 20, 21, 19, 20, 120], {"FDA": (120, 20)}),   # 6배: 피드 범위가 바뀌었거나 전체를 다시 내보냄
    ([20, 20, 21, 19, 20, 3], {"FDA": (3, 20)}),       # 1/6: 일부만 나옴
    ([20, 20, 21, 19, 20, 60], {}),                     # 3배는 정상 범위
    ([20, 20, 21, 120], {}),                            # 기록이 부족하면 판단하지 않음
    ([20, 20, 21, 19, 20, 0], {}),                      # 0건은 stale() 이 따로 본다
])
def test_volume_changes(counts, expected):
    h = SourceHealth(None)
    feed_history(h, "FDA", counts)
    assert h.volume_changes(factor=5, min_history=5) == expected


def test_history_is_bounded():
    h = SourceHealth(None)
    feed_history(h, "FDA", list(range(1, 30)))
    assert len(h.state["FDA"]["history"]) == 20


def test_old_health_file_without_history_still_works(tmp_path):
    p = tmp_path / "seen.health.json"
    p.write_text('{"FDA": {"zero_runs": 0, "last_nonzero": "2026-11-20"}}')
    h = SourceHealth(p)
    h.update({"FDA": 5}, "2026-11-24")
    assert h.state["FDA"]["history"] == [5] and h.volume_changes(5, 5) == {}


def test_volume_change_is_shown_as_fact():
    lines = status_lines(DigestMeta("live", ["FDA"], volume={"FDA": (120, 20.0)}))
    assert lines == ["피드 건수 급변: FDA 120건 (최근 중앙값 20건)"]
