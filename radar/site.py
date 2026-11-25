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


def feed_rows(run: dict) -> list[dict]:
    """마지막 실행의 피드별 결과. 실패 사유는 다이제스트와 같은 짧은 말로."""
    return [{"agency": f["agency"], "kind": f["kind"], "host": f["url"].split("://", 1)[-1].split("/", 1)[0],
             "status": f["status"], "items": f["items"], "skipped": f.get("skipped", 0),
             "error": failure_text(f["error"]) if f.get("error") else ""} for f in run.get("feeds", [])]


def site_data(runs: list[dict], built_at: str, trigger: str = "") -> dict:
    """페이지에 넣을 데이터 전체. trigger 는 "지금 수집" 버튼이 부를 정기 작업 id (없으면 버튼 없음)."""
    last = runs[-1]
    new_last = [i["id"] for i in last["items"]]
    return {"built_at": built_at, "mode": last.get("mode", "synthetic"), "agencies": last.get("agencies", []),
            "last_run": last["run_date"], "runs": len(runs), "new_last": new_last,
            "items": merge_items(runs), "feeds": feed_rows(last),
            "failures": {a: failure_text(w) for a, w in last.get("failures", {}).items()},
            "app": {"trigger": trigger}}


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
          trigger: str = "") -> dict:
    """reports 아래 결과로 out 에 페이지를 쓰고 요약을 돌려준다."""
    runs = load_runs(reports)
    built = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M UTC")
    data = site_data(runs, built, trigger)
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
    args = ap.parse_args(argv)
    print(json.dumps(build(args.reports, args.out, args.fragment, trigger=args.trigger_id), ensure_ascii=False))
    return 0


# ---------- 페이지 (정적 부분) ----------
# 화면 구성: 위에서부터 요약 → 거르기 → 날짜별 공지 → 수집 상태 → 순위 규칙. 데이터는 스크립트가 그린다.

PAGE_HEAD = """<title>RegRadar</title>
<script type="application/json" id="claude-artifacts-manifest">{"permissions": []}</script>
<meta name="claude:viewport-fit-sides" content="cover">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans+KR:wght@400;500;600;700&family=IBM+Plex+Mono:wght@400;500&display=swap">
<style>
/* 규제 공보(官報) 처럼: 날짜 줄 아래 공지가 쌓이고, 우선순위는 왼쪽 띠와 도장 색으로 */
:root {
  --bg: #f3f5f7; --panel: #ffffff; --ink: #14202b; --muted: #5b6772; --line: #d9dfe4;
  --accent: #1f5f8b; --accent-soft: #e3eef6;
  --high: #b3261e; --high-soft: #fbe9e7; --mid: #a15c00; --mid-soft: #fdf1df; --low: #6b7680; --low-soft: #eef1f3;
  --ok: #2e7d4f;
  --sans: "IBM Plex Sans KR", "Apple SD Gothic Neo", "Malgun Gothic", "Noto Sans KR", system-ui, sans-serif;
  --mono: "IBM Plex Mono", ui-monospace, "SFMono-Regular", Menlo, Consolas, monospace;
}
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) {
  --bg: #0e1418; --panel: #151d23; --ink: #e5ebef; --muted: #9aa6af; --line: #26323b;
  --accent: #7ab8e3; --accent-soft: #17293a;
  --high: #ff8a80; --high-soft: #3a1c1a; --mid: #f0b45a; --mid-soft: #35270f; --low: #9aa6af; --low-soft: #1c252c;
  --ok: #7dd3a0; color-scheme: dark; } }
:root[data-theme="dark"] {
  --bg: #0e1418; --panel: #151d23; --ink: #e5ebef; --muted: #9aa6af; --line: #26323b;
  --accent: #7ab8e3; --accent-soft: #17293a;
  --high: #ff8a80; --high-soft: #3a1c1a; --mid: #f0b45a; --mid-soft: #35270f; --low: #9aa6af; --low-soft: #1c252c;
  --ok: #7dd3a0; color-scheme: dark; }
* { box-sizing: border-box; }
[hidden] { display: none !important; }  /* .filters label 등의 display 가 hidden 을 덮지 않게 */
body { margin: 0; background: var(--bg); color: var(--ink); font: 15px/1.6 var(--sans); }
.wrap { max-width: 1040px; margin: 0 auto; padding-block: 28px 64px;
  padding-left: max(16px, env(safe-area-inset-left, 0px)); padding-right: max(16px, env(safe-area-inset-right, 0px));
  display: grid; grid-template-columns: minmax(0, 1fr); gap: 28px; }
.wrap > *, section { min-width: 0; }
a { color: var(--accent); }
a:focus-visible, button:focus-visible, input:focus-visible, select:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.mono { font-family: var(--mono); font-variant-numeric: tabular-nums; }
header.top { display: grid; gap: 10px; }
.brand { display: flex; align-items: center; gap: 14px; }
.brand svg { width: 52px; height: 52px; flex: none; }
.brand .ring { fill: none; stroke: var(--line); stroke-width: 1.5; }
.brand .sweep { fill: var(--accent); opacity: .22; transform-origin: 26px 26px; }
.brand .arm { stroke: var(--accent); stroke-width: 2; stroke-linecap: round; transform-origin: 26px 26px; }
.brand .blip { fill: var(--high); }
.brand .blip.b2 { fill: var(--mid); }
@media (prefers-reduced-motion: no-preference) {
  .brand .sweep, .brand .arm { animation: sweep 6s linear infinite; }
  @keyframes sweep { to { transform: rotate(360deg); } }
}
.wordmark { display: grid; gap: 4px; }
.wordmark b { font-size: clamp(30px, 5vw, 42px); line-height: 1; letter-spacing: -0.02em; font-weight: 700; }
.wordmark b span { color: var(--accent); }
.eyebrow { font: 500 12px/1 var(--mono); letter-spacing: .08em; text-transform: uppercase; color: var(--muted); }
h1 { font-size: clamp(18px, 2.4vw, 22px); line-height: 1.35; margin: 6px 0 0; font-weight: 600; text-wrap: balance; }
h2 { font-size: 18px; margin: 0 0 12px; }
.lead { margin: 0; color: var(--muted); max-width: 68ch; }
.demo { background: var(--mid-soft); color: var(--mid); border-radius: 6px; padding: 8px 12px; font-weight: 500; }
.stats { display: flex; flex-wrap: wrap; gap: 10px 28px; padding: 14px 0; border-block: 1px solid var(--line); }
.stat { display: grid; gap: 2px; min-width: 120px; }
.stat b { font: 600 26px/1.1 var(--mono); font-variant-numeric: tabular-nums; }
.stat span { color: var(--muted); font-size: 13px; }
.stat.high b { color: var(--high); }
.filters { display: flex; flex-wrap: wrap; gap: 8px 12px; align-items: center; position: sticky; top: env(safe-area-inset-top, 0px);
  z-index: 5; background: var(--bg); padding-block: 10px; border-bottom: 1px solid var(--line); }
.filters label { font-size: 13px; color: var(--muted); display: flex; gap: 6px; align-items: center; }
.filters select, .filters input[type=search] { font: inherit; font-size: 14px; color: var(--ink); background: var(--panel);
  border: 1px solid var(--line); border-radius: 6px; padding: 6px 8px; }
.filters input[type=search] { flex: 1 1 200px; min-width: 0; }
.chips { display: flex; flex-wrap: wrap; gap: 6px; }
.chip { font: 500 13px/1 var(--sans); border: 1px solid var(--line); background: var(--panel); color: var(--ink);
  border-radius: 999px; padding: 7px 12px; cursor: pointer; }
.chip[aria-pressed="true"] { background: var(--ink); color: var(--bg); border-color: var(--ink); }
.count { color: var(--muted); font-size: 13px; margin-left: auto; }
.day { display: grid; gap: 10px; }
.day h3 { font: 500 13px/1 var(--mono); color: var(--muted); margin: 8px 0 2px; letter-spacing: .04em; }
.item { background: var(--panel); border: 1px solid var(--line); border-left: 4px solid var(--low); border-radius: 6px;
  padding: 12px 14px; display: grid; gap: 6px; min-width: 0; }
.item.high { border-left-color: var(--high); }
.item.medium { border-left-color: var(--mid); }
.row { display: flex; flex-wrap: wrap; gap: 6px 10px; align-items: center; font-size: 13px; color: var(--muted); }
.prio { font-weight: 600; border-radius: 4px; padding: 2px 7px; font-size: 12px; }
.prio.high { color: var(--high); background: var(--high-soft); }
.prio.medium { color: var(--mid); background: var(--mid-soft); }
.prio.low { color: var(--low); background: var(--low-soft); }
.agency { font: 600 12px/1 var(--mono); color: var(--ink); border: 1px solid var(--line); border-radius: 4px; padding: 3px 6px; }
.new { font-size: 12px; color: var(--accent); background: var(--accent-soft); border-radius: 4px; padding: 2px 7px; font-weight: 600; }
.title { font-size: 15.5px; font-weight: 600; line-height: 1.45; overflow-wrap: anywhere; }
.title a { color: var(--ink); text-decoration: none; }
.title a:hover { text-decoration: underline; }
.mol { font: 500 12px/1 var(--mono); color: var(--accent); background: var(--accent-soft); border-radius: 4px; padding: 3px 6px; }
.act { font-size: 13.5px; }
.act b { font-weight: 600; }
.triage { display: flex; flex-wrap: wrap; gap: 6px 10px; align-items: center; border-top: 1px dashed var(--line);
  padding-top: 8px; margin-top: 2px; font-size: 13px; color: var(--muted); }
.triage select, .triage input { font: inherit; font-size: 13px; color: var(--ink); background: var(--bg);
  border: 1px solid var(--line); border-radius: 6px; padding: 4px 6px; }
.triage input { flex: 1 1 220px; min-width: 0; }
.triage .who { font-size: 12px; }
.triage[data-status="action"] select { border-color: var(--high); color: var(--high); }
.triage[data-status="done"] select { border-color: var(--ok); color: var(--ok); }
.apptools { display: flex; flex-wrap: wrap; gap: 8px 12px; align-items: center; }
.apptools button { font: inherit; font-size: 14px; background: var(--ink); color: var(--bg); border: 0; border-radius: 6px;
  padding: 8px 14px; cursor: pointer; }
.apptools button.ghost { background: var(--panel); color: var(--ink); border: 1px solid var(--line); }
.apptools button:disabled { opacity: .55; cursor: default; }
.apptools .msg { color: var(--muted); font-size: 13px; }
.empty { background: var(--panel); border: 1px dashed var(--line); border-radius: 6px; padding: 20px; color: var(--muted); }
.more { font: inherit; font-size: 14px; background: var(--panel); color: var(--ink); border: 1px solid var(--line);
  border-radius: 6px; padding: 9px 14px; cursor: pointer; justify-self: start; }
.tablewrap { overflow-x: auto; border: 1px solid var(--line); border-radius: 6px; background: var(--panel); }
table { border-collapse: collapse; width: 100%; font-size: 13.5px; }
th, td { text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--line); vertical-align: top; }
th { color: var(--muted); font-weight: 500; white-space: nowrap; }
tr:last-child td { border-bottom: 0; }
td.num { text-align: right; font-family: var(--mono); font-variant-numeric: tabular-nums; }
.st { font-weight: 600; white-space: nowrap; }
.st.ok { color: var(--ok); } .st.unchanged { color: var(--muted); } .st.failed { color: var(--high); }
.rules { display: grid; gap: 8px; color: var(--muted); max-width: 72ch; }
.rules code { font-family: var(--mono); color: var(--ink); background: var(--low-soft); border-radius: 4px; padding: 1px 5px; }
footer { color: var(--muted); font-size: 13px; border-top: 1px solid var(--line); padding-top: 14px; }
@media (prefers-reduced-motion: reduce) { * { scroll-behavior: auto !important; } }
</style>
"""

PAGE_BODY = """<div class="wrap">
<header class="top">
  <div class="brand">
    <svg viewBox="0 0 52 52" aria-hidden="true">
      <circle class="ring" cx="26" cy="26" r="24"/><circle class="ring" cx="26" cy="26" r="15"/><circle class="ring" cx="26" cy="26" r="6"/>
      <path class="sweep" d="M26 26 L26 2 A24 24 0 0 1 46.8 14 Z"/>
      <line class="arm" x1="26" y1="26" x2="26" y2="3"/>
      <circle class="blip" cx="37" cy="13" r="2.6"/><circle class="blip b2" cx="15" cy="34" r="2.2"/>
    </svg>
    <div class="wordmark"><b>Reg<span>Radar</span></b><span class="eyebrow">바이오시밀러 규제 레이더</span></div>
  </div>
  <h1>오늘 각국 규제기관 공지 중 무엇을 먼저 볼지</h1>
  <p class="lead" id="lead">각국 규제기관 공지를 모아 우리 성분·시장·공지 유형으로 점수를 매긴 목록입니다. 판단은 담당자가 합니다.</p>
  <div class="demo" id="demo" hidden>데모용 합성 데이터입니다. 실제 규제기관 공지가 아닙니다.</div>
  <div class="stats" id="stats"></div>
  <div class="apptools" id="apptools" hidden>
    <button type="button" id="collect-now" hidden>지금 수집</button>
    <button type="button" class="ghost" id="install-app" hidden>앱으로 설치</button>
    <span class="msg" id="app-msg" role="status"></span>
  </div>
</header>

<section aria-label="공지 목록">
  <div class="filters" role="search">
    <div class="chips" id="prio-chips" role="group" aria-label="우선순위"></div>
    <label for="f-agency">기관 <select id="f-agency"></select></label>
    <label for="f-topic">유형 <select id="f-topic"></select></label>
    <label for="f-mine"><input type="checkbox" id="f-mine"> 우리 성분만</label>
    <label for="f-status" id="f-status-label" hidden>검토 <select id="f-status"></select></label>
    <input type="search" id="f-q" placeholder="제목·성분 검색" aria-label="제목·성분 검색">
    <span class="count" id="count"></span>
  </div>
  <div id="list" class="day"></div>
</section>

<section aria-labelledby="h-feeds">
  <h2 id="h-feeds">수집 상태 (마지막 실행)</h2>
  <div class="tablewrap"><table>
    <thead><tr><th>기관</th><th>종류</th><th>사이트</th><th>결과</th><th>원본 건수</th><th>제외</th><th>사유</th></tr></thead>
    <tbody id="feeds"></tbody>
  </table></div>
</section>

<section aria-labelledby="h-rules" class="rules">
  <h2 id="h-rules">순위는 이렇게 정합니다</h2>
  <p><code>점수 = 유형 가중치 + 시장 가중치 + 우리 성분 +3 + 바이오시밀러 언급 +2</code> · 높음 9점 이상, 보통 6점 이상.</p>
  <p>가중치·성분·기준값은 저장소의 <code>config/watchlist.toml</code> 에 있고, 유형은 제목의 단어 규칙(<code>radar/classify.py</code>)으로 정합니다. AI 는 순위에 관여하지 않습니다.</p>
</section>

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
  var state = { prio: { high: true, medium: true, low: false }, agency: '', topic: '', mine: false, q: '', status: '', limit: 60 };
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
  function uniq(key) {
    var s = {}; D.items.forEach(function (i) { s[i[key]] = (s[i[key]] || 0) + 1; });
    return Object.keys(s).sort();
  }
  function option(sel, value, label) { var o = el('option', null, label); o.value = value; sel.appendChild(o); }

  function header() {
    document.getElementById('demo').hidden = D.mode !== 'synthetic';
    if (D.mode === 'live') {
      document.getElementById('lead').textContent = '실제 기관 피드(' + D.agencies.join(', ') +
        ')에서 찾은 공지를 우리 성분·시장·공지 유형으로 점수를 매긴 목록입니다. 판단은 담당자가 합니다.';
    }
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

  function controls() {
    var chips = document.getElementById('prio-chips');
    ['high', 'medium', 'low'].forEach(function (p) {
      var b = el('button', 'chip', PRIO[p]); b.type = 'button'; b.setAttribute('aria-pressed', String(state.prio[p]));
      b.addEventListener('click', function () {
        state.prio[p] = !state.prio[p]; b.setAttribute('aria-pressed', String(state.prio[p])); state.limit = 60; draw();
      });
      chips.appendChild(b);
    });
    var ag = document.getElementById('f-agency'); option(ag, '', '전체');
    uniq('agency').forEach(function (a) { option(ag, a, a); });
    var tp = document.getElementById('f-topic'); option(tp, '', '전체');
    uniq('topic').forEach(function (t) { option(tp, t, TOPIC[t] || t); });
    ag.addEventListener('change', function () { state.agency = ag.value; state.limit = 60; draw(); });
    tp.addEventListener('change', function () { state.topic = tp.value; state.limit = 60; draw(); });
    var mine = document.getElementById('f-mine');
    mine.addEventListener('change', function () { state.mine = mine.checked; state.limit = 60; draw(); });
    var q = document.getElementById('f-q');
    q.addEventListener('input', function () { state.q = q.value.trim().toLowerCase(); state.limit = 60; draw(); });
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
    var r = el('div', 'row');
    r.appendChild(el('span', 'prio ' + i.priority, PRIO[i.priority]));
    r.appendChild(el('span', 'agency', i.agency));
    r.appendChild(el('span', null, TOPIC[i.topic] || i.topic));
    r.appendChild(el('span', 'mono', '게시 ' + i.published + (i.date_estimated ? ' (수집일 기준)' : '')));
    if (isNew[i.id]) r.appendChild(el('span', 'new', '새로 찾음'));
    r.appendChild(el('span', 'mono', '점수 ' + i.score));
    c.appendChild(r);
    var t = el('div', 'title');
    if (i.url) { var a = el('a', null, i.title); a.href = i.url; a.target = '_blank'; a.rel = 'noopener'; t.appendChild(a); }
    else t.textContent = i.title;
    c.appendChild(t);
    var m = el('div', 'row');
    (i.molecules || []).forEach(function (x) { m.appendChild(el('span', 'mol', x)); });
    var act = el('span', 'act'); act.appendChild(el('b', null, i.owner)); act.appendChild(document.createTextNode(' · ' + i.action));
    m.appendChild(act);
    c.appendChild(m);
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
        : '아직 찾은 공지가 없습니다. 다음 실행 후 이곳에 쌓입니다.'));
      return;
    }
    var day = null;
    rows.slice(0, state.limit).forEach(function (i) {
      if (i.found !== day) { day = i.found; list.appendChild(el('h3', null, day + ' 실행에서 찾음')); }
      list.appendChild(card(i));
    });
    if (rows.length > state.limit) {
      var more = el('button', 'more', '더 보기 (' + (rows.length - state.limit) + '건 남음)'); more.type = 'button';
      more.addEventListener('click', function () { state.limit += 60; draw(); });
      list.appendChild(more);
    }
  }

  function feeds() {
    var tb = document.getElementById('feeds');
    if (!D.feeds.length) {
      var tr = el('tr'); var td = el('td', null, D.mode === 'synthetic' ? '합성 데이터 실행이라 피드 기록이 없습니다.' : '기록 없음');
      td.colSpan = 7; tr.appendChild(td); tb.appendChild(tr); return;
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
    var d = el('div', 'stat high'); d.id = 'stat-unreviewed'; d.appendChild(el('b', null, '—'));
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

  header(); controls(); draw(); feeds(); startApp();
  document.getElementById('foot').textContent = '마지막 실행 ' + D.last_run + ' · 실행 ' + D.runs + '회 누적 · 페이지 생성 ' +
    D.built_at + ' · 공지 제목과 링크는 각 기관의 공개 피드에서 왔습니다.';
})();
</script>
"""


if __name__ == "__main__":
    sys.exit(main())
