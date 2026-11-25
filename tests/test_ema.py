"""EMA 의약품 데이터(JSON) 수집 테스트.

fixture(tests/fixtures/ema/medicines_synthetic.json)는 실제 파일의 **형식**({"meta", "data"}, snake_case 키 39개,
"Yes"/"No", "DD/MM/YYYY")만 따른 합성 데이터다. 의약품·회사·제품번호는 지어낸 것이다. 네트워크에 접속하지 않는다.
"""
from __future__ import annotations

import io
import json
from email.message import Message
from pathlib import Path

import pytest

from radar.classify import classify, load_watchlist
from radar.ema import EmaJsonSource, EmaMedicinesSource, load_records, parse_eu_date, parse_medicines, record_events
from radar.fetch import RetryPolicy
from radar.sources import load_sources

ROOT = Path(__file__).resolve().parents[1]
FX = Path(__file__).resolve().parent / "fixtures" / "ema" / "medicines_synthetic.json"
DATA = FX.read_bytes()
WL = load_watchlist(ROOT / "tests/fixtures/watchlist.toml")
TODAY = "2026-11-24"


def items(lookback: int = 14):
    return parse_medicines(DATA, TODAY, lookback)


def by_name(name: str):
    return [a for a in items() if f"— {name} " in a.title]


# ---------- 형식 ----------

def test_dates():
    assert parse_eu_date("13/10/2005") == "2005-10-13"
    assert parse_eu_date("") is None and parse_eu_date("2005-10-13") is None and parse_eu_date("31/02/2026") is None


def test_wrapper_and_bare_array_are_both_accepted():
    recs = load_records(DATA)
    assert len(recs) == 9
    assert len(load_records(json.dumps(recs).encode())) == 9


def test_missing_key_fails_loudly():
    recs = load_records(DATA)
    del recs[0]["opinion_adopted_date"]
    with pytest.raises(ValueError, match="missing keys"):
        load_records(json.dumps({"data": recs}).encode())


def test_unexpected_shape_fails_loudly():
    with pytest.raises(ValueError, match="'data' array"):
        load_records(b'{"meta": {}, "data": {"oops": 1}}')


# ---------- 사건 ----------

@pytest.mark.parametrize("name,phrase,topic,priority", [
    ("Synmira", "CHMP positive opinion on 2026-11-12", "approval", "high"),
    ("Denosyn", "marketing authorisation granted on 2026-11-17", "approval", "high"),
    ("Rejectimab", "refusal of marketing authorisation on 2026-11-20", "approval", "high"),
    ("Pullback", "withdrawal of application for marketing authorisation on 2026-11-16", "approval", "high"),
    ("Goneaway", "marketing authorisation withdrawn on 2026-11-21", "other", "high"),
    ("Pausemab", "marketing authorisation suspended on 2026-11-22", "other", "high"),
    ("Novaorig", "marketing authorisation granted on 2026-11-19", "approval", "medium"),
])
def test_events_titles_and_classification(name, phrase, topic, priority):
    (a,) = by_name(name)
    assert a.title.startswith(f"EMA: {phrase} — {name}")
    c = classify(a, WL)
    assert (c.topic, c.priority) == (topic, priority)


def test_biosimilar_flag_and_molecule_from_inn():
    (a,) = by_name("Synmira")
    c = classify(a, WL)
    assert ", biosimilar," in a.title and c.biosimilar and c.molecules == ["adalimumab"]
    (orig,) = by_name("Novaorig")
    assert "biosimilar" not in orig.title and not classify(orig, WL).biosimilar


def test_only_recent_events_within_lookback():
    """오래된 사건(Denosyn 의 9월 의견, Rejectimab 의 10월 부정 의견)은 14일 창 밖이라 빠진다."""
    assert [a.title.split(" — ")[0] for a in by_name("Denosyn")] == ["EMA: marketing authorisation granted on 2026-11-17"]
    assert len(by_name("Rejectimab")) == 1
    assert len(items(lookback=60)) > len(items())


def test_commission_decision_date_alone_is_not_an_event():
    """EC 결정일은 변경 허가 때마다 바뀐다. Oldmab 은 EC 결정일만 최근이라 공지가 없어야 한다."""
    assert by_name("Oldmab") == []


def test_veterinary_is_excluded():
    assert by_name("Vetsyn") == []


def test_ids_dates_urls():
    (a,) = by_name("Denosyn")
    assert a.id == "ema:EMEA/H/C/009002:authorisation:2026-11-17"
    assert (a.published, a.date_estimated, a.agency, a.region) == ("2026-11-17", False, "EMA", "EU")
    assert a.url == "https://example.org/ema/medicines/denosyn"
    assert a.summary == "EMEA/H/C/009002, status: Authorised"


def test_withdrawn_from_rolling_review_has_no_end_event():
    rec = load_records(DATA)[0] | {"medicine_status": "Withdrawn from rolling review", "opinion_adopted_date": "",
                                   "withdrawal_expiry_revocation_lapse_of_marketing_authorisation_date": "20/11/2026"}
    assert record_events(rec, "2026-11-10") == []


# ---------- 수집 ----------

class Server:
    def __init__(self, *bodies):
        self.bodies = list(bodies)

    def __call__(self, req, timeout):
        body = self.bodies.pop(0)
        if isinstance(body, Exception):
            raise body
        resp = io.BytesIO(body)
        resp.headers = Message()
        resp.headers["ETag"] = '"e1"'
        return resp


def test_source_fetch_and_304():
    import urllib.error

    src = EmaMedicinesSource("https://example.org/medicines.json", policy=RetryPolicy(retries=0),
                             sleep=lambda _: None, opener=Server(DATA))
    assert len(src.fetch(fetched_on=TODAY)) == 7 and src.last_status == "ok"
    src.opener = Server(urllib.error.HTTPError(src.url, 304, "nm", Message(), None))
    assert src.fetch(fetched_on=TODAY) == [] and src.last_status == "not_modified"


def write_cfg(tmp_path: Path, url: str) -> Path:
    p = tmp_path / "s.toml"
    p.write_text(f'[settings]\ndelay_seconds = 0\nretries = 0\ndata_lookback_days = 14\n[[sources]]\n'
                 f'type = "ema_medicines"\nagency = "EMA"\nregion = "EU"\nlanguage = "en"\nurl = "{url}"\nenabled = true\n',
                 encoding="utf-8")
    return p


def test_sources_toml_builds_ema_source(tmp_path):
    _, (src,) = load_sources(write_cfg(tmp_path, "https://example.org/medicines.json"))
    assert isinstance(src, EmaJsonSource) and (src.kind, src.lookback_days) == ("ema_medicines", 14)


def test_live_run_end_to_end_with_local_file(tmp_path):
    from radar.cli import run_live

    items_, meta = run_live(write_cfg(tmp_path, FX.as_uri()), ROOT / "tests/fixtures/watchlist.toml", tmp_path / "o",
                            "2026-11-17", tmp_path / "seen.json", TODAY)
    # --since 2026-11-17: Synmira(11-12)·Pullback(11-16) 는 빠지고 5건
    assert len(items_) == 5 and meta.failures == {}
    md = (tmp_path / "o" / f"digest_{TODAY}.md").read_text(encoding="utf-8")
    assert "EMA: refusal of marketing authorisation on 2026-11-20 — Rejectimab" in md
