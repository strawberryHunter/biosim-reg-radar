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
from radar.classify import load_watchlist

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


def stored(title: str, topic: str = "other", score: int = 3, priority: str = "low", **more) -> dict:
    """수집 당시 기록 한 건 (본문·주제·날짜를 남기지 않던 때의 모양이 기본)."""
    return {"id": "x", "agency": "MFDS", "region": "KR", "published": "2026-11-26", "title": title, "url": "https://www.mfds.go.kr/x",
            "topic": topic, "priority": priority, "score": score, "molecules": [], "biosimilar": False, "owner": "RA", "action": "FYI",
            "date_estimated": False, "summary": None, "subjects": None, "comment_due": None, "effective": None} | more


def test_stored_notices_follow_the_current_rules_where_the_title_decides():
    """본문이 없는 예전 기록: 제목으로 정해지는 것만 지금 규칙으로 바꾸고, 수집 당시 값을 was 에 남긴다."""
    wl = load_watchlist(ROOT / "tests" / "fixtures" / "watchlist.toml")
    row = site.apply_rules(stored("식약처, GLP-1 계열 비만치료제 안전사용정보 안내"), None, wl)       # 규칙이 나중에 생긴 유형
    assert (row["topic"], row["score"], row["priority"]) == ("safety", 7, "medium")
    assert row["was"] == {"topic": "other", "score": 3, "priority": "low"}
    assert (row["owner"], row["action"]) == tuple(wl["topics"]["safety"][1:]) and row["subjects"] is None   # 주제·날짜는 페이지가 채운다
    row = site.apply_rules(stored("[보도참고] 제조일자 없는 한식메주 회수 조치", "safety", 7, "medium"), None, wl)   # 범위 밖
    assert (row["topic"], row["score"], row["priority"], row["was"]["topic"]) == ("other", 3, "low", "safety")


def test_stored_notices_keep_what_only_the_body_could_tell():
    """본문이 없는 예전 기록: 본문에서 나온 유형·바이오시밀러 언급은 다시 알 수 없으므로 수집 당시 값을 둔다."""
    wl = load_watchlist(ROOT / "tests" / "fixtures" / "watchlist.toml")
    us = {"agency": "FDA", "region": "US", "url": "https://www.fda.gov/x"}
    row = site.apply_rules(stored("Statement on Deramiocel BLA for Duchenne Muscular Dystrophy", "approval", 6, "medium", **us), None, wl)
    assert (row["topic"], row["score"], row["priority"]) == ("approval", 6, "medium") and "was" not in row
    assert row["action"] == wl["topics"]["approval"][2]                                   # 문구는 지금 watchlist 것
    title = "FDA Purple Book: interchangeable designation on 2026-10-22 — Ahzantive (aflibercept-mrbb), reference Eylea (aflibercept)"
    row = site.apply_rules(stored(title, "interchangeability", 12, "high", biosimilar=True, molecules=["aflibercept"], **us), None, wl)
    assert (row["score"], row["biosimilar"], row["molecules"]) == (12, True, ["aflibercept"]) and "was" not in row


def test_stored_notices_with_their_body_are_classified_again_in_full():
    """본문이 남은 기록은 수집할 때와 같은 입력이라 전부 다시 계산한다 (내려가는 쪽도, 주제·날짜도)."""
    wl = load_watchlist(ROOT / "tests" / "fixtures" / "watchlist.toml")
    us = {"agency": "FDA", "region": "US", "url": "https://www.fda.gov/x"}
    text = "Draft guidance for industry on biosimilar labeling. Comments due by December 8, 2026."
    row = site.apply_rules(stored("Quarterly update", **us), text, wl)
    assert (row["topic"], row["score"], row["priority"], row["biosimilar"]) == ("guidance_draft", 9, "high", True)
    assert row["comment_due"] == "2026-12-08" and "바이오시밀러·상호교환성" in row["subjects"] and row["was"]["priority"] == "low"
    row = site.apply_rules(stored("Quarterly update", "safety", 8, "medium", **us), "General information for stakeholders.", wl)
    assert (row["topic"], row["score"], row["priority"]) == ("other", 4, "low") and row["was"] == {"topic": "safety", "score": 8, "priority": "medium"}
    wl["topics"]["other"][0] = 6                                                           # 가중치를 고치면 쌓인 기록의 점수도 따라간다
    row = site.apply_rules(stored("Quarterly update", "other", 4, "low", **us), "", wl)
    assert (row["score"], row["priority"]) == (9, "high")


def test_page_data_is_rescored_only_when_rules_are_given(tmp_path):
    wl = load_watchlist(ROOT / "tests" / "fixtures" / "watchlist.toml")
    old = {k: v for k, v in stored("식약처, GLP-1 계열 비만치료제 안전사용정보 안내").items() if k not in ("summary", "subjects", "comment_due", "effective")}
    new = stored("Quarterly update", id="y", agency="FDA", region="US", url="https://www.fda.gov/x", subjects=[], comment_due="", effective="",
                 summary="Final guidance on biosimilar interchangeability. " + "x" * 700)
    run_file(tmp_path, "2026-11-26", [old, new])
    rows = {r["id"]: r for r in site.site_data(site.load_runs(tmp_path), "t", wl=wl)["items"]}
    assert (rows["x"]["topic"], rows["x"]["priority"], rows["x"]["was"]["priority"]) == ("safety", "medium", "low")
    assert rows["y"]["biosimilar"] is True and rows["y"]["priority"] == "high" and len(rows["y"]["summary"]) == site.SUMMARY_MAX
    rows = {r["id"]: r for r in site.site_data(site.load_runs(tmp_path), "t")["items"]}
    assert (rows["x"]["topic"], rows["x"]["action"], rows["y"]["priority"]) == ("other", "FYI", "low") and "was" not in rows["x"]


def test_new_notices_cover_every_run_of_the_last_collection_day(tmp_path):
    """하루에 여러 번 수집해도(정기 두 번, 지금 수집) 그날 앞선 실행의 새 소식이 "새 소식" 에서 사라지지 않는다. 전날 것은 빠진다."""
    run_file(tmp_path / "a", "2026-11-29", [item("old")])
    run_file(tmp_path / "b", "2026-11-30", [item("x"), item("y")])       # 그날 첫 실행
    run_file(tmp_path / "c", "2026-11-30", [])                           # 같은 날 다시 수집: 새로 나온 것 없음
    data = site.site_data(site.load_runs(tmp_path), "t")
    assert data["new_last"] == ["x", "y"] and data["last_run"] == "2026-11-30" and data["runs"] == 3
    run_file(tmp_path / "d", "2026-11-30", [item("y"), item("z")])       # 같은 id 가 다시 와도 한 번만
    assert site.site_data(site.load_runs(tmp_path), "t")["new_last"] == ["x", "y", "z"]
    run_file(tmp_path / "e", "2026-12-01", [])                           # 다음 날 첫 실행이 0건이면 새 소식 없음
    assert site.site_data(site.load_runs(tmp_path), "t")["new_last"] == []


def test_feed_section_reaches_page_data_and_decides_scope(tmp_path):
    """피드의 분류 칸은 있는 기록에만 실리고, 다시 계산할 때 범위 밖 판정에 쓰인다. 칸을 남기지 않던 때의 기록은 그대로."""
    wl = load_watchlist(ROOT / "tests" / "fixtures" / "watchlist.toml")
    hc = dict(agency="HC", region="CA", url="https://example.org/alert-recall/x")
    dev = stored("SYN infusion pump", "safety", 6, "medium", id="d", summary="Recall due to a risk of leakage.", subjects=[], comment_due="",
                 effective="", section="Medical devices", **hc)
    old = stored("SYN infusion pump", "safety", 6, "medium", id="o", **hc)
    run_file(tmp_path, "2026-11-27", [dev, old])
    rows = {r["id"]: r for r in site.site_data(site.load_runs(tmp_path), "t", wl=wl)["items"]}
    assert (rows["d"]["section"], rows["d"]["topic"], rows["d"]["priority"], rows["d"]["was"]["priority"]) == ("Medical devices", "other", "low", "medium")
    assert "section" not in rows["o"] and (rows["o"]["topic"], rows["o"]["priority"]) == ("safety", "medium") and "was" not in rows["o"]
    assert "section" not in {k for r in site.site_data(site.load_runs(ROOT / "sample_output"), "t")["items"] for k in r}   # 합성 데이터 형식은 그대로


def test_series_line_is_data_given_on_the_command_line(tmp_path):
    """사이드바의 "시리즈" 줄은 명령줄로 받은 값만 그린다 (저장소에는 다른 도구의 주소를 두지 않는다). 주소가 빈 항목이 이 도구."""
    assert site.parse_series(["RegRadar=", "Other tool=https://example.org/a"]) == [["RegRadar", ""], ["Other tool", "https://example.org/a"]]
    for bad in ("no-equals", "=https://example.org/a", "Tool=http://example.org/a", "Tool=javascript:alert(1)"):
        with pytest.raises(ValueError, match="--series"):
            site.parse_series([bad])
    run_file(tmp_path, "2026-11-25", [item("x")])
    out = tmp_path / "o" / "i.html"
    assert site.main(["--reports", str(tmp_path), "--out", str(out), "--series", "RegRadar=", "--series", "Other tool=https://example.org/a"]) == 0
    assert page_data(out.read_text(encoding="utf-8"))["series"] == [["RegRadar", ""], ["Other tool", "https://example.org/a"]]
    assert site.main(["--reports", str(tmp_path), "--out", str(out)]) == 0
    assert page_data(out.read_text(encoding="utf-8"))["series"] == []                # 주지 않으면 줄을 그리지 않는다
    assert site.main(["--reports", str(tmp_path), "--out", str(out), "--series", "Tool=ftp://x"]) == 2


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
    assert page_data(out.read_text(encoding="utf-8"))["stale_hours"] == 0                       # 기준을 주지 않으면 "수집 지연" 을 띄우지 않는다
    assert site.main(["--reports", str(tmp_path), "--out", str(out), "--stale-hours", "26"]) == 0
    assert page_data(out.read_text(encoding="utf-8"))["stale_hours"] == 26


def test_page_is_an_app_with_sidebar_views_and_detail_sheet():
    """앱 화면: 사이드바(동향·기관·주제·내 것·운영), 주소별 보기, 상세 서랍, 소식 추가가 있어야 한다."""
    body, script = site.PAGE_BODY, site.PAGE_SCRIPT
    assert '<aside class="side"' in body
    assert all(f'id="{i}"' in body for i in ("nav-views", "nav-agency", "nav-subject", "nav-mine", "nav-ops", "nav-help", "add-open"))
    assert all(f'id="v-{v}"' in body for v in ("list", "brief", "rules", "feeds", "help"))
    assert '<aside id="sheet"' in body and '<aside id="addbox"' in body and body.count("inert") == 2
    assert "s-edit-title" in script and "s-edit-agency" in script          # 직접 추가한 소식은 상세에서 제목·기관을 고친다
    assert 'id="env-run"' in body and "h === 'selfcheck'" in script and "collection('diag').doc('last')" in script   # 환경 점검
    assert script.count("recordCollect(") == 3 and "collection('diag').doc('collect')" in script              # 지금 수집 누른 결과 기록
    assert "RX.outOfScope(i.title, i.url, i.section)" in script and "'피드 분류 ' + i.section" in script          # 피드 분류 칸으로 범위 밖
    assert "i.subjects = i.scoped ? [] : RX.detectSubjects(text)" in script                                      # 범위 밖은 주제 묶음에서 뺀다
    assert "foldSame(rows)" in script and "card(g.item, g.more)" in script and "'외 ' + more.length + '건'" in script   # 목록에서 같은 사건 묶기
    assert "c.dataset.more = more.map(" in script and "(c.dataset.more || '')" in script                          # 묶인 소식을 열면 그 묶음 카드를 표시
    assert not re.search(r"catch\(function \(\w*\) \{\s*(/\*.*?\*/)?\s*\}\)", script)                           # 오류를 버리는 빈 catch 없음
    assert "row('피드 기본 유형', '유형 단어 없음', '유형 → ' + topicName(i.topic), true)" in script                 # 피드 기본 유형을 따른 소식의 근거
    assert "[APP.db ? triageBlock(i) : null, summaryBlock(i), datesBlock(i)" in script                               # 상세: 검토가 맨 위 (소식마다 굴려 내려가지 않게)
    assert 'id="s-meta"' in body and "meta.replaceChildren(prioTag(i), statusLine(i))" in script                   # 상세 제목 아래에 카드와 같은 등급 · 일정 줄
    assert "|| RX.agencyFromText(a.title + '\\n' + a.body)" in script                                         # 기관: 주소 → 원문 → 지난번 기관
    assert "$('a-name').placeholder = ADD.bulk ? '' : a.title" in script                                             # 비워 둔 제목 칸에 쓰일 제목이 보인다
    assert "RX.agencyFromUrl(u.url) || RX.agencyFromText(u.title) || agency" in script                               # 여러 건: 주소 → 제목 → 기관 칸
    assert "sel.value = a.parsed.bulk ? '' : auto || ADD.last" in script and "'기관 미확인 ' + unknown + '건'" in script   # 여러 건은 고르기 전에 비워 두고 못 정한 건수를 보여 준다
    assert "summary: RX.keepBody(title, body, ADD_KEEP)" in script                                                   # 저장하는 본문과
    assert "RX.classify(a.title, RX.keepBody(a.title, a.body, ADD_KEEP), region, a.url)" in script                   # 미리보기가 분류하는 본문이 같다
    assert "d.open = !n.ko" in script                                                                                # 요약이 없으면 원문 발췌를 펼쳐 둔다
    assert 'id="s-prev"' in body and 'id="s-next"' in body and "stepSheet(e.key === 'ArrowLeft' ? -1 : 1)" in script   # 서랍 이전 · 다음 + ← →
    assert "splitLows(groups, state.view === 'new' && !state.q && !anyFilter())" in script and "'낮음 ' + sp.n + '건'" in script   # 첫 화면의 낮음 한 줄
    assert script.count("behind(true)") == 2 and script.count("behind(false)") == 2 and ".numb.cur { border-bottom-color: var(--brand); }" in site.PAGE_HEAD   # 뒤 화면 잠금, 숫자 줄 밑줄
    assert body.count('data-theme-set=') == 3 and 'class="sscroll"' in body and 'id="series" hidden' in body        # 테마 3칸, 메뉴만 스크롤, 시리즈 줄
    assert "archive: { nav: '보관', empty: '보관된 소식 없음' }" in script and "if (view === 'archive') return isOld(i);" in script   # 30일 지난 소식은 보관으로
    assert "if (view === 'past') return !i.fresh && !isOld(i);" in script and "pickHero(ITEMS.filter(live)" in script and "triStatus(i), !!APP.db)" in script
    assert 'id="stale" hidden' in body and "staleText(D.built_at, Date.now(), D.stale_hours)" in script and "$('stale').addEventListener" in script   # 수집 지연 표시
    assert script.count(".catch(noteOff('") == 9 and "noteOff('팀 기록')(e)" in script and "row('켜지 못한 기능', OFF.join(' · '), true)" in script and "off: OFF.slice()" in script
    assert "((a.scoped ? 1 : 0) - (b.scoped ? 1 : 0))" in script                                                 # 같은 점수면 범위 밖을 뒤로
    assert "pin.id = 's-date-paste'" in script and "datesPatch(found, note(i.key).dates)" in script           # 원문 붙여넣기 → 날짜
    views = re.search(r"var VIEWS = \{(.*?)\n  \};", script, re.S).group(1)
    assert all(re.search(rf"\b'?{v}'?: \{{", views) for v in ("new", "soon", "consult", "past", "all", "saved", "brief", "rules", "feeds", "help"))


def test_score_breakdown_in_sheet_adds_up():
    """상세 서랍의 영향도 근거: 점수 - 가산점 = 유형 가중치 + 시장 가중치 (기준 설정 기준, 샘플 17건 전부)."""
    wl = load_watchlist(os.environ["RADAR_WATCHLIST"])
    data = site.site_data(site.load_runs(ROOT / "sample_output"), "t", wl=wl)
    bonus, rules = data["bonus"], data["rules"]
    assert rules["bonus"] == bonus
    for i in data["items"]:
        base = i["score"] - (bonus["molecule"] if i["molecules"] else 0) - (bonus["biosimilar"] if i["biosimilar"] else 0)
        assert base == rules["topics"][i["topic"]][0] + rules["regions"].get(i["region"], 1), i["title"]


def test_page_carries_rules_only_when_given_a_watchlist(tmp_path):
    """"소식 추가" 가 같은 규칙으로 분류하도록 규칙을 싣는다. build() 는 기본 watchlist 를 쓰고, 안 주면 기능이 꺼진다(rules = null)."""
    run_file(tmp_path, "2026-11-25", [item("x")])
    assert site.site_data(site.load_runs(tmp_path), "t")["rules"] is None
    out = tmp_path / "o" / "i.html"
    site.build(tmp_path, out, now=NOW)
    rules = page_data(out.read_text(encoding="utf-8"))["rules"]
    assert {"topic_rules", "subjects", "checklists", "agencies", "deadlines", "dates", "topics", "regions", "thresholds"} <= set(rules)
    assert rules["deadlines"] == {"effective_soon_days": 30, "comment_soon_days": 14}


def test_feed_text_is_trimmed_and_old_runs_without_new_fields_still_load(tmp_path):
    """본문은 앞 600자만 싣는다. 주제·날짜 칸이 없는 예전 실행 기록도 그대로 읽힌다(페이지가 같은 규칙으로 채운다)."""
    run_file(tmp_path / "a", "2026-11-24", [item("old")])
    run_file(tmp_path / "b", "2026-11-25", [item("new") | {"summary": "가" * 900, "subjects": ["임상"], "comment_due": "2026-12-08", "effective": ""}])
    rows = {i["id"]: i for i in site.site_data(site.load_runs(tmp_path), "t")["items"]}
    assert len(rows["new"]["summary"]) == site.SUMMARY_MAX and rows["new"]["comment_due"] == "2026-12-08"
    assert rows["old"]["summary"] == "" and rows["old"]["subjects"] is None and rows["old"]["comment_due"] is None


def test_fonts_are_bundled_beside_the_page_and_no_font_server_is_used(tmp_path):
    """글꼴은 저장소의 파일을 페이지 옆 fonts/ 에 복사한다. 외부 글꼴 서버·CDN 주소는 페이지에 없다."""
    assert site.copy_fonts(tmp_path) == 2
    assert sorted(f.name for f in (tmp_path / "fonts").iterdir()) == ["Pretendard-Bold.subset.woff2", "Pretendard-Regular.subset.woff2"]
    assert all(f'url("fonts/{n}")' in site.PAGE_HEAD for n in ("Pretendard-Bold.subset.woff2", "Pretendard-Regular.subset.woff2"))
    page = site.PAGE_HEAD + site.PAGE_BODY
    assert "googleapis" not in page and "gstatic" not in page and "<link" not in page and "src=\"http" not in page


def test_page_wording_stays_terse():
    """문구 원칙: 첫 화면에 소개·안내 문장을 두지 않는다. 설명체("~합니다", "~해 주세요")를 쓰지 않고, 무관 표시를 둔다."""
    text = site.PAGE_BODY + site.PAGE_SCRIPT
    assert not re.search(r"합니다|습니다|해 주세요|하세요|보세요|[가-힣]!", text)
    assert "개인 프로젝트 · 셀트리온과 무관" in site.PAGE_BODY
    home = site.PAGE_BODY[site.PAGE_BODY.index('id="v-list"'):site.PAGE_BODY.index('id="v-brief"')]
    assert "<p" not in home.replace('<p class="hero-why"', "")          # 첫 화면에는 문단이 없다 (맨 위 카드의 근거 한 줄만)


def test_export_table_ends_with_scope_column():
    """Excel · CSV 로 나가는 표: 앞 17열의 자리는 그대로이고 맨 끝이 '범위' 열이다 (범위 밖 소식만 '범위 밖', 나머지는 빈 칸)."""
    script = site.PAGE_SCRIPT
    assert "'담당', '권장 조치', '검토', '메모', '요약', '링크', '범위']]" in script
    assert "i.url, i.scoped ? '범위 밖' : '']);" in script


def test_sheet_steps_from_the_place_a_reviewed_notice_left():
    """검토 표시로 목록에서 빠진 소식: 서랍은 "– / N" 을 보이고 이전 · 다음을 그 자리에서 잇는다. 닫으면 자리를 잊는다."""
    script = site.PAGE_SCRIPT
    assert "stepPlace(SHOWN.map(function (i) { return i.key; }), OPEN ? OPEN.key : '', STEP)" in script
    assert "p.gone ? '– / ' + SHOWN.length : ''" in script and "to = SHOWN[dir < 0 ? p.prev : p.next]" in script
    assert "OPEN = null; STEP = null;" in script


def test_unseen_view_lists_unreviewed_notices_across_new_and_past():
    """"미확인" 화면: 팀 검토 기록이 있을 때만 메뉴 · 숫자에 뜨고, 새 소식 · 지난 소식을 가리지 않으며 보관은 뺀다."""
    script = site.PAGE_SCRIPT
    assert "unseen: { nav: '미확인', empty: '보통 이상 미확인 없음' }" in script and "var LISTS = { 'new': 1, unseen: 1," in script
    assert "if (view === 'unseen') return !!APP.db && !isOld(i) && reviewOpen(i.priority, triStatus(i));" in script
    assert "if (v === 'unseen' && !APP.db) return;" in script                                   # 메뉴
    assert ".concat(APP.db ? [['미확인 보통 이상', n.unseen, function () { clearFilters(); go('unseen'); }" in script   # 숫자 줄 맨 끝
    assert "if (state.view === 'unseen' && APP.loaded && !APP.db) { go('new'); return; }" in script


def test_recall_type_has_its_own_label_and_checklist(tmp_path):
    """회수 유형: 쌓인 "안전성" 회수 공지가 페이지에서 회수로 나오고, 이름표 "회수" 와 QA 쪽 할 일(watchlist [checklists] recall)이 실린다."""
    wl = load_watchlist(ROOT / "config/watchlist.toml")
    old = item("r1", "SYN Pharma Issues Voluntary Nationwide Recall of One Lot of SYN-12 Capsules", priority="medium")
    run_file(tmp_path, "2026-12-01", [old | {"topic": "safety", "score": 8, "biosimilar": False}])
    data = site.site_data(site.load_runs(tmp_path), "t", wl=wl)
    row = data["items"][0]
    assert (row["topic"], row["score"], row["priority"], row["owner"]) == ("recall", 8, "medium", "QA / RA")
    assert row["was"] == {"topic": "safety", "score": 8, "priority": "medium"}                  # 상세의 "수집 당시" 줄
    assert [line.split(":")[0] for line in data["rules"]["checklists"]["recall"]] == ["QA", "RA"]
    assert "safety: '안전성', recall: '회수', inspection:" in site.PAGE_SCRIPT                    # 카드 · 거르기 · 내보내기의 유형 이름
