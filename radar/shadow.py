"""병행 운영 점검 (TODO.md 5단계).

병행 운영 기간에 쌓인 다이제스트(items_<날짜>.json)를 RA 팀이 평소 방식으로 직접 찾은
중요 공지 목록과 대조해 **건수와 합의 기준 충족 여부만** 보여 준다. 전환 결정은 사람이 한다.

    python -m radar.shadow --reports shadow/ --manual eval/manual.csv
    python -m radar.shadow --reports shadow/ --manual eval/manual.csv --review eval/review.csv --show-titles

manual.csv (RA 가 직접 찾은 중요 공지)
    필수 열: agency, title     선택 열: url, published, expected_priority(high|medium, 기본 high), expected_topic
review.csv (다이제스트의 높음 항목에 대한 RA 판정, 선택)
    열: url 또는 title(+agency), verdict(needed|not_needed)

- 대조는 URL 우선, 없으면 기관+정규화 제목. 날짜는 대조에 쓰지 않는다.
- 결과는 화면(stdout)에만 출력한다. 실제 제목은 --show-titles 일 때만 표시한다.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .classify import default_watchlist, load_watchlist
from .dedupe import normalize_title
from .errors import run_cli

ROOT = Path(__file__).resolve().parents[1]
PRIO_RANK = {"absent": 0, "low": 1, "medium": 2, "high": 3}
PRIO_KO = {"absent": "다이제스트에 없음", "low": "낮음", "medium": "보통", "high": "높음"}


# ---------- 대조 키 ----------

def url_key(url: str) -> str:
    """스킴·#조각·끝 / 차이를 없앤 URL. 비어 있으면 빈 문자열."""
    u = (url or "").strip().split("#", 1)[0].rstrip("/")
    return u.split("://", 1)[-1].lower() if u else ""


def title_match_key(agency: str, title: str) -> str:
    return f"{agency.strip().upper()}|{normalize_title(title)}"


def keys_of(row: dict) -> list[str]:
    """한 공지의 대조 키 (URL 키가 있으면 먼저)."""
    keys = [f"url:{url_key(row.get('url', ''))}"] if url_key(row.get("url", "")) else []
    return keys + [f"title:{title_match_key(row.get('agency', ''), row.get('title', ''))}"]


# ---------- 입력 ----------

def load_runs(folder: str | Path) -> list[dict]:
    """폴더 아래(하위 폴더 포함)의 items_*.json 을 실행일 순으로. 하나도 없으면 ValueError."""
    files = sorted(Path(folder).rglob("items_*.json"))
    if not files:
        raise ValueError(f"{folder}: no items_*.json found (download the daily-digest artifacts here)")
    runs = [json.loads(f.read_text(encoding="utf-8")) for f in files]
    return sorted(runs, key=lambda r: r["run_date"])


def _read_csv(path: str | Path, required: tuple[str, ...]) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        missing = [c for c in required if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"{path}: missing columns {missing}")
        return [{k: (v or "").strip() for k, v in r.items()} for r in reader]


def load_manual(path: str | Path) -> list[dict]:
    rows = _read_csv(path, ("agency", "title"))
    for line, r in enumerate(rows, start=2):
        r["expected_priority"] = r.get("expected_priority") or "high"
        if r["expected_priority"] not in ("high", "medium"):
            raise ValueError(f"{path}:{line}: expected_priority must be high or medium")
    return rows


def load_review(path: str | Path) -> dict[str, str]:
    """대조 키 → 판정."""
    out: dict[str, str] = {}
    for line, r in enumerate(_read_csv(path, ("verdict",)), start=2):
        if r["verdict"] not in ("needed", "not_needed"):
            raise ValueError(f"{path}:{line}: verdict must be needed or not_needed")
        if not (r.get("url") or r.get("title")):
            raise ValueError(f"{path}:{line}: url or title is required")
        out.update({k: r["verdict"] for k in keys_of(r)})
    return out


# ---------- 집계 ----------

def index_items(runs: list[dict]) -> dict[str, dict]:
    """대조 키 → 기간 중 가장 높은 우선순위로 실렸던 항목 (같은 공지가 여러 날 실릴 수 있다)."""
    idx: dict[str, dict] = {}
    for run in runs:
        for item in run["items"]:
            for k in keys_of(item):
                if k not in idx or PRIO_RANK[item["priority"]] > PRIO_RANK[idx[k]["priority"]]:
                    idx[k] = item
    return idx


def find(idx: dict[str, dict], row: dict) -> dict | None:
    return next((idx[k] for k in keys_of(row) if k in idx), None)


@dataclass
class Missed:
    agency: str
    topic: str
    got: str            # absent | low | medium | high
    expected: str       # high | medium
    title: str


@dataclass
class Review:
    period: tuple[str, str] = ("", "")
    runs: int = 0
    modes: dict[str, int] = field(default_factory=dict)
    manual_total: int = 0
    found: dict[str, int] = field(default_factory=dict)          # absent/low/medium/high → 건수
    missed: list[Missed] = field(default_factory=list)            # 없음 또는 낮음
    downgraded: list[Missed] = field(default_factory=list)        # 높음 기대인데 보통으로 옴
    missed_high: int = 0                                          # 높음이어야 했는데 높음이 아님
    high_total: int = 0
    false_high: int | None = None                                 # 판정 있을 때만
    unjudged_high: int = 0
    false_high_candidates: list[str] = field(default_factory=list)  # 판정 없을 때: RA 목록에 없는 높음 제목
    per_day: list[tuple[str, int, int]] = field(default_factory=list)  # (날짜, 높음, 보통)
    collection: list[tuple[str, dict, dict, dict]] = field(default_factory=list)  # (날짜, 실패, 연속 0건, 건수 급변)


def _compare_manual(rep: Review, manual: list[dict], idx: dict[str, dict]) -> None:
    rep.manual_total = len(manual)
    rep.found = dict.fromkeys(PRIO_RANK, 0)
    for row in manual:
        item = find(idx, row)
        got = item["priority"] if item else "absent"
        rep.found[got] += 1
        if row["expected_priority"] == "high" and got != "high":
            rep.missed_high += 1
        topic = item["topic"] if item else (row.get("expected_topic") or "(미상)")
        m = Missed(row["agency"].upper(), topic, got, row["expected_priority"], row["title"])
        if got in ("absent", "low"):
            rep.missed.append(m)
        elif got == "medium" and row["expected_priority"] == "high":
            rep.downgraded.append(m)


def _unique_highs(runs: list[dict]) -> list[dict]:
    seen, out = set(), []
    for run in runs:
        for item in run["items"]:
            k = keys_of(item)[0]
            if item["priority"] == "high" and k not in seen:
                seen.add(k)
                out.append(item)
    return out


def _judge_highs(rep: Review, runs: list[dict], manual: list[dict], review: dict[str, str] | None) -> None:
    highs = _unique_highs(runs)
    rep.high_total = len(highs)
    if review is None:
        manual_idx = {k for row in manual for k in keys_of(row)}
        rep.false_high_candidates = [h["title"] for h in highs if not set(keys_of(h)) & manual_idx]
        return
    verdicts = [next((review[k] for k in keys_of(h) if k in review), None) for h in highs]
    rep.false_high = verdicts.count("not_needed")
    rep.unjudged_high = verdicts.count(None)


def _volume_and_collection(rep: Review, runs: list[dict]) -> None:
    for run in runs:
        prios = [i["priority"] for i in run["items"]]
        rep.per_day.append((run["run_date"], prios.count("high"), prios.count("medium")))
        if run.get("failures") or run.get("stale") or run.get("volume"):
            stale = dict(run.get("stale", {}))
            rep.collection.append((run["run_date"], run.get("failures", {}), stale, run.get("volume", {})))


def review_runs(runs: list[dict], manual: list[dict], review: dict[str, str] | None = None) -> Review:
    rep = Review(period=(runs[0]["run_date"], runs[-1]["run_date"]), runs=len(runs))
    for run in runs:
        rep.modes[run.get("mode", "?")] = rep.modes.get(run.get("mode", "?"), 0) + 1
    _compare_manual(rep, manual, index_items(runs))
    _judge_highs(rep, runs, manual, review)
    _volume_and_collection(rep, runs)
    return rep


# ---------- 합의 기준 ----------

def false_high_ratio(rep: Review) -> float | None:
    judged = rep.high_total - rep.unjudged_high
    return rep.false_high / judged if rep.false_high is not None and judged else None


def check_criteria(rep: Review, cutover: dict) -> list[tuple[str, str, str]]:
    """(기준, 실제 값, 결과). 결과는 충족 / 미충족 / 판정 필요. watchlist 에 없는 기준은 건너뛴다."""
    max_day = max((h + m for _, h, m in rep.per_day), default=0)
    ratio = false_high_ratio(rep)
    checks = [
        ("max_missed_high", "높음으로 와야 할 공지를 놓친 건수", rep.missed_high),
        ("max_missed_total", "놓친 공지 (없음 또는 낮음)", len(rep.missed)),
        ("max_false_high_ratio", "헛된 높음 비율", ratio),
        ("max_items_per_day", "하루 최대 높음+보통 건수", max_day),
    ]
    return [_check(label, value, cutover[key], key.endswith("ratio")) for key, label, value in checks if key in cutover]


def _check(label: str, value: float | None, limit: float, is_ratio: bool) -> tuple[str, str, str]:
    fmt = (lambda v: f"{v:.0%}") if is_ratio else str
    if value is None:
        return f"{label} ≤ {fmt(limit)}", "-", "판정 필요 (review.csv)"
    return f"{label} ≤ {fmt(limit)}", fmt(value), "충족" if value <= limit else "미충족"


# ---------- 출력 ----------

def _header(rep: Review) -> list[str]:
    modes = " · ".join(f"{m} {n}회" for m, n in sorted(rep.modes.items()))
    lines = [f"# 병행 운영 점검 — {rep.period[0]} ~ {rep.period[1]}", "", f"실행 {rep.runs}회 ({modes})", ""]
    if "synthetic" in rep.modes:
        lines += ["> 합성 데이터 실행이 포함되어 있습니다.", ""]
    return lines


def _missed_section(rep: Review, show_titles: bool) -> list[str]:
    found = " · ".join(f"{PRIO_KO[p]} {rep.found[p]}" for p in ("high", "medium", "low", "absent"))
    lines = ["## RA 목록 대조", "", f"RA 목록 {rep.manual_total}건 → {found}", "",
             f"- 놓친 공지(없음 또는 낮음): {len(rep.missed)}건",
             f"- 높음으로 와야 할 공지를 놓친 건수: {rep.missed_high}건 (그중 보통으로 온 것 {len(rep.downgraded)}건)", ""]
    if rep.missed:
        by = sorted({(m.agency, m.topic) for m in rep.missed})
        lines += ["| 기관 | 유형 | 놓친 건수 |", "|---|---|---|"]
        lines += [f"| {a} | {t} | {sum(1 for m in rep.missed if (m.agency, m.topic) == (a, t))} |" for a, t in by] + [""]
    shown = rep.missed + rep.downgraded
    if show_titles and shown:
        lines += ["| 기관 | 다이제스트 | RA 기대 | 제목 |", "|---|---|---|---|"]
        lines += [f"| {m.agency} | {PRIO_KO[m.got]} | {PRIO_KO[m.expected]} | {m.title.replace('|', '/')} |"
                  for m in shown] + [""]
    return lines


def _high_section(rep: Review, show_titles: bool) -> list[str]:
    lines = ["## 높음 항목", "", f"기간 중 높음 {rep.high_total}건"]
    if rep.false_high is not None:
        ratio = false_high_ratio(rep)
        lines.append(f"- 헛된 높음(RA 판정 not_needed): {rep.false_high}건"
                     + (f" ({ratio:.0%})" if ratio is not None else "") + f" · 미판정 {rep.unjudged_high}건")
    else:
        lines.append(f"- RA 목록에 없는 높음(헛된 높음 후보, 판정 필요): {len(rep.false_high_candidates)}건")
        if show_titles:
            lines += [f"  - {t}" for t in rep.false_high_candidates]
    return lines + [""]


def _volume_section(rep: Review) -> list[str]:
    totals = [h + m for _, h, m in rep.per_day]
    avg = sum(totals) / len(totals) if totals else 0
    lines = ["## 분량 (하루 높음+보통)", "", f"최대 {max(totals, default=0)}건 · 평균 {avg:.1f}건", "",
             "| 날짜 | 높음 | 보통 |", "|---|---|---|"]
    return lines + [f"| {d} | {h} | {m} |" for d, h, m in rep.per_day] + [""]


def _collection_section(rep: Review) -> list[str]:
    if not rep.collection:
        return ["## 수집 상태", "", "수집 실패·연속 0건·건수 급변 없음", ""]
    lines = ["## 수집 상태", ""]
    for day, failures, stale, volume in rep.collection:
        parts = [f"실패 {a} ({why})" for a, why in sorted(failures.items())]
        parts += [f"0건 {n}회 연속 {a}" for a, n in sorted(stale.items())]
        parts += [f"건수 급변 {a} {v['count']}건 (중앙값 {v['median']:g})" for a, v in sorted(volume.items())]
        lines.append(f"- {day}: " + ", ".join(parts))
    return lines + [""]


def render(rep: Review, cutover: dict, show_titles: bool = False) -> str:
    lines = _header(rep) + _missed_section(rep, show_titles) + _high_section(rep, show_titles)
    lines += _volume_section(rep) + _collection_section(rep)
    criteria = check_criteria(rep, cutover)
    if criteria:
        lines += ["## 합의한 전환 기준 (watchlist.toml [cutover])", "", "| 기준 | 실제 | 결과 |", "|---|---|---|"]
        lines += [f"| {c} | {v} | {r} |" for c, v, r in criteria] + [""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """진입점. 없는 파일·형식 오류는 traceback 대신 한국어 안내 + 종료 코드 2."""
    return run_cli(lambda: _main(argv))


def _main(argv: list[str] | None) -> int:
    ap = argparse.ArgumentParser(description="Compare shadow-run digests with the RA team's own list")
    ap.add_argument("--reports", required=True, type=Path, help="folder with items_*.json (searched recursively)")
    ap.add_argument("--manual", required=True, type=Path, help="CSV of announcements the RA team found themselves")
    ap.add_argument("--review", type=Path, help="CSV of RA verdicts on high items (needed|not_needed)")
    ap.add_argument("--watchlist", default=default_watchlist(), type=Path)
    ap.add_argument("--show-titles", action="store_true", help="also print titles (screen only)")
    args = ap.parse_args(argv)
    review = load_review(args.review) if args.review else None
    rep = review_runs(load_runs(args.reports), load_manual(args.manual), review)
    print(render(rep, load_watchlist(args.watchlist).get("cutover", {}), args.show_titles))
    return 0


if __name__ == "__main__":
    sys.exit(main())
