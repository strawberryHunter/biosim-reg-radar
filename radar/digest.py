"""Render the daily digest as Markdown, HTML and a Slack payload."""
from __future__ import annotations

import html
from collections import Counter

from .models import Announcement, DigestMeta

PRIO_ORDER = {"high": 0, "medium": 1, "low": 2}
PRIO_KO = {"high": "높음", "medium": "보통", "low": "낮음"}
SYNTHETIC_NOTICE = "데모용 합성 데이터입니다. 실제 규제기관 공지가 아닙니다."


def notice(meta: DigestMeta) -> str:
    """머리말 한 줄. 합성과 실제 피드 출력이 섞여 보이지 않게 출처를 밝힌다."""
    if meta.mode == "live":
        return f"실제 피드: {', '.join(meta.agencies)}"
    return SYNTHETIC_NOTICE


def status_lines(meta: DigestMeta) -> list[str]:
    """수집 상태(실패·연속 0건·건수 급변)를 사실만 한 줄씩. 문제가 없으면 빈 목록."""
    lines = [f"수집 실패: {a} ({why})" for a, why in sorted(meta.failures.items())]
    lines += [f"피드 0건 {n}회 연속: {a}" for a, n in sorted(meta.stale.items())]
    lines += [f"피드 건수 급변: {a} {n}건 (최근 중앙값 {mid:g}건)" for a, (n, mid) in sorted(meta.volume.items())]
    lines += [f"제목 필터로 제외: {a} {n}건 (sources.toml skip_title_patterns)" for a, n in sorted(meta.skipped.items())]
    return lines


def date_label(a: Announcement) -> str:
    """게시일 표시. 원본에서 날짜를 못 읽어 수집일로 채운 항목은 그 사실을 함께 적는다."""
    return f"{a.published} (수집일 기준)" if a.date_estimated else a.published


def sort_items(items: list[Announcement]) -> list[Announcement]:
    return sorted(items, key=lambda a: (PRIO_ORDER[a.priority], -a.score, a.published), reverse=False)


def low_lines(low: list[Announcement], low_max: int | None) -> list[str]:
    """참고(낮음) 목록. 길면 점수순 상위 low_max 건만 적고, 나머지는 건수만 남긴다 (HTML 에는 전체가 있다)."""
    shown = low if low_max is None else low[:low_max]
    lines = [f"- {a.agency} {date_label(a)} — {a.title}" for a in shown]
    if len(low) > len(shown):
        lines.append(f"- 외 {len(low) - len(shown)}건 (HTML 다이제스트에 전체 목록)")
    return lines


def to_markdown(items: list[Announcement], run_date: str, summaries: dict[str, str] | None = None,
                meta: DigestMeta | None = None, low_max: int | None = None) -> str:
    summaries = summaries or {}
    meta = meta or DigestMeta()
    items = sort_items(items)
    c = Counter(a.priority for a in items)
    lines = [
        f"# 규제 동향 다이제스트 — {run_date}",
        "",
        f"신규 {len(items)}건 · 높음 {c['high']} · 보통 {c['medium']} · 낮음 {c['low']}",
        "",
        f"> {notice(meta)}",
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
        lines += low_lines(low, low_max)
        lines.append("")
    by_agency = Counter(a.agency for a in items)
    lines += ["## 기관별 건수", "", " · ".join(f"{k} {v}" for k, v in sorted(by_agency.items())), ""]
    status = status_lines(meta)
    if status:
        lines += ["## 수집 상태", "", *[f"- {s}" for s in status], ""]
    return "\n".join(lines)


def _html_status(meta: DigestMeta) -> str:
    status = status_lines(meta)
    if not status:
        return ""
    lis = "".join(f"<li>{html.escape(s)}</li>" for s in status)
    return f"\n<h2>수집 상태</h2><ul>{lis}</ul>"


def to_html(items: list[Announcement], run_date: str, meta: DigestMeta | None = None) -> str:
    meta = meta or DigestMeta()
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
<p class="note">{html.escape(notice(meta))}</p>
<table><tr><th>우선순위</th><th>기관</th><th>게시일</th><th>내용</th><th>분류</th><th>성분</th><th>담당</th><th>점수</th></tr>
{rows}
</table>{_html_status(meta)}</body></html>"""


def to_slack(items: list[Announcement], run_date: str, meta: DigestMeta | None = None) -> dict:
    meta = meta or DigestMeta()
    high = [a for a in sort_items(items) if a.priority == "high"]
    text = f"*규제 동향 {run_date}* — 신규 {len(items)}건, 높음 {len(high)}건"
    status = status_lines(meta)
    if status:
        text += "\n" + "\n".join(status)
    blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": text}}]
    for a in high[:8]:
        blocks.append({"type": "section", "text": {"type": "mrkdwn",
                       "text": f"• *{a.agency}* <{a.url}|{a.title}>\n  담당 {a.owner} · {a.action}"}})
    return {"text": text, "blocks": blocks}


ITEM_FIELDS = ("id", "agency", "region", "published", "title", "url", "topic", "priority", "score", "molecules",
               "biosimilar", "owner", "action", "date_estimated")


def to_items_json(items: list[Announcement], run_date: str, meta: DigestMeta | None = None) -> dict:
    """다이제스트에 실린 공지를 기계가 읽는 형태로. 병행 운영 점검(radar.shadow)이 RA 목록과 대조할 때 쓴다."""
    meta = meta or DigestMeta()
    return {
        "run_date": run_date,
        "mode": meta.mode,
        "agencies": meta.agencies,
        "failures": meta.failures,
        "stale": meta.stale,
        "volume": {a: {"count": n, "median": mid} for a, (n, mid) in meta.volume.items()},
        "skipped": meta.skipped,
        "feeds": meta.feeds,
        "items": [{k: getattr(a, k) for k in ITEM_FIELDS} for a in sort_items(items)],
    }
