"""EMA DHPC(안전성 서한)·공급 부족 JSON 수집 테스트.

fixture 는 실제 파일의 형식({"meta","data"}, 키 이름, "DD/MM/YYYY", ";" 목록)만 따른 합성 데이터다. 네트워크 없음.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from radar.classify import classify, load_watchlist
from radar.ema import EmaJsonSource, load_records, parse_dhpc, parse_shortages, DHPC_REQUIRED
from radar.sources import load_sources

ROOT = Path(__file__).resolve().parents[1]
FX = Path(__file__).resolve().parent / "fixtures" / "ema"
DHPC = (FX / "dhpc_synthetic.json").read_bytes()
SHORT = (FX / "shortages_synthetic.json").read_bytes()
WL = load_watchlist(ROOT / "tests/fixtures/watchlist.toml")
TODAY = "2026-11-24"


def titled(items, name):
    return [a for a in items if f"— {name}" in a.title]


# ---------- DHPC ----------

def test_dhpc_recent_human_only():
    got = parse_dhpc(DHPC, TODAY, 14)
    assert sorted(a.title.split(" — ")[1].split(" (")[0] for a in got) == ["Combosyn", "Infsyn", "Tocisyn"]
    # Oldsafe(4월)는 기간 밖, Vetdhpc 는 동물용이라 빠진다


@pytest.mark.parametrize("name,title,priority,molecules", [
    ("Tocisyn", "EMA DHPC on 2026-11-18 (medication error; quality defect) — Tocisyn (tocilizumab)", "high", ["tocilizumab"]),
    ("Infsyn", "EMA DHPC on 2026-11-21 (safety signal), outcome: variation — Infsyn (infliximab)", "high", ["infliximab"]),
    ("Combosyn", "EMA DHPC on 2026-11-19 (restriction of indication; referral - article 20 procedure), outcome: suspension "
                 "— Combosyn (synthmab, synthinib)", "medium", []),
])
def test_dhpc_titles_and_safety_classification(name, title, priority, molecules):
    (a,) = titled(parse_dhpc(DHPC, TODAY, 14), name)
    c = classify(a, WL)
    assert a.title == title
    assert (c.topic, c.priority, c.molecules) == ("safety", priority, molecules)


def test_dhpc_date_falls_back_to_first_published():
    (a,) = titled(parse_dhpc(DHPC, TODAY, 14), "Infsyn")
    assert a.published == "2026-11-21"  # 배포일이 비어 있으면 처음 게시일


def test_dhpc_missing_key_fails_loudly():
    recs = load_records(DHPC, DHPC_REQUIRED, "EMA DHPC JSON")
    del recs[0]["dhpc_type"]
    with pytest.raises(ValueError, match="EMA DHPC JSON: missing keys"):
        parse_dhpc(json.dumps({"data": recs}).encode(), TODAY, 14)


# ---------- 공급 부족 ----------

def test_shortage_events():
    got = parse_shortages(SHORT, TODAY, 14)
    assert sorted(a.title for a in got) == [
        "EMA: medicine shortage reported on 2026-11-20 — Refmira (adalimumab), status: ongoing, alternatives: yes",
        "EMA: shortage update on 2026-11-16 — Oldshort (synthetinib), status: resolved",
        "EMA: shortage update on 2026-11-22 — Refeye (aflibercept), status: medicine discontinued, alternatives: no",
    ]
    # Ancient 는 처음 게시·갱신 모두 기간 밖이라 빠진다


def test_shortages_are_fyi_until_a_supply_topic_exists():
    """공급(supply) 유형은 아직 없다(TODO ④). 성분이 맞으면 보통까지 올라온다."""
    (a,) = titled(parse_shortages(SHORT, TODAY, 14), "Refmira")
    c = classify(a, WL)
    assert (c.topic, c.priority, c.molecules) == ("other", "medium", ["adalimumab"])


def test_shortage_ids_differ_per_event():
    long_window = parse_shortages(SHORT, TODAY, 400)
    ids = [a.id for a in long_window if "refeye" in a.url]
    assert len(ids) == 2 and len(set(ids)) == 2  # 보고(3월)와 갱신(11월)은 다른 공지


# ---------- 설정 ----------

@pytest.mark.parametrize("kind", ["ema_dhpc", "ema_shortages", "ema_medicines"])
def test_sources_toml_builds_each_ema_kind(tmp_path, kind):
    p = tmp_path / "s.toml"
    p.write_text(f'[settings]\ndelay_seconds = 0\n[[sources]]\ntype = "{kind}"\nagency = "EMA"\nregion = "EU"\n'
                 f'language = "en"\nurl = "https://example.org/x.json"\nenabled = true\n', encoding="utf-8")
    _, (src,) = load_sources(p)
    assert isinstance(src, EmaJsonSource) and src.kind == kind


def test_live_run_with_all_three_ema_files(tmp_path):
    from radar.cli import run_live

    blocks = "".join(f'[[sources]]\ntype = "{k}"\nagency = "EMA"\nregion = "EU"\nlanguage = "en"\n'
                     f'url = "{(FX / f).as_uri()}"\nenabled = true\n'
                     for k, f in (("ema_medicines", "medicines_synthetic.json"), ("ema_dhpc", "dhpc_synthetic.json"),
                                  ("ema_shortages", "shortages_synthetic.json")))
    cfg = tmp_path / "s.toml"
    cfg.write_text("[settings]\ndelay_seconds = 0\nretries = 0\n" + blocks, encoding="utf-8")
    items, meta = run_live(cfg, ROOT / "tests/fixtures/watchlist.toml", tmp_path / "o", None, None, TODAY)
    assert len(items) == 7 + 3 + 3 and meta.failures == {} and meta.agencies == ["EMA"]
