"""피드가 내부 주소를 링크로 줄 때: 수집할 때 피드 사이트 주소로 바꾸고, 홈페이지는 못 고친 링크를 뺀다."""
from __future__ import annotations

import json
from pathlib import Path

from radar import site
from radar.models import Announcement
from radar.sources import collect, public_link

HC_FEED = "https://recalls-rappels.canada.ca/en/feed/health-products-alerts-recalls"
INTERNAL = "http://rsams-drupal-nginx/en/alert-recall/smartport-implantable-ports"
FIXED = "https://recalls-rappels.canada.ca/en/alert-recall/smartport-implantable-ports"


def test_public_link_rebuilds_internal_hosts_on_the_feed_site():
    assert public_link(INTERNAL, HC_FEED) == FIXED
    assert public_link("http://localhost:8080/a?b=1#c", HC_FEED) == "https://recalls-rappels.canada.ca/a?b=1#c"
    assert public_link("https://www.fda.gov/drugs/x", HC_FEED) == "https://www.fda.gov/drugs/x"          # 정상 주소는 그대로
    assert public_link(INTERNAL, "file:///tmp/relay/www.mfds.go.kr/a.xml") == INTERNAL                    # 사이트를 알 수 없으면 그대로
    assert public_link("", HC_FEED) == "" and public_link(INTERNAL, "") == INTERNAL


class FakeSource:
    agency, kind, url, last_status, skip_patterns = "HC", "rss", HC_FEED, "ok", []

    def fetch(self, fetched_on: str) -> list[Announcement]:
        return [Announcement(id="83002", agency="HC", region="CA", published="2026-11-25", title="SmartPort Implantable Ports", summary="", url=INTERNAL)]


def test_collect_fixes_links_but_keeps_ids():
    out = collect([FakeSource()], 0, "2026-11-26")
    assert [(a.id, a.url) for a in out.items] == [("83002", FIXED)]


def run_file(folder: Path, feeds: list[dict]) -> None:
    item = {"id": "83002", "agency": "HC", "region": "CA", "published": "2026-11-25", "title": "t", "url": INTERNAL, "topic": "safety",
            "priority": "medium", "score": 6, "molecules": [], "biosimilar": False, "owner": "PV", "action": "a", "date_estimated": False}
    (folder / "items_2026-11-26.json").write_text(json.dumps({"run_date": "2026-11-26", "feeds": feeds, "items": [item]}), encoding="utf-8")


def feed(url: str) -> dict:
    return {"agency": "HC", "kind": "rss", "url": url, "status": "ok", "items": 1, "skipped": 0, "error": ""}


def test_site_repairs_old_records_or_drops_the_dead_link(tmp_path):
    run_file(tmp_path, [feed(HC_FEED)])
    assert site.site_data(site.load_runs(tmp_path), "t")["items"][0]["url"] == FIXED
    run_file(tmp_path, [feed(HC_FEED), feed("https://www.canada.ca/en/health-canada/feed.xml")])   # 사이트가 둘이면 어느 쪽인지 모른다
    assert site.site_data(site.load_runs(tmp_path), "t")["items"][0]["url"] == ""
    assert site.safe_url("http://localhost/x") == "" and site.safe_url("https://example.org/x") == "https://example.org/x"
