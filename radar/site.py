"""여러 번 실행한 결과(items_*.json)를 모아 한 장짜리 홈페이지(HTML)를 만든다.

    python -m radar.site --reports reports/trial/runs --out reports/site/index.html

- 다이제스트는 "그날 새로 나온 것" 만 보여 준다. 홈페이지는 지금까지 찾은 공지를 날짜별로 쌓아
  기관·우선순위·유형·우리 성분으로 거르고 검색할 수 있게 한다.
- 순위·분류는 다이제스트와 같은 값을 그대로 쓴다(규칙 기반). 페이지는 사실과 조치만 보여 준다.
- 표준 라이브러리만 쓰고, 페이지는 파일 하나로 끝난다(데이터를 안에 넣음). 외부 요청은 글꼴 하나뿐이고
  없어도 시스템 글꼴로 보인다.
- --fragment 는 <!doctype>·<html>·<body> 없이 내용만 쓴다 (Claude 아티팩트로 올릴 때).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from .digest import failure_text
from .errors import run_cli

ITEM_KEYS = ("id", "agency", "region", "published", "title", "url", "topic", "priority", "score",
             "molecules", "biosimilar", "owner", "action", "date_estimated")


def load_runs(folder: Path) -> list[dict]:
    """폴더 아래(하위 폴더 포함)의 items_*.json 을 실행일·경로 순으로 읽는다."""
    paths = sorted(folder.rglob("items_*.json"))
    if not paths:
        raise ValueError(f"{folder}: items_*.json 이 없습니다 (radar.cli 를 --out 이 폴더로 먼저 실행)")
    runs = [json.loads(p.read_text(encoding="utf-8")) | {"_path": str(p)} for p in paths]
    return sorted(runs, key=lambda r: (r["run_date"], r["_path"]))


def safe_url(url: str) -> str:
    """http(s) 링크만 남긴다. 피드에서 온 값이라 javascript: 같은 주소를 막는다."""
    return url if url.startswith(("https://", "http://")) else ""


def item_key(item_id: str) -> str:
    """공지 id(URL 등 '/' 가 든 문자열) → 검토 기록에 쓸 고정 키. 같은 공지는 실행이 달라도 같은 키."""
    return hashlib.sha1(item_id.encode("utf-8")).hexdigest()[:20]


def merge_items(runs: list[dict]) -> list[dict]:
    """여러 실행의 공지를 id 기준으로 하나씩만 남긴다. found = 처음 실린 실행일."""
    seen: dict[str, dict] = {}
    for run in runs:
        for item in run["items"]:
            if item["id"] not in seen:
                row = {k: item.get(k) for k in ITEM_KEYS}
                row["url"] = safe_url(row["url"] or "")
                seen[item["id"]] = row | {"found": run["run_date"], "key": item_key(item["id"])}
    return sorted(seen.values(), key=lambda r: (r["found"], r["score"]), reverse=True)


def feed_host(url: str) -> str:
    """피드 주소의 사이트 이름. 중계된 파일(file://…/relay/<사이트>/x.xml)은 원래 사이트 + "(중계)"."""
    if url.startswith("file://"):
        parts = url.split("/")
        return f"{parts[-2]} (중계)" if "relay" in parts else "로컬 파일"
    return url.split("://", 1)[-1].split("/", 1)[0]


def feed_rows(run: dict) -> list[dict]:
    """마지막 실행의 피드별 결과. 실패 사유는 다이제스트와 같은 짧은 말로."""
    return [{"agency": f["agency"], "kind": f["kind"], "host": feed_host(f["url"]),
             "status": f["status"], "items": f["items"], "skipped": f.get("skipped", 0),
             "error": failure_text(f["error"]) if f.get("error") else ""} for f in run.get("feeds", [])]


def site_data(runs: list[dict], built_at: str, trigger: str = "", schedule: str = "") -> dict:
    """페이지에 넣을 데이터 전체. trigger 는 "지금 수집" 버튼이 부를 정기 작업 id (없으면 버튼 없음)."""
    last = runs[-1]
    new_last = [i["id"] for i in last["items"]]
    return {"built_at": built_at, "mode": last.get("mode", "synthetic"), "agencies": last.get("agencies", []),
            "last_run": last["run_date"], "runs": len(runs), "new_last": new_last,
            "items": merge_items(runs), "feeds": feed_rows(last),
            "failures": {a: failure_text(w) for a, w in last.get("failures", {}).items()},
            "app": {"trigger": trigger}, "schedule": schedule}


def embed_json(data: dict) -> str:
    """<script> 안에 넣어도 태그가 깨지지 않게 '<' 를 이스케이프한다."""
    return json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")


def render_page(data: dict, fragment: bool = False) -> str:
    body = (PAGE_HEAD + PAGE_BODY
            + f'<script type="application/json" id="radar-data">{embed_json(data)}</script>\n'
            + PAGE_SCRIPT)
    if fragment:
        # 아티팩트 갤러리 카드 그림 (thumb.png 는 처음 올릴 때 한 번 같이 올리면 이후 재게시에도 남는다)
        return '<link rel="artifact-thumbnail" href="thumb.png">\n' + body
    return ('<!doctype html>\n<html lang="ko"><head><meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">\n'
            f'</head><body>\n{body}</body></html>\n')


def build(reports: Path, out: Path, fragment: bool = False, now: datetime | None = None,
          trigger: str = "", schedule: str = "") -> dict:
    """reports 아래 결과로 out 에 페이지를 쓰고 요약을 돌려준다."""
    runs = load_runs(reports)
    built = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M UTC")
    data = site_data(runs, built, trigger, schedule)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_page(data, fragment), encoding="utf-8")
    return {"out": str(out), "runs": data["runs"], "items": len(data["items"]),
            "high": sum(i["priority"] == "high" for i in data["items"])}


def main(argv: list[str] | None = None) -> int:
    """진입점. 없는 폴더 등은 한국어 안내 + 종료 코드 2."""
    return run_cli(lambda: _main(argv))


def _main(argv: list[str] | None) -> int:
    ap = argparse.ArgumentParser(description="Build the radar home page from items_*.json files")
    ap.add_argument("--reports", type=Path, required=True, help="folder searched recursively for items_*.json")
    ap.add_argument("--out", type=Path, required=True, help="HTML file to write")
    ap.add_argument("--fragment", action="store_true", help="write page content only (no <html>/<body>)")
    ap.add_argument("--trigger-id", default="", help="Claude scheduled task id for the 'collect now' button (artifact only)")
    ap.add_argument("--schedule", default="", help="how often collection runs, shown on the page (e.g. '매일 02:37 · 08:37 KST')")
    args = ap.parse_args(argv)
    print(json.dumps(build(args.reports, args.out, args.fragment, trigger=args.trigger_id, schedule=args.schedule), ensure_ascii=False))
    return 0


# ---------- 페이지 (정적 부분) ----------
# 화면 구성 (아침 5분 흐름): 머리말·최신성 → 오늘 먼저 볼 것(검토 안 한 높음) → 거르기 → 날짜별 공지 → 수집 상태·규칙(접힘).
# 데이터는 스크립트가 그린다.

PAGE_HEAD = """<title>RegRadar</title>
<script type="application/json" id="claude-artifacts-manifest">{"permissions": []}</script>
<meta name="claude:viewport-fit-sides" content="cover">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans+KR:wght@400;500;600;700&family=IBM+Plex+Mono:wght@400;500;600&display=swap">
<style>
/* 레이더 콘솔: 차가운 종이 바탕, 깊은 청록 한 가지 강조색. 우선순위는 신호색(빨강·호박·회색)으로만 */
:root {
  --bg: #eef2f5; --panel: #ffffff; --panel-2: #f7f9fb; --ink: #0f1b26; --muted: #5a6875; --faint: #8a97a3; --line: #dbe2e8;
  --accent: #0d5e86; --accent-ink: #ffffff; --accent-soft: #e1eef5;
  --high: #c0392b; --high-soft: #fdecea; --mid: #b26a00; --mid-soft: #fff3df; --low: #6b7884; --low-soft: #edf1f4;
  --ok: #23855a; --ok-soft: #e3f4ec;
  --shadow: 0 1px 2px rgba(15, 27, 38, .06), 0 4px 14px rgba(15, 27, 38, .05);
  --sans: "IBM Plex Sans KR", "Apple SD Gothic Neo", "Malgun Gothic", "Noto Sans KR", system-ui, sans-serif;
  --mono: "IBM Plex Mono", ui-monospace, "SFMono-Regular", Menlo, Consolas, monospace;
  --r: 10px;
}
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) {
  --bg: #0b1116; --panel: #121a21; --panel-2: #0f161c; --ink: #e6edf2; --muted: #9eabb6; --faint: #6f7d89; --line: #223039;
  --accent: #6cc0ea; --accent-ink: #06131b; --accent-soft: #10283a;
  --high: #ff7b6e; --high-soft: #3a1714; --mid: #f2b552; --mid-soft: #33250c; --low: #9eabb6; --low-soft: #1a242c;
  --ok: #6fd6a2; --ok-soft: #0f2c20; --shadow: 0 1px 2px rgba(0, 0, 0, .3); color-scheme: dark; } }
:root[data-theme="dark"] {
  --bg: #0b1116; --panel: #121a21; --panel-2: #0f161c; --ink: #e6edf2; --muted: #9eabb6; --faint: #6f7d89; --line: #223039;
  --accent: #6cc0ea; --accent-ink: #06131b; --accent-soft: #10283a;
  --high: #ff7b6e; --high-soft: #3a1714; --mid: #f2b552; --mid-soft: #33250c; --low: #9eabb6; --low-soft: #1a242c;
  --ok: #6fd6a2; --ok-soft: #0f2c20; --shadow: 0 1px 2px rgba(0, 0, 0, .3); color-scheme: dark; }
* { box-sizing: border-box; }
[hidden] { display: none !important; }  /* .filters label 등의 display 가 hidden 을 덮지 않게 */
body { margin: 0; background: var(--bg); color: var(--ink); font: 15px/1.6 var(--sans); -webkit-font-smoothing: antialiased; }
.wrap { max-width: 1080px; margin: 0 auto; padding-block: 0 72px;
  padding-left: max(16px, env(safe-area-inset-left, 0px)); padding-right: max(16px, env(safe-area-inset-right, 0px));
  display: grid; grid-template-columns: minmax(0, 1fr); gap: 22px; }
.wrap > *, section { min-width: 0; }
a { color: var(--accent); }
:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.mono { font-family: var(--mono); font-variant-numeric: tabular-nums; }
button { font: inherit; cursor: pointer; }

/* 머리말 */
.hero { position: relative; overflow: hidden; margin-inline: calc(-1 * max(16px, env(safe-area-inset-left, 0px)));
  padding: 26px max(16px, env(safe-area-inset-left, 0px)) 22px; background: var(--panel); border: 1px solid var(--line); border-top: 0;
  border-radius: 0 0 16px 16px; display: grid; gap: 16px; }
.hero::after { content: ""; position: absolute; right: -120px; top: -140px; width: 420px; height: 420px; border-radius: 50%; pointer-events: none;
  background: repeating-radial-gradient(circle, transparent 0 34px, var(--line) 34px 35px); opacity: .7; }
.hero > * { position: relative; z-index: 1; }
.brand { display: flex; align-items: center; gap: 14px; }
.brand svg { width: 48px; height: 48px; flex: none; }
.brand .ring { fill: none; stroke: var(--line); stroke-width: 1.5; }
.brand .sweep { fill: var(--accent); opacity: .25; transform-origin: 26px 26px; }
.brand .arm { stroke: var(--accent); stroke-width: 2; stroke-linecap: round; transform-origin: 26px 26px; }
.brand .blip { fill: var(--high); } .brand .blip.b2 { fill: var(--mid); }
@media (prefers-reduced-motion: no-preference) {
  .brand .sweep, .brand .arm { animation: sweep 6s linear infinite; }
  @keyframes sweep { to { transform: rotate(360deg); } }
}
.wordmark { display: grid; gap: 3px; }
.wordmark b { font-size: clamp(28px, 4.6vw, 38px); line-height: 1; letter-spacing: -0.025em; font-weight: 700; }
.wordmark b span { color: var(--accent); }
.eyebrow { font: 500 11.5px/1.2 var(--mono); letter-spacing: .1em; text-transform: uppercase; color: var(--muted); }
h1 { font-size: clamp(19px, 2.6vw, 24px); line-height: 1.35; margin: 0; font-weight: 600; letter-spacing: -0.01em; text-wrap: balance; }
.lead { margin: 4px 0 0; color: var(--muted); max-width: 64ch; font-size: 14.5px; }
.fresh { display: flex; flex-wrap: wrap; gap: 6px 14px; align-items: center; font-size: 13px; color: var(--muted); }
.fresh .when { color: var(--ink); font-weight: 500; }
.dots { display: flex; flex-wrap: wrap; gap: 6px; }
.dot { display: inline-flex; align-items: center; gap: 6px; font: 600 11.5px/1 var(--mono); padding: 5px 8px; border-radius: 999px;
  background: var(--panel-2); border: 1px solid var(--line); color: var(--ink); }
.dot::before { content: ""; width: 7px; height: 7px; border-radius: 50%; background: var(--faint); }
.dot.ok::before { background: var(--ok); } .dot.failed::before { background: var(--high); } .dot.unchanged::before { background: var(--faint); }
.demo { background: var(--mid-soft); color: var(--mid); border-radius: 8px; padding: 8px 12px; font-weight: 500; font-size: 14px; }
.stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 10px; }
.stat { display: grid; gap: 2px; background: var(--panel-2); border: 1px solid var(--line); border-radius: var(--r); padding: 10px 14px; }
.stat b { font: 600 24px/1.15 var(--mono); font-variant-numeric: tabular-nums; }
.stat span { color: var(--muted); font-size: 12.5px; }
.stat.high b, .stat.alert b { color: var(--high); }
.stat.alert { border-color: color-mix(in srgb, var(--high) 35%, var(--line)); background: var(--high-soft); }
.apptools { display: flex; flex-wrap: wrap; gap: 8px 10px; align-items: center; }
.btn { font-size: 14px; font-weight: 600; background: var(--accent); color: var(--accent-ink); border: 0; border-radius: 8px; padding: 9px 16px; }
.btn.ghost { background: var(--panel); color: var(--ink); border: 1px solid var(--line); font-weight: 500; }
.btn:disabled { opacity: .55; cursor: default; }
.apptools .msg { color: var(--muted); font-size: 13px; }

/* RegRadar 가 하는 일 (3단계) */
.how { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 0; background: var(--panel);
  border: 1px solid var(--line); border-radius: var(--r); overflow: hidden; }
.step { padding: 14px 16px; display: grid; gap: 6px; align-content: start; position: relative; min-width: 0; }
.step + .step { border-left: 1px solid var(--line); }
.step .n { display: flex; gap: 8px; align-items: center; font-weight: 700; font-size: 14.5px; }
.step .n svg { width: 26px; height: 26px; flex: none; }
.step .n svg * { fill: none; stroke: var(--accent); stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }
.step p { margin: 0; color: var(--muted); font-size: 13.5px; line-height: 1.5; }
.step .fig { font: 600 13px/1.4 var(--mono); color: var(--ink); }
.step .fig .h { color: var(--high); } .step .fig .m { color: var(--mid); }
.howto { display: flex; flex-wrap: wrap; gap: 6px 18px; font-size: 13px; color: var(--muted); padding: 2px 2px 0; }
.howto b { color: var(--ink); font-weight: 600; }
@media (max-width: 720px) {
  .how { grid-template-columns: minmax(0, 1fr); }
  .step + .step { border-left: 0; border-top: 1px solid var(--line); }
}

/* 오늘 먼저 볼 것 */
.brief { background: var(--panel); border: 1px solid var(--line); border-radius: var(--r); box-shadow: var(--shadow); overflow: hidden; }
.brief-head { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: baseline; gap: 4px 12px;
  padding: 14px 16px 10px; border-bottom: 1px solid var(--line); }
.brief-head h2 { font-size: 17px; margin: 0; }
.brief-head span { color: var(--muted); font-size: 13px; }
.brief ol { list-style: none; margin: 0; padding: 0; }
.brief li { display: grid; grid-template-columns: 30px minmax(0, 1fr) auto; gap: 4px 12px; align-items: start; padding: 12px 16px;
  border-bottom: 1px solid var(--line); }
.brief li:last-child { border-bottom: 0; }
.brief .rank { font: 600 13px/1.9 var(--mono); color: var(--high); }
.brief .t { font-weight: 600; line-height: 1.45; overflow-wrap: anywhere; }
.brief .t a { color: var(--ink); text-decoration: none; } .brief .t a:hover { text-decoration: underline; }
.brief .sub { grid-column: 2; display: flex; flex-wrap: wrap; gap: 4px 8px; font-size: 12.5px; color: var(--muted); align-items: center; }
.brief .score { font: 600 12px/1.9 var(--mono); color: var(--muted); white-space: nowrap; }
.brief .clear { padding: 18px 16px; color: var(--ok); font-weight: 500; display: flex; gap: 8px; align-items: center; }

/* 거르기 */
.filters { position: sticky; top: env(safe-area-inset-top, 0px); z-index: 5; background: var(--bg); padding-block: 10px;
  display: grid; grid-template-columns: minmax(0, 1fr); gap: 8px; border-bottom: 1px solid var(--line); }
.filters > * { min-width: 0; }
body::before { content: ""; position: fixed; inset: 0 0 auto; height: env(safe-area-inset-top, 0px); z-index: 10; background: var(--bg); }
.searchrow { display: flex; gap: 8px; align-items: center; }
.searchrow input { flex: 1 1 auto; min-width: 0; font: inherit; font-size: 14.5px; color: var(--ink); background: var(--panel);
  border: 1px solid var(--line); border-radius: 8px; padding: 9px 12px; }
.searchrow select { font: inherit; font-size: 13.5px; color: var(--ink); background: var(--panel); border: 1px solid var(--line);
  border-radius: 8px; padding: 8px 8px; max-width: 46%; }
.chiprow { display: flex; gap: 6px; overflow-x: auto; scrollbar-width: none; padding-bottom: 2px; align-items: center; }
.chiprow::-webkit-scrollbar { display: none; }
.chiprow .chiprow { overflow: visible; flex: none; padding-bottom: 0; }
.sep { width: 1px; height: 22px; background: var(--line); flex: none; margin-inline: 4px; }
.chip { flex: none; display: inline-flex; gap: 6px; align-items: center; font-size: 13px; font-weight: 500; border: 1px solid var(--line);
  background: var(--panel); color: var(--ink); border-radius: 999px; padding: 6px 11px; white-space: nowrap; }
.chip i { font-style: normal; font: 500 11.5px/1 var(--mono); color: var(--muted); }
.chip[aria-pressed="true"] { background: var(--ink); color: var(--bg); border-color: var(--ink); }
.chip[aria-pressed="true"] i { color: inherit; opacity: .7; }
.chip.p-high[aria-pressed="true"] { background: var(--high); border-color: var(--high); color: #fff; }
.chip.p-medium[aria-pressed="true"] { background: var(--mid); border-color: var(--mid); color: #fff; }
.count { flex: none; color: var(--muted); font-size: 12.5px; margin-left: auto; padding-left: 6px; }
#f-status-label { flex: none; display: inline-flex; gap: 6px; align-items: center; font-size: 13px; color: var(--muted); }
#f-status-label select { font: inherit; font-size: 13px; color: var(--ink); background: var(--panel); border: 1px solid var(--line);
  border-radius: 999px; padding: 5px 8px; }

/* 공지 카드 */
.day { display: grid; gap: 10px; }
.day h3 { font: 600 12px/1 var(--mono); color: var(--muted); margin: 14px 0 2px; letter-spacing: .06em; display: flex; gap: 10px; align-items: center; }
.day h3::after { content: ""; flex: 1; height: 1px; background: var(--line); }
.item { background: var(--panel); border: 1px solid var(--line); border-radius: var(--r); padding: 14px 16px 12px; display: grid; gap: 8px;
  min-width: 0; position: relative; box-shadow: var(--shadow); }
.item::before { content: ""; position: absolute; left: -1px; top: 12px; bottom: 12px; width: 3px; border-radius: 0 3px 3px 0; background: var(--low); }
.item.high::before { background: var(--high); } .item.medium::before { background: var(--mid); }
.meta { display: flex; flex-wrap: wrap; gap: 6px 8px; align-items: center; font-size: 12.5px; color: var(--muted); }
.meta .grow { flex: 1; }
.prio { font-weight: 700; border-radius: 6px; padding: 2px 8px; font-size: 12px; }
.prio.high { color: var(--high); background: var(--high-soft); } .prio.medium { color: var(--mid); background: var(--mid-soft); }
.prio.low { color: var(--low); background: var(--low-soft); }
.agency { font: 600 11.5px/1 var(--mono); color: var(--ink); background: var(--panel-2); border: 1px solid var(--line); border-radius: 6px; padding: 4px 7px; }
.topic { color: var(--ink); font-weight: 500; }
.new { font-size: 11.5px; color: var(--accent); background: var(--accent-soft); border-radius: 6px; padding: 2px 7px; font-weight: 700; }
.meter { display: inline-flex; align-items: center; gap: 6px; font: 600 11.5px/1 var(--mono); color: var(--muted); }
.meter span { width: 46px; height: 5px; border-radius: 3px; background: var(--low-soft); overflow: hidden; display: block; }
.meter span i { display: block; height: 100%; background: var(--low); }
.item.high .meter span i { background: var(--high); } .item.medium .meter span i { background: var(--mid); }
.title { font-size: 15.5px; font-weight: 600; line-height: 1.45; overflow-wrap: anywhere; letter-spacing: -0.005em; }
.title a { color: var(--ink); text-decoration: none; } .title a:hover { text-decoration: underline; text-decoration-color: var(--accent); }
.foot { display: flex; flex-wrap: wrap; gap: 6px 8px; align-items: center; font-size: 13px; color: var(--muted); }
.mol { font: 600 11.5px/1 var(--mono); color: var(--accent); background: var(--accent-soft); border-radius: 6px; padding: 4px 7px; }
.owner { font-weight: 600; color: var(--ink); }
.triage { display: flex; flex-wrap: wrap; gap: 6px 8px; align-items: center; border-top: 1px solid var(--line);
  padding-top: 10px; margin-top: 2px; font-size: 13px; color: var(--muted); }
.triage select, .triage input { font: inherit; font-size: 13px; color: var(--ink); background: var(--panel-2);
  border: 1px solid var(--line); border-radius: 8px; padding: 5px 8px; }
.triage input { flex: 1 1 220px; min-width: 0; }
.triage .who { font-size: 12px; color: var(--faint); }
.triage[data-status="action"] select { border-color: var(--high); color: var(--high); background: var(--high-soft); font-weight: 600; }
.triage[data-status="seen"] select, .triage[data-status="na"] select { color: var(--ok); border-color: color-mix(in srgb, var(--ok) 45%, var(--line)); }
.empty { background: var(--panel); border: 1px dashed var(--line); border-radius: var(--r); padding: 22px; color: var(--muted); text-align: center; }
.more { justify-self: center; }

/* 아래쪽: 수집 상태·규칙 (접힘) */
details.panel { background: var(--panel); border: 1px solid var(--line); border-radius: var(--r); }
details.panel summary { cursor: pointer; padding: 13px 16px; font-weight: 600; list-style: none; display: flex; justify-content: space-between; gap: 10px; }
details.panel summary::-webkit-details-marker { display: none; }
details.panel summary::after { content: "펼치기"; font-weight: 400; font-size: 12.5px; color: var(--muted); }
details.panel[open] summary::after { content: "접기"; }
details.panel > div { padding: 0 16px 16px; }
.tablewrap { overflow-x: auto; border: 1px solid var(--line); border-radius: 8px; }
table { border-collapse: collapse; width: 100%; font-size: 13px; }
th, td { text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--line); vertical-align: top; }
th { color: var(--muted); font-weight: 500; white-space: nowrap; background: var(--panel-2); }
tr:last-child td { border-bottom: 0; }
td.num { text-align: right; font-family: var(--mono); font-variant-numeric: tabular-nums; }
.st { font-weight: 600; white-space: nowrap; }
.st.ok { color: var(--ok); } .st.unchanged { color: var(--muted); } .st.failed { color: var(--high); }
.rules { display: grid; gap: 8px; color: var(--muted); max-width: 72ch; font-size: 14px; }
.rules code { font-family: var(--mono); color: var(--ink); background: var(--low-soft); border-radius: 4px; padding: 1px 5px; }
footer { color: var(--faint); font-size: 12.5px; text-align: center; }
@media (max-width: 560px) {
  .hero::after { width: 300px; height: 300px; right: -140px; top: -120px; }
  .brief li { grid-template-columns: 24px minmax(0, 1fr); }
  .brief .score { grid-column: 2; line-height: 1; }
}
</style>
"""

PAGE_BODY = """<div class="wrap">
<header class="hero">
  <div class="brand">
    <svg viewBox="0 0 52 52" aria-hidden="true">
      <circle class="ring" cx="26" cy="26" r="24"/><circle class="ring" cx="26" cy="26" r="15"/><circle class="ring" cx="26" cy="26" r="6"/>
      <path class="sweep" d="M26 26 L26 2 A24 24 0 0 1 46.8 14 Z"/>
      <line class="arm" x1="26" y1="26" x2="26" y2="3"/>
      <circle class="blip" cx="37" cy="13" r="2.6"/><circle class="blip b2" cx="15" cy="34" r="2.2"/>
    </svg>
    <div class="wordmark"><b>Reg<span>Radar</span></b><span class="eyebrow">바이오시밀러 규제 레이더</span></div>
  </div>
  <div>
    <h1>각국 규제기관 공지를 매일 자동으로 모아, 바이오시밀러 담당자가 먼저 볼 것을 골라 줍니다</h1>
    <p class="lead" id="lead">FDA·EMA·식약처 같은 규제기관의 새 공지를 읽어, 우리 성분·시장·공지 유형으로 점수를 매깁니다. 무엇을 할지는 담당자가 정합니다.</p>
  </div>
  <div class="fresh"><span>마지막 수집 <span class="when mono" id="when"></span></span><div class="dots" id="dots" aria-label="기관별 수집 상태"></div></div>
  <div class="demo" id="demo" hidden>데모용 합성 데이터입니다. 실제 규제기관 공지가 아닙니다.</div>
  <div class="stats" id="stats"></div>
  <div class="apptools" id="apptools" hidden>
    <button type="button" class="btn" id="collect-now" hidden>지금 수집</button>
    <button type="button" class="btn ghost" id="install-app" hidden>앱으로 설치</button>
    <span class="msg" id="app-msg" role="status"></span>
  </div>
</header>

<section class="how" aria-label="RegRadar 가 하는 일">
  <div class="step">
    <div class="n"><svg viewBox="0 0 26 26" aria-hidden="true"><circle cx="13" cy="13" r="10"/><circle cx="13" cy="13" r="5"/><path d="M13 13 L20 6"/></svg>1. 모은다</div>
    <p>각국 규제기관의 공개 피드를 자동으로 읽습니다.</p>
    <div class="fig" id="how-collect"></div>
  </div>
  <div class="step">
    <div class="n"><svg viewBox="0 0 26 26" aria-hidden="true"><path d="M5 20 V13 M11 20 V8 M17 20 V11 M23 20 H3"/></svg>2. 점수를 매긴다</div>
    <p>공지 유형 + 시장 + 우리 성분 + 바이오시밀러 여부로 점수를 매깁니다. 규칙으로만 정하고 AI 는 쓰지 않습니다.</p>
    <div class="fig" id="how-score"></div>
  </div>
  <div class="step">
    <div class="n"><svg viewBox="0 0 26 26" aria-hidden="true"><path d="M5 13 L10 18 L21 7"/></svg>3. 사람이 판단한다</div>
    <p>담당자가 원문을 보고 확인함·조치 필요·해당 없음을 표시하면 팀 모두에게 보입니다.</p>
    <div class="fig" id="how-review"></div>
  </div>
</section>
<div class="howto" aria-label="사용법"><span><b>①</b> "오늘 먼저 볼 것"부터 보세요</span><span><b>②</b> 제목을 누르면 기관 원문이 열립니다</span><span><b>③</b> 카드 아래에서 검토 상태를 고르면 목록에서 정리됩니다</span></div>

<section class="brief" aria-labelledby="h-brief">
  <div class="brief-head"><h2 id="h-brief">오늘 먼저 볼 것</h2><span id="brief-sub"></span></div>
  <ol id="brief"></ol>
</section>

<section aria-label="공지 목록">
  <div class="filters" role="search">
    <div class="searchrow">
      <input type="search" id="f-q" placeholder="제목·성분·기관 검색" aria-label="제목·성분·기관 검색">
      <select id="f-topic" aria-label="공지 유형"></select>
    </div>
    <div class="chiprow">
      <div class="chiprow" id="prio-chips" role="group" aria-label="우선순위"></div>
      <span class="sep" aria-hidden="true"></span>
      <div class="chiprow" id="agency-chips" role="group" aria-label="기관"></div>
      <span class="sep" aria-hidden="true"></span>
      <button type="button" class="chip" id="f-mine" aria-pressed="false">우리 성분만</button>
      <label for="f-status" id="f-status-label" hidden>검토 <select id="f-status"></select></label>
      <span class="count" id="count"></span>
    </div>
  </div>
  <div id="list" class="day"></div>
</section>

<details class="panel" id="feeds-panel">
  <summary>수집 상태 (마지막 실행)</summary>
  <div><div class="tablewrap"><table>
    <thead><tr><th>기관</th><th>종류</th><th>사이트</th><th>결과</th><th>원본 건수</th><th>제외</th><th>사유</th></tr></thead>
    <tbody id="feeds"></tbody>
  </table></div></div>
</details>

<details class="panel">
  <summary>순위는 이렇게 정합니다</summary>
  <div class="rules">
    <p><code>점수 = 유형 가중치 + 시장 가중치 + 우리 성분 +3 + 바이오시밀러 언급 +2</code> · 높음 9점 이상, 보통 6점 이상.</p>
    <p>가중치·성분·기준값은 저장소의 <code>config/watchlist.toml</code> 에 있고, 유형은 제목의 단어 규칙(<code>radar/classify.py</code>)으로 정합니다. AI 는 순위에 관여하지 않습니다.</p>
    <p>검토 표시(미확인·확인함·조치 필요·해당 없음)는 팀의 기록일 뿐 순위를 바꾸지 않습니다.</p>
  </div>
</details>

<footer id="foot"></footer>
</div>
"""

PAGE_SCRIPT = """<script>
(function () {
  var D = JSON.parse(document.getElementById('radar-data').textContent);
  var PRIO = { high: '높음', medium: '보통', low: '낮음' };
  var ORDER = { high: 0, medium: 1, low: 2 };
  var TOPIC = { approval: '허가·적응증', interchangeability: '상호교체', guidance_draft: '가이드라인 초안',
    guidance_final: '가이드라인 확정', safety: '안전성', inspection: '실사·GMP', pricing: '약가·급여',
    consultation: '의견수렴', other: '기타' };
  var STATUS = { ok: '정상', unchanged: '변경 없음', failed: '실패' };
  var isNew = {}; D.new_last.forEach(function (id) { isNew[id] = true; });
  var state = { prio: { high: true, medium: true, low: false }, agency: '', topic: '', mine: false, q: '', status: '', limit: 40 };
  // 검토 표시 (Claude 아티팩트에서만): 공지 key → {status, note, by, at}. 아티팩트 밖에서는 비어 있고 UI 도 숨긴다.
  var TRI = {}, APP = { db: null, user: null, me: '', names: {}, canWrite: true };
  var TRI_LABEL = { 'new': '미확인', seen: '확인함', action: '조치 필요', na: '해당 없음' };
  function triStatus(i) { return (TRI[i.key] && TRI[i.key].status) || 'new'; }

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = String(text);
    return e;
  }
  function counts(key) {
    var s = {}; D.items.forEach(function (i) { s[i[key]] = (s[i[key]] || 0) + 1; });
    return s;
  }
  function option(sel, value, label) { var o = el('option', null, label); o.value = value; sel.appendChild(o); }
  function link(i, cls) {
    var t = el('div', cls);
    if (i.url) { var a = el('a', null, i.title); a.href = i.url; a.target = '_blank'; a.rel = 'noopener'; t.appendChild(a); }
    else t.textContent = i.title;
    return t;
  }
  function kst(utc) {                 // "2026-11-25 06:36 UTC" → "11월 25일 15:36 (KST)"
    var m = /^(\\d{4})-(\\d{2})-(\\d{2}) (\\d{2}):(\\d{2})/.exec(utc || '');
    if (!m) return utc || '';
    var d = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]) + 9 * 3600e3);
    return (d.getUTCMonth() + 1) + '월 ' + d.getUTCDate() + '일 ' + String(d.getUTCHours()).padStart(2, '0') + ':' +
      String(d.getUTCMinutes()).padStart(2, '0') + ' (KST)';
  }
  function chip(label, n, pressed, cls) {
    var b = el('button', 'chip' + (cls ? ' ' + cls : '')); b.type = 'button';
    b.appendChild(document.createTextNode(label)); if (n != null) b.appendChild(el('i', null, n));
    b.setAttribute('aria-pressed', String(!!pressed));
    return b;
  }

  function header() {
    document.getElementById('demo').hidden = D.mode !== 'synthetic';
    if (D.mode === 'live') {
      document.getElementById('lead').textContent = '실제 기관 피드(' + D.agencies.join(', ') +
        ')에서 찾은 공지를 우리 성분·시장·공지 유형으로 점수를 매겼습니다. 판단은 담당자가 합니다.';
    }
    document.getElementById('when').textContent = kst(D.built_at);
    var per = {};
    D.feeds.forEach(function (f) {
      var s = per[f.agency] || 'unchanged';
      per[f.agency] = f.status === 'failed' && s !== 'ok' ? 'failed' : (f.status === 'ok' ? 'ok' : s);
    });
    var dots = document.getElementById('dots');
    Object.keys(per).sort().forEach(function (a) {
      var d = el('span', 'dot ' + per[a], a); d.title = a + ' · ' + (STATUS[per[a]] || per[a]); dots.appendChild(d);
    });
    var high = D.items.filter(function (i) { return i.priority === 'high'; }).length;
    var mine = D.items.filter(function (i) { return i.molecules && i.molecules.length; }).length;
    var stats = [['지금까지 찾은 공지', D.items.length, ''], ['그중 높음', high, 'high'],
      ['우리 성분 관련', mine, ''], ['마지막 실행 새 공지', D.new_last.length, '']];
    var box = document.getElementById('stats');
    stats.forEach(function (s) {
      var d = el('div', 'stat ' + s[2]); d.appendChild(el('b', null, s[1])); d.appendChild(el('span', null, s[0]));
      box.appendChild(d);
    });
  }

  function drawHow() {
    var agencies = {}; D.feeds.forEach(function (f) { agencies[f.agency] = 1; });
    var nAg = Object.keys(agencies).length || D.agencies.length;
    var collect = nAg ? nAg + '개 기관 · 피드 ' + (D.feeds.length || '—') + '개' : '데모 데이터';
    document.getElementById('how-collect').textContent = collect + (D.schedule ? ' · ' + D.schedule : '');
    var pc = counts('priority'), fig = document.getElementById('how-score'); fig.replaceChildren();
    fig.appendChild(document.createTextNode(D.items.length + '건 → '));
    fig.appendChild(el('span', 'h', '높음 ' + (pc.high || 0)));
    fig.appendChild(document.createTextNode(' · '));
    fig.appendChild(el('span', 'm', '보통 ' + (pc.medium || 0)));
    fig.appendChild(document.createTextNode(' · 낮음 ' + (pc.low || 0)));
    var done = Object.keys(TRI).filter(function (k) { return TRI[k].status && TRI[k].status !== 'new'; }).length;
    document.getElementById('how-review').textContent = APP.db ? '검토 표시 ' + done + '건' : '이 기능은 RegRadar 앱에서 켜집니다';
  }

  function drawBrief() {
    var ol = document.getElementById('brief'); ol.replaceChildren();
    var todo = D.items.filter(function (i) { return i.priority === 'high' && triStatus(i) === 'new'; })
      .sort(function (a, b) { return (b.score - a.score) || (a.found < b.found ? 1 : -1); });
    document.getElementById('brief-sub').textContent = APP.db
      ? '검토 안 한 높음 ' + todo.length + '건 · 점수순' : '높음 ' + todo.length + '건 · 점수순';
    if (!todo.length) {
      var li = el('li', 'clear'); li.textContent = APP.db ? '✓ 검토할 높음 공지가 없습니다.' : '✓ 높음 공지가 없습니다.';
      ol.appendChild(li); return;
    }
    todo.slice(0, 6).forEach(function (i, n) {
      var li = el('li');
      li.appendChild(el('span', 'rank', String(n + 1).padStart(2, '0')));
      li.appendChild(link(i, 't'));
      li.appendChild(el('span', 'score', i.score + '점'));
      var sub = el('div', 'sub');
      sub.appendChild(el('span', 'agency', i.agency)); sub.appendChild(el('span', null, TOPIC[i.topic] || i.topic));
      (i.molecules || []).forEach(function (x) { sub.appendChild(el('span', 'mol', x)); });
      sub.appendChild(el('span', null, i.owner + ' · ' + i.action));
      li.appendChild(sub); ol.appendChild(li);
    });
    if (todo.length > 6) ol.appendChild(el('li', 'clear', '외 ' + (todo.length - 6) + '건은 아래 목록에서 높음만 골라 보세요.'));
  }

  function controls() {
    var pc = counts('priority'), pr = document.getElementById('prio-chips');
    ['high', 'medium', 'low'].forEach(function (p) {
      var b = chip(PRIO[p], pc[p] || 0, state.prio[p], 'p-' + p);
      b.addEventListener('click', function () {
        state.prio[p] = !state.prio[p]; b.setAttribute('aria-pressed', String(state.prio[p])); state.limit = 40; draw();
      });
      pr.appendChild(b);
    });
    var ac = counts('agency'), ag = document.getElementById('agency-chips'), btns = {};
    Object.keys(ac).sort().forEach(function (a) {
      var b = chip(a, ac[a], false); btns[a] = b;
      b.addEventListener('click', function () {
        state.agency = state.agency === a ? '' : a;
        Object.keys(btns).forEach(function (k) { btns[k].setAttribute('aria-pressed', String(state.agency === k)); });
        state.limit = 40; draw();
      });
      ag.appendChild(b);
    });
    var tp = document.getElementById('f-topic'), tc = counts('topic'); option(tp, '', '모든 유형');
    Object.keys(tc).sort().forEach(function (t) { option(tp, t, (TOPIC[t] || t) + ' ' + tc[t]); });
    tp.addEventListener('change', function () { state.topic = tp.value; state.limit = 40; draw(); });
    var mine = document.getElementById('f-mine');
    mine.addEventListener('click', function () {
      state.mine = !state.mine; mine.setAttribute('aria-pressed', String(state.mine)); state.limit = 40; draw();
    });
    var q = document.getElementById('f-q');
    q.addEventListener('input', function () { state.q = q.value.trim().toLowerCase(); state.limit = 40; draw(); });
  }

  function match(i) {
    if (!state.prio[i.priority]) return false;
    if (state.agency && i.agency !== state.agency) return false;
    if (state.topic && i.topic !== state.topic) return false;
    if (state.mine && !(i.molecules && i.molecules.length)) return false;
    if (state.status && triStatus(i) !== state.status) return false;
    if (state.q) {
      var hay = (i.title + ' ' + (i.molecules || []).join(' ') + ' ' + i.agency).toLowerCase();
      if (hay.indexOf(state.q) < 0) return false;
    }
    return true;
  }

  function card(i) {
    var c = el('article', 'item ' + i.priority);
    var r = el('div', 'meta');
    r.appendChild(el('span', 'prio ' + i.priority, PRIO[i.priority]));
    r.appendChild(el('span', 'agency', i.agency + (i.region ? ' · ' + i.region : '')));
    r.appendChild(el('span', 'topic', TOPIC[i.topic] || i.topic));
    if (isNew[i.id]) r.appendChild(el('span', 'new', '새로 찾음'));
    r.appendChild(el('span', 'grow'));
    r.appendChild(el('span', 'mono', i.published + (i.date_estimated ? ' (수집일)' : '')));
    var m = el('span', 'meter'); m.title = '점수 ' + i.score + ' (높음 9 · 보통 6 이상)';
    var bar = el('span'), fill = el('i'); fill.style.width = Math.min(100, Math.round(i.score / 15 * 100)) + '%';
    bar.appendChild(fill); m.appendChild(bar); m.appendChild(document.createTextNode(i.score)); r.appendChild(m);
    c.appendChild(r);
    c.appendChild(link(i, 'title'));
    var f = el('div', 'foot');
    (i.molecules || []).forEach(function (x) { f.appendChild(el('span', 'mol', x)); });
    f.appendChild(el('span', 'owner', i.owner)); f.appendChild(el('span', null, i.action));
    c.appendChild(f);
    if (APP.db) c.appendChild(triageBox(i));
    return c;
  }

  function draw() {
    var list = document.getElementById('list');
    list.replaceChildren();
    var rows = D.items.filter(match).sort(function (a, b) {
      return a.found < b.found ? 1 : a.found > b.found ? -1 : (ORDER[a.priority] - ORDER[b.priority]) || (b.score - a.score);
    });
    document.getElementById('count').textContent = rows.length + '건';
    if (!rows.length) {
      list.appendChild(el('div', 'empty', D.items.length ? '조건에 맞는 공지가 없습니다. 거르기 조건을 줄여 보세요.'
        : '아직 찾은 공지가 없습니다. 다음 수집 후 이곳에 쌓입니다.'));
      return;
    }
    var day = null;
    rows.slice(0, state.limit).forEach(function (i) {
      if (i.found !== day) { day = i.found; list.appendChild(el('h3', null, day + ' 수집')); }
      list.appendChild(card(i));
    });
    if (rows.length > state.limit) {
      var more = el('button', 'btn ghost more', '더 보기 · ' + (rows.length - state.limit) + '건 남음'); more.type = 'button';
      more.addEventListener('click', function () { state.limit += 40; draw(); });
      list.appendChild(more);
    }
  }

  function feeds() {
    var tb = document.getElementById('feeds');
    if (!D.feeds.length) {
      var tr = el('tr'); var td = el('td', null, D.mode === 'synthetic' ? '합성 데이터 실행이라 피드 기록이 없습니다.' : '기록 없음');
      td.colSpan = 7; tr.appendChild(td); tb.appendChild(tr); return;
    }
    if (D.feeds.some(function (f) { return f.status === 'failed'; })) {
      document.querySelector('#feeds-panel summary').firstChild.textContent = '수집 상태 (마지막 실행) · 실패 있음';
    }
    D.feeds.forEach(function (f) {
      var tr = el('tr');
      tr.appendChild(el('td', null, f.agency)); tr.appendChild(el('td', 'mono', f.kind)); tr.appendChild(el('td', 'mono', f.host));
      tr.appendChild(el('td', 'st ' + f.status, STATUS[f.status] || f.status));
      tr.appendChild(el('td', 'num', f.items)); tr.appendChild(el('td', 'num', f.skipped)); tr.appendChild(el('td', null, f.error));
      tb.appendChild(tr);
    });
  }

  // ---------- 검토 표시 (팀 공용) ----------
  function whoText(t) {
    if (!t || !t.at) return '';
    var name = (t.by && APP.names[t.by]) || (t.by === APP.me ? '나' : '팀원');
    return name + ' · ' + String(t.at).slice(0, 16).replace('T', ' ');
  }
  function triageBox(i) {
    var box = el('div', 'triage'); box.dataset.key = i.key; box.dataset.status = triStatus(i);
    var sel = el('select'); sel.setAttribute('aria-label', '검토 상태');
    Object.keys(TRI_LABEL).forEach(function (k) { option(sel, k, TRI_LABEL[k]); });
    sel.value = triStatus(i);
    var note = el('input'); note.type = 'text'; note.placeholder = '메모 (팀 공유)'; note.setAttribute('aria-label', '메모');
    note.value = (TRI[i.key] && TRI[i.key].note) || '';
    var who = el('span', 'who', whoText(TRI[i.key]));
    sel.disabled = note.disabled = !APP.canWrite;
    sel.addEventListener('change', function () { saveTriage(i.key, sel.value, note.value); });
    note.addEventListener('change', function () { saveTriage(i.key, sel.value, note.value); });
    box.appendChild(sel); box.appendChild(note); box.appendChild(who);
    return box;
  }
  function saveTriage(key, status, note) {
    var body = { status: status, note: String(note).slice(0, 500), by: APP.me, at: new Date().toISOString() };
    APP.db.collection('triage').doc(key).set(body).catch(function (e) {
      if (e && (e.code === 'not_granted' || e.code === 'revoked' || e.code === 'capability_disabled')) {
        APP.canWrite = false; draw();
        msg('검토 표시는 이 페이지를 편집할 수 있는 사람만 저장할 수 있습니다.');
      } else { msg('저장하지 못했습니다 (' + (e && e.code || '오류') + '). 잠시 뒤 다시 바꿔 보세요.'); }
    });
  }
  function refreshTriage() {
    document.querySelectorAll('.triage').forEach(function (box) {
      var t = TRI[box.dataset.key], sel = box.querySelector('select'), note = box.querySelector('input');
      box.dataset.status = (t && t.status) || 'new';
      if (document.activeElement !== sel) sel.value = (t && t.status) || 'new';
      if (document.activeElement !== note) note.value = (t && t.note) || '';
      box.querySelector('.who').textContent = whoText(t);
    });
    var high = D.items.filter(function (i) { return i.priority === 'high' && triStatus(i) === 'new'; }).length;
    var s = document.getElementById('stat-unreviewed');
    if (s) s.querySelector('b').textContent = high;
    drawBrief(); drawHow();
  }
  function loadNames() {
    if (!APP.user) return;
    var ids = {}; Object.keys(TRI).forEach(function (k) { if (TRI[k].by) ids[TRI[k].by] = 1; });
    var list = Object.keys(ids).filter(function (x) { return !(x in APP.names); });
    if (!list.length) return;
    APP.user.profiles(list).then(function (ps) {
      list.forEach(function (x) { APP.names[x] = (ps && ps[x] && ps[x].name) || ''; });
      refreshTriage();
    }).catch(function () {});
  }
  function startTriage(db) {
    APP.db = db;
    var lab = document.getElementById('f-status-label'), fs = document.getElementById('f-status');
    option(fs, '', '전체'); Object.keys(TRI_LABEL).forEach(function (k) { option(fs, k, TRI_LABEL[k]); });
    fs.addEventListener('change', function () { state.status = fs.value; state.limit = 60; draw(); });
    lab.hidden = false;
    var d = el('div', 'stat alert'); d.id = 'stat-unreviewed'; d.appendChild(el('b', null, '—'));
    d.appendChild(el('span', null, '검토 안 한 높음')); document.getElementById('stats').appendChild(d);
    draw();
    db.collection('triage').onSnapshot(function (snap) {
      TRI = {}; snap.docs.forEach(function (doc) { TRI[doc.id] = doc.data() || {}; });
      refreshTriage(); loadNames();
      if (state.status) draw();
    }, function (e) { msg('검토 기록을 불러오지 못했습니다 (' + (e && e.code || '오류') + ').'); });
  }

  // ---------- 아티팩트 앱 기능: 지금 수집, 앱 설치 ----------
  function msg(text) { var m = document.getElementById('app-msg'); m.textContent = text; document.getElementById('apptools').hidden = false; }
  function startCollect(mcp) {
    if (!D.app || !D.app.trigger) return;
    var b = document.getElementById('collect-now'); b.hidden = false; document.getElementById('apptools').hidden = false;
    b.addEventListener('click', function () {
      b.disabled = true; msg('수집을 요청하는 중…');
      mcp.callTool('Claude Code Remote', 'fire_trigger', { trigger_id: D.app.trigger }).then(function () {
        msg('수집을 요청했습니다. 5~10분 뒤 이 페이지가 새 결과로 바뀝니다.');
      }).catch(function (e) {
        b.disabled = false;
        var code = e && e.code;
        if (code === 'not_granted' || code === 'consent_required') msg('Claude Code 연결을 허용해야 지금 수집을 쓸 수 있습니다.');
        else if (code === 'blocked_by_policy' || code === 'not_in_manifest') { b.hidden = true; msg('이 계정에서는 지금 수집을 쓸 수 없습니다.'); }
        else msg('수집을 요청하지 못했습니다 (' + (code || '오류') + '). 정기 수집은 그대로 돕니다.');
      });
    });
  }
  function startInstall(desktop) {
    if (!desktop || !desktop.install) return;
    desktop.install.state().then(function (s) {
      if (s !== 'available') return;
      var b = document.getElementById('install-app'); b.hidden = false; document.getElementById('apptools').hidden = false;
      b.addEventListener('click', function () {
        desktop.install.request().then(function (r) {
          if (r === 'installed') { b.hidden = true; msg('앱으로 설치했습니다.'); }
        }).catch(function () {});
      });
    }).catch(function () {});
  }
  function startApp() {
    var c = window.claude;
    if (!c || typeof c.use !== 'function') return;          // 아티팩트 밖: 앱 기능 없이 그대로
    c.use('user').then(function (u) {
      APP.user = u;
      if (!u) return null;
      return Promise.all([u.id(), u.can('data.write')]).then(function (r) {
        APP.me = r[0] || ''; if (r[1] === false) APP.canWrite = false;   // null 이면 저장을 시도해 보고 거절되면 잠금
      });
    }).catch(function () {}).then(function () { return c.use('db'); }).then(function (db) {
      if (db) startTriage(db);
    }).catch(function () {});
    c.use('mcp').then(function (m) { if (m) startCollect(m); }).catch(function () {});
    c.use('desktop').then(startInstall).catch(function () {});
  }

  header(); drawHow(); drawBrief(); controls(); draw(); feeds(); startApp();
  document.getElementById('foot').textContent = 'RegRadar · 실행 ' + D.runs + '회 누적 · 마지막 실행일 ' + D.last_run +
    ' · 공지 제목과 링크는 각 기관의 공개 피드에서 왔습니다.';
})();
</script>
"""


if __name__ == "__main__":
    sys.exit(main())
