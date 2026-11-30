"""사용자가 고칠 수 있는 실수(설정 형식, 없는 파일, 날짜 형식)는 traceback 대신 한국어 안내 + 종료 코드 2."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from radar import cli, evaluate, shadow
from radar.classify import load_watchlist, watchlist_problems
from radar.sources import load_sources

ROOT = Path(__file__).resolve().parents[1]
WL = (ROOT / "tests/fixtures/watchlist.toml").read_text(encoding="utf-8")


def broken(tmp_path: Path, old: str, new: str) -> Path:
    assert old in WL
    p = tmp_path / "wl.toml"
    p.write_text(WL.replace(old, new, 1), encoding="utf-8")
    return p


@pytest.mark.parametrize("old,new,expect", [
    ("high = 9", "high = ", "형식 오류"),                                 # 값 빠짐
    ("[thresholds]", "[thresholds", "형식 오류"),                          # 대괄호
    ("high = 9", 'high = "9"', "따옴표 없는 숫자"),                         # 문자열 숫자
    ("high = 9", "high = 5", "high 가 medium 보다 작습니다"),
    ('safety             = [5, "PV / RA",', 'safety_x           = [5, "PV / RA",', "'safety' 가 없습니다"),
    ("max_items = 40", "max_items = 60", "[slack] max_items 는 1~48"),              # Slack 50블록 한도를 넘김
])
def test_bad_watchlist_is_explained(tmp_path, capsys, old, new, expect):
    p = broken(tmp_path, old, new)
    code = cli.main(["--since", "2026-11-18", "--date", "2026-11-24", "--watchlist", str(p), "--out", str(tmp_path / "o")])
    err = capsys.readouterr().err
    assert code == 2 and expect in err and "Traceback" not in err
    assert not (tmp_path / "o").exists()          # 잘못된 설정으로 다이제스트를 쓰지 않는다


def test_repo_watchlist_has_no_problems():
    assert watchlist_problems(load_watchlist(ROOT / "config/watchlist.toml")) == []


def test_missing_files_are_explained(tmp_path, capsys):
    assert cli.main(["--watchlist", str(tmp_path / "nope.toml"), "--out", str(tmp_path)]) == 2
    assert evaluate.main(["--labels", str(tmp_path / "labels.csv")]) == 2
    assert shadow.main(["--reports", str(tmp_path), "--manual", str(tmp_path / "m.csv")]) == 2
    err = capsys.readouterr().err
    assert err.count("오류:") == 3 and "파일을 찾을 수 없습니다" in err


def test_bad_date_is_rejected_before_writing(tmp_path, capsys):
    with pytest.raises(SystemExit):
        cli.main(["--date", "2026/11/24", "--out", str(tmp_path / "o")])
    assert "YYYY-MM-DD" in capsys.readouterr().err and not (tmp_path / "o").exists()


def test_sources_typos_are_named(tmp_path):
    p = tmp_path / "s.toml"
    p.write_text("[settings]\ntimeout = 5\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"모르는 항목 \['timeout'\]"):
        load_sources(p)
    p.write_text("[settings\n", encoding="utf-8")
    with pytest.raises(ValueError, match="형식 오류"):
        load_sources(p)


def test_debug_env_shows_traceback(tmp_path):
    env = {**os.environ, "RADAR_DEBUG": "1"}
    r = subprocess.run([sys.executable, "-m", "radar.cli", "--watchlist", str(tmp_path / "x.toml"), "--out", str(tmp_path)],
                       cwd=ROOT, env=env, capture_output=True, text=True)
    assert r.returncode == 1 and "Traceback" in r.stderr


def test_daily_sh_synthetic_default_date_is_end_of_data():
    env = {k: v for k, v in os.environ.items() if not k.startswith("RADAR_")}
    env.update({"RADAR_DRY_RUN": "1", "PYTHON": sys.executable})
    r = subprocess.run(["bash", str(ROOT / "scripts/daily.sh")], env=env, capture_output=True, text=True)
    assert "--date 2026-11-24 --since 2026-11-17" in r.stdout
