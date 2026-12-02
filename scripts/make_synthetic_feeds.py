"""Generate synthetic regulatory announcements for demo and tests.

Every record is fictional. Agency codes are used only as routing labels;
titles, product codes, companies and URLs are invented. Output is
deterministic (fixed seed) so tests and sample reports are reproducible.

    python scripts/make_synthetic_feeds.py --end 2026-11-24 --days 14
"""
from __future__ import annotations

import argparse
import json
import random
from datetime import date, timedelta
from pathlib import Path

AGENCIES = {
    "FDA": ("US", "en"),
    "EMA": ("EU", "en"),
    "MFDS": ("KR", "ko"),
    "PMDA": ("JP", "en"),
    "HC": ("CA", "en"),
    "TGA": ("AU", "en"),
}

MOLECULES = [
    "adalimumab", "infliximab", "trastuzumab", "bevacizumab", "rituximab",
    "ustekinumab", "denosumab", "aflibercept", "tocilizumab", "omalizumab",
    "pembrolizumab", "insulin glargine",
]
COMPANIES = ["Northwind Bio", "Contoso Biologics", "Fabrikam Pharma", "Tailspin Therapeutics", "Lumen Biosciences"]

TEMPLATES_EN = [
    ("approval", "Marketing authorisation granted for {mol} biosimilar {code} ({co})"),
    ("approval", "New indication approved for {mol} biosimilar {code}"),
    ("interchangeability", "Interchangeable designation granted for {mol} biosimilar {code}"),
    ("guidance_draft", "Draft guidance: comparative efficacy studies for biosimilar monoclonal antibodies - comments open"),
    ("guidance_draft", "Draft reflection paper on switching studies for biosimilar products"),
    ("guidance_final", "Final guidance: quality considerations for demonstrating biosimilarity"),
    ("guidance_final", "Revised guideline on immunogenicity assessment of therapeutic proteins"),
    ("safety", "Safety communication: updated labeling for {mol} products (class-wide)"),
    ("recall", "Recall notice: {code} prefilled syringe lot (particulate matter)"),
    ("inspection", "GMP inspection outcome published for biologics fill-finish site ({co})"),
    ("inspection", "Warning letter issued to drug substance manufacturer ({co})"),
    ("pricing", "Reimbursement decision for {mol} biosimilars - listing effective next quarter"),
    ("consultation", "Public consultation on electronic product information (ePI) format"),
    ("other", "Agency annual report on review performance published"),
    ("other", "Updated fee schedule for scientific advice meetings"),
]
TEMPLATES_KO = [
    ("approval", "{mol} 바이오시밀러 {code} 품목허가 ({co})"),
    ("guidance_draft", "바이오시밀러 동등성 평가 가이드라인 개정안 의견조회"),
    ("guidance_final", "생물의약품 품질평가 가이드라인 최종 개정 공고"),
    ("safety", "{mol} 제제 허가사항 변경 지시 (안전성 정보 반영)"),
    ("pricing", "{mol} 바이오시밀러 약가 산정 결과 고시"),
    ("inspection", "바이오의약품 제조소 GMP 실태조사 결과 공개"),
    ("other", "민원 처리 안내서 개정 안내"),
]


def make_item(rng: random.Random, agency: str, day: date, idx: int) -> dict:
    region, lang = AGENCIES[agency]
    pool = TEMPLATES_KO if lang == "ko" else TEMPLATES_EN
    true_type, tmpl = rng.choice(pool)
    mol = rng.choice(MOLECULES)
    code = f"SYN-{rng.randint(100, 999)}"
    co = rng.choice(COMPANIES)
    title = tmpl.format(mol=mol, code=code, co=co)
    summary = (
        f"[SYNTHETIC] Demo record for {agency}. "
        f"Fictional notice about {mol if '{mol}' in tmpl else 'regulatory procedure'}; "
        "not a real announcement."
    )
    return {
        "id": f"{agency}-{day.isoformat()}-{idx:03d}",
        "agency": agency,
        "region": region,
        "language": lang,
        "published": day.isoformat(),
        "title": title,
        "summary": summary,
        "url": f"https://example.org/{agency.lower()}/{day.isoformat()}/{idx:03d}",
        "synthetic": True,
        "_label": true_type,  # ground-truth label used only by tests
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--end", default="2026-11-24")
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default="data/synthetic/feeds")
    args = ap.parse_args()

    rng = random.Random(args.seed)
    end = date.fromisoformat(args.end)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    for agency in AGENCIES:
        items = []
        idx = 0
        for d in range(args.days):
            day = end - timedelta(days=d)
            if day.weekday() >= 5:
                continue
            for _ in range(rng.choice([0, 0, 1, 1, 2])):
                idx += 1
                items.append(make_item(rng, agency, day, idx))
        # one deliberate duplicate re-post to exercise de-duplication
        if items:
            dup = dict(items[0])
            dup["id"] = dup["id"] + "-repost"
            items.append(dup)
        (out / f"{agency.lower()}.json").write_text(
            json.dumps({"agency": agency, "items": items}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"{agency}: {len(items)} items")


if __name__ == "__main__":
    main()
