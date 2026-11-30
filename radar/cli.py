"""python -m radar.cli --since 2026-11-18 --out reports

기본은 합성 데이터(--source synthetic). 실제 피드는 --source live 를 줄 때만 config/sources.toml 에서 읽는다.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from datetime import date, datetime
from pathlib import Path

from .classify import classify, default_watchlist, load_watchlist
from .dedupe import SeenStore
from .errors import run_cli
from .digest import SLACK_MAX_ITEMS, to_html, to_items_json, to_markdown, to_slack
from .feedparse import KST
from .fetch import ValidatorCache, validators_path_for
from .health import SourceHealth, health_path_for
from .models import Announcement, DigestMeta
from .sources import Collected, FixtureSource, collect, load_sources
from .summarize import summarize

ROOT = Path(__file__).resolve().parents[1]
EXIT_LIVE_FAILED = 2


def today_kst() -> str:
    """실행일 기본값. 독자 기준(KST) 날짜다. GitHub Actions 러너는 UTC 라 date.today() 를 쓰면
    KST 아침 실행이 전날 날짜로 찍힌다."""
    return datetime.now(KST).date().isoformat()


class LiveRunError(RuntimeError):
    """실제 피드 실행을 계속할 수 없음 (켜진 피드 없음 / 전부 실패 / 합성 데이터 혼입)."""


def _pipeline(items: list[Announcement], wl: dict, out: Path, since: str | None, state: Path | None,
              run_date: str, use_llm: bool, meta: DigestMeta) -> list[Announcement]:
    """필터 → 중복 제거 → 분류 → 다이제스트 쓰기. 수집 방식과 무관한 공통 부분."""
    if since:
        items = [a for a in items if a.published >= since]
    retention = wl.get("dedupe", {}).get("retention_days", 90)
    store = SeenStore(state, retention_days=retention, today=run_date)
    items = [classify(a, wl) for a in store.filter_new(items)]
    summaries = summarize(items) if use_llm else {}
    low_max = wl.get("digest", {}).get("low_items_max")
    slack_max = wl.get("slack", {}).get("max_items", SLACK_MAX_ITEMS)
    _write_reports(items, out, run_date, summaries, meta, low_max, slack_max)
    if state:
        store.commit()
    return items


def _write_reports(items: list[Announcement], out: Path, run_date: str,
                   summaries: dict[str, str], meta: DigestMeta, low_max: int | None = None,
                   slack_max: int = SLACK_MAX_ITEMS) -> None:
    out.mkdir(parents=True, exist_ok=True)
    md = to_markdown(items, run_date, summaries, meta, low_max)
    (out / f"digest_{run_date}.md").write_text(md, encoding="utf-8")
    (out / f"digest_{run_date}.html").write_text(to_html(items, run_date, meta), encoding="utf-8")
    slack = json.dumps(to_slack(items, run_date, meta, slack_max), ensure_ascii=False, indent=2)
    (out / f"slack_{run_date}.json").write_text(slack, encoding="utf-8")
    items_json = json.dumps(to_items_json(items, run_date, meta), ensure_ascii=False, indent=1)
    (out / f"items_{run_date}.json").write_text(items_json, encoding="utf-8")


def run(feeds: Path, watchlist: Path, out: Path, since: str | None, state: Path | None,
        run_date: str, use_llm: bool = False) -> list:
    """합성 데이터 실행 (기본 경로)."""
    wl = load_watchlist(watchlist)
    items = FixtureSource(feeds).fetch()
    return _pipeline(items, wl, out, since, state, run_date, use_llm, DigestMeta())


def _collect_live(sources_cfg: Path, run_date: str, health: SourceHealth,
                  cache: ValidatorCache) -> tuple[Collected, DigestMeta]:
    settings, sources = load_sources(sources_cfg, cache)
    if not sources:
        raise LiveRunError(f"{sources_cfg}: no enabled sources (check terms of use, then set url and enabled = true)")
    got = collect(sources, settings.delay_seconds, fetched_on=run_date)
    if any(a.synthetic for a in got.items):
        raise LiveRunError("synthetic items found in live run")
    health.update(got.counts, run_date)
    agencies = list(dict.fromkeys(s.agency for s in sources))
    volume = health.volume_changes(settings.volume_change_factor, settings.volume_min_history)
    return got, DigestMeta("live", agencies, got.failures, health.stale(settings.stale_after_runs), volume,
                           got.skipped, got.feeds)


def run_live(sources_cfg: Path, watchlist: Path, out: Path, since: str | None, state: Path | None,
             run_date: str, use_llm: bool = False) -> tuple[list, DigestMeta]:
    """실제 피드 실행. 일부 기관이 실패해도 다이제스트를 쓰고, 전부 실패하면 쓴 뒤 LiveRunError."""
    health = SourceHealth(health_path_for(state))
    # 조건부 요청(ETag)은 --state 가 있을 때만 켠다. 304 로 빠진 공지가 이미 보낸 것임을 seen.json 이 보장하기 때문이다.
    cache = ValidatorCache(validators_path_for(state))
    got, meta = _collect_live(sources_cfg, run_date, health, cache)
    items = _pipeline(got.items, load_watchlist(watchlist), out, since, state, run_date, use_llm, meta)
    health.save()
    cache.save()
    if got.all_failed:
        raise LiveRunError(f"all sources failed: {meta.failures}")
    return items, meta


def post_slack(payload_path: Path) -> None:
    hook = os.getenv("SLACK_WEBHOOK_URL")
    if not hook:
        print("SLACK_WEBHOOK_URL not set; skipped posting (dry run).")
        return
    req = urllib.request.Request(hook, data=payload_path.read_bytes(), headers={"content-type": "application/json"})
    urllib.request.urlopen(req, timeout=20)  # noqa: S310


def iso_date(s: str) -> str:
    """--date / --since 값 검사. 경로가 깨지는 2026/11/24 같은 입력을 미리 막는다."""
    try:
        return date.fromisoformat(s).isoformat()
    except ValueError:
        raise argparse.ArgumentTypeError(f"날짜는 YYYY-MM-DD 형식이어야 합니다 (받은 값: {s})") from None


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Biosimilar regulatory radar (demo)")
    ap.add_argument("--source", choices=("synthetic", "live"), default="synthetic",
                    help="synthetic (default, demo data) or live (feeds in --sources)")
    ap.add_argument("--feeds", default=ROOT / "data/synthetic/feeds", type=Path)
    ap.add_argument("--sources", default=ROOT / "config/sources.toml", type=Path, help="live feed list")
    ap.add_argument("--watchlist", default=default_watchlist(), type=Path)
    ap.add_argument("--out", default=ROOT / "reports", type=Path)
    ap.add_argument("--since", type=iso_date, help="YYYY-MM-DD; only items published on/after this date")
    ap.add_argument("--state", type=Path, help="JSON file of already-sent items (enables cross-run dedupe)")
    ap.add_argument("--date", default=today_kst(), type=iso_date, help="run date YYYY-MM-DD (default: today in KST)")
    ap.add_argument("--llm", action="store_true", help="add one-line Korean summaries (needs ANTHROPIC_API_KEY)")
    ap.add_argument("--post", action="store_true", help="post high-priority items to Slack webhook")
    return ap


def main(argv: list[str] | None = None) -> int:
    """진입점. 없는 파일·설정 형식 오류는 traceback 대신 한국어 안내 + 종료 코드 2."""
    return run_cli(lambda: _main(argv))


def _main(argv: list[str] | None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.source == "live":
            items, meta = run_live(args.sources, args.watchlist, args.out, args.since, args.state, args.date, args.llm)
            for agency, why in sorted(meta.failures.items()):
                print(f"fetch failed: {agency} ({why})", file=sys.stderr)
        else:
            items = run(args.feeds, args.watchlist, args.out, args.since, args.state, args.date, args.llm)
    except LiveRunError as e:
        print(f"live run failed: {e}", file=sys.stderr)
        return EXIT_LIVE_FAILED
    hi = sum(a.priority == "high" for a in items)
    print(f"{len(items)} new items, {hi} high priority -> {args.out}")
    if args.post:
        post_slack(args.out / f"slack_{args.date}.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
