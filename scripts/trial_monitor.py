"""실제 피드 시험 모니터링 1회 실행 + 현황판용 CSV 갱신.

    python scripts/trial_monitor.py                       # docs/examples/sources.real-trial.toml, 결과는 reports/trial/
    python scripts/trial_monitor.py --sources my.toml --root /tmp/trial
    python scripts/trial_monitor.py --mfds-relay          # 식약처는 GitHub Actions 중계로 (scripts/mfds_relay.py)
    python scripts/trial_monitor.py --export-state b.json # 쌓인 기록을 파일 하나로 묶기 (수집 환경이 바뀌어도 이어 가게)
    python scripts/trial_monitor.py --import-state b.json # 기록이 없는 새 환경에서 묶음을 풀기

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


def build_site(runs: Path, out: Path, trigger: str = "", series: tuple[str, ...] = ()) -> None:
    """쌓인 실행 결과로 홈페이지를 다시 만든다 (radar.site, 아티팩트로 올릴 수 있게 --fragment)."""
    if any(runs.rglob("items_*.json")):
        subprocess.run([sys.executable, "-m", "radar.site", "--reports", str(runs), "--out", str(out), "--fragment",
                        "--trigger-id", trigger, "--schedule", SCHEDULE, "--stale-hours", str(STALE_HOURS)]
                       + [x for s in series for x in ("--series", s)],
                       cwd=ROOT, check=True, capture_output=True, text=True)


def monitor(sources: Path, root: Path, now: datetime, trigger: str = "", series: tuple[str, ...] = ()) -> dict:
    """한 번 실행하고 현황판을 갱신한 뒤 요약을 돌려준다."""
    run_date = now.astimezone(KST).date().isoformat()
    since = (date.fromisoformat(run_date) - timedelta(days=7)).isoformat()
    state = root / "state" / "seen.json"
    out = root / "runs" / now.strftime("%Y%m%dT%H%MZ")
    code, log = run_radar(sources, state, out, run_date, since)
    data = load_items(out, run_date)
    row = run_row(now.strftime("%Y-%m-%d %H:%M UTC"), run_date, data["items"], data.get("feeds", []), code)
    update_board(root / "board", row, data.get("feeds", []), data["items"], state.with_name("seen.health.json"))
    build_site(root / "runs", root / "site" / "index.html", trigger, series)
    high = [f'{i["agency"]}: {i["title"]}' for i in data["items"] if i["priority"] == "high"]
    return {**row, "high_titles": high, "log": log[-400:]}


BUNDLE_FORMAT = 1
BUNDLE_GLOBS = ("runs/*/items_*.json", "state/*.json", "board/*.csv")   # 홈페이지·중복 제거·현황판을 이어 가는 데 필요한 것만. site/ 와 다이제스트는 다시 만들 수 있다


def export_state(root: Path, out: Path, now: datetime) -> dict:
    """root 아래에 쌓인 실행 기록·중복 제거 상태·현황판을 JSON 파일 하나로 묶는다.

    수집 환경(클라우드 세션)이 새로 만들어지면 root 가 비어 그동안의 소식과 "처음 확인한 날" 이 사라진다.
    실행이 끝날 때마다 이 묶음을 밖에 올려 두고, 빈 환경에서는 import_state 로 푼다."""
    files = {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
             for pattern in BUNDLE_GLOBS for p in sorted(root.glob(pattern)) if p.is_file()}
    if not any(k.startswith("runs/") for k in files):
        raise SystemExit(f"{root}: 묶을 실행 기록이 없습니다 (runs/*/items_*.json). 수집을 한 번 실행한 뒤 다시 시도하세요")
    stamp = now.strftime("%Y-%m-%d %H:%M UTC")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"format": BUNDLE_FORMAT, "exported_at": stamp, "files": files}, ensure_ascii=False), encoding="utf-8")
    # exported_at 을 출력에도 싣는다: 올리는 쪽(정기 작업)이 시각을 짐작해서 적지 않게
    return {"out": str(out), "exported_at": stamp, "files": len(files), "runs": sum(k.startswith("runs/") for k in files),
            "bytes": out.stat().st_size}


def import_state(root: Path, bundle: Path) -> dict:
    """export_state 가 만든 묶음을 root 아래에 푼다. root 에 이미 기록이 있으면 섞이지 않게 멈춘다."""
    if (root / "state" / "seen.json").exists() or any(root.glob("runs/*/items_*.json")):
        raise SystemExit(f"{root}: 이미 수집 기록이 있어 묶음을 풀지 않았습니다 (두 기록이 섞이지 않게). 빈 폴더에서만 복원합니다")
    try:
        data = json.loads(bundle.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise SystemExit(f"{bundle}: 묶음 파일을 읽지 못했습니다 ({type(e).__name__}: {e})") from e
    if not isinstance(data, dict) or data.get("format") != BUNDLE_FORMAT or not isinstance(data.get("files"), dict):
        raise SystemExit(f"{bundle}: export-state 로 만든 묶음이 아닙니다 (format {BUNDLE_FORMAT} 필요)")
    for rel, text in data["files"].items():
        parts = Path(rel).parts
        if (not isinstance(text, str) or Path(rel).is_absolute() or ".." in parts or len(parts) < 2
                or parts[0] not in ("runs", "state", "board")):
            raise SystemExit(f"{bundle}: 묶음 안의 경로가 올바르지 않습니다 ({rel!r}). 아무것도 풀지 않았습니다")
    for rel, text in data["files"].items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return {"root": str(root), "files": len(data["files"]), "runs": sum(k.startswith("runs/") for k in data["files"]),
            "exported_at": data.get("exported_at", "")}


def main(argv: list[str] | None = None) -> int:
    if sys.version_info < (3, 11):
        raise SystemExit("Python 3.11 이상이 필요합니다. docs/TUTORIAL.md 1장 '준비' 참고")
    ap = argparse.ArgumentParser(description="Real-feed trial run + board CSVs")
    ap.add_argument("--sources", type=Path, default=ROOT / "docs/examples/sources.real-trial.toml")
    ap.add_argument("--mfds-relay", action="store_true",
                    help="fetch MFDS feeds through the probe-mfds GitHub Actions workflow (needs gh)")
    ap.add_argument("--trigger-id", default="", help="scheduled task id for the home page's 'collect now' button")
    ap.add_argument("--root", type=Path, default=ROOT / "reports/trial", help="state, runs/ and board/ live here")
    ap.add_argument("--series", action="append", default=[], metavar="NAME=URL",
                    help="entry of the home page's 'series' line (passed to radar.site); repeat per tool, empty URL = this tool")
    ap.add_argument("--export-state", type=Path, metavar="FILE", help="write the collected records as one JSON bundle and exit (no feeds are read)")
    ap.add_argument("--import-state", type=Path, metavar="FILE", help="restore a bundle into an empty --root and exit (no feeds are read)")
    args = ap.parse_args(argv)
    if args.export_state and args.import_state:
        raise SystemExit("--export-state 와 --import-state 는 함께 쓸 수 없습니다")
    if args.export_state or args.import_state:
        done = (export_state(args.root, args.export_state, datetime.now(timezone.utc)) if args.export_state
                else import_state(args.root, args.import_state))
        print(json.dumps(done, ensure_ascii=False))
        return 0
    sources, relay = args.sources, ""
    if args.mfds_relay:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import mfds_relay
        sources, relay = mfds_relay.prepare(args.sources, args.root)
    summary = monitor(sources, args.root, datetime.now(timezone.utc), args.trigger_id, tuple(args.series))
    if relay:
        summary["relay"] = relay
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
