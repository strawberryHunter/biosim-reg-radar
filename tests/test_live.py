"""실제 피드 경로(--source live) 테스트. 피드는 전부 tests/fixtures/feeds 의 합성 XML 을 file:// 로 읽는다.

외부 네트워크에 접속하지 않는다.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from radar.cli import EXIT_LIVE_FAILED, LiveRunError, main, run, run_live
from radar.health import SourceHealth, health_path_for
from radar.models import DigestMeta
from radar.sources import LiveSettings, RSSSource, collect, load_sources

ROOT = Path(__file__).resolve().parents[1]
FX = Path(__file__).resolve().parent / "fixtures" / "feeds"
WL = ROOT / "tests/fixtures/watchlist.toml"
TODAY = "2026-11-24"


def uri(name: str) -> str:
    return (FX / name).as_uri()


def write_sources(path: Path, feeds: list[tuple[str, str, str]], settings: str = "delay_seconds = 0") -> Path:
    """(agency, region, url) 목록으로 임시 sources.toml 을 만든다."""
    blocks = [f'[[sources]]\nagency = "{a}"\nregion = "{r}"\nlanguage = "en"\nurl = "{u}"\nenabled = true\n'
              for a, r, u in feeds]
    path.write_text(f"[settings]\n{settings}\n\n" + "\n".join(blocks), encoding="utf-8")
    return path


# ---------- 2-1 설정 ----------

def test_default_sources_file_has_nothing_enabled():
    """0단계(약관 확인) 전이므로 저장소의 기본 설정은 전부 꺼져 있고 URL 도 비어 있다."""
    settings, sources = load_sources(ROOT / "config/sources.toml")
    assert sources == []
    assert settings == LiveSettings(timeout_seconds=20, delay_seconds=2,
                                    user_agent="biosim-reg-radar/0.1", stale_after_runs=3)


def test_enabled_source_without_url_is_rejected(tmp_path):
    p = write_sources(tmp_path / "s.toml", [("FDA", "US", "")])
    with pytest.raises(ValueError, match="#1 \\(FDA\\)"):
        load_sources(p)


def test_source_with_missing_key_is_rejected(tmp_path):
    p = tmp_path / "s.toml"
    p.write_text('[[sources]]\nagency = "FDA"\nurl = ""\nenabled = false\n', encoding="utf-8")
    with pytest.raises(ValueError, match="missing"):
        load_sources(p)


def test_disabled_sources_are_skipped(tmp_path):
    p = write_sources(tmp_path / "s.toml", [("FDA", "US", uri("rss2_basic.xml"))])
    p.write_text(p.read_text(encoding="utf-8") + '\n[[sources]]\nagency = "EMA"\nregion = "EU"\n'
                 'language = "en"\nurl = ""\nenabled = false\n', encoding="utf-8")
    _, sources = load_sources(p)
    assert [s.agency for s in sources] == ["FDA"]


# ---------- 2-2 요청 옵션 ----------

def test_user_agent_and_timeout_come_from_settings(tmp_path):
    p = write_sources(tmp_path / "s.toml", [("FDA", "US", uri("rss2_basic.xml"))],
                      settings='timeout_seconds = 5\nuser_agent = "generic-tool/1.0"')
    (src,) = load_sources(p)[1]
    assert src.timeout == 5
    assert src.request().get_header("User-agent") == "generic-tool/1.0"


def test_delay_only_between_feeds():
    slept: list[float] = []
    sources = [RSSSource(a, "US", uri("rss2_basic.xml")) for a in ("A", "B", "C")]
    collect(sources, 1.5, TODAY, sleep=slept.append)
    assert slept == [1.5, 1.5]


# ---------- 2-3 실패 격리 ----------

def test_one_failing_source_does_not_stop_others():
    sources = [RSSSource("FDA", "US", uri("rss2_basic.xml")),
               RSSSource("PMDA", "JP", uri("does_not_exist.xml")),
               RSSSource("EMA", "EU", uri("broken.xml")),
               RSSSource("MFDS", "KR", uri("euc_kr.xml"))]
    got = collect(sources, 0, TODAY, sleep=lambda _: None)
    assert got.counts == {"FDA": 3, "MFDS": 1}
    assert set(got.failures) == {"PMDA", "EMA"}
    assert got.failures["EMA"].startswith("ParseError")
    assert not got.all_failed


def test_failures_for_same_agency_are_combined():
    sources = [RSSSource("PMDA", "JP", uri("nope1.xml")), RSSSource("PMDA", "JP", uri("nope2.xml"))]
    got = collect(sources, 0, TODAY, sleep=lambda _: None)
    assert got.failures["PMDA"].count(";") == 1
    assert got.all_failed


def test_live_digest_header_and_status(tmp_path):
    cfg = write_sources(tmp_path / "s.toml", [("FDA", "US", uri("rss2_basic.xml")),
                                               ("PMDA", "JP", uri("does_not_exist.xml"))])
    items, meta = run_live(cfg, WL, tmp_path / "out", None, None, TODAY)
    md = (tmp_path / "out" / f"digest_{TODAY}.md").read_text(encoding="utf-8")
    page = (tmp_path / "out" / f"digest_{TODAY}.html").read_text(encoding="utf-8")
    slack = json.loads((tmp_path / "out" / f"slack_{TODAY}.json").read_text(encoding="utf-8"))
    assert items and meta.mode == "live"
    assert "> 실제 피드: FDA, PMDA" in md
    assert "합성 데이터" not in md and "합성 데이터" not in page
    assert "## 수집 상태" in md and "- 수집 실패: PMDA — 파일 없음 · URLError" in md
    assert "수집 실패: PMDA" in page and "수집 실패: PMDA" in slack["text"]


def test_all_sources_failing_still_writes_digest_then_raises(tmp_path):
    cfg = write_sources(tmp_path / "s.toml", [("PMDA", "JP", uri("does_not_exist.xml"))])
    with pytest.raises(LiveRunError, match="all sources failed"):
        run_live(cfg, WL, tmp_path / "out", None, None, TODAY)
    md = (tmp_path / "out" / f"digest_{TODAY}.md").read_text(encoding="utf-8")
    assert "신규 0건" in md and "수집 실패: PMDA" in md


def test_cli_exit_codes(tmp_path, capsys):
    ok = write_sources(tmp_path / "ok.toml", [("FDA", "US", uri("rss2_basic.xml")),
                                               ("PMDA", "JP", uri("does_not_exist.xml"))])
    bad = write_sources(tmp_path / "bad.toml", [("PMDA", "JP", uri("does_not_exist.xml"))])
    none = tmp_path / "none.toml"
    none.write_text("[settings]\n", encoding="utf-8")
    base = ["--source", "live", "--watchlist", str(WL), "--out", str(tmp_path / "o"), "--date", TODAY]
    assert main(base + ["--sources", str(ok)]) == 0
    assert "fetch failed: PMDA" in capsys.readouterr().err
    assert main(base + ["--sources", str(bad)]) == EXIT_LIVE_FAILED
    assert main(base + ["--sources", str(none)]) == EXIT_LIVE_FAILED
    assert "no enabled sources" in capsys.readouterr().err


def test_live_never_reads_synthetic_feeds(tmp_path):
    cfg = write_sources(tmp_path / "s.toml", [("FDA", "US", uri("rss2_basic.xml"))])
    items, _ = run_live(cfg, WL, tmp_path / "out", None, None, TODAY)
    assert len(items) == 3 and {a.agency for a in items} == {"FDA"}  # rss2_basic.xml 의 3건만
    assert not any(a.synthetic for a in items)


def test_default_cli_is_synthetic_and_unchanged(tmp_path):
    assert main(["--since", "2026-11-18", "--date", TODAY, "--out", str(tmp_path)]) == 0
    for f in (ROOT / "sample_output").iterdir():
        assert (tmp_path / f.name).read_bytes() == f.read_bytes(), f.name


# ---------- 조용한 고장(연속 0건) ----------

def test_health_counts_zero_runs_and_resets(tmp_path):
    h = SourceHealth(tmp_path / "seen.health.json")
    for d in ("2026-11-20", "2026-11-23", "2026-11-24"):
        h.update({"TGA": 0, "FDA": 2}, d)
    assert h.stale(3) == {"TGA": 3}
    assert (h.state["FDA"]["zero_runs"], h.state["FDA"]["last_nonzero"]) == (0, "2026-11-24")
    assert h.state["FDA"]["history"] == [2, 2, 2]
    h.update({"TGA": 1}, "2026-11-25")
    assert h.stale(1) == {}


def test_health_failed_run_does_not_change_count(tmp_path):
    h = SourceHealth(None)
    h.update({"TGA": 0}, "2026-11-23")
    h.update({}, "2026-11-24")  # TGA 수집 실패: counts 에 없음
    assert h.state["TGA"]["zero_runs"] == 1


def test_health_persists_next_to_state(tmp_path):
    state = tmp_path / "seen.json"
    assert health_path_for(state) == tmp_path / "seen.health.json"
    assert health_path_for(None) is None
    cfg = write_sources(tmp_path / "s.toml", [("TGA", "AU", uri("empty_rss.xml")),
                                               ("FDA", "US", uri("rss2_basic.xml"))],
                        settings="delay_seconds = 0\nstale_after_runs = 2")
    _, first = run_live(cfg, WL, tmp_path / "o1", None, state, "2026-11-23")
    _, second = run_live(cfg, WL, tmp_path / "o2", None, state, TODAY)
    assert first.stale == {} and second.stale == {"TGA": 2}
    md = (tmp_path / "o2" / f"digest_{TODAY}.md").read_text(encoding="utf-8")
    assert "- 피드 0건 2회 연속: TGA" in md
    assert json.loads((tmp_path / "seen.health.json").read_text())["TGA"]["zero_runs"] == 2


def test_synthetic_meta_renders_nothing_extra(tmp_path):
    from radar.digest import notice, status_lines

    assert status_lines(DigestMeta()) == []
    assert "합성 데이터" in notice(DigestMeta())
    items = run(ROOT / "data/synthetic/feeds", WL, tmp_path, "2026-11-18", None, TODAY)
    assert items and all(a.synthetic for a in items)


def test_per_feed_results_are_recorded(tmp_path):
    """운영자가 '무엇을 어떻게 읽었나' 를 볼 수 있게 피드별 결과(성공·그대로·실패, 건수, 제외)를 남긴다."""
    cfg = tmp_path / "s.toml"
    cfg.write_text(
        "[settings]\ndelay_seconds = 0\n"
        f'[[sources]]\nagency = "FDA"\nregion = "US"\nlanguage = "en"\nurl = "{uri("rss2_basic.xml")}"\nenabled = true\n'
        'skip_title_patterns = ["annual report"]\n'
        f'[[sources]]\nagency = "PMDA"\nregion = "JP"\nlanguage = "en"\nurl = "{uri("does_not_exist.xml")}"\nenabled = true\n',
        encoding="utf-8")
    _, meta = run_live(cfg, WL, tmp_path / "out", None, None, TODAY)
    fda, pmda = meta.feeds
    assert (fda["agency"], fda["kind"], fda["status"], fda["items"], fda["skipped"]) == ("FDA", "rss", "ok", 3, 1)
    assert (pmda["status"], pmda["items"]) == ("failed", 0) and pmda["error"].startswith("URLError")
    data = json.loads((tmp_path / "out" / f"items_{TODAY}.json").read_text(encoding="utf-8"))
    assert [f["status"] for f in data["feeds"]] == ["ok", "failed"]


def test_daily_workflow_runs_after_us_and_eu_close():
    """매일 실행은 미국 동부 업무 마감(18시 이후)과 EMA 18:00 CET 갱신 이후다."""
    text = (ROOT / ".github" / "workflows" / "daily.yml").read_text(encoding="utf-8")
    assert '- cron: "37 23 * * 0-4"' in text
