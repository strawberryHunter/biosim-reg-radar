"""python -m radar.cli --since 2026-11-18 --out reports"""
from __future__ import annotations

import argparse
import json
import os
import urllib.request
from datetime import date
from pathlib import Path

from .classify import classify, load_watchlist
from .dedupe import SeenStore
from .digest import to_html, to_markdown, to_slack
from .sources import FixtureSource
from .summarize import summarize

ROOT = Path(__file__).resolve().parents[1]


def run(feeds: Path, watchlist: Path, out: Path, since: str | None, state: Path | None,
        run_date: str, use_llm: bool = False) -> list:
    wl = load_watchlist(watchlist)
    items = FixtureSource(feeds).fetch()
    if since:
        items = [a for a in items if a.published >= since]
    retention = wl.get("dedupe", {}).get("retention_days", 90)
    store = SeenStore(state, retention_days=retention, today=run_date)
    items = store.filter_new(items)
    items = [classify(a, wl) for a in items]
    summaries = summarize(items) if use_llm else {}

    out.mkdir(parents=True, exist_ok=True)
    (out / f"digest_{run_date}.md").write_text(to_markdown(items, run_date, summaries), encoding="utf-8")
    (out / f"digest_{run_date}.html").write_text(to_html(items, run_date), encoding="utf-8")
    (out / f"slack_{run_date}.json").write_text(json.dumps(to_slack(items, run_date), ensure_ascii=False, indent=2), encoding="utf-8")
    if state:
        store.commit()
    return items


def post_slack(payload_path: Path) -> None:
    hook = os.getenv("SLACK_WEBHOOK_URL")
    if not hook:
        print("SLACK_WEBHOOK_URL not set; skipped posting (dry run).")
        return
    req = urllib.request.Request(hook, data=payload_path.read_bytes(), headers={"content-type": "application/json"})
    urllib.request.urlopen(req, timeout=20)  # noqa: S310


def main() -> None:
    ap = argparse.ArgumentParser(description="Biosimilar regulatory radar (demo)")
    ap.add_argument("--feeds", default=ROOT / "data/synthetic/feeds", type=Path)
    ap.add_argument("--watchlist", default=ROOT / "config/watchlist.toml", type=Path)
    ap.add_argument("--out", default=ROOT / "reports", type=Path)
    ap.add_argument("--since", help="YYYY-MM-DD; only items published on/after this date")
    ap.add_argument("--state", type=Path, help="JSON file of already-sent items (enables cross-run dedupe)")
    ap.add_argument("--date", default=date.today().isoformat())
    ap.add_argument("--llm", action="store_true", help="add one-line Korean summaries (needs ANTHROPIC_API_KEY)")
    ap.add_argument("--post", action="store_true", help="post high-priority items to Slack webhook")
    args = ap.parse_args()

    items = run(args.feeds, args.watchlist, args.out, args.since, args.state, args.date, args.llm)
    hi = sum(a.priority == "high" for a in items)
    print(f"{len(items)} new items, {hi} high priority -> {args.out}")
    if args.post:
        post_slack(args.out / f"slack_{args.date}.json")


if __name__ == "__main__":
    main()
