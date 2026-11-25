"""EMA 공개 데이터(JSON) 수집 — 의약품(허가·의견·철회), DHPC(안전성 서한), 공급 부족.

세 파일 모두 {"meta": {...}, "data": [...]} 형식, 빈 값 "", 날짜 "DD/MM/YYYY", 목록은 ";" 로 이은 문자열이다.
아래는 의약품 표 설명이고, DHPC·공급 부족은 파일 끝쪽 구역에 있다.

[의약품] 중앙허가 의약품의 허가·의견·철회 사건.

EMA 는 중앙허가 의약품 전체 표를 하루 두 번 JSON 으로 내놓는다
("These data files specifically target use via automated systems." — EMA JSON 안내 페이지).
표는 "지금 상태" 스냅숏이라, 의약품 한 행에 사건별 날짜 열이 따로 있다:

    opinion_adopted_date (+ opinion_status Positive/Negative)  → CHMP 긍정/부정 의견
    marketing_authorisation_date                              → 허가
    withdrawal_of_application_date                            → 허가 신청 철회
    refusal_of_marketing_authorisation_date                   → 허가 거부
    withdrawal_expiry_revocation_lapse_of_marketing_authorisation_date → 허가 종료(철회·만료·취소·실효)
    suspension_of_marketing_authorisation_date                → 허가 정지

이 모듈은 사람용 의약품(category = Human)의 각 사건을 **그 날짜를 게시일로 하는 공지**로 바꾸고,
최근 lookback_days 일 안의 사건만 남긴다(오래된 역사가 한꺼번에 쏟아지지 않게).
european_commission_decision_date 는 변경 허가 때마다 바뀌어 사건으로 쓰지 않는다.

파일 형식 (2026-11 확인): {"meta": {...}, "data": [ {snake_case 키 39개}, ... ]}, 빈 값은 "",
플래그는 "Yes"/"No", 날짜는 "DD/MM/YYYY". 필요한 키가 없으면 ValueError (조용히 틀리지 않게).
"""
from __future__ import annotations

import json
import time
import urllib.request
from datetime import date, timedelta
from typing import Callable

from .fetch import RetryPolicy, ValidatorCache, download
from .models import Announcement

REQUIRED = ("category", "name_of_medicine", "ema_product_number", "medicine_status", "opinion_status",
            "international_non_proprietary_name_common_name", "biosimilar",
            "marketing_authorisation_developer_applicant_holder", "opinion_adopted_date",
            "withdrawal_of_application_date", "marketing_authorisation_date",
            "refusal_of_marketing_authorisation_date",
            "withdrawal_expiry_revocation_lapse_of_marketing_authorisation_date",
            "suspension_of_marketing_authorisation_date", "medicine_url")
END_WORDS = {"Withdrawn": "withdrawn", "Expired": "expired", "Revoked": "revoked", "Lapsed": "lapsed"}


def parse_eu_date(raw: str) -> str | None:
    """"13/10/2005" → "2005-10-13". 비었거나 형식이 다르면 None."""
    parts = (raw or "").strip().split("/")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        return None
    try:
        return date(int(parts[2]), int(parts[1]), int(parts[0])).isoformat()
    except ValueError:
        return None


def load_records(data: bytes, required: tuple[str, ...] = REQUIRED, label: str = "EMA medicines JSON") -> list[dict]:
    """JSON 바이트 → 레코드 목록. {"data": [...]} 와 맨 배열 모두 받는다. 필요한 키가 없으면 ValueError."""
    doc = json.loads(data.decode("utf-8-sig"))
    records = doc.get("data") if isinstance(doc, dict) else doc
    if not isinstance(records, list):
        raise ValueError(f"{label}: expected a 'data' array")
    if records:
        missing = [k for k in required if k not in records[0]]
        if missing:
            raise ValueError(f"{label}: missing keys {missing}")
    return records


def _phrase(event: str, rec: dict) -> str | None:
    """사건 이름 → 제목의 사건 부분. 분류 규칙(TOPIC_RULES)이 알아보는 표현을 쓴다."""
    if event == "opinion":
        status = rec["opinion_status"].strip().lower()
        return f"CHMP {status} opinion" if status in ("positive", "negative") else None
    if event == "end":
        word = END_WORDS.get(rec["medicine_status"].strip())
        return f"marketing authorisation {word}" if word else None
    return {"authorisation": "marketing authorisation granted",
            "application_withdrawal": "withdrawal of application for marketing authorisation",
            "refusal": "refusal of marketing authorisation",
            "suspension": "marketing authorisation suspended"}[event]


EVENT_DATES = (("opinion", "opinion_adopted_date"), ("authorisation", "marketing_authorisation_date"),
               ("application_withdrawal", "withdrawal_of_application_date"),
               ("refusal", "refusal_of_marketing_authorisation_date"),
               ("end", "withdrawal_expiry_revocation_lapse_of_marketing_authorisation_date"),
               ("suspension", "suspension_of_marketing_authorisation_date"))


def _subject(rec: dict) -> str:
    name, inn = rec["name_of_medicine"].strip(), rec["international_non_proprietary_name_common_name"].strip()
    subject = f"{name} ({inn})" if inn and inn.lower() != name.lower() else name
    if rec["biosimilar"].strip() == "Yes":
        subject += ", biosimilar"
    holder = rec["marketing_authorisation_developer_applicant_holder"].strip()
    return f"{subject}, {holder}" if holder else subject


def record_events(rec: dict, since: str) -> list[Announcement]:
    """한 의약품 레코드 → since 이후 날짜의 사건 공지들 (사람용 의약품만)."""
    if rec["category"].strip() != "Human":
        return []
    out = []
    for event, key in EVENT_DATES:
        when, phrase = parse_eu_date(rec[key]), _phrase(event, rec)
        if not when or when < since or not phrase:
            continue
        out.append(Announcement(
            id=f"ema:{rec['ema_product_number'].strip()}:{event}:{when}", agency="EMA", region="EU",
            published=when, title=f"EMA: {phrase} on {when} — {_subject(rec)}",
            # 요약은 제목이 other 일 때 분류에 다시 쓰이므로 식별 정보만 둔다
            summary=f"{rec['ema_product_number'].strip()}, status: {rec['medicine_status'].strip()}",
            url=rec["medicine_url"].strip(), language="en"))
    return out


def _since(fetched_on: str, lookback_days: int) -> str:
    return (date.fromisoformat(fetched_on) - timedelta(days=lookback_days)).isoformat()


def parse_medicines(data: bytes, fetched_on: str, lookback_days: int) -> list[Announcement]:
    since = _since(fetched_on, lookback_days)
    return [a for rec in load_records(data) for a in record_events(rec, since)]


# ---------- [DHPC] 의료 전문가 대상 안전성 서한 ----------
# 레코드 하나 = DHPC 하나. 게시일은 배포일(dissemination_date), 없으면 처음 게시일.
# 제목에 "DHPC" 가 들어가므로 기존 safety 규칙이 안전성으로 분류한다.

DHPC_REQUIRED = ("category", "name_of_medicine", "active_substances", "dhpc_type", "regulatory_outcome",
                 "dissemination_date", "first_published_date", "dhpc_url")


def dhpc_event(rec: dict, since: str) -> Announcement | None:
    if rec["category"].strip() != "Human":
        return None
    when = parse_eu_date(rec["dissemination_date"]) or parse_eu_date(rec["first_published_date"])
    if not when or when < since:
        return None
    kinds = "; ".join(k.strip().lower() for k in rec["dhpc_type"].split(";") if k.strip())
    outcome = rec["regulatory_outcome"].strip().lower()
    name, subs = rec["name_of_medicine"].strip(), rec["active_substances"].strip().replace(";", ", ")
    title = (f"EMA DHPC on {when}" + (f" ({kinds})" if kinds else "") + (f", outcome: {outcome}" if outcome else "")
             + f" — {name}" + (f" ({subs})" if subs and subs.lower() != name.lower() else ""))
    url = rec["dhpc_url"].strip()
    return Announcement(id=f"ema-dhpc:{url}:{when}", agency="EMA", region="EU", published=when, title=title,
                        summary=f"DHPC, {name}", url=url, language="en")


def parse_dhpc(data: bytes, fetched_on: str, lookback_days: int) -> list[Announcement]:
    since = _since(fetched_on, lookback_days)
    recs = load_records(data, DHPC_REQUIRED, "EMA DHPC JSON")
    return [a for a in (dhpc_event(r, since) for r in recs) if a]


# ---------- [공급 부족] ----------
# 처음 게시일 → "부족 보고", 마지막 갱신일 → "부족 정보 갱신"(해소·단종 포함). 상태는 제목에 사실로만 적는다.
# 지금 분류 규칙에는 공급(supply) 유형이 없어 FYI 로 분류된다 (TODO.md ④, RA 결정 대기).

SHORTAGE_REQUIRED = ("category", "medicine_affected", "supply_shortage_status",
                     "international_non_proprietary_name_inn_or_common_name", "availability_of_alternatives",
                     "first_published_date", "last_updated_date", "shortage_url")
SHORTAGE_STATUS = {"Shortage ongoing": "ongoing", "Shortage resolved": "resolved",
                   "Medicine discontinued": "medicine discontinued"}


def _shortage_subject(rec: dict) -> str:
    med = rec["medicine_affected"].strip()
    inn = rec["international_non_proprietary_name_inn_or_common_name"].strip().replace(";", ", ")
    subject = f"{med} ({inn})" if inn and inn.lower() not in med.lower() else med
    status = SHORTAGE_STATUS.get(rec["supply_shortage_status"].strip(), rec["supply_shortage_status"].strip().lower())
    alt = rec["availability_of_alternatives"].strip()
    return f"{subject}, status: {status}" + (f", alternatives: {alt.lower()}" if alt else "")


def shortage_events(rec: dict, since: str) -> list[Announcement]:
    if rec["category"].strip() != "Human":
        return []
    first, updated = parse_eu_date(rec["first_published_date"]), parse_eu_date(rec["last_updated_date"])
    url, subject = rec["shortage_url"].strip(), _shortage_subject(rec)
    events = [("reported", first, "medicine shortage reported")]
    if updated and updated != first:
        events.append(("updated", updated, "shortage update"))
    return [Announcement(id=f"ema-shortage:{url}:{kind}:{when}", agency="EMA", region="EU", published=when,
                         title=f"EMA: {phrase} on {when} — {subject}", summary=f"supply, {rec['medicine_affected'].strip()}",
                         url=url, language="en")
            for kind, when, phrase in events if when and when >= since]


def parse_shortages(data: bytes, fetched_on: str, lookback_days: int) -> list[Announcement]:
    since = _since(fetched_on, lookback_days)
    recs = load_records(data, SHORTAGE_REQUIRED, "EMA shortages JSON")
    return [a for r in recs for a in shortage_events(r, since)]


# ---------- 수집 ----------

PARSERS = {"ema_medicines": parse_medicines, "ema_dhpc": parse_dhpc, "ema_shortages": parse_shortages}


class EmaJsonSource:
    """sources.toml 의 type = "ema_medicines" | "ema_dhpc" | "ema_shortages" 항목. url 은 해당 JSON 파일 주소."""

    kind = "ema_medicines"

    def __init__(self, url: str, lookback_days: int = 14, timeout: float = 20,
                 user_agent: str = "biosim-reg-radar/0.1", policy: RetryPolicy | None = None,
                 cache: ValidatorCache | None = None, sleep: Callable[[float], None] = time.sleep,
                 opener: Callable = urllib.request.urlopen, kind: str | None = None):
        self.kind = kind or self.kind
        self.agency, self.region, self.url, self.lookback_days = "EMA", "EU", url, lookback_days
        self.timeout, self.user_agent = timeout, user_agent
        self.policy, self.cache = policy or RetryPolicy(), cache or ValidatorCache(None)
        self.sleep, self.opener = sleep, opener
        self.last_status = ""

    def fetch(self, fetched_on: str | None = None) -> list[Announcement]:
        fetched_on = fetched_on or date.today().isoformat()
        resp = download(self.url, timeout=self.timeout, user_agent=self.user_agent,
                        validators=self.cache.get(self.url), policy=self.policy,
                        sleep=self.sleep, opener=self.opener)
        self.last_status = resp.status
        if resp.status == "not_modified":
            return []
        items = PARSERS[self.kind](resp.body, fetched_on, self.lookback_days)
        self.cache.remember(self.url, resp)
        return items


class EmaMedicinesSource(EmaJsonSource):
    """예전 이름 호환: type = "ema_medicines"."""

    kind = "ema_medicines"
