"""여러 번 실행한 결과(items_*.json)를 모아 한 장짜리 홈페이지(HTML)를 만든다.

    python -m radar.site --reports reports/trial/runs --out reports/site/index.html

- 다이제스트는 "그날 새로 나온 것" 만 보여 준다. 홈페이지는 지금까지 찾은 공지를 날짜별로 쌓아
  기관·우선순위·유형·우리 성분으로 거르고 검색할 수 있게 한다.
- 순위·분류는 다이제스트와 같은 규칙으로, 페이지를 만들 때의 watchlist 기준으로 다시 계산한다(apply_rules). 페이지는 사실과 조치만 보여 준다.
- 표준 라이브러리만 쓰고, 페이지는 파일 하나로 끝난다(데이터를 안에 넣음). 외부 요청은 없다.
  글꼴(Pretendard)은 페이지 옆 fonts/ 에 같이 두고, 없으면 시스템 글꼴로 보인다.
- --fragment 는 <!doctype>·<html>·<body> 없이 내용만 쓴다 (Claude 아티팩트로 올릴 때).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from datetime import datetime, timezone
from urllib.parse import urlsplit
from pathlib import Path

from .classify import (BIOSIMILAR_BONUS, MOLECULE_BONUS, classify, default_watchlist, detect_topic, load_watchlist, out_of_scope,
                       rate, rules_for_page)
from .digest import failure_text
from .errors import run_cli
from .models import Announcement
from .sources import public_link

ITEM_KEYS = ("id", "agency", "region", "published", "title", "url", "topic", "priority", "score",
             "molecules", "biosimilar", "owner", "action", "date_estimated", "summary", "subjects", "comment_due", "effective")
SUMMARY_MAX = 600   # 피드 본문은 상세 화면·요약용으로 앞부분만 싣는다
FONTS = Path(__file__).resolve().parents[1] / "assets" / "fonts"   # Pretendard (SIL OFL). 페이지가 fonts/ 로 찾는다


def load_runs(folder: Path) -> list[dict]:
    """폴더 아래(하위 폴더 포함)의 items_*.json 을 실행일·경로 순으로 읽는다."""
    paths = sorted(folder.rglob("items_*.json"))
    if not paths:
        raise ValueError(f"{folder}: items_*.json 이 없습니다 (radar.cli 를 --out 이 폴더로 먼저 실행)")
    runs = [json.loads(p.read_text(encoding="utf-8")) | {"_path": str(p)} for p in paths]
    return sorted(runs, key=lambda r: (r["run_date"], r["_path"]))


def safe_url(url: str) -> str:
    """http(s) 링크만 남긴다. 피드에서 온 값이라 javascript: 같은 주소와, 밖에서 열리지 않는 내부 주소(점 없는 호스트)를 막는다."""
    if not url.startswith(("https://", "http://")):
        return ""
    return url if "." in (urlsplit(url).hostname or "") else ""


def feed_site(run: dict, agency: str) -> str:
    """그 실행에서 이 기관의 http(s) 피드가 한 사이트뿐이면 그 피드 주소, 여럿이거나 없으면 "" (내부 주소 링크를 고칠 때 쓴다)."""
    urls = [f["url"] for f in run.get("feeds", []) if f.get("agency") == agency and f.get("url", "").startswith(("https://", "http://"))]
    return urls[0] if len({urlsplit(u).netloc for u in urls}) == 1 else ""


def item_key(item_id: str) -> str:
    """공지 id(URL 등 '/' 가 든 문자열) → 검토 기록에 쓸 고정 키. 같은 공지는 실행이 달라도 같은 키."""
    return hashlib.sha1(item_id.encode("utf-8")).hexdigest()[:20]


def apply_rules(row: dict, text: str | None, wl: dict) -> dict:
    """쌓인 기록 한 건을 지금 규칙으로 다시 계산한다. text = 기록에 남은 본문 전체, 본문을 남기지 않던 때의 기록이면 None.

    - 본문이 있으면 수집할 때와 같은 입력이므로 유형·성분·점수·주제·날짜를 전부 다시 계산한다.
    - 본문이 없으면 제목만으로 정해지는 것(제목의 유형, 성분, 범위 밖)만 지금 규칙으로 바꾼다.
      본문에서 나왔을 수 있는 것(제목에 유형 단어가 없을 때의 유형, 바이오시밀러 언급)은 수집 당시 값을 둔다.
    유형·점수·등급이 달라지면 row["was"] 에 수집 당시 값을 남긴다 (상세 화면이 함께 보여 준다)."""
    before = {k: row[k] for k in ("topic", "score", "priority")}
    a = classify(Announcement(id=row["id"], agency=row["agency"], region=row["region"], published=row["published"] or "",
                              title=row["title"], summary=text or "", url=row["url"] or "", section=row.get("section") or "",
                              default_topic=row.get("default_topic") or ""), wl)
    if text is None:
        if detect_topic(a.title) == "other" and not a.default_topic:
            a.topic = row["topic"]
        a.biosimilar = a.biosimilar or bool(row["biosimilar"])
        if not a.molecules and not a.biosimilar and out_of_scope(a.title, a.url, wl.get("scope", {}), a.section):
            a.topic = "other"
        rate(a, wl)
    else:
        row.update(subjects=a.subjects, comment_due=a.comment_due, effective=a.effective)
    row.update(topic=a.topic, score=a.score, priority=a.priority, molecules=a.molecules, biosimilar=a.biosimilar,
               owner=a.owner, action=a.action)
    if before != {k: row[k] for k in before}:
        row["was"] = before
    return row


def merge_items(runs: list[dict], wl: dict | None = None) -> list[dict]:
    """여러 실행의 공지를 id 기준으로 하나씩만 남긴다. found = 처음 실린 실행일. wl 을 주면 지금 규칙으로 다시 계산한다."""
    seen: dict[str, dict] = {}
    for run in runs:
        for item in run["items"]:
            if item["id"] not in seen:
                row = {k: item.get(k) for k in ITEM_KEYS}
                row["url"] = safe_url(public_link(row["url"] or "", feed_site(run, item["agency"])))
                if item.get("section"):   # 피드 분류 칸은 있는 기록에만 싣는다 (범위 밖 판정용)
                    row["section"] = item["section"]
                if item.get("default_topic"):   # 피드 기본 유형도 있는 기록에만 (다시 계산할 때와 상세 근거에 쓴다)
                    row["default_topic"] = item["default_topic"]
                if wl:
                    apply_rules(row, item.get("summary"), wl)
                row["summary"] = (row["summary"] or "")[:SUMMARY_MAX]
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


def site_data(runs: list[dict], built_at: str, trigger: str = "", schedule: str = "", wl: dict | None = None,
              stale_hours: int = 0, series: list[list[str]] | None = None) -> dict:
    """페이지에 넣을 데이터 전체. trigger 는 "지금 수집" 버튼이 부를 정기 작업 id (없으면 버튼 없음).
    stale_hours 는 마지막 수집이 이 시간보다 오래되면 페이지가 "수집 지연" 을 띄우는 기준 (0 이면 띄우지 않음).
    series 는 사이드바 아래 "시리즈" 줄: [[이름, 주소], ...]. 주소가 빈 항목이 이 도구다 (없으면 줄을 그리지 않음).
    wl 을 주면 "소식 추가" 가 수집된 공지와 같은 규칙으로 분류하도록 규칙을 함께 넣는다 (없으면 그 기능이 꺼진다)."""
    last = runs[-1]
    # 새 소식 = 마지막 수집일의 모든 실행에서 나온 것. 마지막 실행 한 번만 보면 하루 두 번 도는 정기 수집이나 [지금 수집] 뒤에 앞 실행의 새 소식이 사라진다
    new_last = list(dict.fromkeys(i["id"] for run in runs if run["run_date"] == last["run_date"] for i in run["items"]))
    return {"built_at": built_at, "mode": last.get("mode", "synthetic"), "agencies": last.get("agencies", []),
            "last_run": last["run_date"], "runs": len(runs), "new_last": new_last,
            "items": merge_items(runs, wl), "feeds": feed_rows(last),
            "failures": {a: failure_text(w) for a, w in last.get("failures", {}).items()},
            "app": {"trigger": trigger}, "schedule": schedule, "stale_hours": stale_hours, "series": series or [],
            "bonus": {"molecule": MOLECULE_BONUS, "biosimilar": BIOSIMILAR_BONUS},
            "rules": rules_for_page(wl) if wl else None}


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


def copy_fonts(folder: Path) -> int:
    """페이지 옆 fonts/ 에 글꼴 파일을 둔다 (외부 글꼴 서버를 쓰지 않는다). 없으면 페이지는 시스템 글꼴로 보인다."""
    files = sorted(FONTS.glob("*.woff2"))
    if files:
        (folder / "fonts").mkdir(parents=True, exist_ok=True)
    for f in files:
        shutil.copyfile(f, folder / "fonts" / f.name)
    return len(files)


def build(reports: Path, out: Path, fragment: bool = False, now: datetime | None = None,
          trigger: str = "", schedule: str = "", stale_hours: int = 0, series: list[list[str]] | None = None) -> dict:
    """reports 아래 결과로 out 에 페이지를 쓰고 요약을 돌려준다."""
    runs = load_runs(reports)
    built = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M UTC")
    data = site_data(runs, built, trigger, schedule, load_watchlist(default_watchlist()), stale_hours, series)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_page(data, fragment), encoding="utf-8")
    copy_fonts(out.parent)
    return {"out": str(out), "runs": data["runs"], "items": len(data["items"]),
            "high": sum(i["priority"] == "high" for i in data["items"])}


def parse_series(entries: list[str]) -> list[list[str]]:
    """--series "이름=주소" 들을 [[이름, 주소], ...] 로. 주소는 비어 있거나(이 도구) https 여야 한다."""
    out = []
    for e in entries:
        name, sep, url = e.partition("=")
        if not sep or not name.strip() or (url and not url.startswith("https://")):
            raise ValueError(f"--series {e!r}: '이름=https://주소' 또는 '이름='(이 도구) 형식이어야 합니다")
        out.append([name.strip(), url.strip()])
    return out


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
    ap.add_argument("--stale-hours", type=int, default=0, help="show a 'collection delayed' flag when the last run is older than this many hours (0 = never)")
    ap.add_argument("--series", action="append", default=[], metavar="NAME=URL",
                    help="one entry of the 'series' line in the sidebar; repeat per tool, leave URL empty for this tool")
    args = ap.parse_args(argv)
    print(json.dumps(build(args.reports, args.out, args.fragment, trigger=args.trigger_id, schedule=args.schedule,
                           stale_hours=args.stale_hours, series=parse_series(args.series)), ensure_ascii=False))
    return 0


# ---------- 페이지 (정적 부분) ----------
# 화면 구성 (앱 형태): 왼쪽 사이드바(소식 추가 · 동향 · 기관 · 주제 · 내 것 · 운영 · 사용법) + 위쪽 검색
# + 본문(먼저 볼 것 카드 → 제목·건수 → 숫자 줄 → 거르기 → 카드 3열) + 오른쪽 상세 서랍(요약 · 날짜 · 할 일 · 근거 · 검토).
# 보기는 주소의 #new / #soon / #consult / #past / #archive / #saved / #brief / #rules / #feeds / #help 로 나뉜다. 데이터는 스크립트가 그린다.
# 문구 원칙: 화면에는 이름표 · 숫자 · 버튼만. 문장은 빈 상태와 오류에만 한 줄. 설명은 사용법 화면에만.

PAGE_HEAD = """<title>RegRadar</title>
<script type="application/json" id="claude-artifacts-manifest">{"permissions": []}</script>
<meta name="claude:viewport-fit-sides" content="cover">
<style>
/* 업무용 앱 화면: 흰 카드 + 초록 한 가지 강조색(행동 · 선택에만). 영향도는 신호색 + 글자 라벨로 표시하고 초록을 "정상" 뜻으로 쓰지 않는다 */
@font-face { font-family: "Pretendard"; font-weight: 400; font-display: swap; src: url("fonts/Pretendard-Regular.subset.woff2") format("woff2"); }
@font-face { font-family: "Pretendard"; font-weight: 700; font-display: swap; src: url("fonts/Pretendard-Bold.subset.woff2") format("woff2"); }
:root {
  --bg: #F7F9F8; --card: #FFFFFF; --line: #E3E8E6; --edge: #86908C; --ink: #1A1F1C; --muted: #5A6469;
  --brand: #00733C; --brand-strong: #00552D; --brand-tint: #EAF7EE; --on-brand: #FFFFFF;
  --accent: #00466E; --accent-tint: #E6F0F6; --bright: #00CD00;
  --high: #D92D20; --high-tint: #FFF6F5; --mid: #C2410C; --mid-tint: #FFF4ED; --low: #5A6469; --low-tint: #EEF1F0;
  --scrim: rgba(15, 20, 18, .45); --toast: #1A1F1C; --on-toast: #FFFFFF;
  --ff: "Pretendard", system-ui, -apple-system, "Apple SD Gothic Neo", "Malgun Gothic", sans-serif;
  --fmono: ui-monospace, "SFMono-Regular", Menlo, Consolas, monospace;
  --t13: 13px; --t15: 15px; --t17: 17px; --t19: 19px; --t24: 24px; --t32: 32px;
}
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) {
  --bg: #0F1412; --card: #171D1A; --line: #2A332E; --edge: #7C8A84; --ink: #E8EEEA; --muted: #9AA6A0;
  --brand: #5FE65A; --brand-strong: #8CF088; --brand-tint: #14301F; --on-brand: #06200F;
  --accent: #7FC4EA; --accent-tint: #10283A; --bright: #00CD00;
  --high: #FF8A80; --high-tint: #3A1A17; --mid: #F5A068; --mid-tint: #33200F; --low: #9AA6A0; --low-tint: #1F2723;
  --scrim: rgba(0, 0, 0, .6); --toast: #E8EEEA; --on-toast: #0F1412; color-scheme: dark; } }
:root[data-theme="dark"] {
  --bg: #0F1412; --card: #171D1A; --line: #2A332E; --edge: #7C8A84; --ink: #E8EEEA; --muted: #9AA6A0;
  --brand: #5FE65A; --brand-strong: #8CF088; --brand-tint: #14301F; --on-brand: #06200F;
  --accent: #7FC4EA; --accent-tint: #10283A; --bright: #00CD00;
  --high: #FF8A80; --high-tint: #3A1A17; --mid: #F5A068; --mid-tint: #33200F; --low: #9AA6A0; --low-tint: #1F2723;
  --scrim: rgba(0, 0, 0, .6); --toast: #E8EEEA; --on-toast: #0F1412; color-scheme: dark; }
* { box-sizing: border-box; }
[hidden] { display: none !important; }  /* 클래스의 display 가 hidden 속성을 덮지 않게 */
body { margin: 0; background: var(--bg); color: var(--ink); font: 400 var(--t15)/1.55 var(--ff); word-break: keep-all;
  overflow-wrap: anywhere; -webkit-font-smoothing: antialiased; }
b, strong, h1, h2, h3, h4, th { font-weight: 700; }
button, input, select, textarea { font: inherit; color: inherit; }
button { cursor: pointer; }
a { color: var(--brand); }
:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; border-radius: 6px; }
.tn { font-variant-numeric: tabular-nums; }
.ic { width: 18px; height: 18px; flex: none; fill: none; stroke: currentColor; stroke-width: 2; stroke-linecap: round; stroke-linejoin: round; }
body::before { content: ""; position: fixed; inset: 0 0 auto; height: env(safe-area-inset-top, 0px); z-index: 40; background: var(--bg); }

/* 뼈대: 사이드바 | 본문 */
.app { display: grid; grid-template-columns: 260px minmax(0, 1fr); min-height: 100vh; }
.side { position: sticky; top: env(safe-area-inset-top, 0px); align-self: start; height: calc(100vh - env(safe-area-inset-top, 0px));
  overflow: hidden; background: var(--card); border-right: 1px solid var(--line); display: flex; flex-direction: column; gap: 12px;
  padding-block: 20px 14px; padding-left: max(14px, env(safe-area-inset-left, 0px)); padding-right: 14px; }
.brand { display: flex; align-items: center; gap: 10px; padding: 0 6px 2px; }
.mark { flex: none; width: 30px; height: 30px; display: block; }
.mark .tile { fill: var(--brand); }
.mark .ring { fill: none; stroke: var(--on-brand); stroke-opacity: .45; stroke-width: 1.5; }
.mark .arm { stroke: var(--on-brand); stroke-width: 2.4; stroke-linecap: round; }
.mark .blip { fill: var(--on-brand); }
.wm { font-size: var(--t19); font-weight: 700; letter-spacing: -0.02em; line-height: 1; }
.cta { width: 100%; border: 1px solid var(--brand); border-radius: 10px; background: var(--card); color: var(--brand); font-weight: 700;
  padding: 9px 12px; display: flex; align-items: center; justify-content: center; gap: 6px; }
.cta:hover { background: var(--brand-tint); }
.sgroup { display: flex; flex-direction: column; gap: 1px; }
.slabel { font-size: var(--t13); color: var(--muted); padding: 10px 10px 4px; border-top: 1px solid var(--line); }
.slabel.first { border-top: 0; padding-top: 0; }
.snav { position: relative; display: flex; align-items: baseline; gap: 8px; width: 100%; border: 0; background: none; text-align: left;
  padding: 7px 10px 7px 13px; border-radius: 10px; color: var(--ink); }
.snav small { font-size: var(--t13); color: var(--muted); }
.snav b { margin-left: auto; font-size: var(--t13); font-weight: 400; color: var(--muted); font-variant-numeric: tabular-nums; }
.snav.zero { color: var(--muted); }
.snav:hover { background: var(--bg); }
.snav[aria-current="page"], .snav[aria-pressed="true"] { background: var(--brand-tint); font-weight: 700; }
.snav[aria-current="page"]::before, .snav[aria-pressed="true"]::before { content: ""; position: absolute; left: 0; top: 5px; bottom: 5px;
  width: 3px; border-radius: 2px; background: var(--brand); }
.snav[aria-current="page"] b, .snav[aria-pressed="true"] b { color: var(--ink); font-weight: 700; }
.snav b.alert { color: var(--high); font-weight: 700; }
.sfoot { flex: none; display: grid; gap: 6px; padding-top: 10px; border-top: 1px solid var(--line); }
.sscroll { flex: 1; min-height: 0; overflow-y: auto; display: flex; flex-direction: column; gap: 12px; }   /* 메뉴만 스크롤. 아래 블록은 늘 보인다 */
.series { margin: 0; padding: 0 10px; font-size: var(--t13); color: var(--muted); }
.series b { color: var(--ink); }
.disc { margin: 0; padding: 0 10px; font-size: var(--t13); color: var(--muted); }
.apptools { display: grid; gap: 6px; padding: 0 4px; }
.apptools .msg:empty { display: none; }
.side .mclose { display: none; }

.mainwrap { min-width: 0; display: flex; flex-direction: column; }
.top { position: sticky; top: env(safe-area-inset-top, 0px); z-index: 30; background: var(--bg); border-bottom: 1px solid var(--line); }
.wrap { width: 100%; max-width: 1320px; margin: 0 auto; padding-left: 32px; padding-right: max(32px, env(safe-area-inset-right, 0px)); }
.topin { display: flex; align-items: center; gap: 10px; padding-block: 10px; }
#mmenu { display: none; }
.search { flex: 1 1 auto; max-width: 640px; margin-right: auto; min-width: 0; position: relative; }
.search .ic { position: absolute; left: 12px; top: 50%; transform: translateY(-50%); color: var(--muted); pointer-events: none; }
.search input { width: 100%; border: 1px solid var(--edge); background: var(--card); border-radius: 10px; padding: 9px 40px 9px 38px; outline: none; }
.search input:focus { border-color: var(--brand); }
.search kbd { position: absolute; right: 10px; top: 50%; transform: translateY(-50%); font: 400 var(--t13)/1 var(--fmono); color: var(--muted);
  border: 1px solid var(--line); border-radius: 5px; padding: 3px 6px; pointer-events: none; }
.search input:focus + kbd { display: none; }
.iconbtn { flex: none; width: 38px; height: 38px; display: grid; place-items: center; border: 1px solid var(--line); background: var(--card);
  border-radius: 10px; color: var(--ink); padding: 0; }
.iconbtn:hover { border-color: var(--muted); }
.iconbtn.on { border-color: var(--brand); color: var(--brand); }
.iconbtn.on .ic { fill: currentColor; }
#theme-slot { padding: 0 4px; }
#theme-slot:empty { display: none; }
.tag { display: inline-flex; align-items: center; gap: 4px; font-size: var(--t13); border-radius: 999px; padding: 2px 9px; white-space: nowrap;
  overflow-wrap: normal; background: var(--low-tint); color: var(--muted); border: 0; }
.tag.info { background: var(--accent-tint); color: var(--accent); }
.tag.high { background: var(--high-tint); color: var(--high); font-weight: 700; }
.tag.medium { background: var(--mid-tint); color: var(--mid); font-weight: 700; }
.tag.low { background: var(--low-tint); color: var(--low); font-weight: 700; }
button.tag { min-height: 28px; border: 1px solid var(--line); }
button.tag:hover { color: var(--ink); }
.tag.chip { background: var(--card); border: 1px solid var(--line); color: var(--muted); padding-block: 1px; }   /* 상태 칩은 중립 (초록은 행동 · 선택에만) */
main { padding-block: 22px 72px; }

/* ① 먼저 볼 것 */
.hero { background: var(--card); border: 1px solid var(--line); border-radius: 16px; padding: 24px; margin-bottom: 24px;
  display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 8px 24px; align-items: center; }
.hero-top { grid-column: 1 / -1; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.hero-nav { margin-top: 6px; display: flex; align-items: center; gap: 8px; color: var(--muted); font-size: var(--t13); }
.hero-nav .iconbtn { width: 30px; height: 30px; border-radius: 50%; }
.dots { display: flex; gap: 5px; }
.dots i { width: 6px; height: 6px; border-radius: 50%; background: var(--line); }
.dots i.on { width: 16px; border-radius: 999px; background: var(--brand); }
.hero-main { min-width: 0; display: grid; gap: 6px; }
.hero-main h2 { margin: 0; font-size: var(--t24); line-height: 1.3; letter-spacing: -0.02em; }
.hero-main h2 button { border: 0; background: none; padding: 0; text-align: left; font: inherit; color: inherit; letter-spacing: inherit;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.hero-main h2 button:hover { color: var(--brand-strong); }
.hero-why { margin: 0; color: var(--muted); display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.hero-meta { font-size: var(--t13); color: var(--muted); }
.hero-list { list-style: none; margin: 4px 0 0; padding: 8px 0 0; border-top: 1px solid var(--line); display: grid; grid-template-columns: minmax(0, 1fr); gap: 2px; }
#hero-more .ic { width: 13px; height: 13px; transition: transform .15s; }
#hero-more[aria-expanded="true"] .ic { transform: rotate(180deg); }
.fold .ic { width: 13px; height: 13px; transition: transform .15s; }
.fold[aria-expanded="true"] .ic { transform: rotate(180deg); }
.card .hero-list { margin: 0; }
.hero-list button { border: 0; background: none; padding: 3px 0; width: 100%; text-align: left; font: inherit; font-size: var(--t13); color: var(--ink);
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.hero-list button:hover { color: var(--brand-strong); text-decoration: underline; }
.btn { border: 1px solid var(--line); background: var(--card); color: var(--ink); border-radius: 10px; min-height: 40px; padding: 0 14px; font-weight: 700;
  display: inline-flex; align-items: center; justify-content: center; gap: 6px; text-decoration: none; white-space: nowrap; }
.btn:hover { border-color: var(--muted); }
.btn:disabled { opacity: .45; cursor: default; }
.btn.fill { background: var(--brand); border-color: var(--brand); color: var(--on-brand); font-weight: 700; }
.btn.fill:hover { background: var(--brand-strong); border-color: var(--brand-strong); }
.btn.big { font-size: var(--t17); height: 48px; padding: 0 20px; }
.btn.on { border-color: var(--brand); color: var(--brand); background: var(--brand-tint); font-weight: 700; }
.btn.on .ic { fill: currentColor; }
.btn.small { font-size: var(--t13); min-height: 36px; padding: 0 10px; }

/* ② 제목 ③ 숫자 줄 ④ 거르기 */
.bar { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
.bar .grow { flex: 1; }
.bar .btn { align-self: center; }
h1 { margin: 0; font-size: var(--t24); letter-spacing: -0.02em; line-height: 1.3; }
.cnt { color: var(--muted); }
.nums, .numrow { display: flex; align-items: center; gap: 6px 24px; flex-wrap: wrap; }
.nums { padding-block: 12px; }
.numb { border: 0; background: none; padding: 0 0 2px; border-bottom: 2px solid transparent; display: inline-flex; align-items: baseline; gap: 7px; color: var(--muted); font-size: var(--t13); }
.numb b { font-size: var(--t19); color: var(--ink); font-variant-numeric: tabular-nums; }
.numb:hover b { color: var(--brand); }
.numb.cur { border-bottom-color: var(--brand); }
.numb.hot b { color: var(--high); }
.fresh { margin-left: auto; display: inline-flex; align-items: center; gap: 8px; font-size: var(--t13); color: var(--muted); }
.fresh .iconbtn { width: 30px; height: 30px; }
.tools { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; padding-block: 12px; margin-bottom: 16px; border-block: 1px solid var(--line); }
.tools select, .field select, .field input, .field textarea { border: 1px solid var(--edge); background: var(--card); border-radius: 10px; padding: 7px 10px; }
.tools select { height: 40px; }
.tools label { display: inline-flex; align-items: center; gap: 6px; font-size: var(--t13); color: var(--muted); }
.seg { display: inline-flex; height: 40px; border: 1px solid var(--edge); border-radius: 10px; overflow: hidden; background: var(--card); }
.seg button { border: 0; background: none; padding: 0 12px; display: inline-flex; gap: 5px; align-items: baseline; border-left: 1px solid var(--line); }
.seg button:first-child { border-left: 0; }
.seg button i { font-style: normal; font-size: var(--t13); color: var(--muted); font-variant-numeric: tabular-nums; }
.seg button[aria-pressed="true"] { background: var(--brand-tint); font-weight: 700; }
.seg.theme { flex: none; }
.seg.theme button { width: 40px; padding: 0; justify-content: center; align-items: center; color: var(--muted); }
.seg.theme button[aria-pressed="true"] { color: var(--ink); }
.tools .spacer { margin-left: auto; }

/* ⑤ 카드 */
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 280px), 1fr)); gap: 16px; }
.card { background: var(--card); border: 1px solid var(--line); border-radius: 16px; padding: 16px; display: flex; flex-direction: column;
  gap: 8px; min-width: 0; cursor: pointer; }
.card:hover { border-color: var(--muted); }
.card.sel { border-color: var(--brand); }
.chead { display: flex; align-items: center; gap: 9px; min-width: 0; }
.av { flex: none; width: 36px; height: 36px; border-radius: 50%; display: inline-grid; place-items: center; font-size: 11px; font-weight: 700;
  letter-spacing: 0; background: var(--low-tint); color: var(--ink); }
.cag { min-width: 0; flex: 1; font-size: var(--t13); color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cag b { color: var(--ink); margin-right: 6px; }
.star { flex: none; width: 32px; height: 32px; display: grid; place-items: center; border: 0; background: none; border-radius: 8px; color: var(--muted); padding: 0; }
.star:hover { background: var(--bg); color: var(--ink); }
.star.on { color: var(--brand); }
.star.on .ic { fill: currentColor; }
.ct { margin: 0; font-size: var(--t17); line-height: 1.4; letter-spacing: -0.01em; }
.ct button { border: 0; background: none; padding: 0; margin: 0; text-align: left; font: inherit; color: inherit; letter-spacing: inherit;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.cstat { font-size: var(--t13); color: var(--muted); }
.cstat b { color: var(--ink); }
.cstat b.hot { color: var(--high); }
.cfoot { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; margin-top: auto; padding-top: 4px; }
.cfoot .ago { margin-left: auto; font-size: var(--t13); color: var(--muted); white-space: nowrap; }
.empty { grid-column: 1 / -1; border: 1px dashed var(--line); border-radius: 16px; padding: 28px 20px; text-align: center; color: var(--muted);
  display: flex; align-items: center; justify-content: center; gap: 12px; flex-wrap: wrap; }
.more { grid-column: 1 / -1; justify-self: center; }
.lowrow { grid-column: 1 / -1; display: flex; align-items: center; gap: 10px; width: 100%; border: 1px solid var(--line); background: var(--card);
  border-radius: 16px; padding: 12px 16px; text-align: left; color: var(--ink); }
.lowrow:hover { border-color: var(--muted); }
.lowrow small { font-size: var(--t13); color: var(--muted); }
.lowrow .grow { flex: 1; }
.lowrow .ic { width: 16px; height: 16px; color: var(--muted); transition: transform .15s; }
.lowrow[aria-expanded="true"] .ic { transform: rotate(180deg); }

/* 표 · 패널 (브리핑, 규칙, 수집 상태, 사용법) */
.panel { background: var(--card); border: 1px solid var(--line); border-radius: 16px; padding: 18px 20px; display: grid; gap: 10px; min-width: 0; }
.panel h2 { margin: 0; font-size: var(--t17); display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.panel p { margin: 0; }
.stack { display: grid; gap: 16px; margin-top: 16px; }
.cols { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 320px), 1fr)); gap: 16px; }
.tablewrap { overflow-x: auto; border: 1px solid var(--line); border-radius: 10px; }
table { border-collapse: collapse; width: 100%; }
th, td { text-align: left; padding: 8px 12px; border-bottom: 1px solid var(--line); vertical-align: top; }
th { color: var(--muted); font-size: var(--t13); font-weight: 400; white-space: nowrap; background: var(--bg); }
tr:last-child td { border-bottom: 0; }
td.num { text-align: right; font-variant-numeric: tabular-nums; }
td.host { font-family: var(--fmono); font-size: var(--t13); }
.st.failed { color: var(--high); font-weight: 700; } .st.unchanged { color: var(--muted); }
code { font-family: var(--fmono); font-size: var(--t13); background: var(--low-tint); border-radius: 5px; padding: 1px 5px; }
.acts { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
.paper { background: var(--card); border: 1px solid var(--line); border-radius: 16px; padding: 24px 28px; display: grid; gap: 16px; }
.paper h2 { margin: 0; font-size: var(--t19); }
.paper h3 { margin: 0; font-size: var(--t15); display: flex; gap: 8px; align-items: baseline; border-bottom: 1px solid var(--line); padding-bottom: 6px; }
.paper ol { margin: 0; padding-left: 22px; display: grid; gap: 4px; }
.bitem { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 2px 12px; padding-block: 8px; border-bottom: 1px solid var(--line); }
.bitem:last-child { border-bottom: 0; }
.bitem .t { font-weight: 700; border: 0; background: none; padding: 0; text-align: left; }
.bitem .m, .bitem .s { grid-column: 1; font-size: var(--t13); color: var(--muted); }
.bitem .s { color: var(--ink); white-space: pre-line; }
.bitem .x { grid-row: 1; grid-column: 2; }
.steps { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 220px), 1fr)); gap: 12px; }
.steps div { border: 1px solid var(--line); border-radius: 10px; padding: 12px 14px; display: grid; gap: 4px; }
.steps span { font-size: var(--t13); color: var(--muted); }
.kv { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 6px 14px; margin: 0; }
.kv dt { color: var(--muted); font-size: var(--t13); padding-top: 2px; }
.kv dd { margin: 0; min-width: 0; }
.kv dd.bad { color: var(--high); font-weight: 700; }
.panel h2 .grow { flex: 1; }
footer { margin-top: 32px; color: var(--muted); font-size: var(--t13); }

/* ⑥ 상세 서랍 · 소식 추가 */
.scrim { position: fixed; inset: 0; background: var(--scrim); opacity: 0; pointer-events: none; transition: opacity .16s; z-index: 50; }
.scrim.on { opacity: 1; pointer-events: auto; }
#sheet, #addbox { position: fixed; top: 0; right: 0; bottom: 0; width: min(640px, 100vw); background: var(--card); z-index: 51; display: flex;
  flex-direction: column; transform: translateX(101%); visibility: hidden; transition: transform .2s ease, visibility 0s linear .2s;
  border-left: 1px solid var(--line); }
#sheet.on, #addbox.on { transform: none; visibility: visible; transition: transform .2s ease; }
@media (prefers-reduced-motion: reduce) { #sheet, #addbox, #sheet.on, #addbox.on, .scrim { transition: none; } }
.sh { display: flex; gap: 10px; align-items: flex-start; border-bottom: 1px solid var(--line);
  padding: calc(16px + env(safe-area-inset-top, 0px)) max(20px, env(safe-area-inset-right, 0px)) 14px 20px; }
.sh > div { flex: 1; min-width: 0; display: grid; gap: 8px; }
.sh .iconbtn { width: 36px; height: 36px; }
.smeta { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.sh h2 { margin: 0; font-size: var(--t19); line-height: 1.4; letter-spacing: -0.01em; }
.sb { flex: 1; overflow-y: auto; padding: 16px max(20px, env(safe-area-inset-right, 0px)) 20px 20px; display: grid; gap: 20px; align-content: start; }
.sf { border-top: 1px solid var(--line); display: flex; gap: 8px; align-items: center; flex-wrap: wrap;
  padding: 10px max(20px, env(safe-area-inset-right, 0px)) calc(10px + env(safe-area-inset-bottom, 0px)) 20px; }
.sf .grow { flex: 1; }
.sf .brk { display: none; }
.blk { display: grid; gap: 8px; min-width: 0; }
.blk h3 { margin: 0; font-size: var(--t13); color: var(--muted); font-weight: 400; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.blk h3 .grow { flex: 1; }
.blk textarea, .blk input[type="text"], .blk input[type="url"], .blk input[type="date"], .blk select { width: 100%; border: 1px solid var(--edge);
  background: var(--card); border-radius: 10px; padding: 8px 10px; }
.blk textarea { resize: vertical; min-height: 78px; line-height: 1.5; }
.excerpt { font-size: var(--t13); color: var(--muted); }
.excerpt summary { cursor: pointer; }
.excerpt p { margin: 6px 0 0; white-space: pre-line; }
.dates { display: grid; gap: 6px; }
.drow { display: grid; grid-template-columns: 76px 150px minmax(0, 1fr); gap: 8px; align-items: center; }
.drow > span:first-child { font-size: var(--t13); color: var(--muted); }
.drow .wide { grid-column: 2 / -1; }
.drow .dd { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: var(--t13); color: var(--muted); }
.drow .dd b { font-size: var(--t15); color: var(--ink); }
.drow .dd b.hot { color: var(--high); }
.drow .dd a { white-space: nowrap; }
.todo { display: grid; grid-template-columns: auto 52px minmax(0, 1fr); gap: 8px; align-items: baseline; padding: 5px 0; }
.todo input { width: 16px; height: 16px; accent-color: var(--brand); margin: 0; align-self: center; }
.todo .dept { font-size: var(--t13); color: var(--muted); }
.todo input:checked ~ span:last-child { color: var(--muted); text-decoration: line-through; }
.chg { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 6px; }
.chg > span { font-size: var(--t13); color: var(--muted); }
.why { display: grid; border: 1px solid var(--line); border-radius: 10px; overflow: hidden; }
.why > div { display: flex; align-items: baseline; gap: 10px; padding: 8px 12px; border-top: 1px solid var(--line); }
.why > div:first-child { border-top: 0; }
.why > div > span:first-child { flex: 1; min-width: 0; }
.why small { color: var(--muted); margin-left: 6px; font-size: var(--t13); }
.why b { font-variant-numeric: tabular-nums; white-space: nowrap; }
.why .off, .why .off b { color: var(--muted); font-weight: 400; }
.why .sum { background: var(--bg); align-items: center; }
.states { display: flex; flex-wrap: wrap; gap: 6px; }
.stb { border: 1px solid var(--line); background: var(--card); border-radius: 999px; padding: 6px 13px; }
.stb[aria-pressed="true"] { background: var(--brand-tint); border-color: var(--brand); font-weight: 700; }
.stb.s-action[aria-pressed="true"] { background: var(--high-tint); border-color: var(--high); color: var(--high); }
.stb:disabled { opacity: .5; cursor: default; }
.who { font-size: var(--t13); color: var(--muted); }
.field { display: grid; gap: 4px; }
.field > span { font-size: var(--t13); color: var(--muted); }
.field input, .field textarea, .field select { width: 100%; }
.field textarea { resize: vertical; line-height: 1.5; }
.preview { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; min-height: 26px; }
.err { color: var(--high); font-size: var(--t13); min-height: 20px; display: flex; gap: 8px; align-items: center; }
.toast { position: fixed; left: 50%; bottom: calc(24px + env(safe-area-inset-bottom, 0px)); transform: translate(-50%, 12px); z-index: 90;
  width: max-content; max-width: calc(100vw - 32px); background: var(--toast); color: var(--on-toast); border-radius: 10px; padding: 10px 16px;
  font-size: var(--t13); opacity: 0; pointer-events: none; transition: opacity .2s, transform .2s; }
.toast.on { opacity: 1; transform: translate(-50%, 0); }

/* 1024px 이하: 사이드바는 메뉴로 접힘. 768px 이하: 카드 1열 */
@media (max-width: 1024px) {
  .app { grid-template-columns: minmax(0, 1fr); }
  .side { display: none; }
  #mmenu { display: grid; }
  body.menuopen { overflow: hidden; }
  body.menuopen .side { display: flex; position: fixed; inset: 0 auto 0 0; z-index: 85; width: min(300px, 100vw); height: 100%; align-self: stretch;   /* 화면 높이에 맞춘다: 안 그러면 내용 높이만큼 길어져 아래 메뉴에 닿을 수 없다 */
    padding-top: calc(16px + env(safe-area-inset-top, 0px)); padding-bottom: calc(14px + env(safe-area-inset-bottom, 0px)); }
  body.menuopen .side .mclose { display: grid; margin-left: auto; }
  body.menuopen .scrim { opacity: 1; pointer-events: auto; z-index: 80; }
  .wrap { padding-left: max(20px, env(safe-area-inset-left, 0px)); padding-right: max(20px, env(safe-area-inset-right, 0px)); }
}
@media (max-width: 768px) {
  .sf .btn { padding-inline: 8px; flex: 1; }
  .sf .grow { display: none; }
  .sf .brk { display: block; flex-basis: 100%; height: 0; }   /* 좁은 화면: 첫 줄은 n / N · 이전 · 다음, 둘째 줄은 행동 */
  #sheet .sf #s-go { flex: 1.4; }
  .wrap { padding-left: max(16px, env(safe-area-inset-left, 0px)); padding-right: max(16px, env(safe-area-inset-right, 0px)); }
  .grid { grid-template-columns: minmax(0, 1fr); }
  .hero { grid-template-columns: minmax(0, 1fr); padding: 16px 18px; }
  .hero-main h2 { font-size: var(--t19); } .hero-main h2 button { -webkit-line-clamp: 3; }
  .hero .btn.big { justify-self: stretch; width: 100%; }
  .search kbd, #store-chip { display: none; }
  .topin { flex-wrap: wrap; } #demo-chip { order: 5; flex-basis: 100%; justify-content: center; }   /* 합성 데이터 표시는 아랫줄로 (검색창을 밀어내지 않게) */
  .fresh { margin-left: 0; width: 100%; }
  .tools .spacer { display: none; }
  .seg { width: 100%; } .seg button { flex: 1; justify-content: center; padding-inline: 6px; }
  #sheet, #addbox { width: 100vw; top: auto; height: 92vh; border-left: 0; border-top: 1px solid var(--line); border-radius: 16px 16px 0 0; transform: translateY(101%); }
  #sheet.on, #addbox.on { transform: none; }
  .sh { padding-top: 14px; }
  .drow { grid-template-columns: 64px minmax(0, 1fr); }
  .drow .dd { grid-column: 1 / -1; }
  .paper { padding: 18px 16px; }
}
@media print {
  .side, .top, .scrim, #sheet, #addbox, .toast, .acts, .bitem .x, footer, #v-brief > .bar { display: none !important; }
  .app { display: block; } main { padding: 0; } .wrap { padding: 0; max-width: none; }
  body, .paper { background: #fff; color: #000; } .paper { border: 0; padding: 0; }
}
</style>
"""

MARK_SVG = """<svg class="mark" viewBox="0 0 30 30" aria-hidden="true">
      <rect class="tile" width="30" height="30" rx="8"/>
      <circle class="ring" cx="15" cy="15" r="9.5"/><circle class="ring" cx="15" cy="15" r="5"/>
      <line class="arm" x1="15" y1="15" x2="21.5" y2="8.5"/>
      <circle class="blip" cx="15" cy="15" r="1.8"/>
    </svg>"""

PAGE_BODY = """<div class="app">
<aside class="side" id="side" aria-label="메뉴">
  <div class="brand">
    """ + MARK_SVG + """
    <span class="wm">RegRadar</span>
    <button type="button" class="iconbtn mclose" id="mclose" aria-label="메뉴 닫기" data-icon="close"></button>
  </div>
  <button type="button" class="cta" id="add-open" data-icon="plus">소식 추가</button>
  <div class="sscroll">
  <div class="sgroup"><div class="slabel first">동향</div><nav id="nav-views" aria-label="동향"></nav></div>
  <div class="sgroup"><div class="slabel">기관</div><div id="nav-agency"></div></div>
  <div class="sgroup"><div class="slabel">주제</div><div id="nav-subject"></div></div>
  <div class="sgroup"><div class="slabel">내 것</div><div id="nav-mine"></div></div>
  <div class="sgroup"><div class="slabel">운영</div><div id="nav-ops"></div></div>
  </div>
  <div class="sfoot">
    <p class="series" id="series" hidden></p>
    <div id="nav-help"></div>
    <div id="theme-slot"></div>
    <div class="apptools" id="apptools" hidden>
      <button type="button" class="btn small" id="install-app" hidden>앱으로 설치</button>
      <span class="who msg" id="app-msg" role="status"></span>
    </div>
    <p class="disc">개인 프로젝트 · 셀트리온과 무관</p>
  </div>
</aside>
<div class="mainwrap">
  <div class="top"><div class="wrap"><div class="topin">
    <button type="button" class="iconbtn" id="mmenu" aria-label="메뉴 열기" data-icon="menu"></button>
    <div class="search" role="search" data-icon="search">
      <input type="search" id="f-q" placeholder="제목 · 성분 · 기관 · 유형 · 주제 검색" aria-label="제목 · 성분 · 기관 · 유형 · 주제 검색" autocomplete="off"><kbd>/</kbd>
    </div>
    <span class="tag chip" id="demo-chip" hidden>합성 데이터 · 실제 소식 아님</span>
    <span class="tag chip" id="store-chip"></span>
    <span id="theme-top"><div class="seg theme" id="theme" role="group" aria-label="화면 테마">
      <button type="button" data-theme-set="light" aria-label="라이트" title="라이트" data-icon="sun"></button>
      <button type="button" data-theme-set="dark" aria-label="다크" title="다크" data-icon="moon"></button>
      <button type="button" data-theme-set="system" aria-label="시스템" title="시스템" data-icon="monitor"></button>
    </div></span>
  </div></div></div>
  <main><div class="wrap">

    <section id="v-list">
      <section class="hero" id="hero" hidden aria-label="먼저 볼 것">
        <div class="hero-top"><span class="tag" id="hero-badge"></span><span class="tag info" id="hero-new" hidden>NEW</span>
          <button type="button" class="tag" id="hero-more" aria-expanded="false" aria-controls="hero-list" hidden></button>
          </div>
        <div class="hero-main"><h2><button type="button" id="hero-open"></button></h2><p class="hero-why" id="hero-why"></p>
          <span class="hero-meta" id="hero-meta"></span><ul class="hero-list" id="hero-list" hidden></ul>
          <div class="hero-nav" id="hero-nav"><button type="button" class="iconbtn" id="hero-prev" aria-label="이전" data-icon="left"></button>
            <span class="dots" id="hero-dots" aria-hidden="true"></span><span class="tn" id="hero-pos"></span>
            <button type="button" class="iconbtn" id="hero-next" aria-label="다음" data-icon="right"></button></div></div>
        <a class="btn fill big" id="hero-go" target="_blank" rel="noopener" data-icon-after="external">원문 열기</a>
      </section>
      <div class="bar"><h1 id="list-title"></h1><span class="cnt tn" id="count"></span><span class="grow"></span>
        <button type="button" class="btn small" id="x-tsv" data-icon="table">Excel용 복사</button>
        <button type="button" class="btn small" id="x-csv" hidden data-icon="download">CSV</button></div>
      <div class="nums"><div class="numrow" id="nums"></div>
        <span class="fresh"><button type="button" class="tag high" id="stale" hidden title="정기 수집이 예정대로 돌지 않음 · 수집 상태 보기"></button><span id="fresh"></span>
          <button type="button" class="iconbtn" id="collect-now" hidden aria-label="지금 수집" title="지금 수집" data-icon="refresh"></button></span></div>
      <div class="tools">
        <select id="f-agency" aria-label="기관"></select>
        <select id="f-region" aria-label="국가"></select>
        <select id="f-topic" aria-label="문서 유형"></select>
        <label for="f-status" id="f-status-label" hidden>검토 <select id="f-status"></select></label>
        <div class="seg" id="seg" role="group" aria-label="영향도"></div>
        <button type="button" class="tag" id="f-clear" hidden>거르기 해제</button>
        <span class="spacer"></span>
        <select id="f-sort" aria-label="정렬"><option value="score">영향도</option><option value="due">시행일 · 마감일</option><option value="date">등록일</option></select>
      </div>
      <div class="grid" id="list"></div>
    </section>

    <section id="v-brief" hidden>
      <div class="bar"><h1>주간 브리핑</h1><span class="cnt tn" id="brief-count"></span></div>
      <div class="stack">
        <div class="acts">
          <button type="button" class="btn fill" id="b-mail" data-icon="mail">메일용 복사</button>
          <button type="button" class="btn" id="b-tsv" data-icon="table">Excel용 복사</button>
          <button type="button" class="btn" id="b-csv" hidden data-icon="download">CSV</button>
          <button type="button" class="btn" id="b-ics" hidden data-icon="calendar">일정 .ics</button>
          <button type="button" class="btn" id="b-print" hidden data-icon="download">인쇄</button>
        </div>
        <div class="paper" id="brief-paper"></div>
      </div>
    </section>

    <section id="v-rules" hidden>
      <div class="bar"><h1>알림 규칙</h1><span class="tag">config/watchlist.toml 에서 수정</span></div>
      <div class="stack" id="rules-body"></div>
    </section>

    <section id="v-feeds" hidden>
      <div class="bar"><h1>수집 상태</h1><span class="cnt tn" id="feeds-sub"></span></div>
      <div class="stack"><div class="tablewrap"><table>
        <thead><tr><th>기관</th><th>종류</th><th>사이트</th><th>결과</th><th>원본 건수</th><th>제외</th><th>사유</th></tr></thead>
        <tbody id="feeds"></tbody>
      </table></div>
        <div class="panel"><h2>환경 점검<span class="grow"></span><button type="button" class="btn small" id="env-run">점검</button></h2>
          <dl class="kv" id="env"></dl></div>
      </div>
    </section>

    <section id="v-help" hidden aria-label="사용법">
      <div class="bar"><h1>사용법</h1></div>
      <div class="stack">
        <div class="panel"><h2>흐름</h2>
          <div class="steps">
            <div><b>1. 모은다</b><span>규제기관 공개 피드를 정해진 시각에 자동 수집. 주소 · 원문 붙여넣기로 직접 추가 가능.</span></div>
            <div><b>2. 점수를 매긴다</b><span>유형 + 시장 + 우리 성분 + 바이오시밀러 언급. 규칙으로만 계산, AI 는 순위에 관여 안 함.</span></div>
            <div><b>3. 사람이 판단한다</b><span>담당자가 원문 확인 후 검토 상태 · 할 일 · 메모 기록. 기록은 순위를 바꾸지 않음.</span></div>
          </div></div>
        <div class="cols">
          <div class="panel"><h2>업무별</h2><dl class="kv">
            <dt>새 문서 확인</dt><dd>첫 화면 맨 위 카드부터. 숫자 · 칩 · 메뉴를 누르면 거르기.</dd>
            <dt>요약</dt><dd>상세 &gt; 요약. Claude 연결 시 [요약 만들기], 아니면 직접 입력.</dd>
            <dt>일정</dt><dd>상세 &gt; 날짜. 본문에서 찾은 날짜는 "자동", 고치거나 원문을 붙여넣어 찾으면 "입력". 캘린더 링크로 등록.</dd>
            <dt>영향 검토</dt><dd>상세 &gt; 근거 · 할 일. 체크 상태는 팀 공유.</dd>
            <dt>주간 보고</dt><dd>카드의 책갈피로 저장 → 주간 브리핑 [메일용 복사]. 이번 주에 저장한 소식이 자동 포함.</dd>
            <dt>기록 · 공유</dt><dd>목록 [Excel용 복사] 또는 CSV.</dd>
          </dl></div>
          <div class="panel"><h2>단축키 · 기록</h2><dl class="kv">
            <dt><code>/</code></dt><dd>검색</dd>
            <dt><code>Esc</code></dt><dd>상세 · 추가 · 메뉴 닫기</dd>
            <dt>팀 공유</dt><dd>Claude 아티팩트에서 열면 검토 · 요약 · 할 일 · 추가한 소식을 팀 공용으로 기록.</dd>
            <dt>미확인</dt><dd>보통 이상 중 아무도 검토 표시를 하지 않은 소식. 표시하면 목록에서 빠짐.</dd>
            <dt>이 브라우저</dt><dd>파일로 열면 이 브라우저에만 기록. 저장한 소식 · 브리핑은 항상 개인별.</dd>
            <dt>요약</dt><dd>Claude 에는 소식 제목 · 본문만 전달. 성분 목록 · 메모는 보내지 않음.</dd>
            <dt>규칙 변경</dt><dd>쌓인 소식도 지금 규칙으로 다시 계산. 달라진 소식은 영향도 근거에 수집 당시 값 표시.</dd>
            <dt>보관</dt><dd>확인한 지 30일 지난 소식은 보관 메뉴로. 의견 마감 · 시행일이 남았거나 조치 필요 · 미확인 높음이면 그대로. 검색은 보관 포함.</dd>
          </dl></div>
        </div>
      </div>
    </section>

    <footer id="foot"></footer>
  </div></main>
</div>
</div>
<div class="scrim" id="scrim"></div>
<aside id="sheet" role="dialog" aria-modal="true" aria-labelledby="s-title" inert>
  <div class="sh"><div><div class="chead" id="s-head"></div><h2 id="s-title"></h2><div class="smeta" id="s-meta"></div></div>
    <button type="button" class="iconbtn" id="s-star" aria-label="저장" title="저장" data-icon="bookmark"></button>
    <button type="button" class="iconbtn" id="s-x" aria-label="닫기" data-icon="close"></button></div>
  <div class="sb" id="s-body"></div>
  <div class="sf">
    <span class="who tn" id="s-pos"></span>
    <button type="button" class="btn small" id="s-prev" data-icon="left">이전</button>
    <button type="button" class="btn small" id="s-next" data-icon-after="right">다음</button>
    <span class="brk"></span>
    <button type="button" class="btn small" id="s-brief" data-icon="mail">브리핑에 넣기</button>
    <button type="button" class="btn small" id="s-copy" data-icon="copy">링크 복사</button>
    <span class="grow"></span>
    <a class="btn fill" id="s-go" target="_blank" rel="noopener" data-icon-after="external">원문 열기</a>
  </div>
</aside>
<aside id="addbox" role="dialog" aria-modal="true" aria-labelledby="a-title" inert>
  <div class="sh"><div><h2 id="a-title">소식 추가</h2></div>
    <button type="button" class="iconbtn" id="a-x" aria-label="닫기" data-icon="close"></button></div>
  <form class="sb" id="a-form" novalidate>
    <label class="field"><span>주소 · 원문 붙여넣기</span><textarea id="a-paste" rows="3" placeholder="https://…  또는 원문. 주소 여러 줄이면 여러 건"></textarea></label>
    <label class="field"><span>제목</span><input type="text" id="a-name" autocomplete="off"></label>
    <label class="field"><span>기관</span><select id="a-agency"></select></label>
    <div class="blk"><h3>자동 분류</h3><div class="preview" id="a-preview"></div></div>
    <label class="field"><span>요약 <span class="tag" id="a-ko-src" hidden>Claude 요약</span></span><textarea id="a-ko" rows="3" placeholder="요약 3줄"></textarea></label>
    <div class="acts"><button type="button" class="btn small" id="a-sum" hidden>요약 만들기</button></div>
    <div class="err" id="a-err" role="alert"></div>
  </form>
  <div class="sf"><span class="grow"></span>
    <button type="button" class="btn" id="a-cancel">취소</button>
    <button type="button" class="btn fill" id="a-save">추가</button></div>
</aside>
<div class="toast" id="toast" role="status" aria-live="polite"></div>
"""

PAGE_SCRIPT = r"""<script>
(function () {
  'use strict';
  var D = JSON.parse(document.getElementById('radar-data').textContent);

  // ==RULES== 순수 함수. tests/test_site_rules.py 가 이 구역만 꺼내 node 로 돌려 파이썬 분류(radar/classify.py)와 결과를 맞춰 본다.
  function pad(n) { return String(n).padStart(2, '0'); }
  function utc(iso) { var p = iso.split('-'); return Date.UTC(+p[0], p[1] - 1, +p[2]); }
  function isoOf(y, mo, d) {                    // 없는 날짜(2월 30일 등)는 ''
    var t = new Date(Date.UTC(y, mo - 1, d));
    if (t.getUTCFullYear() !== y || t.getUTCMonth() !== mo - 1 || t.getUTCDate() !== d) return '';
    return y + '-' + pad(mo) + '-' + pad(d);
  }
  function dayDiff(a, b) { return Math.round((utc(b) - utc(a)) / 864e5); }      // b - a (일)
  function addDays(iso, n) { var t = new Date(utc(iso) + n * 864e5); return t.getUTCFullYear() + '-' + pad(t.getUTCMonth() + 1) + '-' + pad(t.getUTCDate()); }
  function ddayText(iso, today) { var n = dayDiff(today, iso); return n === 0 ? 'D-day' : n > 0 ? 'D-' + n : 'D+' + (-n); }
  function weekRange(today) { var mon = addDays(today, -((new Date(utc(today)).getUTCDay() + 6) % 7)); return [mon, addDays(mon, 6)]; }
  function makeRules(R) {
    function rx(p, f) { return new RegExp(p, f || 'i'); }
    var MONTHS = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'];
    var topicRx = R.topic_rules.map(function (r) { return [r[0], rx(r[1])]; }), bioRx = rx(R.biosimilar);
    var subjRx = Object.keys(R.subjects).map(function (k) { return [k, R.subjects[k].map(function (p) { return rx(p); })]; });
    var commentRx = rx(R.dates.comment, 'gi'), effRx = rx(R.dates.effective, 'gi'), afterRx = rx(R.dates.effective_after);
    var scopeRx = ((R.scope || {}).exclude_title || []).map(function (p) { return rx(p); }), scopeUrl = (R.scope || {}).exclude_url || [];
    var scopeSec = ((R.scope || {}).exclude_section || []).map(function (p) { return rx(p); });
    function sectionOut(section) { return !!section && scopeSec.some(function (r) { return r.test(section); }); }   // 피드의 분류 칸
    function outOfScope(title, url, section) {  // 의약품이 아닌 공지: 제목의 단어나 주소 조각, 피드의 분류 칸
      return scopeRx.some(function (r) { return r.test(title); }) || scopeUrl.some(function (part) { return (url || '').indexOf(part) >= 0; }) || sectionOut(section);
    }
    function detectTopic(text) {
      for (var k = 0; k < topicRx.length; k++) if (topicRx[k][1].test(text)) return topicRx[k][0];
      return 'other';
    }
    function detectMolecules(text) {
      var low = text.toLowerCase();
      return R.molecules.filter(function (m) {
        return [m].concat(R.aliases[m] || []).some(function (n) { return low.indexOf(n.toLowerCase()) >= 0; });
      });
    }
    function detectSubjects(text) {
      return subjRx.filter(function (s) { return s[1].some(function (r) { return r.test(text); }); }).map(function (s) { return s[0]; });
    }
    function lastAt(re, s) { re.lastIndex = 0; var m, at = -1; while ((m = re.exec(s))) { at = m.index; if (!m[0]) re.lastIndex++; } return at; }
    function extractDates(text) {               // [의견 마감일(가장 늦은 날), 시행일(가장 이른 날)]
      var re = rx(R.dates.date, 'gi'), m, c = [], e = [];
      while ((m = re.exec(text))) {
        var iso = m[1] ? isoOf(+m[1], +m[2], +m[3]) : m[4] ? isoOf(+m[6], MONTHS.indexOf(m[4].toLowerCase()) + 1, +m[5])
          : isoOf(+m[9], MONTHS.indexOf(m[8].toLowerCase()) + 1, +m[7]);
        if (!iso) continue;
        var before = text.slice(Math.max(0, m.index - R.dates.window), m.index), end = m.index + m[0].length;
        if (afterRx.test(text.slice(end, end + 12))) { e.push(iso); continue; }   // "…부터 시행" 이 앞줄의 "의견" 보다 확실하다
        before = before.slice(before.lastIndexOf('\n') + 1);                       // 같은 줄 안에서만 본다
        var ci = lastAt(commentRx, before), ei = lastAt(effRx, before);
        if (ci >= 0 && ci >= ei) c.push(iso);
        else if (ei >= 0) e.push(iso);
      }
      return [c.length ? c.sort()[c.length - 1] : '', e.length ? e.sort()[0] : ''];
    }
    function keepBody(title, body, limit) {     // "소식 추가" 가 남길 본문: 앞 limit 자(낱말 경계) + 잘린 뒤쪽에서만 찾은 날짜 한 줄. 남긴 글로 다시 계산해도 붙여넣은 글 전체와 같은 날짜가 나온다
      var all = extractDates(title + ' ' + body), head = clipText(body, limit);
      for (;;) {
        var got = extractDates(title + ' ' + head);
        var tail = [all[0] && all[0] !== got[0] ? '의견 마감 ' + all[0] : '', all[1] && all[1] !== got[1] ? '시행 ' + all[1] : ''].filter(Boolean).join(' · ');
        var out = tail ? (head ? head + '\n' : '') + tail : head, chk = extractDates(title + ' ' + out);
        if (!head || (chk[0] === all[0] && chk[1] === all[1])) return out;
        head = head.slice(0, Math.max(0, head.lastIndexOf('\n')));   // 잘린 자리의 날짜가 다르게 읽히면 그 줄을 뺀다
      }
    }
    function classify(title, summary, region, url, section, defaultTopic) { // radar.classify.classify 와 같은 순서
      var text = title + ' ' + (summary || ''), topic = detectTopic(title);
      if (topic === 'other') topic = defaultTopic || detectTopic(text);   // 제목에 유형 단어가 없으면 피드 · 문서 종류가 먼저, 본문은 그다음
      else if (topic === 'guidance_final' && defaultTopic === 'guidance_draft') topic = 'guidance_draft';   // 초안만 싣는 피드: 최종으로 읽혀도 초안
      var mols = detectMolecules(title), bio = bioRx.test(text);
      var out = !mols.length && !bio && outOfScope(title, url, section);
      if (out) topic = 'other';                    // 범위 밖은 기타로. 성분·바이오시밀러 언급이 있으면 그대로
      var t = R.topics[topic] || R.topics.other;
      var rw = R.regions[region] != null ? R.regions[region] : 1;
      var score = t[0] + rw + (mols.length ? R.bonus.molecule : 0) + (bio ? R.bonus.biosimilar : 0), d = extractDates(text);
      return { topic: topic, molecules: mols, biosimilar: bio, score: score, owner: t[1], action: t[2],
        priority: score >= R.thresholds.high ? 'high' : score >= R.thresholds.medium ? 'medium' : 'low',
        subjects: out ? [] : detectSubjects(text), comment_due: d[0], effective: d[1] };   // 범위 밖은 주제 묶음에 넣지 않는다
    }
    function agencyFromUrl(url) {               // 주소의 사이트로 기관 판정. 모르면 ''
      var host = '', hit = '';
      try { host = new URL(url).hostname.toLowerCase(); } catch (e) { return ''; }
      Object.keys(R.agencies).forEach(function (a) {
        R.agencies[a].slice(2).forEach(function (h) { if (!hit && (host === h || host.endsWith('.' + h))) hit = a; });
      });
      return hit;
    }
    function agencyFromText(text) {             // 글에서 가장 먼저 나오는 기관. 정식 이름([agency_names]) · 표시 이름은 대소문자 무시, 코드(3자 이상)는 대문자 낱말로만. 없으면 ''
      var low = text.toLowerCase(), hit = '', at = -1;
      Object.keys(R.agencies).forEach(function (a) {
        var names = ((R.agency_names || {})[a] || []).concat(R.agencies[a][1] === a ? [] : [R.agencies[a][1]]), pos = -1;
        names.forEach(function (n) { var k = low.indexOf(String(n).toLowerCase()); if (k >= 0 && (pos < 0 || k < pos)) pos = k; });
        var m = a.length >= 3 && /^[A-Z]+$/.test(a) ? new RegExp('(^|[^A-Za-z])' + a + '(?![A-Za-z])').exec(text) : null;
        if (m && (pos < 0 || m.index + m[1].length < pos)) pos = m.index + m[1].length;
        if (pos >= 0 && (at < 0 || pos < at)) { at = pos; hit = a; }
      });
      return hit;
    }
    return { detectTopic: detectTopic, detectMolecules: detectMolecules, detectSubjects: detectSubjects, extractDates: extractDates, keepBody: keepBody,
      classify: classify, agencyFromUrl: agencyFromUrl, agencyFromText: agencyFromText, outOfScope: outOfScope, sectionOut: sectionOut };
  }
  function nextDue(cd, ed, today) {             // 아직 안 지난 날짜 중 가장 가까운 것. 없으면 null
    var out = null;
    [['comment', cd], ['effective', ed]].forEach(function (p) {
      if (!p[1]) return;
      var left = dayDiff(today, p[1]);
      if (left >= 0 && (!out || left < out.left)) out = { kind: p[0], date: p[1], left: left };
    });
    return out;
  }
  function archived(i, today, days, status, tracked) {   // 보관: 새 소식이 아니고, 확인한 지 days 일이 지났고, 다가오는 일정이 없고, "조치 필요" 가 아닌 소식. days 0 = 보관 안 함
    if (tracked && i.priority === 'high' && status === 'new') return false;   // 검토 기록을 쓰는 화면에서 아무도 확인하지 않은 높음은 남긴다
    return !i.fresh && !i.due && status !== 'action' && days > 0 && dayDiff(i.found, today) > days;
  }
  function staleText(builtAt, nowMs, hours) {   // 마지막 수집("YYYY-MM-DD HH:MM UTC")이 기준 시간보다 오래됐으면 "수집 지연 n시간" (48시간부터 n일), 아니면 ''
    var m = /^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2})/.exec(builtAt || '');
    if (!m || !(hours > 0)) return '';
    var h = Math.floor((nowMs - Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5])) / 3600e3);
    return h <= hours ? '' : '수집 지연 ' + (h >= 48 ? Math.floor(h / 24) + '일' : h + '시간');
  }
  function clipText(text, limit) {              // radar.feedparse.clip_text 와 같다: limit 자를 넘으면 마지막 낱말 경계에서 자르고 "…" 를 붙인다
    if (text.length <= limit) return text;
    var cut = text.slice(0, limit - 1), at = cut.lastIndexOf(' ');
    if (text.charAt(limit - 1) !== ' ' && at >= Math.floor(limit / 2)) cut = cut.slice(0, at);
    return cut.replace(/[ ,;:]+$/, '') + '…';
  }
  function datesPatch(found, dates) {           // 붙여넣은 본문에서 찾은 날짜([의견 마감, 시행])만 덮어쓴다. 못 찾은 쪽은 그대로
    var out = Object.assign({}, dates || {});
    if (found[0]) out.comment_due = found[0];
    if (found[1]) out.effective = found[1];
    return out;
  }
  function isSoon(due, cfg) { return !!due && due.left <= (due.kind === 'comment' ? cfg.comment_soon_days : cfg.effective_soon_days); }
  function heroKey(i) {                         // 같은 사건 = 같은 기관 · 유형 · 성분 · 발행일 · 날짜. 성분이 없으면 묶지 않는다
    if (!i.molecules || !i.molecules.length) return '';
    return [i.agency, i.topic, i.molecules.slice().sort().join('+'), String(i.published || '').slice(0, 10), i.cd || '', i.ed || ''].join('|');
  }
  function tailTitles(lead, others) {           // 묶인 제목에서 대표 제목과 똑같은 앞부분을 뺀다 (단어 경계까지만. 겹침이 16자보다 짧으면 그대로)
    var n = lead.length;
    others.forEach(function (t) { var k = 0; while (k < n && k < t.length && t[k] === lead[k]) k++; n = k; });
    var cut = lead.slice(0, n).lastIndexOf(' ') + 1;
    return others.map(function (t) { return cut >= 16 && t.length > n ? t.slice(cut) : t; });
  }
  function pickHero(items, today, cfg, isOpen) { // 먼저 볼 것 3장: ① 높음 · 임박(남은 날 적은 순) ② 높음(점수순) ③ 보통 · 임박. 같은 사건은 한 장(more)
    var rows = [];
    items.forEach(function (i) {
      if (!isOpen(i)) return;
      var d = nextDue(i.cd, i.ed, today), s = isSoon(d, cfg);
      var tier = i.priority === 'high' ? (s ? 0 : 1) : (i.priority === 'medium' && s ? 2 : 9);
      if (tier < 9) rows.push({ item: i, due: s ? d : null, tier: tier });
    });
    rows.sort(function (a, b) {
      return (a.tier - b.tier) || ((a.due ? a.due.left : 0) - (b.due ? b.due.left : 0)) || (b.item.score - a.item.score) ||
        (a.item.found < b.item.found ? 1 : a.item.found > b.item.found ? -1 : 0);
    });
    var out = [], lead = {};
    rows.forEach(function (r) {
      var k = heroKey(r.item);
      if (k && lead[k]) { lead[k].more.push(r.item); return; }
      r.more = []; if (k) lead[k] = r;
      out.push(r);
    });
    return out.slice(0, 3);
  }
  function foldSame(rows) {                     // 목록에서 같은 사건(heroKey)을 한 장으로: [{ item, more }]. 순서는 먼저 나온 소식 기준, 성분 없는 소식은 묶지 않는다
    var out = [], lead = {};
    rows.forEach(function (i) {
      var k = heroKey(i);
      if (k && lead[k]) { lead[k].more.push(i); return; }
      var g = { item: i, more: [] }; if (k) lead[k] = g;
      out.push(g);
    });
    return out;
  }
  function splitLows(groups, on) {              // 첫 화면: 보통 이상은 카드로, 낮음은 한 줄로 접는다. 전부 낮음이거나 낮음이 없으면 나누지 않는다
    var main = [], lows = [];
    groups.forEach(function (g) { (g.item.priority === 'low' ? lows : main).push(g); });
    if (!on || !main.length || !lows.length) return { main: groups, lows: [], n: 0, scoped: 0 };
    var n = 0, scoped = 0;
    lows.forEach(function (g) { [g.item].concat(g.more).forEach(function (i) { n++; if (i.scoped) scoped++; }); });
    return { main: main, lows: lows, n: n, scoped: scoped };
  }
  function scoreParts(R, bonus, i) {            // 점수 근거. 저장된 점수와 지금 가중치가 맞을 때만 유형 · 시장을 나눠 보여 준다
    var m = i.molecules && i.molecules.length ? bonus.molecule : 0, b = i.biosimilar ? bonus.biosimilar : 0, base = i.score - m - b;
    var tw = R && R.topics[i.topic] ? R.topics[i.topic][0] : null, rw = R ? (R.regions[i.region] != null ? R.regions[i.region] : 1) : null;
    var out = tw != null && tw + rw === base ? [['topic', tw], ['region', rw]] : [['base', base]];
    return out.concat([['molecule', m], ['biosimilar', b]]);
  }
  function cell(v) { v = v == null ? '' : String(v); return /^[=+\-@]/.test(v) ? "'" + v : v; }   // 엑셀이 수식으로 읽지 않게
  function csvText(rows) {
    return '\ufeff' + rows.map(function (r) {
      return r.map(function (v) { v = cell(v); return /[",\r\n]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v; }).join(',');
    }).join('\r\n') + '\r\n';
  }
  function tsvText(rows) {
    return rows.map(function (r) { return r.map(function (v) { return cell(v).replace(/[\t\r\n]+/g, ' '); }).join('\t'); }).join('\n');
  }
  function icsEsc(s) { return String(s).replace(/\\/g, '\\\\').replace(/;/g, '\\;').replace(/,/g, '\\,').replace(/\r?\n/g, '\\n'); }
  function icsText(events, stamp) {             // events: [{uid, date, title, url}] 하루 종일 일정
    var L = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//RegRadar//KO', 'CALSCALE:GREGORIAN'];
    events.forEach(function (e) {
      L.push('BEGIN:VEVENT', 'UID:' + e.uid, 'DTSTAMP:' + stamp, 'DTSTART;VALUE=DATE:' + e.date.replace(/-/g, ''),
        'DTEND;VALUE=DATE:' + addDays(e.date, 1).replace(/-/g, ''), 'SUMMARY:' + icsEsc(e.title));
      if (e.url) L.push('DESCRIPTION:' + icsEsc(e.url));
      L.push('END:VEVENT');
    });
    L.push('END:VCALENDAR');
    return L.map(function (line) {              // 긴 줄 접기: 한 줄 75바이트 이하 (한글은 3바이트라 24자씩)
      var n = /[^\x00-\x7f]/.test(line) ? 24 : 72, out = [];
      while (line.length > n) { out.push(line.slice(0, n)); line = ' ' + line.slice(n); }
      out.push(line); return out.join('\r\n');
    }).join('\r\n') + '\r\n';
  }
  function calendarUrl(kind, e) {
    var d1 = e.date.replace(/-/g, ''), d2 = addDays(e.date, 1);
    if (kind === 'google') {
      return 'https://calendar.google.com/calendar/render?action=TEMPLATE&text=' + encodeURIComponent(e.title) + '&dates=' + d1 + '/' +
        d2.replace(/-/g, '') + (e.url ? '&details=' + encodeURIComponent(e.url) : '');
    }
    return 'https://outlook.office.com/calendar/0/deeplink/compose?path=%2Fcalendar%2Faction%2Fcompose&rru=addevent&allday=true&subject=' +
      encodeURIComponent(e.title) + '&startdt=' + e.date + '&enddt=' + d2 + (e.url ? '&body=' + encodeURIComponent(e.url) : '');
  }
  function briefText(head, top, groups) {       // 메일에 붙일 글
    var L = [head, ''];
    if (top.length) { L.push('■ 핵심'); top.forEach(function (t, n) { L.push((n + 1) + '. ' + t); }); L.push(''); }
    groups.forEach(function (g) {
      L.push('■ ' + g.name + ' (' + g.rows.length + '건)');
      g.rows.forEach(function (r) {
        L.push('- ' + r.title, '  ' + r.meta);
        if (r.summary) L.push('  요약: ' + r.summary.replace(/\s*\n\s*/g, ' / '));
        if (r.todo) L.push('  할 일: ' + r.todo);
        if (r.url) L.push('  ' + r.url);
      });
      L.push('');
    });
    return L.join('\n').replace(/\n+$/, '\n');
  }
  function parsePaste(text) {                   // 붙여넣은 글 → {urls: [{url, title}], body}. 주소만 여러 줄이면 여러 건
    var lines = String(text || '').split(/\r?\n/).map(function (s) { return s.trim(); }).filter(Boolean), urls = [], rest = [];
    var found = lines.map(function (line) {
      var m = /https?:\/\/[^\s<>"']+/.exec(line);
      return m ? { url: m[0], title: line.replace(m[0], '').replace(/^[\s\-–—|·:,\t]+|[\s\-–—|·:,\t]+$/g, '') } : null;
    });
    // 모든 줄에 주소가 있으면 주소 목록. 글이 섞여 있으면 원문이다: 주소만 있는 줄과 "제목 + 주소" 꼴의 첫 줄만 소식 주소이고, 문장 안의 주소는 본문에 둔다
    var list = found.every(Boolean);
    // 목록에서 복사한 모양: 주소만 있는 줄이 2개 이상이고 글 줄마다 바로 다음 줄이 주소만 있는 줄이면, 글 줄은 그 주소의 제목이고 여러 건이다
    var only = function (n) { return !!found[n] && !found[n].title; };
    if (!list && lines.filter(function (line, n) { return only(n); }).length >= 2 && lines.every(function (line, n) { return only(n) || (!found[n] && only(n + 1)); })) {
      lines.forEach(function (line, n) { if (only(n)) urls.push({ url: found[n].url, title: n && !found[n - 1] ? lines[n - 1] : '' }); });
      return { urls: urls, body: '', bulk: true };
    }
    lines.forEach(function (line, n) {
      if (found[n] && (list || !found[n].title || n === 0)) urls.push(found[n]);
      else rest.push(line);
    });
    return { urls: urls, body: rest.join('\n'), bulk: urls.length >= 2 && !rest.length };
  }
  function deadlineOpen(day, today, withinDays, scoped) {   // 날짜 메뉴 · 숫자에 셀 소식인지: 날짜가 남았고(기간이 있으면 그 안) 범위 밖이 아니다
    if (scoped || !day) return false;
    var left = dayDiff(today, day);
    return left >= 0 && (withinDays == null || left <= withinDays);
  }
  function emptyNext(view, pastCount) {     // 비어 있는 "새 소식" 에서 다음에 갈 곳. 지난 소식이 없거나 다른 화면이면 빈 문자열
    return view === 'new' && pastCount > 0 ? '지난 소식 ' + pastCount + '건 보기' : '';
  }
  function briefSort(a, b, cfg) {             // 브리핑 순서: 등급(높음 → 보통 → 낮음) → 임박한 일정(남은 날이 적은 순) → 점수. 맨 앞 3건이 "핵심"
    var tier = { high: 0, medium: 1, low: 2 }, left = function (i) { return i.due && isSoon(i.due, cfg) ? i.due.left : 1e9; };
    return (tier[a.priority] - tier[b.priority]) || (left(a) - left(b)) || (b.score - a.score);
  }
  function countLabel(total, view, soonCount, soonDays) {   // 목록 제목 옆 건수. "의견수렴 중" 은 마감 임박 건수를 같이 적는다 (첫 화면 숫자 "의견 마감 임박" 이 여는 화면)
    return total + '건' + (view === 'consult' && soonCount > 0 ? ' · ' + soonDays + '일 안 마감 ' + soonCount + '건' : '');
  }
  function reviewOpen(priority, status) {     // 검토 대기: 보통 이상인데 아무도 검토 표시를 하지 않은 소식 ("미확인" 화면 · 숫자)
    return status === 'new' && (priority === 'high' || priority === 'medium');
  }
  function stepPlace(keys, openKey, last) {   // 서랍의 이전 · 다음이 갈 자리(없으면 -1). 열린 소식이 목록에서 빠졌으면(검토 표시로 거르기에서 벗어남) 빠지기 전 자리 last = { key, at } 를 기준으로 한다
    var at = keys.indexOf(openKey), n = keys.length;
    if (at >= 0) return { at: at, prev: at - 1, next: at + 1 < n ? at + 1 : -1, gone: false };
    if (!last || last.key !== openKey) return { at: -1, prev: -1, next: -1, gone: false };
    var slot = Math.min(last.at, n);          // 빠진 자리로 올라온 소식이 "다음"
    return { at: -1, prev: slot - 1, next: slot < n ? slot : -1, gone: true };
  }
  function storeChip(loaded, db, canWrite) {   // 기록 위치 표시. 팀 기록을 볼 수만 있는 사람의 저장은 그 브라우저에 남는다
    return !loaded ? '불러오는 중' : !db ? '이 브라우저 기록' : canWrite ? '팀 공유' : '팀 공유 · 보기';
  }
  // ==/RULES==

  var R = D.rules || null, RX = R ? makeRules(R) : null, BONUS = D.bonus || { molecule: 3, biosimilar: 2 };
  var CFG = { effective_soon_days: 30, comment_soon_days: 14, archive_after_days: 30 };
  if (R && R.deadlines) Object.keys(CFG).forEach(function (k) { if (typeof R.deadlines[k] === 'number') CFG[k] = R.deadlines[k]; });
  if (R && R.archive && typeof R.archive.after_days === 'number') CFG.archive_after_days = R.archive.after_days;   // watchlist [archive]
  var PRIO = { high: '높음', medium: '보통', low: '낮음' }, ORDER = { high: 0, medium: 1, low: 2 };
  var TOPIC = { approval: '허가 · 적응증', interchangeability: '상호교체', guidance_draft: '가이드라인 초안',
    guidance_final: '가이드라인 확정', safety: '안전성', recall: '회수', inspection: '실사 · GMP', pricing: '약가 · 급여',
    consultation: '의견수렴', other: '기타' };
  var REGION = { US: '미국', EU: 'EU', KR: '한국', JP: '일본', CA: '캐나다', AU: '호주', CN: '중국', INT: '국제' };
  var STATUS = { ok: '정상', unchanged: '변경 없음', failed: '실패' };
  var TRI_LABEL = { 'new': '미확인', seen: '확인함', action: '조치 필요', na: '해당 없음' };
  var DUE = { comment: '의견 마감', effective: '시행' };
  var VIEWS = {
    'new': { nav: '새 소식', empty: '새 소식 없음' },
    unseen: { nav: '미확인', empty: '보통 이상 미확인 없음' },      // 팀 검토 기록이 있는 화면(아티팩트)에서만
    soon: { nav: '시행 임박', empty: CFG.effective_soon_days + '일 안 시행 없음' },
    consult: { nav: '의견수렴 중', empty: '의견수렴 중인 소식 없음' },
    past: { nav: '지난 소식', empty: '지난 소식 없음' },
    archive: { nav: '보관', empty: '보관된 소식 없음' },
    all: { nav: '전체 소식', empty: '소식 없음' },
    saved: { nav: '저장', empty: '저장한 소식 없음 · 카드의 책갈피로 저장' },
    brief: { nav: '주간 브리핑' }, rules: { nav: '알림 규칙' }, feeds: { nav: '수집 상태' }, help: { nav: '사용법' }
  };
  var LISTS = { 'new': 1, unseen: 1, soon: 1, consult: 1, past: 1, archive: 1, all: 1, saved: 1 };
  var ICONS = {
    search: 'M11 4a7 7 0 1 1 0 14a7 7 0 0 1 0-14zM20 20l-3.5-3.5', menu: 'M4 7h16M4 12h16M4 17h16', close: 'M6 6l12 12M18 6L6 18',
    plus: 'M12 5v14M5 12h14', left: 'M14.5 6l-6 6l6 6', right: 'M9.5 6l6 6l-6 6', down: 'M6 9.5l6 6l6-6',
    bookmark: 'M7 4h10a1 1 0 0 1 1 1v15l-6-4l-6 4V5a1 1 0 0 1 1-1z', external: 'M9 7h8v8M17 7L7 17', copy: 'M9 9h10v10H9zM5 15V5h10',
    calendar: 'M5 6h14v14H5zM5 10h14M9 4v4M15 4v4', refresh: 'M19 12a7 7 0 1 1-2.05-4.95M19 5v4h-4',
    sun: 'M12 8a4 4 0 1 0 0 8a4 4 0 0 0 0-8zM12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6L7 7M17 17l1.4 1.4M5.6 18.4L7 17M17 7l1.4-1.4',
    moon: 'M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z', monitor: 'M4 5h16v11H4zM9 20h6M12 16v4', download: 'M12 4v11M7.5 10.5L12 15l4.5-4.5M5 19h14',
    mail: 'M4 6h16v12H4zM4 7l8 6l8-6', table: 'M4 5h16v14H4zM4 10h16M10 5v14', trash: 'M5 7h14M10 7V4h4v3M7 7l1 13h8l1-13'
  };
  var IN_APP = !!(window.claude && typeof window.claude.use === 'function');
  var isNew = {}; D.new_last.forEach(function (id) { isNew[id] = true; });
  var TODAY = (function () { var d = new Date(Date.now() + 9 * 3600e3); return isoOf(d.getUTCFullYear(), d.getUTCMonth() + 1, d.getUTCDate()); })();
  // 기록: triage(검토, 아티팩트에서만) · notes(요약 · 날짜 · 할 일 · 바뀌는 것) · added(직접 추가한 소식) 는 팀 공용, marks(저장 · 브리핑)는 개인별.
  // 아티팩트 밖에서는 이 브라우저에만 저장한다.
  var S = { triage: {}, notes: {}, added: {}, marks: {} };
  var APP = { db: null, user: null, me: '', names: {}, canWrite: true, sample: null, dl: null, mcp: null, loaded: !IN_APP, ready: Promise.resolve() };
  var state = { view: 'new', seg: '', agency: '', region: '', topic: '', subject: '', status: '', q: '', sort: 'score', limit: 30, theme: 'system', lows: '' };   // lows '1' = 첫 화면의 낮음 줄을 펼쳐 둠
  var ITEMS = [], SHOWN = [], OPEN = null, OPEN_NEXT = '', HERO = [], heroAt = 0, heroOpen = false, lastFocus = null, FOLDS = {};   // FOLDS = 목록에서 펼친 묶음

  // ---------- 작은 도구 ----------
  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = String(text);
    return e;
  }
  function icon(name) {
    var s = document.createElementNS('http://www.w3.org/2000/svg', 'svg'), p = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    s.setAttribute('viewBox', '0 0 24 24'); s.setAttribute('class', 'ic'); s.setAttribute('aria-hidden', 'true');
    p.setAttribute('d', ICONS[name] || ''); s.appendChild(p);
    return s;
  }
  function button(cls, text, ic) { var b = el('button', cls, text); b.type = 'button'; if (ic) b.prepend(icon(ic)); return b; }
  function option(sel, value, label) { var o = el('option', null, label); o.value = value; sel.appendChild(o); }
  function counts(rows, key) { var s = {}; rows.forEach(function (i) { s[i[key]] = (s[i[key]] || 0) + 1; }); return s; }
  function regionName(r) { return REGION[r] || r || ''; }
  function topicName(t) { return TOPIC[t] || t; }
  function agencyName(a) { return R && R.agencies && R.agencies[a] ? R.agencies[a][1] : a; }
  function kst(utcText) {             // "2026-11-25 06:36 UTC" → "11-25 15:36"
    var m = /^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2})/.exec(utcText || '');
    if (!m) return utcText || '';
    var d = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]) + 9 * 3600e3);
    return pad(d.getUTCMonth() + 1) + '-' + pad(d.getUTCDate()) + ' ' + pad(d.getUTCHours()) + ':' + pad(d.getUTCMinutes());
  }
  var toastTimer = null;
  function toast(text) {
    var t = $('toast'); t.textContent = text; t.classList.add('on');
    clearTimeout(toastTimer); toastTimer = setTimeout(function () { t.classList.remove('on'); }, 3200);
  }
  function copyText(text, done) {
    function fallback() {
      var ta = el('textarea'); ta.value = text; ta.setAttribute('readonly', ''); ta.style.position = 'fixed'; ta.style.opacity = '0';
      document.body.appendChild(ta); ta.select();
      var ok = false; try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
      ta.remove(); toast(ok ? done : '복사 실패 · 브라우저가 복사를 막음');
    }
    try { navigator.clipboard.writeText(text).then(function () { toast(done); }, fallback); } catch (e) { fallback(); }
  }
  function canSave(ext) {             // 파일 저장: 아티팩트에서는 허용된 형식만, 밖에서는 브라우저 내려받기
    if (IN_APP) return !!APP.dl && ['csv', 'html', 'txt'].indexOf(ext) >= 0;
    return true;
  }
  function saveFile(name, text, type) {
    if (APP.dl) {
      APP.dl.save({ filename: name, data: text }).then(function () { toast(name + ' 내려받음'); }, function (e) {
        if (!e || e.code !== 'declined') toast('내려받기 실패 (' + (e && e.code || '오류') + ') · [Excel용 복사] 사용');
      });
      return;
    }
    var a = el('a'); a.href = URL.createObjectURL(new Blob([text], { type: type })); a.download = name;
    document.body.appendChild(a); a.click(); a.remove(); setTimeout(function () { URL.revokeObjectURL(a.href); }, 2000);
    toast(name + ' 내려받음');
  }

  // ---------- 기록 저장 ----------
  function refOf(kind, key) {
    if (!APP.db) return null;
    if (kind === 'marks') return APP.me && APP.canWrite ? APP.db.collection('data/users/' + APP.me).doc(key) : null;   // 보기 권한만 있으면 이 브라우저에
    return APP.db.collection(kind).doc(key);
  }
  function readLocal() { try { return JSON.parse(localStorage.getItem('regradar-data') || '{}') || {}; } catch (e) { return {}; } }
  function saveLocal() {
    var o = readLocal();
    Object.keys(S).forEach(function (k) { if (!refOf(k, 'x')) o[k] = S[k]; });
    try { localStorage.setItem('regradar-data', JSON.stringify(o)); } catch (e) { toast('이 브라우저에 기록 안 됨 · 새로고침하면 사라짐'); }
  }
  var QUEUE = {};
  function write(kind, key, doc) {    // doc = null 이면 삭제. 같은 문서는 한 번에 하나씩 쓴다
    if (doc) S[kind][key] = doc; else delete S[kind][key];
    var ref = refOf(kind, key), path = kind + '/' + key;
    if (!ref) saveLocal();
    else {
      QUEUE[path] = (QUEUE[path] || Promise.resolve()).then(function () { return doc ? ref.set(doc) : ref.delete(); }).catch(function (e) {
        if (e && (e.code === 'not_granted' || e.code === 'revoked' || e.code === 'capability_disabled' || e.code === 'permission_denied')) {
          APP.canWrite = false; $('store-chip').textContent = storeChip(APP.loaded, !!APP.db, false);
          if (kind === 'marks') { saveLocal(); toast('보기 권한 · 저장한 소식은 이 브라우저에만 기록'); } else toast('기록 권한 없음 · 편집 권한 필요');
        } else toast('기록 실패 (' + (e && e.code || '오류') + ') · 잠시 뒤 다시');
      });
    }
    changed(kind);
  }
  function note(key) { return S.notes[key] || {}; }
  function setNote(key, patch) {
    var n = Object.assign({}, note(key), patch, { by: APP.me, at: new Date().toISOString() });
    write('notes', key, n);
  }
  function mark(key) { return S.marks[key] || {}; }
  function inBrief(key) {             // 주간 브리핑: 직접 넣은 것 + 이번 주에 저장한 것 (뺀 것은 제외)
    var m = mark(key);
    return m.brief === true || (m.brief !== false && !!m.star && String(m.starAt || '').slice(0, 10) >= weekRange(TODAY)[0]);
  }
  function toggleStar(i) {
    var m = Object.assign({}, mark(i.key)); m.star = !m.star; m.starAt = m.star ? TODAY : '';
    if (!m.star && m.brief === false) delete m.brief;
    write('marks', i.key, m.star || m.brief != null ? m : null);
    toast(m.star ? '저장함 · 이번 주 브리핑에 포함' : '저장 해제');
  }
  function toggleBrief(i) {
    var m = Object.assign({}, mark(i.key)), on = !inBrief(i.key); m.brief = on;
    if (!on && !m.star) delete m.brief;
    write('marks', i.key, m.star || m.brief != null ? m : null);
    toast(on ? '브리핑에 넣음' : '브리핑에서 뺌');
  }
  function triStatus(i) { return (S.triage[i.key] && S.triage[i.key].status) || 'new'; }
  var redraw = 0;
  function changed(kind) {
    if (kind === 'notes' || kind === 'added') rebuild();
    cancelAnimationFrame(redraw);
    redraw = requestAnimationFrame(function () { render(); syncSheet(); });
  }

  // ---------- 공지 목록 만들기 ----------
  function rebuild() {                // 수집된 공지 + 직접 추가한 소식. 날짜는 담당자가 고친 값이 먼저
    var rows = D.items.slice();
    Object.keys(S.added).forEach(function (key) {
      var a = S.added[key] || {}, c = RX ? RX.classify(a.title || '', a.summary || '', a.region || '', a.url || '') : {};
      rows.push(Object.assign({ id: 'added:' + key, key: key, agency: a.agency || '', region: a.region || '', published: a.published || a.found || TODAY,
        title: a.title || '', url: /^https?:\/\//.test(a.url || '') ? a.url : '', summary: a.summary || '', found: a.found || TODAY, date_estimated: false,
        added: true, by: a.by || '', topic: 'other', priority: 'low', score: 0, molecules: [], biosimilar: false, owner: '', action: '', subjects: [],
        comment_due: '', effective: '' }, c));
    });
    rows.forEach(function (i) {
      i.molecules = i.molecules || []; i.summary = i.summary || '';
      i.scoped = !!RX && !i.molecules.length && !i.biosimilar && RX.outOfScope(i.title, i.url, i.section);
      if (RX && (!i.subjects || i.comment_due == null)) {   // 예전 실행 기록에는 주제 · 날짜가 없어 여기서 같은 규칙으로 채운다
        var text = i.title + ' ' + i.summary, d = RX.extractDates(text);
        if (!i.subjects) i.subjects = i.scoped ? [] : RX.detectSubjects(text);
        if (i.comment_due == null) { i.comment_due = d[0]; i.effective = d[1]; }
      }
      i.subjects = i.subjects || [];
      var o = note(i.key).dates || {};
      i.cd = o.comment_due != null ? o.comment_due : (i.comment_due || '');
      i.ed = o.effective != null ? o.effective : (i.effective || '');
      i.due = nextDue(i.cd, i.ed, TODAY);
      i.fresh = i.added ? i.found >= D.last_run : !!isNew[i.id];
    });
    ITEMS = rows;
  }
  function isOld(i) { return archived(i, TODAY, CFG.archive_after_days, triStatus(i), !!APP.db); }   // 보관으로 내려간 소식
  function live(i) { return !isOld(i); }
  function inView(i, view) {
    if (view === 'new') return i.fresh;
    if (view === 'unseen') return !!APP.db && !isOld(i) && reviewOpen(i.priority, triStatus(i));   // 새 소식 · 지난 소식을 가리지 않는다: 하루 건너뛰어도 남은 것이 보인다
    if (view === 'past') return !i.fresh && !isOld(i);
    if (view === 'archive') return isOld(i);
    if (view === 'all') return !isOld(i);                  // 기관 · 주제 · 영향도로 모아 볼 때도 보관은 뺀다 (검색은 전체)
    if (view === 'soon') return deadlineOpen(i.ed, TODAY, CFG.effective_soon_days, i.scoped);     // 날짜 메뉴는 범위 밖을 세지 않는다 (목록 · 검색에는 그대로 있다)
    if (view === 'consult') return deadlineOpen(i.cd, TODAY, null, i.scoped);
    if (view === 'saved') return !!mark(i.key).star;
    return true;
  }
  function commentSoon(i) { return deadlineOpen(i.cd, TODAY, CFG.comment_soon_days, i.scoped); }
  function match(i) {
    if (state.q) {
      var hay = [i.title, i.molecules.join(' '), i.agency, agencyName(i.agency), topicName(i.topic), i.subjects.join(' '), i.owner, note(i.key).ko || ''].join(' ').toLowerCase();
      if (hay.indexOf(state.q) < 0) return false;
    } else if (!inView(i, state.view)) return false;
    if (state.agency && i.agency !== state.agency) return false;
    if (state.region && i.region !== state.region) return false;
    if (state.topic && i.topic !== state.topic) return false;
    if (state.subject && i.subjects.indexOf(state.subject) < 0) return false;
    if (APP.db && state.status && triStatus(i) !== state.status) return false;
    return true;
  }
  var SORTS = {
    score: function (a, b) { return (b.score - a.score) || ((a.scoped ? 1 : 0) - (b.scoped ? 1 : 0)) || (a.found < b.found ? 1 : a.found > b.found ? -1 : 0); },   // 같은 점수면 범위 밖을 뒤로
    due: function (a, b) { return ((a.due ? a.due.left : 1e9) - (b.due ? b.due.left : 1e9)) || (b.score - a.score); },
    date: function (a, b) { return a.published < b.published ? 1 : a.published > b.published ? -1 : (b.score - a.score); }
  };

  // ---------- 카드 ----------
  function avatar(agency) { return el('span', 'av', agency || '?'); }
  function head(box, i) {
    box.appendChild(avatar(i.agency));
    var ag = el('div', 'cag'); ag.appendChild(el('b', null, agencyName(i.agency) || '기관 미확인')); ag.appendChild(document.createTextNode(regionName(i.region)));
    box.appendChild(ag);
    if (i.fresh) box.appendChild(el('span', 'tag info', 'NEW'));
    if (i.added) box.appendChild(el('span', 'tag', '직접 추가'));
    var t = triStatus(i);
    if (APP.db && t !== 'new') box.appendChild(el('span', 'tag ' + (t === 'action' ? 'high' : ''), TRI_LABEL[t]));
  }
  function statusLine(i) {            // "의견 마감 D-3 · 2026-12-08 · 가이드라인 초안"
    var s = el('div', 'cstat tn');
    if (i.due) {
      var b = el('b', isSoon(i.due, CFG) ? 'hot' : null, DUE[i.due.kind] + ' ' + ddayText(i.due.date, TODAY)); s.appendChild(b);
      s.appendChild(document.createTextNode(' · ' + i.due.date + ' · ' + topicName(i.topic)));
    } else s.textContent = (i.added ? '추가 ' : i.date_estimated ? '수집 ' : '게시 ') + i.published + ' · ' + topicName(i.topic);
    return s;
  }
  function prioTag(i, filter) {
    var t = filter ? button('tag ' + i.priority, PRIO[i.priority] + ' ' + i.score) : el('span', 'tag ' + i.priority, PRIO[i.priority] + ' ' + i.score);
    if (filter) { t.title = '영향도 ' + PRIO[i.priority] + ' 만 보기'; t.addEventListener('click', function (e) { e.stopPropagation(); setFilter('seg', i.priority); }); }
    return t;
  }
  function agoText(i) { var n = dayDiff(i.found, TODAY); return n <= 0 ? '오늘 확인' : n + '일 전 확인'; }
  function starButton(i) {
    var on = !!mark(i.key).star, b = button('star' + (on ? ' on' : ''), null, 'bookmark');
    b.setAttribute('aria-label', on ? '저장 해제' : '저장'); b.setAttribute('aria-pressed', String(on)); b.title = on ? '저장 해제' : '저장';
    b.addEventListener('click', function (e) { e.stopPropagation(); toggleStar(i); });
    return b;
  }
  function card(i, more) {                      // more = 같은 사건으로 묶인 나머지 소식 (없으면 한 장짜리)
    more = more || [];
    var sel = OPEN && (OPEN.key === i.key || more.some(function (m) { return m.key === OPEN.key; }));
    var c = el('article', 'card' + (sel ? ' sel' : '')); c.dataset.key = i.key;
    if (more.length) c.dataset.more = more.map(function (m) { return m.key; }).join(' ');
    var h = el('div', 'chead'); head(h, i); h.appendChild(starButton(i)); c.appendChild(h);
    var t = el('h3', 'ct'); t.appendChild(button('open', i.title)); c.appendChild(t);
    c.appendChild(statusLine(i));
    var f = el('div', 'cfoot'); f.appendChild(prioTag(i, true));
    i.molecules.slice(0, 2).forEach(function (m) { f.appendChild(el('span', 'tag', m)); });
    if (i.scoped) f.appendChild(el('span', 'tag', '범위 밖'));
    else if (i.subjects[0]) {
      var sb = button('tag', i.subjects[0]); sb.title = '이 주제만 보기';
      sb.addEventListener('click', function (e) { e.stopPropagation(); setFilter('subject', i.subjects[0]); }); f.appendChild(sb);
    }
    if (more.length) {                          // "외 n건" 을 누르면 묶인 제목 목록, 제목을 누르면 그 소식의 상세
      var fb = button('tag fold', '외 ' + more.length + '건'), ul = el('ul', 'hero-list'), on = !!FOLDS[i.key];
      fb.appendChild(icon('down')); fb.setAttribute('aria-expanded', String(on)); ul.hidden = !on;
      fb.addEventListener('click', function (e) { e.stopPropagation(); FOLDS[i.key] = !FOLDS[i.key]; drawList(); });
      if (on) tailTitles(i.title, more.map(function (m) { return m.title; })).forEach(function (t, n) {
        var li = el('li'), o = button(null, t); o.title = more[n].title;
        o.addEventListener('click', function (e) { e.stopPropagation(); openSheet(more[n]); });
        li.appendChild(o); ul.appendChild(li);
      });
      f.appendChild(fb);
    }
    f.appendChild(el('span', 'ago tn', agoText(i)));
    c.appendChild(f);
    if (more.length) c.appendChild(ul);
    c.addEventListener('click', function (e) { if (!e.target.closest('a, .star')) openSheet(i); });
    return c;
  }

  // ---------- ① 먼저 볼 것 ----------
  function whyLine(i) {               // 근거 한 줄: 요약이 있으면 요약 첫 줄, 없으면 점수 계산
    var ko = (note(i.key).ko || '').split('\n')[0];
    if (ko) return ko;
    var names = { topic: topicName(i.topic), region: regionName(i.region), base: '유형 + 시장', molecule: i.molecules.join(', '), biosimilar: '바이오시밀러' };
    return scoreParts(R, BONUS, i).filter(function (p) { return p[1]; }).map(function (p) { return names[p[0]] + ' ' + p[1]; }).join(' + ') + ' = ' + i.score + '점';
  }
  function drawHero() {
    var box = $('hero'), show = state.view === 'new' && !state.q && !anyFilter();
    HERO = show ? pickHero(ITEMS.filter(live), TODAY, CFG, function (i) { return !APP.db || triStatus(i) === 'new'; }) : [];
    box.hidden = !HERO.length;
    if (!HERO.length) return;
    heroAt = Math.min(heroAt, HERO.length - 1);
    var h = HERO[heroAt], i = h.item, badge = $('hero-badge');
    badge.className = 'tag ' + (h.due ? 'high' : i.priority);
    badge.textContent = h.due ? DUE[h.due.kind] + ' ' + ddayText(h.due.date, TODAY) : PRIO[i.priority] + ' ' + i.score + '점';
    $('hero-new').hidden = !i.fresh;
    var more = $('hero-more'), list = $('hero-list');
    more.hidden = !h.more.length; more.replaceChildren(document.createTextNode('외 ' + h.more.length + '건'), icon('down'));
    if (!h.more.length) heroOpen = false;
    more.setAttribute('aria-expanded', String(heroOpen)); list.hidden = !heroOpen; list.replaceChildren();
    var tails = heroOpen ? tailTitles(i.title, h.more.map(function (x) { return x.title; })) : [];
    if (heroOpen) h.more.forEach(function (x, n) {
      var b = el('button', null, tails[n]); b.type = 'button'; b.title = x.title;
      b.addEventListener('click', function () { openSheet(x); });
      var li = el('li'); li.appendChild(b); list.appendChild(li);
    });
    $('hero-open').textContent = i.title; $('hero-why').textContent = whyLine(i);
    $('hero-meta').textContent = [agencyName(i.agency), topicName(i.topic), '영향도 ' + PRIO[i.priority]].join(' · ');
    var go = $('hero-go'); go.hidden = !i.url; if (i.url) go.href = i.url; else go.removeAttribute('href');
    $('hero-nav').hidden = HERO.length < 2; $('hero-pos').textContent = (heroAt + 1) + '/' + HERO.length;
    var dots = $('hero-dots'); dots.replaceChildren();
    HERO.forEach(function (x, n) { dots.appendChild(el('i', n === heroAt ? 'on' : null)); });
  }

  // ---------- ②③④⑤ 목록 ----------
  function anyFilter() { return !!(state.seg || state.agency || state.region || state.topic || state.subject || (APP.db && state.status)); }
  function setFilter(k, v, all) {    // all: 사이드바에서 고르면 전체 소식에서 거른다 (메뉴의 건수가 전체 기준이라)
    state[k] = state[k] === v ? '' : v; state.limit = 30; savePrefs();
    if (all && state[k]) { state.q = ''; $('f-q').value = ''; go('all'); } else if (LISTS[state.view]) render(); else go('all');
  }
  function clearFilters() { ['seg', 'agency', 'region', 'topic', 'subject', 'status'].forEach(function (k) { state[k] = ''; }); state.limit = 30; savePrefs(); }
  function drawNums() {
    var box = $('nums'); box.replaceChildren();
    var n = { fresh: 0, soon: 0, comment: 0, high: 0, unseen: 0 };
    ITEMS.forEach(function (i) {
      if (i.fresh) n.fresh++; if (inView(i, 'soon')) n.soon++; if (commentSoon(i)) n.comment++; if (i.priority === 'high' && live(i)) n.high++;
      if (inView(i, 'unseen')) n.unseen++;
    });
    var plain = !state.q && !state.agency && !state.region && !state.topic && !state.subject && !state.status;   // 숫자가 가리키는 화면 그대로인지
    [['새 소식', n.fresh, function () { clearFilters(); go('new'); }, false, state.view === 'new' && !state.seg],
      [CFG.effective_soon_days + '일 안 시행', n.soon, function () { clearFilters(); go('soon'); }, false, state.view === 'soon' && !state.seg],
      ['의견 마감 임박', n.comment, function () { clearFilters(); state.sort = 'due'; go('consult'); }, n.comment > 0, state.view === 'consult' && !state.seg],
      ['영향 높음', n.high, function () { clearFilters(); state.seg = 'high'; savePrefs(); go('all'); }, n.high > 0, state.view === 'all' && state.seg === 'high']]
      .concat(APP.db ? [['미확인 보통 이상', n.unseen, function () { clearFilters(); go('unseen'); }, false, state.view === 'unseen' && !state.seg]] : []).forEach(function (s) {
      var b = button('numb' + (s[3] ? ' hot' : '') + (s[4] && plain ? ' cur' : '')); b.appendChild(document.createTextNode(s[0])); b.appendChild(el('b', null, s[1]));
      if (s[4] && plain) b.setAttribute('aria-current', 'true');
      b.addEventListener('click', s[2]); box.appendChild(b);
    });
  }
  function lowRow(sp) {                         // 첫 화면의 낮음 한 줄. 누르면 펼치고, 펼친 상태는 이 브라우저에 기억한다
    var b = button('lowrow', null); b.setAttribute('aria-expanded', String(!!state.lows));
    b.appendChild(el('b', null, '낮음 ' + sp.n + '건'));
    if (sp.scoped) b.appendChild(el('small', null, '범위 밖 ' + sp.scoped));
    b.appendChild(el('span', 'grow')); b.appendChild(el('small', null, state.lows ? '접기' : '펼치기')); b.appendChild(icon('down'));
    b.addEventListener('click', function () { state.lows = state.lows ? '' : '1'; savePrefs(); drawList(); });
    return b;
  }
  function drawSeg(base) {
    var pc = counts(base, 'priority'), box = $('seg'); box.replaceChildren();
    [['', '전체', base.length], ['high', '높음', pc.high || 0], ['medium', '보통', pc.medium || 0], ['low', '낮음', pc.low || 0]].forEach(function (s) {
      var b = button(null, s[1]); b.appendChild(el('i', null, s[2])); b.setAttribute('aria-pressed', String(state.seg === s[0]));
      b.addEventListener('click', function () { state.seg = s[0]; state.limit = 30; savePrefs(); render(); });
      box.appendChild(b);
    });
  }
  function fillSelect(id, first, pairs, value) {
    var sel = $(id); sel.replaceChildren(); option(sel, '', first);
    pairs.forEach(function (p) { option(sel, p[0], p[1]); });
    sel.value = value; if (sel.value !== value) sel.value = '';
  }
  function drawSelects() {
    var now = ITEMS.filter(live), ac = counts(now, 'agency'), rc = counts(now, 'region'), tc = counts(now, 'topic');
    fillSelect('f-agency', '기관 전체', Object.keys(ac).sort().map(function (a) { return [a, a + ' ' + ac[a]]; }), state.agency);
    fillSelect('f-region', '국가 전체', Object.keys(rc).sort().map(function (r) { return [r, regionName(r) + ' ' + rc[r]]; }), state.region);
    fillSelect('f-topic', '문서 유형 전체', Object.keys(tc).sort(function (a, b) { return tc[b] - tc[a]; }).map(function (t) { return [t, topicName(t) + ' ' + tc[t]]; }), state.topic);
    $('f-status').value = state.status; $('f-sort').value = state.sort;
    $('f-clear').hidden = !anyFilter();
  }
  function drawList() {
    var v = VIEWS[state.view], base = ITEMS.filter(match);
    var rows = base.filter(function (i) { return !state.seg || i.priority === state.seg; }).sort(SORTS[state.sort] || SORTS.score);
    var parts = [state.q ? '검색 "' + state.q + '"' : v.nav + (state.view === 'soon' ? ' ' + CFG.effective_soon_days + '일' : state.view === 'unseen' ? ' 보통 이상' : '')];
    if (state.agency) parts.push(state.agency); if (state.subject) parts.push(state.subject);
    $('list-title').textContent = parts.join(' · '); $('count').textContent = countLabel(rows.length, state.view, rows.filter(commentSoon).length, CFG.comment_soon_days);
    drawSeg(base); drawSelects();
    var list = $('list'); list.replaceChildren(); SHOWN = rows;
    if (!rows.length) {
      var e = el('div', 'empty');
      if (!APP.loaded) e.textContent = '팀 기록 불러오는 중';
      else if (state.q || anyFilter()) {
        e.appendChild(el('span', null, '조건에 맞는 소식 없음'));
        var c = button('btn small', '거르기 해제'); c.addEventListener('click', function () { clearFilters(); state.q = ''; $('f-q').value = ''; render(); }); e.appendChild(c);
      } else {
        var next = emptyNext(state.view, ITEMS.filter(function (i) { return inView(i, 'past'); }).length);
        e.appendChild(el('span', null, v.empty + (state.view === 'new' ? ' · 마지막 확인 ' + kst(D.built_at) : '')));
        if (next) { var g = button('btn small', next); g.addEventListener('click', function () { go('past'); }); e.appendChild(g); }
      }
      list.appendChild(e); return;
    }
    var groups = foldSame(rows);                // 같은 사건은 한 장으로 (건수는 소식 수 그대로)
    var sp = splitLows(groups, state.view === 'new' && !state.q && !anyFilter());   // 첫 화면에서 거르기 · 검색이 없을 때만 낮음을 한 줄로
    groups = sp.lows.length && state.lows ? sp.main.concat(sp.lows) : sp.main;       // 그리는 순서: 보통 이상 → "낮음 n건" 줄 → (펼쳤으면) 낮음
    groups.slice(0, state.limit).forEach(function (g) { list.appendChild(card(g.item, g.more)); });
    if (sp.lows.length && sp.main.length <= state.limit) list.insertBefore(lowRow(sp), list.children[sp.main.length] || null);
    if (groups.length > state.limit) {
      var left = groups.slice(state.limit).reduce(function (n, g) { return n + 1 + g.more.length; }, 0);
      var more = button('btn more', '더 보기 ' + left + '건');
      more.addEventListener('click', function () { state.limit += 30; drawList(); });
      list.appendChild(more);
    }
  }
  function exportRows(rows) {         // Excel · CSV 로 나가는 표
    var out = [['기관', '국가', '문서 유형', '제목', '영향도', '점수', '성분', '주제', '게시일', '의견 마감', '시행일', '담당', '권장 조치', '검토', '메모', '요약', '링크', '범위']];   // 새 열은 맨 끝에만 붙인다 (앞 열의 자리가 바뀌면 붙여넣는 쪽 표가 어긋난다)
    rows.forEach(function (i) {
      var t = S.triage[i.key] || {};
      out.push([i.agency, regionName(i.region), topicName(i.topic), i.title, PRIO[i.priority], i.score, i.molecules.join(', '), i.subjects.join(', '),
        i.published, i.cd, i.ed, i.owner, i.action, APP.db ? TRI_LABEL[triStatus(i)] : '', t.note || '', note(i.key).ko || '', i.url, i.scoped ? '범위 밖' : '']);
    });
    return out;
  }

  // ---------- 사이드바 ----------
  function navButton(label, n, opts) {
    var b = button('snav' + (opts.zero ? ' zero' : ''));
    b.appendChild(el('span', null, label));
    if (opts.small) b.appendChild(el('small', null, opts.small));
    if (n != null) b.appendChild(el('b', opts.alert ? 'alert' : null, n));
    if (opts.current) b.setAttribute('aria-current', 'page');
    if (opts.pressed != null) b.setAttribute('aria-pressed', String(opts.pressed));
    b.addEventListener('click', opts.click);
    return b;
  }
  function drawNav() {
    var nv = $('nav-views'); nv.replaceChildren();
    ['new', 'unseen', 'soon', 'consult', 'past', 'archive'].forEach(function (v) {
      if (v === 'unseen' && !APP.db) return;
      var n = ITEMS.filter(function (i) { return inView(i, v); }).length;
      nv.appendChild(navButton(VIEWS[v].nav, n, { current: state.view === v && !state.q, zero: !n,
        small: v === 'soon' ? CFG.effective_soon_days + '일' : v === 'unseen' ? '보통 이상' : v === 'archive' ? CFG.archive_after_days + '일 지남' : '',
        click: function () { state.q = ''; $('f-q').value = ''; go(v); } }));
    });
    var ac = counts(ITEMS.filter(live), 'agency'), na = $('nav-agency'), order = R && R.agencies ? Object.keys(R.agencies) : [];
    Object.keys(ac).sort().forEach(function (a) { if (order.indexOf(a) < 0) order.push(a); });
    na.replaceChildren();
    order.forEach(function (a) {
      var name = agencyName(a), small = name !== a ? name : regionName((R && R.agencies && R.agencies[a] || [])[0] || '');
      na.appendChild(navButton(a, ac[a] || 0, { small: small, zero: !ac[a], pressed: state.agency === a, click: function () { setFilter('agency', a, true); closeMenu(); } }));
    });
    var ns = $('nav-subject'), subs = R ? Object.keys(R.subjects) : []; ns.replaceChildren();
    subs.forEach(function (s) {
      var n = ITEMS.filter(function (i) { return i.subjects.indexOf(s) >= 0 && live(i); }).length;
      ns.appendChild(navButton(s, n, { zero: !n, pressed: state.subject === s, click: function () { setFilter('subject', s, true); closeMenu(); } }));
    });
    ns.parentNode.hidden = !subs.length;
    var nm = $('nav-mine'), stars = 0, briefs = 0; nm.replaceChildren();
    Object.keys(S.marks).forEach(function (k) { if (S.marks[k].star) stars++; if (inBrief(k)) briefs++; });
    nm.appendChild(navButton('저장', stars, { current: state.view === 'saved', zero: !stars, click: function () { state.q = ''; $('f-q').value = ''; go('saved'); } }));
    nm.appendChild(navButton('알림 규칙', null, { current: state.view === 'rules', click: function () { go('rules'); } }));
    nm.appendChild(navButton('주간 브리핑', briefs, { current: state.view === 'brief', zero: !briefs, click: function () { go('brief'); } }));
    var failed = D.feeds.filter(function (f) { return f.status === 'failed'; }).length, no = $('nav-ops'); no.replaceChildren();
    no.appendChild(navButton('수집 상태', failed ? '실패 ' + failed : D.feeds.length, { alert: !!failed, current: state.view === 'feeds', click: function () { go('feeds'); } }));
    var nh = $('nav-help'); nh.replaceChildren();
    nh.appendChild(navButton('사용법', null, { current: state.view === 'help', click: function () { go('help'); } }));
    $('add-open').hidden = !RX;
  }

  // ---------- 화면 전환 (#보기) ----------
  function fromHash() {
    var h = location.hash.slice(1);
    if (h === 'selfcheck') { state.view = 'feeds'; APP.ready.then(runEnv); return; }   // 주소 끝에 #selfcheck: 열자마자 환경 점검
    state.view = VIEWS[h] ? h : 'new';
  }
  function go(view) {
    closeMenu();
    if ((location.hash.slice(1) || 'new') === view) { state.view = view; render(); openNext(); return; }
    location.hash = view;             // hashchange 가 render 를 부른다
  }
  function openNext() {               // 방금 추가한 소식을 화면 전환 뒤에 연다
    var key = OPEN_NEXT; OPEN_NEXT = '';
    var i = key && ITEMS.filter(function (x) { return x.key === key; })[0];
    if (i) openSheet(i);
  }
  function render() {
    if (state.view === 'unseen' && APP.loaded && !APP.db) { go('new'); return; }   // 검토 기록이 없는 화면(파일로 연 화면)에는 "미확인" 이 없다
    var list = !!LISTS[state.view];
    $('v-list').hidden = !list;
    ['brief', 'rules', 'feeds', 'help'].forEach(function (v) { $('v-' + v).hidden = state.view !== v; });
    if (list) { drawHero(); drawNums(); drawList(); } else SHOWN = [];
    if (state.view === 'brief') drawBrief();
    drawNav();
    $('store-chip').textContent = storeChip(APP.loaded, !!APP.db, APP.canWrite);
  }

  // ---------- ⑥ 상세 서랍 ----------
  function blk(title) { var b = el('div', 'blk'), h = el('h3', null, title); b.appendChild(h); b.head = h; return b; }
  function summaryBlock(i) {
    var n = note(i.key), b = blk('요약');
    if (n.ko) b.head.appendChild(el('span', 'tag' + (n.koSrc === 'claude' ? ' info' : ''), n.koSrc === 'claude' ? 'Claude 요약' : '담당자 작성'));
    b.head.appendChild(el('span', 'grow'));
    var ta = el('textarea'); ta.id = 's-ko'; ta.rows = 3; ta.placeholder = '요약 3줄'; ta.value = n.ko || ''; ta.disabled = !APP.canWrite;
    ta.setAttribute('aria-label', '요약');
    ta.addEventListener('change', function () { setNote(i.key, { ko: ta.value.trim(), koSrc: 'manual' }); });
    if (APP.sample && APP.canWrite) {
      var mk = button('btn small', n.ko ? '다시 만들기' : '요약 만들기');
      mk.addEventListener('click', function () {
        mk.disabled = true; mk.textContent = '만드는 중';
        summarize(i.title, i.summary).then(function (text) {
          if (!text) { toast('요약 없음 · 직접 입력'); return; }
          setNote(i.key, { ko: text, koSrc: 'claude' }); toast('요약 기록함');
        }, sampleFailed).then(function () { if (OPEN && OPEN.key === i.key) openSheet(OPEN); });
      });
      b.head.appendChild(mk);
    }
    b.appendChild(ta);
    if (i.summary) {
      var d = el('details', 'excerpt'); d.open = !n.ko;   // 요약이 아직 없으면 펼쳐 둔다 (무슨 문서인지 알 수 있는 글이 이것뿐)
      d.appendChild(el('summary', null, '원문 발췌')); d.appendChild(el('p', null, i.summary)); b.appendChild(d);
    }
    return b;
  }
  function dueEvent(i, kind, date) { return { uid: i.key + '-' + kind + '@regradar', date: date, title: '[' + DUE[kind] + '] ' + (i.agency ? i.agency + ' · ' : '') + i.title, url: i.url }; }
  function datesBlock(i) {
    var b = blk('날짜'), box = el('div', 'dates'), o = note(i.key).dates || {};
    var r0 = el('div', 'drow'); r0.appendChild(el('span', null, i.added ? '추가' : i.date_estimated ? '수집' : '발행')); r0.appendChild(el('b', 'tn', i.published));
    r0.appendChild(el('span', 'dd', '확인 ' + i.found)); box.appendChild(r0);
    [['comment', 'comment_due', i.cd, i.comment_due], ['effective', 'effective', i.ed, i.effective]].forEach(function (p) {
      var r = el('div', 'drow'); r.appendChild(el('span', null, DUE[p[0]]));
      var inp = el('input'); inp.type = 'date'; inp.id = 's-date-' + p[0]; inp.value = p[2]; inp.disabled = !APP.canWrite; inp.setAttribute('aria-label', DUE[p[0]] + '일');
      inp.addEventListener('change', function () {
        var dates = Object.assign({}, note(i.key).dates || {}); dates[p[1]] = inp.value;
        if (inp.value === (p[3] || '')) delete dates[p[1]];
        setNote(i.key, { dates: dates });
      });
      r.appendChild(inp);
      var dd = el('span', 'dd');
      if (p[2]) {
        var left = dayDiff(TODAY, p[2]);
        dd.appendChild(el('b', 'tn' + (left >= 0 && isSoon({ kind: p[0], left: left }, CFG) ? ' hot' : ''), ddayText(p[2], TODAY)));
        dd.appendChild(el('span', 'tag', o[p[1]] != null ? '입력' : '자동'));
        var ev = dueEvent(i, p[0], p[2]);
        [['Google', 'google'], ['Outlook', 'outlook']].forEach(function (c) {
          var a = el('a', null, c[0]); a.href = calendarUrl(c[1], ev); a.target = '_blank'; a.rel = 'noopener'; a.title = c[0] + ' 캘린더에 추가'; dd.appendChild(a);
        });
        if (canSave('ics')) {
          var ib = button('tag', '.ics'); ib.title = '캘린더 파일 내려받기';
          ib.addEventListener('click', function () { saveFile('regradar-' + p[0] + '-' + p[2] + '.ics', icsText([ev], stamp()), 'text/calendar'); }); dd.appendChild(ib);
        }
      }
      r.appendChild(dd); box.appendChild(r);
    });
    if (RX && APP.canWrite) {          // 피드에 본문이 없는 소식: 원문을 붙여넣으면 같은 규칙으로 날짜를 찾는다 (본문은 기록하지 않음)
      var pr = el('div', 'drow'), pin = el('input', 'wide'); pr.appendChild(el('span', null, '본문'));
      pin.type = 'text'; pin.id = 's-date-paste'; pin.placeholder = '원문 붙여넣기 → 날짜 찾기'; pin.autocomplete = 'off'; pin.setAttribute('aria-label', '원문 붙여넣기');
      var fill = function (text) {
        var found = RX.extractDates(text || '');
        if (!found[0] && !found[1]) { pin.value = ''; toast('날짜를 찾지 못함'); return; }
        pin.blur();                     // 입력 중인 칸이 있으면 서랍을 다시 그리지 않으므로 먼저 뗀다
        setNote(i.key, { dates: datesPatch(found, note(i.key).dates) });
        toast([found[0] ? DUE.comment + ' ' + found[0] : '', found[1] ? DUE.effective + ' ' + found[1] : ''].filter(Boolean).join(' · ') + ' 채움');
      };
      pin.addEventListener('paste', function (e) {   // 입력 칸은 줄바꿈을 지우므로 붙여넣은 글을 그대로 받아 쓴다
        var text = e.clipboardData ? e.clipboardData.getData('text') : '';
        if (text) { e.preventDefault(); fill(text); }
      });
      pin.addEventListener('change', function () { if (pin.value.trim()) fill(pin.value); });
      pr.appendChild(pin); box.appendChild(pr);
    }
    b.appendChild(box);
    return b;
  }
  function stamp() { return new Date().toISOString().replace(/[-:]/g, '').replace(/\.\d+Z$/, 'Z'); }
  function todoBlock(i) {
    var list = (R && R.checklists && R.checklists[i.topic]) || [], checks = note(i.key).checks || {};
    if (!list.length) return null;
    var done = list.filter(function (x, n) { return checks[n]; }).length, b = blk('할 일'); b.head.appendChild(el('span', 'tn', done + '/' + list.length));
    list.forEach(function (line, n) {
      var at = line.indexOf(':'), lab = el('label', 'todo'), cb = el('input'); cb.type = 'checkbox'; cb.id = 's-todo-' + n; cb.checked = !!checks[n]; cb.disabled = !APP.canWrite;
      cb.addEventListener('change', function () {
        var c = Object.assign({}, note(i.key).checks || {}); if (cb.checked) c[n] = true; else delete c[n];
        setNote(i.key, { checks: c });
      });
      lab.appendChild(cb); lab.appendChild(el('span', 'dept', at > 0 ? line.slice(0, at).trim() : ''));
      lab.appendChild(el('span', null, at > 0 ? line.slice(at + 1).trim() : line)); b.appendChild(lab);
    });
    return b;
  }
  function changeBlock(i) {
    var rows = (note(i.key).changes || []).slice(), b = blk('바뀌는 것'); b.head.appendChild(el('span', 'tag', '담당자 작성'));
    var g = el('div', 'chg'); g.appendChild(el('span', null, '이전')); g.appendChild(el('span', null, '이후'));
    function save() {
      var out = []; g.querySelectorAll('input').forEach(function (x, n) { if (n % 2 === 0) out.push([x.value.trim(), '']); else out[out.length - 1][1] = x.value.trim(); });
      setNote(i.key, { changes: out.filter(function (r) { return r[0] || r[1]; }) });
    }
    function addRow(r) {
      [0, 1].forEach(function (k) {
        var x = el('input'); x.type = 'text'; x.value = r[k] || ''; x.disabled = !APP.canWrite; x.setAttribute('aria-label', k ? '이후' : '이전');
        x.addEventListener('change', save); g.appendChild(x);
      });
    }
    rows.concat([['', '']]).forEach(addRow);
    b.appendChild(g);
    return b;
  }
  function row(label, sub, value, off) {
    var d = el('div', off ? 'off' : null), s = el('span', null, label);
    if (sub) s.appendChild(el('small', null, sub));
    d.appendChild(s); d.appendChild(el('b', null, value));
    return d;
  }
  function scoreBlock(i) {
    var b = blk('영향도 근거'), why = el('div', 'why');
    if (i.scoped) why.appendChild(row('범위 밖', RX.sectionOut(i.section) ? '피드 분류 ' + i.section : '의약품 아닌 소식', '유형 → 기타', true));
    else if (i.default_topic && i.default_topic !== 'other' && i.topic === i.default_topic && RX.detectTopic(i.title) === 'other')   // 제목에 유형 단어가 없어 피드 · 문서 종류를 따른 소식
      why.appendChild(row('피드 기본 유형', '유형 단어 없음', '유형 → ' + topicName(i.topic), true));
    scoreParts(R, BONUS, i).forEach(function (p) {
      if (p[0] === 'topic') why.appendChild(row('유형', topicName(i.topic), p[1] + '점'));
      else if (p[0] === 'region') why.appendChild(row('시장', regionName(i.region), '+' + p[1]));
      else if (p[0] === 'base') why.appendChild(row('유형 + 시장', topicName(i.topic) + ' · ' + regionName(i.region), p[1] + '점'));
      else if (p[0] === 'molecule') why.appendChild(row('우리 성분', i.molecules.join(', ') || '해당 없음', '+' + p[1], !p[1]));
      else why.appendChild(row('바이오시밀러 언급', i.biosimilar ? '있음' : '없음', '+' + p[1], !p[1]));
    });
    var sum = el('div', 'sum'); sum.appendChild(el('span', null, '합계')); sum.appendChild(prioTag(i)); why.appendChild(sum);
    if (i.was) why.appendChild(row('수집 당시', topicName(i.was.topic), PRIO[i.was.priority] + ' ' + i.was.score + '점', true));
    b.appendChild(why);
    var dl = el('dl', 'kv');
    [['담당', i.owner], ['권장 조치', i.action]].forEach(function (p) { if (p[1]) { dl.appendChild(el('dt', null, p[0])); dl.appendChild(el('dd', null, p[1])); } });
    b.appendChild(dl);
    return b;
  }
  function whoText(t) {
    if (!t || !t.at) return '';
    var name = (t.by && APP.names[t.by]) || (t.by === APP.me ? '나' : '팀원'), d = new Date(t.at);
    if (isNaN(d)) return name;
    d = new Date(d.getTime() + 9 * 3600e3);    // 기록 시각은 한국 시간으로 보여 준다
    return name + ' · ' + pad(d.getUTCMonth() + 1) + '-' + pad(d.getUTCDate()) + ' ' + pad(d.getUTCHours()) + ':' + pad(d.getUTCMinutes());
  }
  function triageBlock(i) {
    var b = blk('검토'), t = S.triage[i.key] || {}; b.id = 's-triage'; b.head.appendChild(el('span', 'tag', '팀 공유'));
    var st = el('div', 'states'); st.setAttribute('role', 'group'); st.setAttribute('aria-label', '검토 상태');
    Object.keys(TRI_LABEL).forEach(function (k) {
      var x = button('stb s-' + k, TRI_LABEL[k]); x.disabled = !APP.canWrite; x.setAttribute('aria-pressed', String(triStatus(i) === k));
      x.addEventListener('click', function () { saveTriage(i.key, k, $('s-note').value); });
      st.appendChild(x);
    });
    b.appendChild(st);
    var ta = el('textarea'); ta.id = 's-note'; ta.placeholder = '메모'; ta.setAttribute('aria-label', '메모'); ta.value = t.note || ''; ta.disabled = !APP.canWrite;
    ta.style.minHeight = '42px'; ta.style.height = (20 + 22 * Math.min(4, ta.value.split('\n').length)) + 'px';   // 맨 위 칸이라 낮게: 적힌 줄 수만큼, 4줄까지
    ta.addEventListener('change', function () { saveTriage(i.key, triStatus(i), ta.value); });
    b.appendChild(ta); b.appendChild(el('div', 'who', whoText(t)));
    return b;
  }
  function saveTriage(key, status, text) {
    write('triage', key, { status: status, note: String(text).slice(0, 500), by: APP.me, at: new Date().toISOString() });
  }
  function sourceBlock(i) {
    var b = blk('원문'), dl = el('dl', 'kv');
    if (i.added && APP.canWrite && R) {      // 직접 추가한 소식은 제목 · 기관을 고칠 수 있다 (분류 · 점수는 고친 값으로 다시 계산)
      var ti = el('input'), ag = el('select');
      ti.type = 'text'; ti.id = 's-edit-title'; ti.value = i.title; ti.setAttribute('aria-label', '제목');
      ag.id = 's-edit-agency'; ag.setAttribute('aria-label', '기관'); option(ag, '', '기관 미확인');
      Object.keys(R.agencies).forEach(function (k) { option(ag, k, k === R.agencies[k][1] ? k : k + ' · ' + R.agencies[k][1]); });
      ag.value = i.agency;
      var saveEdit = function () {
        var t = ti.value.trim();
        if (!t) { ti.value = i.title; toast('제목 없음 · 제목 필요'); return; }
        write('added', i.key, Object.assign({}, S.added[i.key], { title: t.slice(0, 300), agency: ag.value, region: R.agencies[ag.value] ? R.agencies[ag.value][0] : '' }));
        toast('고침');
      };
      ti.addEventListener('change', saveEdit); ag.addEventListener('change', saveEdit);
      dl.appendChild(el('dt', null, '제목')); dl.appendChild(el('dd')).appendChild(ti);
      dl.appendChild(el('dt', null, '기관')); dl.appendChild(el('dd')).appendChild(ag);
    } else {
      dl.appendChild(el('dt', null, '기관')); dl.appendChild(el('dd', null, [agencyName(i.agency), regionName(i.region), topicName(i.topic)].filter(Boolean).join(' · ')));
    }
    if (i.url) { dl.appendChild(el('dt', null, '주소')); var dd = el('dd'), a = el('a', null, i.url); a.href = i.url; a.target = '_blank'; a.rel = 'noopener'; dd.appendChild(a); dl.appendChild(dd); }
    b.appendChild(dl);
    if (i.added && APP.canWrite) {
      var del = button('btn small', '삭제', 'trash'), armed = false;
      del.addEventListener('click', function () {
        if (!armed) { armed = true; del.lastChild.textContent = '삭제 확인'; return; }
        closeSheet(); write('added', i.key, null); toast('삭제함');
      });
      b.appendChild(el('div', 'acts')).appendChild(del);
    }
    return b;
  }
  function openSheet(i) {
    if (!OPEN && !$('addbox').classList.contains('on')) lastFocus = document.activeElement;
    OPEN = i;
    var h = $('s-head'); h.replaceChildren(); head(h, i);
    $('s-title').textContent = i.title;
    var meta = $('s-meta'); meta.replaceChildren(prioTag(i), statusLine(i));   // 카드와 같은 줄: 다음으로 넘기며 볼 때 등급 · 일정 · 유형이 스크롤 없이 보인다
    if (i.scoped) meta.insertBefore(el('span', 'tag', '범위 밖'), meta.lastChild);
    var body = $('s-body'), keep = body.scrollTop, same = body.dataset.key === i.key; body.dataset.key = i.key;
    var a = document.activeElement, tri = same && a && a.classList.contains('stb') && body.contains(a);   // 검토 버튼을 누른 뒤 다시 그려도 초점을 그 자리에 둔다
    // 검토가 맨 위: 소식마다 굴려 내려가지 않고 표시한다 (2026-12-01 실제 54건으로 재 보니 검토 칸이 화면 아래 1205px 에 있었다)
    body.replaceChildren.apply(body, [APP.db ? triageBlock(i) : null, summaryBlock(i), datesBlock(i), todoBlock(i), changeBlock(i), scoreBlock(i), sourceBlock(i)].filter(Boolean));
    body.scrollTop = same ? keep : 0;
    if (tri) { var on = body.querySelector('.stb[aria-pressed="true"]'); if (on) on.focus(); }
    var g = $('s-go'); g.hidden = !i.url; if (i.url) g.href = i.url; else g.removeAttribute('href');
    $('s-copy').hidden = !i.url;
    syncMarks(); syncStep();
    var sh = $('sheet'); sh.inert = false; sh.classList.add('on'); $('scrim').classList.add('on'); behind(true);
    markSelected(); if (!same) $('s-x').focus();
  }
  function behind(on) { document.querySelector('.app').inert = on; }   // 서랍 · 추가 창이 열린 동안 뒤 화면은 Tab · 클릭이 닿지 않는다
  var STEP = null;                    // 열린 소식이 목록에 있던 마지막 자리 { key, at }
  function stepNow() {                // 지금 목록에서 열린 소식의 자리와 이전 · 다음
    var p = stepPlace(SHOWN.map(function (i) { return i.key; }), OPEN ? OPEN.key : '', STEP);
    if (p.at >= 0) STEP = { key: OPEN.key, at: p.at };
    return p;
  }
  function syncStep() {               // 서랍 바닥의 "n / N" · 이전 · 다음. 목록에 없는 소식(맨 위 카드로 연 지난 소식 등)이면 꺼 둔다
    var p = stepNow();                // 검토 표시로 목록에서 빠진 소식은 "– / N": 이전 · 다음은 빠진 자리에서 이어 간다
    $('s-pos').textContent = p.at >= 0 ? (p.at + 1) + ' / ' + SHOWN.length : p.gone ? '– / ' + SHOWN.length : '';
    $('s-prev').disabled = p.prev < 0; $('s-next').disabled = p.next < 0;
  }
  function stepSheet(dir) {           // 서랍을 닫지 않고 목록의 앞 · 뒤 소식으로
    var p = stepNow(), to = SHOWN[dir < 0 ? p.prev : p.next], had = document.activeElement;
    if (!to) return;
    openSheet(to);
    if (had && (had.id === 's-prev' || had.id === 's-next') && !had.disabled) had.focus();   // 같은 버튼을 이어서 누를 수 있게
  }
  function syncMarks() {
    if (!OPEN) return;
    var m = mark(OPEN.key), s = $('s-star'), b = $('s-brief'), br = inBrief(OPEN.key);
    s.classList.toggle('on', !!m.star); s.setAttribute('aria-pressed', String(!!m.star));
    s.setAttribute('aria-label', m.star ? '저장 해제' : '저장'); s.title = m.star ? '저장 해제' : '저장';
    b.classList.toggle('on', br); b.setAttribute('aria-pressed', String(br)); b.lastChild.textContent = br ? '브리핑에 있음' : '브리핑에 넣기';
  }
  function syncSheet() {              // 기록이 바뀌면 열린 서랍도 맞춘다. 입력 중인 칸은 건드리지 않는다
    if (!OPEN) return;
    var cur = ITEMS.filter(function (i) { return i.key === OPEN.key; })[0];
    if (!cur) { closeSheet(); return; }
    var a = document.activeElement, inside = a && $('s-body').contains(a);
    if (inside && (a.tagName === 'TEXTAREA' || a.type === 'text')) { OPEN = cur; syncMarks(); return; }
    openSheet(cur);
    if (inside && a.id && $(a.id)) $(a.id).focus();
  }
  function closeSheet() {
    if (!OPEN) return;
    OPEN = null; STEP = null; var sh = $('sheet'); sh.classList.remove('on'); sh.inert = true; delete $('s-body').dataset.key;
    $('scrim').classList.remove('on'); behind(false); markSelected();
    if (lastFocus && document.contains(lastFocus)) lastFocus.focus();
  }
  function markSelected() {
    document.querySelectorAll('.card').forEach(function (c) {   // 묶인 소식이 열려 있으면 그 묶음의 카드를 표시
      c.classList.toggle('sel', !!OPEN && (c.dataset.key === OPEN.key || (' ' + (c.dataset.more || '') + ' ').indexOf(' ' + OPEN.key + ' ') >= 0));
    });
  }

  // ---------- Claude 요약 (선택 기능. 공지 제목 · 본문만 보낸다) ----------
  function summarize(title, body) {
    var prompt = '다음은 의약품 규제기관 공지임. 바이오시밀러 인허가 담당자가 읽을 한국어 요약을 3줄로 작성. ' +
      '각 줄 60자 이내, 번호 · 머리표 없이 줄바꿈으로 구분. 공지에 없는 내용은 추가하지 않음. 요약만 출력.\n\n제목: ' + title + '\n본문: ' + (body || '(본문 없음)');
    return APP.sample(prompt, { modelTier: 'quick' }).then(function (r) {
      return String(r && r.text || '').split(/\n+/).map(function (s) { return s.replace(/^\s*(?:[-•·]|\d{1,2}[.)])\s*/, '').trim(); }).filter(Boolean).slice(0, 3).join('\n');
    });
  }
  function sampleFailed(e) {
    var code = e && e.code;
    if (code === 'not_granted') { APP.sample = null; $('a-sum').hidden = true; toast('Claude 연결 꺼짐 · 요약 직접 입력'); }
    else toast(code === 'rate_limited' ? '요약 요청이 많음 · 잠시 뒤 다시' : '요약 실패 (' + (code || '오류') + ') · 직접 입력');
  }

  // ---------- 소식 추가 ----------
  var ADD = { bulk: null, koSrc: 'manual', last: '' }, ADD_KEEP = 600;   // 붙여넣은 본문은 앞 600자만 남긴다 (미리보기도 남길 글로 분류한다)
  function addRead() {
    var p = parsePaste($('a-paste').value), name = $('a-name').value.trim();
    return { parsed: p, url: p.urls[0] ? p.urls[0].url : '', title: name || (p.urls[0] && p.urls[0].title) || p.body.split('\n')[0].slice(0, 200) || '', body: p.body };
  }
  function addPreview() {
    var a = addRead(), box = $('a-preview'), sel = $('a-agency');
    var auto = (a.url ? RX.agencyFromUrl(a.url) : '') || RX.agencyFromText(a.title + '\n' + a.body);   // 주소의 사이트 → 원문에 먼저 나오는 기관 → 지난번 기관
    if (!sel.dataset.touched) sel.value = a.parsed.bulk ? '' : auto || ADD.last;   // 여러 건은 건마다 정한다. 기관 칸은 못 정한 건에만 쓰므로 고르기 전에는 비워 둔다
    ADD.bulk = a.parsed.bulk ? a.parsed.urls : null;
    $('a-name').placeholder = ADD.bulk ? '' : a.title;   // 제목 칸을 비워 두면 쓰일 제목 (원문의 첫 줄)
    $('a-save').textContent = ADD.bulk ? ADD.bulk.length + '건 추가' : '추가';
    box.replaceChildren(); $('a-err').replaceChildren();
    if (ADD.bulk) {
      box.appendChild(el('span', 'tag info', '주소 ' + ADD.bulk.length + '건'));
      var unknown = sel.value ? 0 : ADD.bulk.filter(function (u) { return !(RX.agencyFromUrl(u.url) || RX.agencyFromText(u.title)); }).length;
      if (unknown) box.appendChild(el('span', 'tag', '기관 미확인 ' + unknown + '건'));   // 기관 칸에서 고르면 이 건들에 들어간다
      return;
    }
    if (!a.title && !a.body) { box.appendChild(el('span', 'who', '붙여넣으면 분류 표시')); return; }
    var region = sel.value && R.agencies[sel.value] ? R.agencies[sel.value][0] : '', c = RX.classify(a.title, RX.keepBody(a.title, a.body, ADD_KEEP), region, a.url);
    box.appendChild(el('span', 'tag ' + c.priority, PRIO[c.priority] + ' ' + c.score));
    box.appendChild(el('span', 'tag', topicName(c.topic)));
    if (!c.molecules.length && !c.biosimilar && RX.outOfScope(a.title, a.url)) box.appendChild(el('span', 'tag', '범위 밖'));
    c.subjects.forEach(function (s) { box.appendChild(el('span', 'tag', s)); });
    c.molecules.forEach(function (m) { box.appendChild(el('span', 'tag', m)); });
    if (c.comment_due) box.appendChild(el('span', 'tag info', '의견 마감 ' + c.comment_due));
    if (c.effective) box.appendChild(el('span', 'tag info', '시행 ' + c.effective));
  }
  function addError(text, i) {
    var e = $('a-err'); e.replaceChildren(el('span', null, text));
    if (i) { var b = button('btn small', '열기'); b.addEventListener('click', function () { closeAdd(); openSheet(i); }); e.appendChild(b); }
  }
  function newKey() { return 'a' + Date.now().toString(16) + Math.floor(Math.random() * 0xffff).toString(16); }
  function addDoc(title, url, body, agency, ko, koSrc) {
    var key = newKey();
    write('added', key, { title: title.slice(0, 300), url: url, summary: RX.keepBody(title, body, ADD_KEEP), agency: agency, region: R.agencies[agency] ? R.agencies[agency][0] : '',
      published: TODAY, found: TODAY, by: APP.me, at: new Date().toISOString() });
    if (ko) setNote(key, { ko: ko, koSrc: koSrc });
    return key;
  }
  function addSave() {
    var a = addRead(), agency = $('a-agency').value;
    function dup(url) { return ITEMS.filter(function (i) { return i.url && i.url === url; })[0]; }
    if (ADD.bulk) {
      var n = 0;
      ADD.bulk.forEach(function (u) { if (!dup(u.url)) { addDoc(u.title || u.url.replace(/^https?:\/\//, ''), u.url, '', RX.agencyFromUrl(u.url) || RX.agencyFromText(u.title) || agency, '', ''); n++; } });   // 기관: 주소 → 제목 → 기관 칸
      closeAdd(); toast(n + '건 추가' + (n < ADD.bulk.length ? ' · 이미 있는 ' + (ADD.bulk.length - n) + '건 제외' : '')); go('new'); return;
    }
    if (!a.title) return addError('제목 없음 · 제목이나 원문 필요');
    if (a.url && dup(a.url)) return addError('이미 있는 소식', dup(a.url));
    if (!agency) return addError('기관 미확인 · 기관 선택 필요');
    var key = addDoc(a.title, a.url, a.body, agency, $('a-ko').value.trim(), ADD.koSrc);
    try { localStorage.setItem('regradar-last-agency', agency); } catch (e) { /* 기억 못 해도 추가는 됨 */ }
    closeAdd(); toast('추가함'); clearFilters(); state.q = ''; $('f-q').value = ''; OPEN_NEXT = key; go('new');
  }
  function openAdd() {
    if (!RX) return;
    closeSheet(); closeMenu(); lastFocus = document.activeElement;
    ['a-paste', 'a-name', 'a-ko'].forEach(function (id) { $(id).value = ''; });
    var sel = $('a-agency'); sel.replaceChildren(); option(sel, '', '자동 (주소 · 원문으로 판정)');
    Object.keys(R.agencies).forEach(function (k) { option(sel, k, k === R.agencies[k][1] ? k : k + ' · ' + R.agencies[k][1]); });
    delete sel.dataset.touched; ADD.koSrc = 'manual'; ADD.last = ''; $('a-ko-src').hidden = true;
    try { var last = localStorage.getItem('regradar-last-agency'); if (last && R.agencies[last]) ADD.last = last; } catch (e) { /* 없으면 자동 */ }
    $('a-sum').hidden = !APP.sample; addPreview();
    var box = $('addbox'); box.inert = false; box.classList.add('on'); $('scrim').classList.add('on'); behind(true); $('a-paste').focus();
  }
  function closeAdd() {
    var box = $('addbox'); if (!box.classList.contains('on')) return;
    box.classList.remove('on'); box.inert = true; $('scrim').classList.remove('on'); behind(false);
    if (lastFocus && document.contains(lastFocus)) lastFocus.focus();
  }

  // ---------- 주간 브리핑 ----------
  function briefItems() {
    return ITEMS.filter(function (i) { return inBrief(i.key); }).sort(function (a, b) { return briefSort(a, b, CFG); });
  }
  function metaLine(i) {
    var m = [topicName(i.topic), '영향도 ' + PRIO[i.priority] + ' ' + i.score + '점'];
    if (i.cd) m.push('의견 마감 ' + i.cd + ' (' + ddayText(i.cd, TODAY) + ')');
    if (i.ed) m.push('시행 ' + i.ed + ' (' + ddayText(i.ed, TODAY) + ')');
    if (!i.cd && !i.ed) m.push((i.added ? '추가 ' : i.date_estimated ? '수집 ' : '게시 ') + i.published);
    return m.join(' · ');
  }
  function topLine(i) {
    return '[' + i.agency + '] ' + i.title + ' (' + (i.due ? DUE[i.due.kind] + ' ' + i.due.date + ' · ' + ddayText(i.due.date, TODAY) : PRIO[i.priority] + ' ' + i.score + '점') + ')';
  }
  function briefModel() {
    var rows = briefItems(), w = weekRange(TODAY), by = {}, groups = [];
    rows.forEach(function (i) { (by[i.agency] = by[i.agency] || []).push(i); });
    Object.keys(by).forEach(function (a) {
      groups.push({ name: agencyName(a) === a ? a : a + ' · ' + agencyName(a), items: by[a], rows: by[a].map(function (i) {
        return { title: i.title, meta: metaLine(i), summary: note(i.key).ko || '', todo: [i.owner, i.action].filter(Boolean).join(' · '), url: i.url };
      }) });
    });
    return { rows: rows, head: '[규제 동향 주간 브리핑] ' + w[0] + ' ~ ' + w[1] + ' · ' + rows.length + '건', week: w, top: rows.slice(0, 3).map(topLine), groups: groups };
  }
  function drawBrief() {
    var m = briefModel(), paper = $('brief-paper'); paper.replaceChildren();
    $('brief-count').textContent = m.rows.length + '건 · ' + m.week[0] + ' ~ ' + m.week[1];
    ['b-mail', 'b-tsv'].forEach(function (id) { $(id).disabled = !m.rows.length; });
    $('b-csv').hidden = !canSave('csv') || !m.rows.length;
    $('b-ics').hidden = !canSave('ics') || !m.rows.some(function (i) { return i.cd || i.ed; });
    var pb = $('b-print'); pb.hidden = !m.rows.length || (IN_APP && !canSave('html')); pb.lastChild.textContent = IN_APP ? '인쇄용 파일' : '인쇄';
    if (!m.rows.length) { paper.appendChild(el('div', 'empty', '브리핑에 넣은 소식 없음 · 카드의 책갈피로 저장')); return; }
    paper.appendChild(el('h2', null, '규제 동향 주간 브리핑 ' + m.week[0] + ' ~ ' + m.week[1]));
    var ol = el('ol'); m.top.forEach(function (t) { ol.appendChild(el('li', null, t)); }); paper.appendChild(ol);
    m.groups.forEach(function (g) {
      var sec = el('div'), h = el('h3', null, g.name); h.appendChild(el('span', 'cnt tn', g.rows.length + '건')); sec.appendChild(h);
      g.items.forEach(function (i, n) {
        var r = g.rows[n], d = el('div', 'bitem'), t = button('t', r.title); t.addEventListener('click', function () { openSheet(i); });
        var x = button('tag x', '빼기'); x.addEventListener('click', function () { toggleBrief(i); });
        d.appendChild(t); d.appendChild(x); d.appendChild(el('div', 'm tn', r.meta));
        if (r.summary) d.appendChild(el('div', 's', r.summary));
        if (r.todo) d.appendChild(el('div', 'm', '할 일 ' + r.todo));
        if (r.url) { var u = el('div', 'm'), a = el('a', null, r.url); a.href = r.url; a.target = '_blank'; a.rel = 'noopener'; u.appendChild(a); d.appendChild(u); }
        sec.appendChild(d);
      });
      paper.appendChild(sec);
    });
  }
  function esc(s) { return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;'); }
  function briefHtml(m) {             // 인쇄용 한 장 (아티팩트에서는 인쇄 창을 못 열어 파일로 저장)
    var h = ['<!' + 'doctype html><html lang="ko"><head><meta charset="utf-8"><title>' + esc(m.head) + '</title><style>body{font:14px/1.6 system-ui,sans-serif;margin:32px;color:#111}',
      'h1{font-size:20px}h2{font-size:15px;border-bottom:1px solid #999;padding-bottom:4px;margin-top:22px}p{margin:2px 0}.m{color:#444;font-size:12.5px}.i{margin:10px 0}</style></head><' + 'body>',
      '<h1>' + esc(m.head) + '</h1><ol>' + m.top.map(function (t) { return '<li>' + esc(t) + '</li>'; }).join('') + '</ol>'];
    m.groups.forEach(function (g) {
      h.push('<h2>' + esc(g.name) + ' (' + g.rows.length + '건)</h2>');
      g.rows.forEach(function (r) {
        h.push('<div class="i"><p><b>' + esc(r.title) + '</b></p><p class="m">' + esc(r.meta) + '</p>' + (r.summary ? '<p>' + esc(r.summary).replace(/\n/g, '<br>') + '</p>' : '') +
          (r.todo ? '<p class="m">할 일 ' + esc(r.todo) + '</p>' : '') + (r.url ? '<p class="m">' + esc(r.url) + '</p>' : '') + '</div>');
      });
    });
    return h.join('') + '</' + 'body></html>';
  }

  // ---------- 알림 규칙 · 수집 상태 ----------
  function panel(title, chip) { var p = el('div', 'panel'), h = el('h2', null, title); if (chip) h.appendChild(el('span', 'tag', chip)); p.appendChild(h); return p; }
  function table(heads, rows, numCols) {
    var w = el('div', 'tablewrap'), t = el('table'), tr = el('tr'); heads.forEach(function (x) { tr.appendChild(el('th', null, x)); });
    t.appendChild(el('thead')).appendChild(tr); var tb = t.appendChild(el('tbody'));
    rows.forEach(function (r) { var x = el('tr'); r.forEach(function (c, n) { x.appendChild(el('td', (numCols || []).indexOf(n) >= 0 ? 'num' : null, c)); }); tb.appendChild(x); });
    w.appendChild(t); return w;
  }
  function drawRules() {
    var box = $('rules-body'); box.replaceChildren();
    if (!R) { box.appendChild(el('div', 'empty', '규칙 정보 없음 · 저장소의 config/watchlist.toml 확인')); return; }
    var tc = counts(ITEMS, 'topic'), p1 = panel('먼저 볼 것', '맨 위 카드 3건');
    p1.appendChild(table(['순서', '조건'], [['1', '높음 · 임박 (남은 날 적은 순)'], ['2', '높음 (점수순)'], ['3', '보통 · 임박']]));
    p1.appendChild(table(['임박 기준', '일'], [['의견 마감', CFG.comment_soon_days], ['시행', CFG.effective_soon_days], ['보관 (확인 후)', CFG.archive_after_days]], [1]));
    var p2 = panel('영향도 점수', '유형 + 시장 + 성분 ' + '+' + R.bonus.molecule + ' + 바이오시밀러 +' + R.bonus.biosimilar);
    p2.appendChild(table(['기준', '점수'], [['높음', R.thresholds.high + ' 이상'], ['보통', R.thresholds.medium + ' 이상'], ['낮음', '그 아래']]));
    p2.appendChild(table(['시장', '가중치'], Object.keys(R.regions).map(function (k) { return [regionName(k), R.regions[k]]; }).concat([['그 밖', 1]]), [1]));
    var p3 = panel('문서 유형', '제목의 단어 규칙 · radar/classify.py');
    p3.appendChild(table(['유형', '가중치', '담당', '권장 조치', '건수'], Object.keys(R.topics).map(function (t) {
      return [topicName(t), R.topics[t][0], R.topics[t][1], R.topics[t][2], tc[t] || 0];
    }), [1, 4]));
    var p4 = panel('주제 단어', '점수에 안 씀');
    p4.appendChild(table(['주제', '단어'], Object.keys(R.subjects).map(function (s) { return [s, R.subjects[s].join(', ')]; })));
    var sc = R.scope || {}, p5 = panel('범위 밖', '유형을 기타로 · 성분 · 바이오시밀러 언급 시 제외');
    p5.appendChild(table(['구분', '값'], [['제목 단어', (sc.exclude_title || []).join(', ')], ['주소', (sc.exclude_url || []).join(', ')], ['피드 분류', (sc.exclude_section || []).join(', ')]]));
    var cols = el('div', 'cols'); cols.appendChild(p1); cols.appendChild(p2);
    box.appendChild(cols); box.appendChild(p3); box.appendChild(p5); box.appendChild(p4);
  }
  function drawFeeds() {
    var tb = $('feeds'), failed = D.feeds.filter(function (f) { return f.status === 'failed'; }).length;
    $('feeds-sub').textContent = (D.feeds.length ? '출처 ' + D.feeds.length + '곳' + (failed ? ' · 실패 ' + failed : '') + ' · ' : '') + '마지막 확인 ' + kst(D.built_at) +
      (D.schedule ? ' · 정기 ' + D.schedule : '') + (lateText() ? ' · ' + lateText() : '');
    if (!D.feeds.length) {
      var tr = el('tr'), td = el('td', null, D.mode === 'synthetic' ? '합성 데이터 실행 · 피드 기록 없음' : '기록 없음');
      td.colSpan = 7; tr.appendChild(td); tb.appendChild(tr); return;
    }
    D.feeds.forEach(function (f) {
      var tr = el('tr');
      tr.appendChild(el('td', null, f.agency)); tr.appendChild(el('td', null, f.kind)); tr.appendChild(el('td', 'host', f.host));
      tr.appendChild(el('td', 'st ' + f.status, STATUS[f.status] || f.status));
      tr.appendChild(el('td', 'num', f.items)); tr.appendChild(el('td', 'num', f.skipped)); tr.appendChild(el('td', null, f.error));
      tb.appendChild(tr);
    });
  }

  // ---------- 고정 부분 · 조작 ----------
  function msg(text) { $('app-msg').textContent = text; $('apptools').hidden = false; toast(text); }
  function openMenu() { document.body.classList.add('menuopen'); $('mclose').focus(); }
  function closeMenu() { document.body.classList.remove('menuopen'); }
  var THEMES = ['system', 'light', 'dark'];
  function applyTheme(t) {
    state.theme = THEMES.indexOf(t) < 0 ? 'system' : t;
    if (state.theme === 'system') document.documentElement.removeAttribute('data-theme');
    else document.documentElement.setAttribute('data-theme', state.theme);
    $('theme').querySelectorAll('button').forEach(function (b) { b.setAttribute('aria-pressed', String(b.dataset.themeSet === state.theme)); });
  }
  var PREFS = ['seg', 'agency', 'region', 'topic', 'subject', 'status', 'sort', 'theme', 'lows'];
  function savePrefs() {              // 거르기 · 정렬 · 테마는 새로고침해도 유지 (이 브라우저에만)
    var o = {}; PREFS.forEach(function (k) { o[k] = state[k]; });
    try { localStorage.setItem('regradar-ui', JSON.stringify(o)); } catch (e) { /* 저장이 막힌 브라우저: 이번 화면에만 적용 */ }
  }
  function loadPrefs() {
    try { var o = JSON.parse(localStorage.getItem('regradar-ui') || '{}') || {}; PREFS.forEach(function (k) { if (typeof o[k] === 'string') state[k] = o[k]; }); }
    catch (e) { /* 처음이거나 저장이 막힘: 기본값 */ }
    if (!SORTS[state.sort]) state.sort = 'score';
  }
  function controls() {
    document.querySelectorAll('[data-icon]').forEach(function (n) { n.prepend(icon(n.dataset.icon)); });
    document.querySelectorAll('[data-icon-after]').forEach(function (n) { n.appendChild(icon(n.dataset.iconAfter)); });
    var q = $('f-q');
    q.addEventListener('input', function () { state.q = q.value.trim().toLowerCase(); state.limit = 30; if (LISTS[state.view]) render(); else go('new'); });
    [['f-agency', 'agency'], ['f-region', 'region'], ['f-topic', 'topic'], ['f-status', 'status'], ['f-sort', 'sort']].forEach(function (p) {
      $(p[0]).addEventListener('change', function () { state[p[1]] = $(p[0]).value; state.limit = 30; savePrefs(); render(); });
    });
    $('f-clear').addEventListener('click', function () { clearFilters(); render(); });
    $('x-tsv').addEventListener('click', function () { copyText(tsvText(exportRows(SHOWN)), SHOWN.length + '건 복사 · Excel 에 붙여넣기'); });
    $('x-csv').addEventListener('click', function () { saveFile('regradar-' + TODAY + '.csv', csvText(exportRows(SHOWN)), 'text/csv'); });
    $('hero-prev').addEventListener('click', function () { heroAt = (heroAt + HERO.length - 1) % HERO.length; heroOpen = false; drawHero(); });
    $('hero-next').addEventListener('click', function () { heroAt = (heroAt + 1) % HERO.length; heroOpen = false; drawHero(); });
    $('hero-more').addEventListener('click', function () { heroOpen = !heroOpen; drawHero(); });
    $('stale').addEventListener('click', function () { go('feeds'); });
    $('hero-open').addEventListener('click', function () { if (HERO[heroAt]) openSheet(HERO[heroAt].item); });
    $('s-x').addEventListener('click', closeSheet);
    $('s-star').addEventListener('click', function () { if (OPEN) toggleStar(OPEN); });
    $('s-brief').addEventListener('click', function () { if (OPEN) toggleBrief(OPEN); });
    $('s-copy').addEventListener('click', function () { if (OPEN) copyText(OPEN.url, '링크 복사'); });
    $('s-prev').addEventListener('click', function () { stepSheet(-1); });
    $('s-next').addEventListener('click', function () { stepSheet(1); });
    $('scrim').addEventListener('click', function () { closeAdd(); closeSheet(); closeMenu(); });
    $('mmenu').addEventListener('click', openMenu); $('mclose').addEventListener('click', closeMenu);
    $('add-open').addEventListener('click', openAdd); $('a-x').addEventListener('click', closeAdd); $('a-cancel').addEventListener('click', closeAdd);
    $('a-save').addEventListener('click', addSave);
    $('a-form').addEventListener('submit', function (e) { e.preventDefault(); addSave(); });
    ['a-paste', 'a-name'].forEach(function (id) { $(id).addEventListener('input', addPreview); });
    $('a-agency').addEventListener('change', function () { $('a-agency').dataset.touched = '1'; addPreview(); });
    $('a-ko').addEventListener('input', function () { ADD.koSrc = 'manual'; $('a-ko-src').hidden = true; });
    $('a-sum').addEventListener('click', function () {
      var a = addRead(), b = $('a-sum');
      if (!a.title && !a.body) return addError('요약할 내용 없음 · 제목이나 원문 필요');
      b.disabled = true; b.textContent = '만드는 중';
      summarize(a.title, a.body).then(function (text) {
        if (text) { $('a-ko').value = text; ADD.koSrc = 'claude'; $('a-ko-src').hidden = false; } else toast('요약 없음 · 직접 입력');
      }, sampleFailed).then(function () { b.disabled = false; b.textContent = '요약 만들기'; });
    });
    $('b-mail').addEventListener('click', function () { var m = briefModel(); copyText(briefText(m.head, m.top, m.groups), '브리핑 복사 · 메일에 붙여넣기'); });
    $('b-tsv').addEventListener('click', function () { var m = briefModel(); copyText(tsvText(exportRows(m.rows)), m.rows.length + '건 복사 · Excel 에 붙여넣기'); });
    $('b-csv').addEventListener('click', function () { saveFile('regradar-briefing-' + TODAY + '.csv', csvText(exportRows(briefModel().rows)), 'text/csv'); });
    $('b-ics').addEventListener('click', function () {
      var ev = []; briefModel().rows.forEach(function (i) { if (i.cd) ev.push(dueEvent(i, 'comment', i.cd)); if (i.ed) ev.push(dueEvent(i, 'effective', i.ed)); });
      saveFile('regradar-briefing-' + TODAY + '.ics', icsText(ev, stamp()), 'text/calendar');
    });
    $('b-print').addEventListener('click', function () {
      if (IN_APP) saveFile('regradar-briefing-' + TODAY + '.html', briefHtml(briefModel()), 'text/html'); else window.print();
    });
    document.addEventListener('keydown', function (e) {
      var typing = /^(INPUT|TEXTAREA|SELECT)$/.test((e.target && e.target.tagName) || '');
      if (e.key === '/' && !typing && !e.ctrlKey && !e.metaKey) { e.preventDefault(); $('f-q').focus(); return; }
      if ((e.key === 'ArrowLeft' || e.key === 'ArrowRight') && OPEN && !typing && !e.altKey && !e.ctrlKey && !e.metaKey && !$('addbox').classList.contains('on')) {
        e.preventDefault(); stepSheet(e.key === 'ArrowLeft' ? -1 : 1); return;    // ← → : 서랍의 이전 · 다음
      }
      if (e.key !== 'Escape') return;
      if ($('addbox').classList.contains('on')) closeAdd(); else if (OPEN) closeSheet(); else if (document.body.classList.contains('menuopen')) closeMenu();
      else if (document.activeElement === $('f-q')) $('f-q').blur();
    });
    window.addEventListener('hashchange', function () { fromHash(); state.limit = 30; closeSheet(); render(); window.scrollTo(0, 0); openNext(); });
    $('env-run').addEventListener('click', function () { APP.ready.then(runEnv); });
    $('theme').querySelectorAll('button').forEach(function (b) { b.addEventListener('click', function () { applyTheme(b.dataset.themeSet); savePrefs(); }); });
    var narrow = window.matchMedia('(max-width: 768px)');           // 좁은 화면에서는 테마 3칸을 메뉴 안으로 (상단은 메뉴 + 검색 한 줄)
    function placeTheme() { (narrow.matches ? $('theme-slot') : $('theme-top')).appendChild($('theme')); }
    placeTheme(); narrow.addEventListener('change', placeTheme);
    $('x-csv').hidden = !canSave('csv');
  }
  function lateText() { return D.mode === 'live' ? staleText(D.built_at, Date.now(), D.stale_hours) : ''; }   // 정기 수집이 멈췄는지
  function header() {
    $('demo-chip').hidden = D.mode !== 'synthetic';
    var sv = D.series || [], sl = $('series'); sl.hidden = !sv.length; sl.replaceChildren();   // 같은 시리즈의 다른 도구로 가는 줄. 이 도구는 굵게(링크 아님)
    if (sv.length) sl.appendChild(document.createTextNode('시리즈 '));
    sv.forEach(function (s, n) {
      if (n) sl.appendChild(document.createTextNode(' · '));
      if (/^https:\/\//.test(s[1] || '')) { var a = el('a', null, s[0]); a.href = s[1]; a.target = '_blank'; a.rel = 'noopener'; sl.appendChild(a); }
      else sl.appendChild(el('b', null, s[0]));
    });
    var late = lateText(), sb = $('stale'); sb.hidden = !late; sb.textContent = late;
    $('fresh').textContent = '마지막 확인 ' + kst(D.built_at) + (D.feeds.length ? ' · 출처 ' + D.feeds.length + '곳' : '');
    $('foot').textContent = 'RegRadar · 실행 ' + D.runs + '회 누적 · 마지막 실행일 ' + D.last_run + ' · ' +
      (D.mode === 'synthetic' ? '시연용 합성 데이터' : '제목 · 링크 출처: 각 기관 공개 피드');
  }

  // ---------- 아티팩트 앱 기능: 팀 기록, 지금 수집, 앱 설치 ----------
  function loadNames() {
    if (!APP.user) return;
    var ids = {}; Object.keys(S.triage).forEach(function (k) { if (S.triage[k].by) ids[S.triage[k].by] = 1; });
    var list = Object.keys(ids).filter(function (x) { return !(x in APP.names); });
    if (!list.length) return;
    APP.user.profiles(list).then(function (ps) {
      list.forEach(function (x) { APP.names[x] = (ps && ps[x] && ps[x].name) || ''; });
      syncSheet();
    }).catch(noteOff('팀원 이름'));          // 이름을 못 불러오면 '팀원' 으로 표시
  }
  function watch(kind, col) {
    S[kind] = {};
    col.onSnapshot(function (snap) {
      var m = {}; snap.docs.forEach(function (doc) { m[doc.id] = doc.data() || {}; });
      S[kind] = m; APP.loaded = true; changed(kind); if (kind === 'triage') loadNames();
    }, function (e) { APP.loaded = true; render(); toast('팀 기록 불러오기 실패 (' + (e && e.code || '오류') + ') · 새로고침'); });
  }
  function startDb(db) {
    var local = readLocal(); APP.db = db;
    var fs = $('f-status'); option(fs, '', '전체'); Object.keys(TRI_LABEL).forEach(function (k) { option(fs, k, TRI_LABEL[k]); });
    $('f-status-label').hidden = false;
    ['triage', 'notes', 'added'].forEach(function (k) { watch(k, db.collection(k)); });
    if (APP.me && APP.canWrite) watch('marks', db.collection('data/users/' + APP.me)); else S.marks = local.marks || {};
    setTimeout(function () { if (!APP.loaded) { APP.loaded = true; render(); toast('팀 기록 응답 없음 · 새로고침'); } }, 10000);
    rebuild(); render();
  }
  function recordCollect(ok, code, detail) {   // 누른 결과를 팀 기록(diag/collect)에 남긴다. 버튼이 안 될 때 이유를 화면 밖에서 읽을 수 있게
    if (!APP.db || !APP.canWrite) return;
    var doc = { at: new Date().toISOString(), by: APP.me, ok: ok, code: code, detail: String(detail || '').slice(0, 200), trigger: D.app.trigger, built: D.built_at };
    Promise.resolve().then(function () { return APP.db.collection('diag').doc('collect').set(doc); })
      .catch(function (e) { toast((ok ? '수집 요청함' : '수집 요청 실패') + ' · 결과 기록 실패 (' + (e && e.code || '오류') + ')'); });
  }
  function startCollect(mcp) {
    if (!D.app || !D.app.trigger) return;
    var b = $('collect-now'); b.hidden = false;
    b.addEventListener('click', function () {
      b.disabled = true; msg('수집 요청 중');
      mcp.callTool('Claude Code Remote', 'fire_trigger', { trigger_id: D.app.trigger }).then(function () {
        msg('수집 요청함 · 5~10분 뒤 새 결과로 바뀜'); recordCollect(true, '');
      }).catch(function (e) {
        b.disabled = false;
        var code = e && e.code;
        recordCollect(false, code || '오류', e && e.message);
        if (code === 'not_granted' || code === 'consent_required') msg('Claude Code 연결 허용 필요');
        else if (code === 'blocked_by_policy' || code === 'not_in_manifest') { b.hidden = true; msg('이 계정은 지금 수집 사용 불가'); }
        else msg('수집 요청 실패 (' + (code || '오류') + ') · 정기 수집은 그대로 진행');
      });
    });
  }
  function startInstall(desktop) {
    if (!desktop || !desktop.install) return;
    desktop.install.state().then(function (s) {
      if (s !== 'available') return;
      var b = $('install-app'); b.hidden = false; $('apptools').hidden = false;
      b.addEventListener('click', function () {
        desktop.install.request().then(function (r) {
          if (r === 'installed') { b.hidden = true; msg('앱으로 설치함'); }
        }).catch(noteOff('앱 설치'));
      });
    }).catch(noteOff('앱 설치 상태'));
  }
  function startApp() {
    var c = window.claude;
    if (!c || typeof c.use !== 'function') return;          // 아티팩트 밖: 앱 기능 없이 그대로
    var jobs = [];
    jobs.push(c.use('user').then(function (u) {
      APP.user = u;
      if (!u) return null;
      return Promise.all([u.id(), u.can('data.write')]).then(function (r) {
        APP.me = r[0] || ''; if (r[1] === false) APP.canWrite = false;   // null 이면 저장을 시도해 보고 거절되면 잠금
      });
    }).catch(noteOff('사용자 정보')).then(function () { return c.use('db'); }).then(function (db) {
      if (db) startDb(db); else { APP.loaded = true; render(); }
    }).catch(function (e) { noteOff('팀 기록')(e); APP.loaded = true; render(); }));
    jobs.push(c.use('mcp').then(function (m) { if (m) { APP.mcp = m; startCollect(m); } }).catch(noteOff('지금 수집')));
    jobs.push(c.use('desktop').then(startInstall).catch(noteOff('앱 설치')));
    jobs.push(c.use('sample').then(function (s) { if (s) { APP.sample = s; syncSheet(); } }).catch(noteOff('Claude 요약')));
    jobs.push(c.use('downloads').then(function (d) { if (d) { APP.dl = d; $('x-csv').hidden = false; render(); } }).catch(noteOff('파일 내려받기')));
    APP.ready = Promise.all(jobs);
  }

  // ---------- 환경 점검: 이 화면이 열린 곳에서 실제로 되는 것. 아티팩트에서는 결과를 팀 기록(diag/last)에 남긴다 ----------
  var ENV = null;
  function checkFont() {
    function states() { var st = []; document.fonts.forEach(function (f) { if (f.family.replace(/["']/g, '') === 'Pretendard') st.push(f.status); }); return st; }
    function verdict() { var st = states(); return st.length && st.every(function (x) { return x === 'loaded'; }) ? 'loaded' : (st.join(',') || 'missing'); }
    return Promise.all([document.fonts.load('400 15px Pretendard'), document.fonts.load('700 15px Pretendard')]).then(verdict, verdict);
  }
  function checkSample() {                // 실제로 한 번 물어본다 (처음이면 허용 창이 뜬다)
    if (!APP.sample) return Promise.resolve(IN_APP ? '없음 · 요약 직접 입력' : '아티팩트에서만');
    return APP.sample('"확인" 두 글자만 답하기.', { modelTier: 'quick', cache: false }).then(function (r) {
      return r && r.text ? '응답 확인' : '응답 없음';
    }, function (e) { return '실패 (' + (e && e.code || '오류') + ')'; });
  }
  var OFF = [];                           // 켜지 못한 기능과 이유. 화면은 그 기능 없이 동작하고, 이유는 환경 점검에 보이고 점검 기록에 남는다
  function noteOff(what) {                // 기능을 켜다 난 오류를 버리지 않는다: .catch(noteOff('지금 수집'))
    return function (e) { OFF.push(what + ' (' + String(e && (e.code || e.message) || '오류').slice(0, 80) + ')'); drawEnv(); };
  }
  function checkCollect() {               // 수집을 실행하지 않고 연결과 인자 이름만 본다
    if (!APP.mcp || !D.app || !D.app.trigger) return Promise.resolve(IN_APP ? '연결 없음' : '아티팩트에서만');
    if (typeof APP.mcp.describeTool !== 'function') return Promise.resolve('연결됨');
    return APP.mcp.describeTool('Claude Code Remote', 'fire_trigger').then(function (t) {
      var props = t && t.inputSchema && t.inputSchema.properties ? Object.keys(t.inputSchema.properties) : [];
      return props.length && props.indexOf('trigger_id') < 0 ? '인자 이름 다름 (' + props.join(', ') + ')' : '연결됨' + (props.length ? ' · 인자 확인' : '');
    }, function (e) { return e && e.code === 'not_in_manifest' ? '허용 전 · 버튼을 처음 누를 때 물어봄' : '연결 안 됨 (' + (e && e.code || '오류') + ')'; });
  }
  function drawEnv() {
    var dl = $('env'); dl.replaceChildren();
    function row(label, text, bad) { dl.appendChild(el('dt', null, label)); dl.appendChild(el('dd', bad ? 'bad' : null, text)); }
    if (OFF.length) row('켜지 못한 기능', OFF.join(' · '), true);
    if (!ENV) { row('상태', '점검 전'); return; }
    var wait = '확인 중';
    row('글꼴', ENV.font === 'loaded' ? 'Pretendard 적용' : ENV.font === wait ? wait : '시스템 글꼴 (' + ENV.font + ')', ENV.font !== 'loaded' && ENV.font !== wait);
    row('기록 위치', ENV.db ? '팀 공유' + (ENV.write ? '' : ' · 보기 권한') : '이 브라우저');
    row('Claude 요약', ENV.sample, /실패|초과|없음$/.test(ENV.sample));
    row('파일 내려받기', ENV.downloads ? '가능' : ENV.inApp ? '없음 · 복사만' : '브라우저 내려받기');
    row('지금 수집', ENV.mcp, /다름|안 됨|초과/.test(ENV.mcp));
    row('점검 시각', kst(ENV.at.slice(0, 16).replace('T', ' ')));
  }
  var envQueue = Promise.resolve();
  function recordEnv() {                  // 같은 문서를 차례로 쓴다. 허용 창에서 멈춰도 그때까지의 결과는 남는다
    if (!APP.db || !APP.canWrite) return;
    var doc = JSON.parse(JSON.stringify(ENV));
    envQueue = envQueue.then(function () { return APP.db.collection('diag').doc('last').set(doc); }).then(function () {
      if (doc.stage === 'done') toast('점검 결과 기록함');
    }, function (e) { toast('점검 결과 기록 실패 (' + (e && e.code || '오류') + ')'); });
  }
  function within(p, ms, late) { return Promise.race([p, new Promise(function (r) { setTimeout(function () { r(late); }, ms); })]); }
  function runEnv() {
    var b = $('env-run'), wait = '확인 중';
    if (b.disabled) return Promise.resolve();
    b.disabled = true; b.lastChild.textContent = '점검 중';
    ENV = { at: new Date().toISOString(), by: APP.me, inApp: IN_APP, stage: 'started', hash: location.hash, font: wait, db: !!APP.db, write: APP.canWrite,
      sample: wait, downloads: !!APP.dl, mcp: wait, built: D.built_at, items: D.items.length, off: OFF.slice() };
    function step(p, key) { return p.then(function (v) { ENV[key] = v; drawEnv(); recordEnv(); }); }
    drawEnv(); recordEnv();
    return Promise.all([step(within(checkFont(), 8000, '응답 대기 초과'), 'font'),
      step(within(checkSample(), 60000, '응답 대기 초과 · 허용 창 확인'), 'sample'),
      step(within(checkCollect(), 15000, '응답 대기 초과'), 'mcp')]).then(function () {
      ENV.stage = 'done'; drawEnv(); recordEnv(); b.disabled = false; b.lastChild.textContent = '점검';
    });
  }

  var local = readLocal();
  ['notes', 'added', 'marks'].forEach(function (k) { if (local[k] && typeof local[k] === 'object') S[k] = local[k]; });
  loadPrefs(); controls(); applyTheme(state.theme); header(); drawFeeds(); drawEnv(); rebuild(); drawRules(); startApp(); fromHash(); render();
})();
</script>
"""


if __name__ == "__main__":
    sys.exit(main())
