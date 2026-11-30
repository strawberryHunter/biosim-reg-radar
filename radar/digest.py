"""Render the daily digest as Markdown, HTML and a Slack payload."""
from __future__ import annotations

import html
import re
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


NO_ITEMS = "새 공지 없음 (이미 보낸 공지는 다시 싣지 않습니다)"

# 수집 실패 사유 → 읽는 사람용 짧은 말. 위에서부터 먼저 맞는 것을 쓴다. 원문 사유는 items JSON 에 그대로 남는다.
FAILURE_LABELS = [
    (re.compile(r"timed? ?out|TimeoutError", re.I), "응답 시간 초과"),
    (re.compile(r"Connection reset|RemoteDisconnected|ConnectionResetError", re.I), "연결 끊김"),
    (re.compile(r"Connection refused", re.I), "접속 거부"),
    (re.compile(r"gaierror|Name or service not known|nodename nor servname", re.I), "주소를 찾지 못함"),
    (re.compile(r"HTTP(?:Error)?:? ?(?:Error )?(\d{3})", re.I), "HTTP {0}"),
    (re.compile(r"ParseError|JSONDecodeError|not well-formed", re.I), "피드 형식 오류"),
    (re.compile(r"FileNotFoundError|No such file", re.I), "파일 없음"),
]


def _clean_reason(why: str) -> str:
    """urllib 의 '<urlopen error …>' 껍데기를 벗긴다. 꺾쇠는 Slack 에서 링크로 해석된다."""
    return re.sub(r"<urlopen error ([^>]*)>?", r"\1", why).replace("<", "(").replace(">", ")")


def failure_text(why: str) -> str:
    """'URLError: …; URLError: …' 처럼 피드별로 이어 붙은 사유를 한 줄로 줄인다: 짧은 말 (피드 N개) · 원인."""
    parts = [_clean_reason(p.strip()) for p in why.split("; ") if p.strip()]
    first = parts[0] if parts else why
    label = next((lab.format(*m.groups()) for rx, lab in FAILURE_LABELS if (m := rx.search(first))), "")
    count = f" (피드 {len(parts)}개)" if len(parts) > 1 else ""
    detail = first if len(set(parts)) <= 1 else "; ".join(dict.fromkeys(parts))
    return f"{label}{count} · {detail}" if label else f"{detail}{count}"


def status_lines(meta: DigestMeta) -> list[str]:
    """수집 상태(실패·연속 0건·건수 급변)를 사실만 한 줄씩. 문제가 없으면 빈 목록."""
    lines = [f"수집 실패: {a} — {failure_text(why)}" for a, why in sorted(meta.failures.items())]
    lines += [f"피드 0건 {n}회 연속: {a}" for a, n in sorted(meta.stale.items())]
    lines += [f"피드 건수 급변: {a} {n}건 (최근 중앙값 {mid:g}건)" for a, (n, mid) in sorted(meta.volume.items())]
    lines += [f"제목 필터로 제외: {a} {n}건 (공지가 아닌 안내 페이지 · sources.toml skip_title_patterns)" for a, n in sorted(meta.skipped.items())]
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
    if items:
        by_agency = Counter(a.agency for a in items)
        lines += ["## 기관별 건수", "", " · ".join(f"{k} {v}" for k, v in sorted(by_agency.items())), ""]
    else:
        lines += [NO_ITEMS, ""]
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


def _html_table_open(items: list[Announcement]) -> str:
    """공지가 없으면 빈 표 대신 한 줄 안내를 쓴다."""
    if not items:
        return f"<p>{NO_ITEMS}</p>"
    return "<table><tr><th>우선순위</th><th>기관</th><th>게시일</th><th>내용</th><th>분류</th><th>성분</th><th>담당</th><th>점수</th></tr>"


def _html_table_close(items: list[Announcement]) -> str:
    return "</table>" if items else ""


def slack_escape(s: str) -> str:
    """Slack mrkdwn 의 제어 문자(&, <, >)를 이스케이프한다. 제목의 꺾쇠가 링크로 깨지지 않게."""
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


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
{_html_table_open(items)}
{rows}
{_html_table_close(items)}{_html_status(meta)}</body></html>"""


SLACK_BLOCK_LIMIT = 50     # Slack 한 메시지의 블록 수 한도
SLACK_MAX_ITEMS = 40       # watchlist.toml [slack] max_items 기본값 (머리 1 + 공지 + 넘은 건수 1 ≤ 한도)


def to_slack(items: list[Announcement], run_date: str, meta: DigestMeta | None = None,
             max_items: int = SLACK_MAX_ITEMS) -> dict:
    """높음 공지를 모두 싣는다. max_items 를 넘으면 넘은 건수를 적고, 조용히 빼지 않는다."""
    meta = meta or DigestMeta()
    high = [a for a in sort_items(items) if a.priority == "high"]
    text = f"*규제 동향 {run_date}* — 신규 {len(items)}건, 높음 {len(high)}건"
    status = status_lines(meta)
    if not items:
        text += "\n" + NO_ITEMS
    if status:
        text += "\n" + "\n".join(slack_escape(s) for s in status)
    blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": text}}]
    for a in high[:max_items]:
        title = slack_escape(a.title).replace("|", "/")
        blocks.append({"type": "section", "text": {"type": "mrkdwn",
                       "text": f"• *{a.agency}* <{a.url}|{title}>\n  담당 {a.owner} · {a.action}"}})
    if len(high) > max_items:
        more = f"높음 {len(high) - max_items}건 더 있음. 다이제스트 파일에서 확인"
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": more}]})
    return {"text": text, "blocks": blocks}


ITEM_FIELDS = ("id", "agency", "region", "published", "title", "url", "topic", "priority", "score", "molecules",
               "biosimilar", "owner", "action", "date_estimated", "summary", "subjects", "comment_due", "effective")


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
        "items": [{k: getattr(a, k) for k in ITEM_FIELDS} | ({"section": a.section} if a.section else {})   # 피드 분류 칸은 있을 때만
                  | ({"default_topic": a.default_topic} if a.default_topic else {})                        # 피드 기본 유형도 있을 때만
                  for a in sort_items(items)],
    }
