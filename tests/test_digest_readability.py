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


def high_items(n: int) -> list[Announcement]:
    out = []
    for i in range(n):
        a = Announcement(id=str(i), agency="FDA", region="US", published="2026-11-25", title=f"notice {i}", summary="",
                         url=f"https://example.org/{i}", language="en")
        a.priority, a.owner, a.action, a.score = "high", "RA", "FYI", 10
        out.append(a)
    return out


def test_slack_carries_every_high_item():
    """높음이 8건을 넘어도 조용히 빠지는 공지가 없다 (예전: 9번째부터 빠짐)."""
    slack = to_slack(high_items(12), "2026-11-25")
    items = [b for b in slack["blocks"][1:] if b["type"] == "section"]
    assert len(items) == 12 and "높음 12건" in slack["text"]
    assert all(f"https://example.org/{i}|" in " ".join(b["text"]["text"] for b in items) for i in range(12))


def test_slack_says_how_many_items_are_beyond_the_cap():
    blocks = to_slack(high_items(5), "2026-11-25", max_items=3)["blocks"]
    assert sum(b["type"] == "section" for b in blocks) == 1 + 3
    assert blocks[-1] == {"type": "context", "elements": [{"type": "mrkdwn", "text": "높음 2건 더 있음. 다이제스트 파일에서 확인"}]}


def test_sample_slack_message_has_all_nine_high_items():
    """커밋된 샘플 출력: 머리말이 말하는 높음 건수와 메시지에 실린 건수가 같다."""
    import json
    from pathlib import Path
    slack = json.loads((Path(__file__).resolve().parents[1] / "sample_output/slack_2026-11-24.json").read_text(encoding="utf-8"))
    items = [b for b in slack["blocks"][1:] if b["type"] == "section"]
    assert "높음 9건" in slack["text"] and len(items) == 9
    assert any("trastuzumab" in b["text"]["text"] for b in items)
