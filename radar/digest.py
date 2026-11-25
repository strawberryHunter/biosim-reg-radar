"""Render the daily digest as Markdown, HTML and a Slack payload."""
from __future__ import annotations

import html
from collections import Counter

from .models import Announcement

PRIO_ORDER = {"high": 0, "medium": 1, "low": 2}
PRIO_KO = {"high": "높음", "medium": "보통", "low": "낮음"}


def date_label(a: Announcement) -> str:
    """게시일 표시. 원본에서 날짜를 못 읽어 수집일로 채운 항목은 그 사실을 함께 적는다."""
    return f"{a.published} (수집일 기준)" if a.date_estimated else a.published


def sort_items(items: list[Announcement]) -> list[Announcement]:
    return sorted(items, key=lambda a: (PRIO_ORDER[a.priority], -a.score, a.published), reverse=False)


def to_markdown(items: list[Announcement], run_date: str, summaries: dict[str, str] | None = None) -> str:
    summaries = summaries or {}
    items = sort_items(items)
    c = Counter(a.priority for a in items)
    lines = [
        f"# 규제 동향 다이제스트 — {run_date}",
        "",
        f"신규 {len(items)}건 · 높음 {c['high']} · 보통 {c['medium']} · 낮음 {c['low']}",
        "",
        "> 데모용 합성 데이터입니다. 실제 규제기관 공지가 아닙니다.",
        "",
    ]
    for prio in ("high", "medium"):
        group = [a for a in items if a.priority == prio]
        if not group:
            continue
        lines += [f"## 우선순위 {PRIO_KO[prio]}", "", "| 기관 | 게시일 | 내용 | 분류 | 담당 | 권장 조치 |", "|---|---|---|---|---|---|"]
        for a in group:
            title = summaries.get(a.id, a.title).replace("|", "/")
            mol = f" `{', '.join(a.molecules)}`" if a.molecules else ""
            lines.append(f"| {a.agency} | {date_label(a)} | [{title}]({a.url}){mol} | {a.topic} | {a.owner} | {a.action} |")
        lines.append("")
    low = [a for a in items if a.priority == "low"]
    if low:
        lines += ["## 참고 (낮음)", ""]
        lines += [f"- {a.agency} {date_label(a)} — {a.title}" for a in low]
        lines.append("")
    by_agency = Counter(a.agency for a in items)
    lines += ["## 기관별 건수", "", " · ".join(f"{k} {v}" for k, v in sorted(by_agency.items())), ""]
    return "\n".join(lines)


def to_html(items: list[Announcement], run_date: str) -> str:
    items = sort_items(items)
    rows = "\n".join(
        f"<tr class='{a.priority}'><td>{PRIO_KO[a.priority]}</td><td>{a.agency}</td><td>{date_label(a)}</td>"
        f"<td><a href='{html.escape(a.url)}'>{html.escape(a.title)}</a></td><td>{a.topic}</td>"
        f"<td>{html.escape(', '.join(a.molecules))}</td><td>{html.escape(a.owner)}</td><td>{a.score}</td></tr>"
        for a in items
    )
    return f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><title>규제 동향 다이제스트 {run_date}</title>
<style>
body{{font-family:Arial,sans-serif;margin:32px;color:#111}}
table{{border-collapse:collapse;width:100%;font-size:13px}}
th{{background:#111;color:#fff;text-align:left;padding:6px 8px}}
td{{padding:6px 8px;border-bottom:1px solid #ddd;vertical-align:top}}
tr:nth-child(even) td{{background:#f3f3f3}}
tr.high td:first-child{{font-weight:bold}}
.note{{color:#666;font-size:12px}}
</style></head><body>
<h1>규제 동향 다이제스트 — {run_date}</h1>
<p class="note">데모용 합성 데이터입니다. 실제 규제기관 공지가 아닙니다.</p>
<table><tr><th>우선순위</th><th>기관</th><th>게시일</th><th>내용</th><th>분류</th><th>성분</th><th>담당</th><th>점수</th></tr>
{rows}
</table></body></html>"""


def to_slack(items: list[Announcement], run_date: str) -> dict:
    high = [a for a in sort_items(items) if a.priority == "high"]
    text = f"*규제 동향 {run_date}* — 신규 {len(items)}건, 높음 {len(high)}건"
    blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": text}}]
    for a in high[:8]:
        blocks.append({"type": "section", "text": {"type": "mrkdwn",
                       "text": f"• *{a.agency}* <{a.url}|{a.title}>\n  담당 {a.owner} · {a.action}"}})
    return {"text": text, "blocks": blocks}
