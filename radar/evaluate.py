"""분류기 정확도 측정 (TODO.md 3단계).

RA 담당자가 실제 공지 제목에 유형 라벨을 붙인 CSV 를 읽어, 분류 규칙(classify.py)이
유형별로 무엇을 맞히고 놓치고 잘못 잡았는지 Markdown 표로 출력한다.

    python -m radar.evaluate --labels eval/labels.csv
    python -m radar.evaluate --labels eval/labels.csv --show-titles   # 틀린 제목까지 화면에 표시

CSV 열: agency, region, title, expected_topic (첫 줄은 머리글)
- 실제 공지 제목은 저장소에 커밋하지 않는다. 라벨 파일은 gitignore 된 eval/ 에 둔다.
- 결과는 화면(stdout)에만 출력한다. 파일로 저장하지 않는다.
- 기록해 둘 것은 수치와 "빠진 표현 패턴" 뿐이다 (예: "PMDA 의 ○○ 표현이 other 로 빠짐").
"""
from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .classify import classify, default_watchlist, load_watchlist
from .errors import run_cli
from .models import Announcement

ROOT = Path(__file__).resolve().parents[1]
COLUMNS = ("agency", "region", "title", "expected_topic")


@dataclass
class Labeled:
    agency: str
    region: str
    title: str
    expected: str


@dataclass
class Report:
    total: int = 0
    correct: int = 0
    expected: Counter = field(default_factory=Counter)   # 유형 → 정답 라벨 건수
    hit: Counter = field(default_factory=Counter)        # 유형 → 맞힌 건수
    missed: Counter = field(default_factory=Counter)     # 유형 → other 로 빠진 건수
    confused: Counter = field(default_factory=Counter)   # (기대, 결과) → 건수 (other 제외)
    false_pos: Counter = field(default_factory=Counter)  # 유형 → 다른 유형인데 이 유형으로 잡힌 건수
    errors: list[tuple[str, str, str]] = field(default_factory=list)  # (기대, 결과, 제목)


def load_labels(path: str | Path, topics: set[str]) -> list[Labeled]:
    """라벨 CSV 를 읽는다. 열이 빠졌거나 모르는 유형이면 몇 번째 줄인지 알려 주는 ValueError."""
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        missing = [c for c in COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"{path}: missing columns {missing}")
        return [_row(i, r, topics, path) for i, r in enumerate(reader, start=2)]


def _row(line: int, r: dict, topics: set[str], path: str | Path) -> Labeled:
    expected = (r["expected_topic"] or "").strip()
    if expected not in topics:
        raise ValueError(f"{path}:{line}: unknown expected_topic {expected!r} (one of {sorted(topics)})")
    return Labeled(r["agency"].strip(), r["region"].strip(), r["title"].strip(), expected)


def evaluate(rows: list[Labeled], wl: dict) -> Report:
    """각 제목을 실제 분류 경로(classify)로 돌려 집계한다."""
    rep = Report()
    for i, row in enumerate(rows):
        got = classify(Announcement(id=str(i), agency=row.agency, region=row.region, published="",
                                    title=row.title, summary="", url=""), wl).topic
        _count(rep, row, got)
    return rep


def _count(rep: Report, row: Labeled, got: str) -> None:
    rep.total += 1
    rep.expected[row.expected] += 1
    if got == row.expected:
        rep.correct += 1
        rep.hit[got] += 1
        return
    rep.errors.append((row.expected, got, row.title))
    rep.false_pos[got] += 1
    if got == "other":
        rep.missed[row.expected] += 1
    else:
        rep.confused[(row.expected, got)] += 1


def _pct(n: int, d: int) -> str:
    return f"{100 * n / d:.0f}%" if d else "-"


def _topic_table(rep: Report) -> list[str]:
    lines = ["| 유형 | 라벨 | 맞힘 | 놓침(→other) | 다른 유형으로 | 잘못 잡힘 | 재현율 |",
             "|---|---|---|---|---|---|---|"]
    for t in sorted(set(rep.expected) | set(rep.false_pos)):
        wrong = sum(n for (e, _), n in rep.confused.items() if e == t)
        lines.append(f"| {t} | {rep.expected[t]} | {rep.hit[t]} | {rep.missed[t]} | {wrong} | "
                     f"{rep.false_pos[t]} | {_pct(rep.hit[t], rep.expected[t])} |")
    return lines


def render(rep: Report, show_titles: bool = False) -> str:
    """사람이 읽는 Markdown. 제목은 show_titles 일 때만 포함한다."""
    lines = ["# 분류기 정확도", "", f"전체 {rep.total}건 · 맞힘 {rep.correct}건 ({_pct(rep.correct, rep.total)})", ""]
    lines += _topic_table(rep) + [""]
    if rep.confused:
        lines += ["## 다른 유형으로 잡힌 조합", ""]
        lines += [f"- {e} → {g}: {n}건" for (e, g), n in rep.confused.most_common()] + [""]
    if show_titles and rep.errors:
        lines += ["## 틀린 제목 (화면 확인용, 저장하지 말 것)", "", "| 기대 | 결과 | 제목 |", "|---|---|---|"]
        lines += [f"| {e} | {g} | {t.replace('|', '/')} |" for e, g, t in sorted(rep.errors)] + [""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """진입점. 없는 파일·형식 오류는 traceback 대신 한국어 안내 + 종료 코드 2."""
    return run_cli(lambda: _main(argv))


def _main(argv: list[str] | None) -> int:
    ap = argparse.ArgumentParser(description="Measure rule-based classifier accuracy on labeled titles")
    ap.add_argument("--labels", default=ROOT / "eval/labels.csv", type=Path, help="CSV: agency,region,title,expected_topic")
    ap.add_argument("--watchlist", default=default_watchlist(), type=Path)
    ap.add_argument("--show-titles", action="store_true", help="also print misclassified titles (screen only)")
    args = ap.parse_args(argv)
    wl = load_watchlist(args.watchlist)
    rows = load_labels(args.labels, set(wl["topics"]))
    print(render(evaluate(rows, wl), args.show_titles))
    return 0


if __name__ == "__main__":
    sys.exit(main())
