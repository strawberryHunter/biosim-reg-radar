"""radar.site: 여러 실행의 items JSON → 홈페이지. 합성 데이터만 쓴다."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from radar import site

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 11, 25, 0, 0, tzinfo=timezone.utc)


def page_data(html: str) -> dict:
    return json.loads(re.search(r'id="radar-data">(.*?)</script>', html, re.S).group(1))


def run_file(folder: Path, run_date: str, items: list[dict], **meta) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    body = {"run_date": run_date, "mode": "live", "agencies": ["FDA"], "failures": {}, "stale": {}, "volume": {},
            "skipped": {}, "feeds": [], "items": items} | meta
    (folder / f"items_{run_date}.json").write_text(json.dumps(body), encoding="utf-8")


def item(id_: str, title: str = "t", url: str = "https://example.org/x", priority: str = "high") -> dict:
    return {"id": id_, "agency": "FDA", "region": "US", "published": "2026-11-20", "title": title, "url": url,
            "topic": "approval", "priority": priority, "score": 9, "molecules": [], "biosimilar": True,
            "owner": "RA", "action": "FYI", "date_estimated": False}


def test_builds_from_sample_output(tmp_path):
    out = tmp_path / "index.html"
    summary = site.build(ROOT / "sample_output", out, now=NOW)
    assert summary == {"out": str(out), "runs": 1, "items": 17, "high": 9}
    html = out.read_text(encoding="utf-8")
    assert html.startswith("<!doctype html>") and "<title>RegRadar</title>" in html
    data = page_data(html)
    assert data["mode"] == "synthetic" and data["built_at"] == "2026-11-25 00:00 UTC"


def test_items_are_merged_across_runs_with_first_found_date(tmp_path):
    run_file(tmp_path / "a", "2026-11-24", [item("x"), item("y")])
    run_file(tmp_path / "b", "2026-11-25", [item("y"), item("z")])
    data = page_data(site.render_page(site.site_data(site.load_runs(tmp_path), "t")))
    found = {i["id"]: i["found"] for i in data["items"]}
    assert found == {"x": "2026-11-24", "y": "2026-11-24", "z": "2026-11-25"}
    assert data["new_last"] == ["y", "z"] and data["runs"] == 2


def test_untrusted_titles_and_links_cannot_break_the_page(tmp_path):
    run_file(tmp_path, "2026-11-25", [item("x", title="</script><script>alert(1)</script>", url="javascript:alert(1)")])
    html = site.render_page(site.site_data(site.load_runs(tmp_path), "t"))
    assert "</script><script>alert" not in html
    data = page_data(html)
    assert data["items"][0]["title"] == "</script><script>alert(1)</script>" and data["items"][0]["url"] == ""


def test_failures_use_readable_reasons(tmp_path):
    reset = "URLError: <urlopen error [Errno 104] Connection reset by peer>"
    feeds = [{"agency": "MFDS", "kind": "rss", "url": "https://www.mfds.go.kr/rss", "status": "failed",
              "items": 0, "skipped": 0, "error": reset}]
    run_file(tmp_path, "2026-11-25", [], feeds=feeds, failures={"MFDS": reset})
    data = page_data(site.render_page(site.site_data(site.load_runs(tmp_path), "t")))
    assert data["feeds"][0]["host"] == "www.mfds.go.kr" and data["feeds"][0]["error"].startswith("연결 끊김")


def test_fragment_has_no_document_wrapper(tmp_path):
    html = site.render_page({"items": []} | site.site_data([{"run_date": "d", "items": []}], "t"), fragment=True)
    assert "<!doctype" not in html and "<body" not in html
    assert html.startswith('<link rel="artifact-thumbnail" href="thumb.png">\n<title>')


def test_missing_folder_is_explained(tmp_path, capsys):
    assert site.main(["--reports", str(tmp_path), "--out", str(tmp_path / "i.html")]) == 2
    assert "items_*.json 이 없습니다" in capsys.readouterr().err


def test_page_script_runs_in_node_without_errors(tmp_path):
    """페이지 스크립트가 문법 오류 없이 파싱되는지 (node 가 있을 때만)."""
    node = subprocess.run(["which", "node"], capture_output=True, text=True).stdout.strip()
    if not node:
        pytest.skip("node not installed")
    js = re.search(r"<script>\n(.*?)</script>", site.PAGE_SCRIPT, re.S).group(1)
    (tmp_path / "p.js").write_text(js, encoding="utf-8")
    assert subprocess.run([node, "--check", str(tmp_path / "p.js")], capture_output=True).returncode == 0


def test_daily_sh_builds_site_and_keeps_history(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith("RADAR_")}
    env.update({"PYTHON": sys.executable, "RADAR_WATCHLIST": os.environ["RADAR_WATCHLIST"],
                "RADAR_STATE_DIR": str(tmp_path / "st"), "RADAR_OUT": str(tmp_path / "out"), "RADAR_DATE": "2026-11-24"})
    hist = tmp_path / "st" / "history-synthetic"
    hist.mkdir(parents=True)
    for n in range(91):                                    # 90개를 넘는 오래된 기록은 지운다
        (hist / f"items_2026-01-01_{n:03d}.json").write_text(json.dumps({"run_date": "2026-01-01", "items": []}))
    r = subprocess.run(["bash", str(ROOT / "scripts/daily.sh")], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert len(list(hist.glob("items_*.json"))) == 90
    data = page_data((tmp_path / "out" / "site" / "index.html").read_text(encoding="utf-8"))
    assert len(data["items"]) == 22


def test_item_keys_are_stable_and_path_safe(tmp_path):
    """검토 기록은 공지 key 로 저장된다: 실행이 달라도 같고, '/' 가 든 URL id 도 문서 id 로 쓸 수 있어야 한다."""
    run_file(tmp_path / "a", "2026-11-24", [item("https://www.fda.gov/a/b?x=1")])
    run_file(tmp_path / "b", "2026-11-25", [item("https://www.fda.gov/a/b?x=1")])
    (row,) = site.site_data(site.load_runs(tmp_path), "t")["items"]
    assert row["key"] == site.item_key("https://www.fda.gov/a/b?x=1") and re.fullmatch(r"[0-9a-f]{20}", row["key"])


def test_app_features_are_optional(tmp_path):
    """'지금 수집' 은 정기 작업 id 를 줄 때만. 아티팩트 밖에서는 window.claude 가 없어 앱 기능이 꺼진다."""
    run_file(tmp_path, "2026-11-25", [item("x")])
    plain = page_data(site.render_page(site.site_data(site.load_runs(tmp_path), "t")))
    assert plain["app"] == {"trigger": ""}
    out = tmp_path / "i.html"
    assert site.main(["--reports", str(tmp_path), "--out", str(out), "--fragment", "--trigger-id", "trig_x"]) == 0
    html = out.read_text(encoding="utf-8")
    assert page_data(html)["app"] == {"trigger": "trig_x"}
    assert 'id="claude-artifacts-manifest"' in html and "typeof c.use !== 'function'" in site.PAGE_SCRIPT


def test_hidden_app_controls_stay_hidden_outside_artifacts():
    """아티팩트 밖에서는 검토 선택칸·앱 버튼이 보이면 안 된다 (CSS display 가 hidden 속성을 덮지 않게)."""
    assert "[hidden] { display: none !important; }" in site.PAGE_HEAD
    assert 'id="f-status-label" hidden' in site.PAGE_BODY and 'id="apptools" hidden' in site.PAGE_BODY


def test_page_explains_what_it_does(tmp_path):
    """처음 보는 사람도 무엇을 하는 화면인지 알 수 있게: 3단계 설명과 사용법, 수집 주기."""
    assert all(s in site.PAGE_BODY for s in ("1. 모은다", "2. 점수를 매긴다", "3. 사람이 판단한다", 'aria-label="사용법"'))
    run_file(tmp_path, "2026-11-25", [item("x")])
    out = tmp_path / "i.html"
    assert site.main(["--reports", str(tmp_path), "--out", str(out), "--schedule", "매일 02:37 · 08:37 (KST)"]) == 0
    assert page_data(out.read_text(encoding="utf-8"))["schedule"] == "매일 02:37 · 08:37 (KST)"
