"""scripts/trial_monitor.py: 실제 피드 시험 모니터링의 현황판 CSV 갱신. 피드는 tests/fixtures 의 합성 XML(file://)."""
from __future__ import annotations

import csv
import importlib.util
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FX = ROOT / "tests" / "fixtures" / "feeds"
spec = importlib.util.spec_from_file_location("trial_monitor", ROOT / "scripts" / "trial_monitor.py")
tm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tm)


def sources(tmp: Path) -> Path:
    p = tmp / "s.toml"
    p.write_text(
        "[settings]\ndelay_seconds = 0\n"
        f'[[sources]]\nagency = "FDA"\nregion = "US"\nlanguage = "en"\nurl = "{(FX / "rss2_basic.xml").as_uri()}"\nenabled = true\n'
        f'[[sources]]\nagency = "PMDA"\nregion = "JP"\nlanguage = "en"\nurl = "{(FX / "nope.xml").as_uri()}"\nenabled = true\n',
        encoding="utf-8")
    return p


def rows(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def test_two_runs_fill_board_and_second_finds_nothing_new(tmp_path):
    src, root = sources(tmp_path), tmp_path / "trial"
    first = tm.monitor(src, root, datetime(2026, 11, 24, 0, 0, tzinfo=timezone.utc))
    second = tm.monitor(src, root, datetime(2026, 11, 24, 6, 0, tzinfo=timezone.utc))
    # rss2_basic.xml 3건 중 11-10 게시분은 최근 7일 밖이라 빠진다
    assert (first["new_items"], first["feeds_ok"], first["feeds_failed"]) == (2, 1, 1)
    assert second["new_items"] == 0
    board = root / "board"
    assert [r["new_items"] for r in rows(board / "runs.csv")] == ["2", "0"]
    page = (root / "site" / "index.html").read_text(encoding="utf-8")
    assert page.startswith('<link rel="artifact-thumbnail"')                                    # 홈페이지(조각)
    assert f'"stale_hours": {tm.STALE_HOURS}' in page and tm.STALE_HOURS == 26                    # 수집이 멈추면 홈페이지가 알리는 기준
    assert len(rows(board / "found.csv")) == 2                       # 두 번째 실행은 덧붙이지 않음
    feeds = {r["agency"]: r for r in rows(board / "feeds_latest.csv")}
    assert feeds["PMDA"]["status"] == "failed" and feeds["PMDA"]["error"].startswith("URLError")
    assert {r["agency"] for r in rows(board / "health.csv")} == {"FDA"}  # 실패한 기관은 건수 기록 없음


def test_missing_items_file_is_recorded_as_empty_run(tmp_path):
    assert tm.load_items(tmp_path, "2026-11-24") == {"items": [], "feeds": []}
    row = tm.run_row("t", "2026-11-24", [], [], 2)
    assert row["new_items"] == 0 and row["exit_code"] == 2


def test_mfds_relay_rewrites_only_relayed_boards(tmp_path):
    """중계 파일이 있는 식약처 게시판만 file:// 로 바뀌고, 나머지 설정은 그대로."""
    spec = importlib.util.spec_from_file_location("mfds_relay", ROOT / "scripts" / "mfds_relay.py")
    relay = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(relay)
    text = (ROOT / "docs/examples/sources.real-trial.toml").read_text(encoding="utf-8")
    f = tmp_path / "relay" / "www.mfds.go.kr" / "ntc0021.xml"
    f.parent.mkdir(parents=True)
    f.write_text("<rss/>", encoding="utf-8")
    out = relay.relayed_sources(text, {"ntc0021": f})
    assert f.resolve().as_uri() in out and "brdId=ntc0021" not in out
    assert "brdId=data0009" in out                       # 중계 파일 없는 게시판은 그대로
    assert out.replace(f'url = "{f.resolve().as_uri()}"', "") == text.replace(
        'url = "https://www.mfds.go.kr/www/rss/brd.do?brdId=ntc0021"', "")


def test_site_labels_relayed_feeds():
    from radar.site import feed_host
    assert feed_host("file:///x/reports/trial/relay/www.mfds.go.kr/ntc0021.xml") == "www.mfds.go.kr (중계)"
    assert feed_host("file:///tmp/feed.xml") == "로컬 파일"
    assert feed_host("https://www.fda.gov/rss.xml") == "www.fda.gov"


def test_state_bundle_carries_the_records_to_an_empty_environment(tmp_path):
    """수집 환경이 새로 만들어져도 이어 간다: 묶음을 빈 폴더에 풀면 실행 기록·중복 제거 상태·현황판이 같고, 다음 실행이 같은 공지를 다시 새 소식으로 올리지 않는다."""
    src, old, new = sources(tmp_path), tmp_path / "old", tmp_path / "new"
    tm.monitor(src, old, datetime(2026, 11, 24, 0, 0, tzinfo=timezone.utc))
    done = tm.export_state(old, tmp_path / "bundle.json", datetime(2026, 11, 24, 0, 5, tzinfo=timezone.utc))
    assert (done["runs"], done["files"] >= 6) == (1, True)           # 실행 1 + 상태 + 현황판 4
    assert done["exported_at"] == "2026-11-24 00:05 UTC" and done["bytes"] == (tmp_path / "bundle.json").stat().st_size   # 올리는 쪽이 그대로 옮겨 적을 값
    back = tm.import_state(new, tmp_path / "bundle.json")
    assert (back["runs"], back["files"], back["exported_at"]) == (1, done["files"], "2026-11-24 00:05 UTC")
    for pattern in tm.BUNDLE_GLOBS:
        for p in old.glob(pattern):
            assert (new / p.relative_to(old)).read_text(encoding="utf-8") == p.read_text(encoding="utf-8"), p.name
    assert not (new / "site").exists()                                # 홈페이지는 다음 실행이 다시 만든다
    again = tm.monitor(src, new, datetime(2026, 11, 24, 6, 0, tzinfo=timezone.utc))
    assert again["new_items"] == 0 and [r["new_items"] for r in rows(new / "board" / "runs.csv")] == ["2", "0"]
    assert '"runs": 2' in (new / "site" / "index.html").read_text(encoding="utf-8")


def test_state_bundle_refuses_to_mix_or_escape(tmp_path):
    src, old = sources(tmp_path), tmp_path / "old"
    with pytest.raises(SystemExit, match="묶을 실행 기록이 없습니다"):
        tm.export_state(tmp_path / "empty", tmp_path / "b.json", datetime(2026, 11, 24, tzinfo=timezone.utc))
    tm.monitor(src, old, datetime(2026, 11, 24, 0, 0, tzinfo=timezone.utc))
    tm.export_state(old, tmp_path / "b.json", datetime(2026, 11, 24, tzinfo=timezone.utc))
    with pytest.raises(SystemExit, match="이미 수집 기록이 있어"):
        tm.import_state(old, tmp_path / "b.json")                      # 기록이 있는 곳에는 풀지 않는다
    for bad in ('{"format": 1, "files": {"../x.json": "{}"}}', '{"format": 1, "files": {"site/index.html": "x"}}',
                '{"format": 1, "files": {"/etc/x": "x"}}', '{"format": 2, "files": {}}', "not json"):
        (tmp_path / "bad.json").write_text(bad, encoding="utf-8")
        with pytest.raises(SystemExit):
            tm.import_state(tmp_path / "fresh", tmp_path / "bad.json")
        assert not (tmp_path / "fresh").exists() and not (tmp_path / "x.json").exists()


def test_state_bundle_command_line(tmp_path, capsys):
    src, old = sources(tmp_path), tmp_path / "old"
    tm.monitor(src, old, datetime(2026, 11, 24, 0, 0, tzinfo=timezone.utc))
    assert tm.main(["--root", str(old), "--export-state", str(tmp_path / "b.json")]) == 0
    assert tm.main(["--root", str(tmp_path / "new"), "--import-state", str(tmp_path / "b.json")]) == 0
    assert '"runs": 1' in capsys.readouterr().out and (tmp_path / "new" / "state" / "seen.json").exists()
    with pytest.raises(SystemExit, match="함께 쓸 수 없습니다"):
        tm.main(["--root", str(old), "--export-state", "a", "--import-state", "b"])


def test_series_entries_are_passed_through_to_the_home_page(tmp_path):
    """정기 작업이 --series 로 준 값이 홈페이지 데이터까지 간다. 주지 않으면 빈 목록."""
    src = sources(tmp_path)
    tm.monitor(src, tmp_path / "a", datetime(2026, 11, 24, 0, 0, tzinfo=timezone.utc), series=("RegRadar=", "Other tool=https://example.org/a"))
    assert '"series": [["RegRadar", ""], ["Other tool", "https://example.org/a"]]' in (tmp_path / "a" / "site" / "index.html").read_text(encoding="utf-8")
    tm.monitor(src, tmp_path / "b", datetime(2026, 11, 24, 0, 0, tzinfo=timezone.utc))
    assert '"series": []' in (tmp_path / "b" / "site" / "index.html").read_text(encoding="utf-8")

