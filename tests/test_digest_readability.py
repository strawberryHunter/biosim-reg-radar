"""읽는 사람(RA·BD) 기준 다이제스트 표시: 새 공지 없는 날, 수집 실패 사유, Slack 이스케이프."""
from __future__ import annotations

from radar.digest import NO_ITEMS, failure_text, to_html, to_markdown, to_slack
from radar.models import Announcement, DigestMeta

RESET = "URLError: <urlopen error [Errno 104] Connection reset by peer>"


def test_empty_day_says_no_new_items_instead_of_empty_sections():
    meta = DigestMeta("live", ["FDA"])
    md = to_markdown([], "2026-11-25", meta=meta)
    assert NO_ITEMS in md and "## 기관별 건수" not in md
    page = to_html([], "2026-11-25", meta)
    assert NO_ITEMS in page and "<table>" not in page
    assert NO_ITEMS in to_slack([], "2026-11-25", meta)["text"]


def test_repeated_failure_reasons_collapse_to_one_readable_line():
    assert failure_text("; ".join([RESET] * 3)) == "연결 끊김 (피드 3개) · URLError: [Errno 104] Connection reset by peer"
    assert failure_text("URLError: <urlopen error timed out>").startswith("응답 시간 초과 · ")
    assert failure_text("HTTPError: HTTP Error 503: Service Unavailable").startswith("HTTP 503 · ")
    assert failure_text("ValueError: odd") == "ValueError: odd"          # 모르는 사유는 원문 그대로
    assert failure_text(f"{RESET}; HTTPError: HTTP Error 404: Not Found").count(";") == 1  # 서로 다른 사유는 모두 남김


def test_slack_text_has_no_raw_angle_brackets():
    a = Announcement("x", "FDA", "US", "2026-11-25", "Recall <Lot 5> & more | note", "https://example.org/a", "en")
    a.priority, a.owner, a.action = "high", "RA", "FYI"
    slack = to_slack([a], "2026-11-25", DigestMeta("live", ["FDA", "MFDS"], {"MFDS": RESET}))
    assert "<urlopen" not in slack["text"]
    item = slack["blocks"][1]["text"]["text"]
    assert "&lt;Lot 5&gt; &amp; more / note" in item
