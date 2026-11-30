"""실제 피드 시험 모니터링 1회 실행 + 현황판용 CSV 갱신.

    python scripts/trial_monitor.py                       # docs/examples/sources.real-trial.toml, 결과는 reports/trial/
    python scripts/trial_monitor.py --sources my.toml --root /tmp/trial
    python scripts/trial_monitor.py --mfds-relay          # 식약처는 GitHub Actions 중계로 (scripts/mfds_relay.py)

1) radar.cli --source live 를 실행한다 (실행일 = 오늘 KST, 최근 7일, 상태 유지로 새 공지만)
2) <root>/board/ 의 runs.csv · feeds_latest.csv · found.csv · health.csv 를 갱신한다
3) <root>/site/index.html 홈페이지를 다시 만든다 (radar.site --fragment, 아티팩트로 올리는 용도)

실제 기관 사이트에 접속하므로 기본 경로(합성 데이터)와 분리된 수동·정기 점검용 도구다.
결과에는 실제 공지 제목이 들어가므로 기본 출력 폴더 reports/ 는 .gitignore 대상이다.
"""
from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KST = timezone(timedelta(hours=9))
RUNS_HDR = ["run_at", "run_date_kst", "new_items", "high", "medium", "low",
            "feeds_ok", "feeds_unchanged", "feeds_failed", "filtered", "exit_code"]
FEEDS_HDR = ["agency", "kind", "feed", "status", "items", "filtered", "error", "checked_at"]
FOUND_HDR = ["found_at", "agency", "published", "priority", "topic", "score", "molecules", "title", "url", "id"]
HEALTH_HDR = ["agency", "zero_runs", "last_nonzero", "recent_counts"]
SCHEDULE = "매일 02:37 · 08:37 (KST)"   # 정기 수집 시각 (미국·유럽 업무 마감 뒤). 홈페이지에 그대로 보인다
STALE_HOURS = 26   # 마지막 수집이 이보다 오래되면 홈페이지가 "수집 지연" 을 띄운다. 가장 긴 정상 간격(08:37 → 다음 날 02:37, 18시간) + 한 번 놓친 만큼(6시간) + 여유 2시간


def run_radar(sources: Path, state: Path, out: Path, run_date: str, since: str) -> tuple[int, str]:
    """radar.cli 를 실제 피드 모드로 한 번 돌린다. (종료 코드, 출력) 을 돌려준다."""
    cmd = [sys.executable, "-m", "radar.cli", "--source", "live", "--sources", str(sources),
           "--date", run_date, "--since", since, "--state", str(state), "--out", str(out)]
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    return p.returncode, (p.stdout + p.stderr).strip()


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(path: Path, header: list[str], rows: list[dict]) -> None:
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=header, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def load_items(out: Path, run_date: str) -> dict:
    """items JSON 을 읽는다. 실행이 파일을 쓰기 전에 죽었으면 빈 결과로 본다."""
    path = out / f"items_{run_date}.json"
    if not path.exists():
        return {"items": [], "feeds": []}
    return json.loads(path.read_text(encoding="utf-8"))


def run_row(stamp: str, run_date: str, items: list[dict], feeds: list[dict], code: int) -> dict:
    """실행 기록 한 줄: 우선순위별 건수와 피드 결과별 건수."""
    prios = [i["priority"] for i in items]
    status = [f["status"] for f in feeds]
    return {"run_at": stamp, "run_date_kst": run_date, "new_items": len(items),
            "high": prios.count("high"), "medium": prios.count("medium"), "low": prios.count("low"),
            "feeds_ok": status.count("ok"), "feeds_unchanged": status.count("unchanged"),
            "feeds_failed": status.count("failed"), "filtered": sum(f.get("skipped", 0) for f in feeds),
            "exit_code": code}


def feed_rows(feeds: list[dict], stamp: str) -> list[dict]:
    return [{"agency": f["agency"], "kind": f["kind"], "feed": f["url"].split("://", 1)[-1][:90],
             "status": f["status"], "items": f["items"], "filtered": f.get("skipped", 0),
             "error": (f.get("error") or "")[:120], "checked_at": stamp} for f in feeds]


def merge_found(found: list[dict], items: list[dict], stamp: str) -> list[dict]:
    """처음 본 공지만 found 에 덧붙인다 (id 기준). 기존 줄은 그대로 둔다."""
    seen = {r["id"] for r in found}
    new = [{"found_at": stamp, "agency": i["agency"], "published": i["published"], "priority": i["priority"],
            "topic": i["topic"], "score": i["score"], "molecules": ";".join(i["molecules"]),
            "title": i["title"], "url": i["url"], "id": i["id"]} for i in items if i["id"] not in seen]
    return found + new


def health_rows(health_file: Path) -> list[dict]:
    state = json.loads(health_file.read_text(encoding="utf-8")) if health_file.exists() else {}
    return [{"agency": a, "zero_runs": h.get("zero_runs", 0), "last_nonzero": h.get("last_nonzero") or "",
             "recent_counts": " ".join(map(str, h.get("history", [])))} for a, h in sorted(state.items())]


def update_board(board: Path, row: dict, feeds: list[dict], items: list[dict], health_file: Path) -> None:
    """현황판 CSV 4개를 갱신한다."""
    board.mkdir(parents=True, exist_ok=True)
    stamp = row["run_at"]
    write_csv(board / "runs.csv", RUNS_HDR, read_csv(board / "runs.csv") + [row])
    write_csv(board / "feeds_latest.csv", FEEDS_HDR, feed_rows(feeds, stamp))
    write_csv(board / "found.csv", FOUND_HDR, merge_found(read_csv(board / "found.csv"), items, stamp))
    write_csv(board / "health.csv", HEALTH_HDR, health_rows(health_file))


def build_site(runs: Path, out: Path, trigger: str = "") -> None:
    """쌓인 실행 결과로 홈페이지를 다시 만든다 (radar.site, 아티팩트로 올릴 수 있게 --fragment)."""
    if any(runs.rglob("items_*.json")):
        subprocess.run([sys.executable, "-m", "radar.site", "--reports", str(runs), "--out", str(out), "--fragment",
                        "--trigger-id", trigger, "--schedule", SCHEDULE, "--stale-hours", str(STALE_HOURS)],
                       cwd=ROOT, check=True, capture_output=True, text=True)


def monitor(sources: Path, root: Path, now: datetime, trigger: str = "") -> dict:
    """한 번 실행하고 현황판을 갱신한 뒤 요약을 돌려준다."""
    run_date = now.astimezone(KST).date().isoformat()
    since = (date.fromisoformat(run_date) - timedelta(days=7)).isoformat()
    state = root / "state" / "seen.json"
    out = root / "runs" / now.strftime("%Y%m%dT%H%MZ")
    code, log = run_radar(sources, state, out, run_date, since)
    data = load_items(out, run_date)
    row = run_row(now.strftime("%Y-%m-%d %H:%M UTC"), run_date, data["items"], data.get("feeds", []), code)
    update_board(root / "board", row, data.get("feeds", []), data["items"], state.with_name("seen.health.json"))
    build_site(root / "runs", root / "site" / "index.html", trigger)
    high = [f'{i["agency"]}: {i["title"]}' for i in data["items"] if i["priority"] == "high"]
    return {**row, "high_titles": high, "log": log[-400:]}


def main(argv: list[str] | None = None) -> int:
    if sys.version_info < (3, 11):
        raise SystemExit("Python 3.11 이상이 필요합니다. docs/TUTORIAL.md 1장 '준비' 참고")
    ap = argparse.ArgumentParser(description="Real-feed trial run + board CSVs")
    ap.add_argument("--sources", type=Path, default=ROOT / "docs/examples/sources.real-trial.toml")
    ap.add_argument("--mfds-relay", action="store_true",
                    help="fetch MFDS feeds through the probe-mfds GitHub Actions workflow (needs gh)")
    ap.add_argument("--trigger-id", default="", help="scheduled task id for the home page's 'collect now' button")
    ap.add_argument("--root", type=Path, default=ROOT / "reports/trial", help="state, runs/ and board/ live here")
    args = ap.parse_args(argv)
    sources, relay = args.sources, ""
    if args.mfds_relay:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import mfds_relay
        sources, relay = mfds_relay.prepare(args.sources, args.root)
    summary = monitor(sources, args.root, datetime.now(timezone.utc), args.trigger_id)
    if relay:
        summary["relay"] = relay
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
