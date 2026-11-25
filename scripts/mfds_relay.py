"""식약처(MFDS) 피드 중계: GitHub Actions 가 받아 온 피드 파일을 이 환경으로 가져와 file:// 로 읽게 한다.

Claude Code 클라우드 환경은 보안 프록시와 식약처 HTTPS 가 맞지 않아 직접 연결이 끊긴다(TLS 단계에서 reset).
GitHub Actions 서버에서는 정상 연결된다(2026-11-25 probe-mfds 로 확인). 그래서
  1) probe-mfds 워크플로를 실행하고 끝날 때까지 기다린 뒤
  2) 첨부(mfds-probe)의 RSS 파일을 <root>/relay/www.mfds.go.kr/ 에 풀고
  3) sources.toml 의 식약처 주소를 그 파일의 file:// 주소로 바꾼 사본을 만든다.
중계가 실패하면 원래 설정을 그대로 돌려준다 (식약처는 이전처럼 "수집 실패" 로 표시된다).
gh CLI 가 필요한 시험 운영용 도구이고, radar/ 는 이 스크립트에 의존하지 않는다.
"""
from __future__ import annotations

import io
import json
import re
import subprocess
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = "probe-mfds.yml"
ARTIFACT = "mfds-probe"
MFDS_URL = re.compile(r'url = "https://www\.mfds\.go\.kr/www/rss/brd\.do\?brdId=(\w+)"')


def gh(args: list[str], binary: bool = False) -> bytes | str:
    """gh CLI 한 번 호출. 실패하면 CalledProcessError (호출한 쪽이 중계 실패로 처리)."""
    p = subprocess.run(["gh", *args], cwd=ROOT, capture_output=True, check=True)
    return p.stdout if binary else p.stdout.decode("utf-8")


def repo_slug() -> str:
    """origin 주소에서 owner/name."""
    url = subprocess.run(["git", "remote", "get-url", "origin"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return re.sub(r"\.git$", "", url.strip()).split("github.com/")[-1].split("github.com:")[-1]


def latest_run(repo: str) -> dict:
    runs = json.loads(gh(["api", f"repos/{repo}/actions/workflows/{WORKFLOW}/runs?per_page=1"]))["workflow_runs"]
    return runs[0] if runs else {}


def dispatch_and_wait(repo: str, timeout: float = 300, poll: float = 10) -> int:
    """워크플로를 실행하고 새 실행이 끝날 때까지 기다린다. 성공한 실행 id 를 돌려준다."""
    before = latest_run(repo).get("id")
    gh(["api", "-X", "POST", f"repos/{repo}/actions/workflows/{WORKFLOW}/dispatches", "-f", "ref=main"])
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        time.sleep(poll)
        run = latest_run(repo)
        if run.get("id") != before and run.get("status") == "completed":
            if run.get("conclusion") != "success":
                raise RuntimeError(f"{WORKFLOW} run {run['id']} ended {run.get('conclusion')}")
            return run["id"]
    raise TimeoutError(f"{WORKFLOW} did not finish in {timeout:.0f}s")


def download(repo: str, run_id: int, dest: Path) -> list[Path]:
    """실행의 mfds-probe 첨부를 dest 에 푼다. 비어 있지 않은 .xml 만 돌려준다."""
    arts = json.loads(gh(["api", f"repos/{repo}/actions/runs/{run_id}/artifacts"]))["artifacts"]
    art = next(a for a in arts if a["name"] == ARTIFACT)
    blob = gh(["api", f"repos/{repo}/actions/artifacts/{art['id']}/zip"], binary=True)
    dest.mkdir(parents=True, exist_ok=True)
    zipfile.ZipFile(io.BytesIO(blob)).extractall(dest)
    return sorted(p for p in dest.glob("*.xml") if p.stat().st_size > 0)


def relayed_sources(text: str, files: dict[str, Path]) -> str:
    """sources.toml 본문의 식약처 주소를 중계 파일 주소로 바꾼다. 중계 파일이 없는 게시판은 그대로 둔다."""
    def swap(m: re.Match) -> str:
        path = files.get(m.group(1))
        return f'url = "{path.resolve().as_uri()}"' if path else m.group(0)
    return MFDS_URL.sub(swap, text)


def prepare(sources: Path, root: Path) -> tuple[Path, str]:
    """중계를 시도하고 (쓸 sources 경로, 한 줄 결과) 를 돌려준다. 실패해도 예외 없이 원래 경로를 돌려준다."""
    try:
        repo = repo_slug()
        files = download(repo, dispatch_and_wait(repo), root / "relay" / "www.mfds.go.kr")
    except Exception as e:  # 중계는 선택 단계: 실패해도 나머지 수집은 그대로 진행
        return sources, f"MFDS relay failed: {type(e).__name__}: {e}"
    out = root / "relay" / "sources.relayed.toml"
    out.write_text(relayed_sources(sources.read_text(encoding="utf-8"), {p.stem: p for p in files}), encoding="utf-8")
    return out, f"MFDS relay ok: {', '.join(p.stem for p in files)}"
