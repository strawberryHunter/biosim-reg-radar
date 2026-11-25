"""다이제스트의 기계용 사본(items_<날짜>.json) 테스트."""
from __future__ import annotations

import json
from pathlib import Path

from radar.cli import run, run_live
from radar.digest import ITEM_FIELDS

ROOT = Path(__file__).resolve().parents[1]
FX = Path(__file__).resolve().parent / "fixtures" / "feeds"
WL = ROOT / "tests/fixtures/watchlist.toml"
TODAY = "2026-11-24"


def test_synthetic_run_writes_items_json_matching_digest(tmp_path):
    items = run(ROOT / "data/synthetic/feeds", WL, tmp_path, "2026-11-18", None, TODAY)
    data = json.loads((tmp_path / f"items_{TODAY}.json").read_text(encoding="utf-8"))
    assert (data["run_date"], data["mode"], data["failures"]) == (TODAY, "synthetic", {})
    assert len(data["items"]) == len(items) == 17
    assert set(data["items"][0]) == set(ITEM_FIELDS)
    assert [i["priority"] for i in data["items"]][:9] == ["high"] * 9  # 다이제스트와 같은 순서


def test_sample_output_items_json_is_committed():
    assert (ROOT / "sample_output" / f"items_{TODAY}.json").exists()


def test_live_items_json_records_failures(tmp_path):
    cfg = tmp_path / "s.toml"
    cfg.write_text(
        "[settings]\ndelay_seconds = 0\n"
        f'[[sources]]\nagency = "FDA"\nregion = "US"\nlanguage = "en"\nurl = "{(FX / "rss2_basic.xml").as_uri()}"\nenabled = true\n'
        f'[[sources]]\nagency = "PMDA"\nregion = "JP"\nlanguage = "en"\nurl = "{(FX / "nope.xml").as_uri()}"\nenabled = true\n',
        encoding="utf-8")
    run_live(cfg, WL, tmp_path / "out", None, None, TODAY)
    data = json.loads((tmp_path / "out" / f"items_{TODAY}.json").read_text(encoding="utf-8"))
    assert data["mode"] == "live" and data["agencies"] == ["FDA", "PMDA"]
    assert "PMDA" in data["failures"] and len(data["items"]) == 3
