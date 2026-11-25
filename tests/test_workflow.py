"""운영 실행(scripts/daily.sh, .github/workflows/daily.yml) 테스트.

워크플로를 실제로 돌리지는 않는다. 스크립트는 DRY_RUN 또는 합성 데이터로만 실행한다.
"""
from __future__ import annotations

import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

from radar.cli import _parser, today_kst
from radar.feedparse import KST

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "daily.sh"
WORKFLOW = ROOT / ".github" / "workflows" / "daily.yml"


def daily(env: dict[str, str], dry: bool = True) -> subprocess.CompletedProcess:
    """daily.sh 를 깨끗한 환경에서 실행한다 (러너의 RADAR_* 값이 새지 않게)."""
    base = {k: v for k, v in os.environ.items() if not k.startswith(("RADAR_", "ANTHROPIC_", "SLACK_"))}
    base.update({"PYTHON": sys.executable, "RADAR_DATE": "2026-11-24",
                 "RADAR_WATCHLIST": os.environ["RADAR_WATCHLIST"], **env})  # conftest 의 고정 설정 유지
    if dry:
        base["RADAR_DRY_RUN"] = "1"
    return subprocess.run(["bash", str(SCRIPT)], env=base, capture_output=True, text=True)


# ---------- 실행일 (KST) ----------

def test_cli_default_date_is_kst_today():
    assert _parser().parse_args([]).date == today_kst() == datetime.now(KST).date().isoformat()


# ---------- scripts/daily.sh 인자 조립 ----------

def test_defaults_are_synthetic_with_state_and_no_post_or_llm():
    r = daily({})
    assert r.returncode == 0, r.stderr
    cmd = r.stdout.split()
    assert cmd[cmd.index("--source") + 1] == "synthetic"
    assert cmd[cmd.index("--since") + 1] == "2026-11-17"  # 7일 전
    assert cmd[cmd.index("--state") + 1] == ".radar-state/seen-synthetic.json"
    assert "--post" not in cmd and "--llm" not in cmd


def test_live_post_and_llm_are_switched_by_env_and_secret_is_not_printed():
    r = daily({"RADAR_SOURCE": "live", "RADAR_POST": "true", "ANTHROPIC_API_KEY": "sk-test-secret-value",
               "SLACK_WEBHOOK_URL": "https://example.org/hook-secret"})
    assert r.returncode == 0, r.stderr
    cmd = r.stdout.split()
    assert cmd[cmd.index("--source") + 1] == "live"
    assert cmd[cmd.index("--state") + 1] == ".radar-state/seen-live.json"  # 모드별 상태 분리
    assert "--post" in cmd and "--llm" in cmd
    assert "secret" not in r.stdout + r.stderr


@pytest.mark.parametrize("post", ["", "false"])
def test_post_is_off_unless_true(post):
    assert "--post" not in daily({"RADAR_POST": post}).stdout


@pytest.mark.parametrize("env", [{"RADAR_SOURCE": "prod"}, {"RADAR_POST": "yes"}, {"RADAR_SINCE_DAYS": "a"}])
def test_invalid_settings_are_rejected(env):
    r = daily(env)
    assert r.returncode == 64
    assert "daily.sh:" in r.stderr and r.stdout == ""


def test_since_days_is_configurable():
    cmd = daily({"RADAR_SINCE_DAYS": "3"}).stdout.split()
    assert cmd[cmd.index("--since") + 1] == "2026-11-21"


def test_real_run_keeps_state_between_runs(tmp_path):
    env = {"RADAR_STATE_DIR": str(tmp_path / "state"), "RADAR_OUT": str(tmp_path / "out")}
    first = daily(env, dry=False)
    second = daily({**env, "RADAR_OUT": str(tmp_path / "out2")}, dry=False)
    assert first.returncode == 0 and second.returncode == 0, first.stderr + second.stderr
    assert first.stdout.startswith("22 new items")  # 합성 데이터 11-17 ~ 11-24
    assert second.stdout.startswith("0 new items")  # 같은 공지를 다시 보내지 않음
    assert (tmp_path / "state" / "seen-synthetic.json").exists()


def test_live_run_without_enabled_sources_fails_with_code_2(tmp_path):
    r = daily({"RADAR_SOURCE": "live", "RADAR_STATE_DIR": str(tmp_path / "s"), "RADAR_OUT": str(tmp_path / "o")},
              dry=False)
    assert r.returncode == 2
    assert "no enabled sources" in r.stderr


# ---------- .github/workflows/daily.yml 구조 ----------

@pytest.fixture(scope="module")
def workflow() -> dict:
    yaml = pytest.importorskip("yaml")  # 개발 환경 검사용. 런타임 의존성 아님
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _steps(wf: dict) -> list[dict]:
    return wf["jobs"]["digest"]["steps"]


def test_workflow_runs_script_with_secrets_only_on_that_step(workflow):
    steps = _steps(workflow)
    run = next(s for s in steps if s.get("id") == "run")
    assert run["run"] == "scripts/daily.sh"
    assert set(run["env"]) == {"SLACK_WEBHOOK_URL", "ANTHROPIC_API_KEY"}
    assert all("secrets." not in str(s) for s in steps if s is not run)


def test_workflow_defaults_are_safe(workflow):
    env = workflow["jobs"]["digest"]["env"]
    assert "vars.RADAR_SOURCE" in env["RADAR_SOURCE"] and env["RADAR_SOURCE"].endswith("'synthetic' }}")
    assert "vars.RADAR_POST" in env["RADAR_POST"] and env["RADAR_POST"].endswith("'' }}")
    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["concurrency"]["cancel-in-progress"] is False


def test_workflow_state_cache_is_per_mode_and_saved_only_on_success(workflow):
    steps = _steps(workflow)
    restore = next(s for s in steps if s.get("uses", "").startswith("actions/cache/restore"))
    save = next(s for s in steps if s.get("uses", "").startswith("actions/cache/save"))
    assert restore["with"]["path"] == save["with"]["path"] == ".radar-state"
    assert "env.RADAR_SOURCE" in restore["with"]["key"] and "env.RADAR_SOURCE" in restore["with"]["restore-keys"]
    assert restore["with"]["key"] == save["with"]["key"]
    assert "steps.run.outcome == 'success'" in save["if"]
    names = [s.get("uses") or s.get("id") or s.get("name") for s in steps]
    assert names.index(restore["uses"]) < names.index("run") < names.index(save["uses"])


def test_workflow_keeps_reports_even_when_run_fails(workflow):
    steps = _steps(workflow)
    upload = next(s for s in steps if s.get("uses", "").startswith("actions/upload-artifact"))
    summary = next(s for s in steps if "GITHUB_STEP_SUMMARY" in s.get("run", ""))
    assert upload["if"] == "always()" and summary["if"] == "always()"


def test_pages_deploy_is_opt_in_and_scoped(workflow):
    """홈페이지 Pages 게시는 RADAR_PAGES=true 일 때만, 쓰기 권한은 그 작업에만 (Pages 는 공개 사이트)."""
    prep = next(s for s in _steps(workflow) if s.get("uses", "").startswith("actions/upload-pages-artifact"))
    assert "env.RADAR_PAGES == 'true'" in prep["if"] and prep["with"]["path"] == "reports/site"
    env = workflow["jobs"]["digest"]["env"]["RADAR_PAGES"]
    assert "vars.RADAR_PAGES" in env and "inputs.pages" in env and env.endswith("'' }}")   # 기본은 꺼짐
    pages = workflow["jobs"]["pages"]
    assert "needs.digest.outputs.pages == 'true'" in pages["if"] and pages["needs"] == "digest"
    assert pages["permissions"] == {"pages": "write", "id-token": "write"}
    assert pages["steps"][0]["uses"].startswith("actions/deploy-pages@")
    assert "permissions" not in workflow["jobs"]["digest"]          # 수집 작업은 읽기 권한 그대로


def test_mfds_probe_is_manual_only():
    """식약처 점검 워크플로는 수동 실행만 (실제 기관 사이트 접속을 기본 동작으로 만들지 않는다)."""
    yaml = pytest.importorskip("yaml")
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "probe-mfds.yml").read_text(encoding="utf-8"))
    triggers = wf.get("on", wf.get(True))       # PyYAML 은 'on' 키를 True 로 읽는다
    assert set(triggers) == {"workflow_dispatch"} and wf["permissions"] == {"contents": "read"}
