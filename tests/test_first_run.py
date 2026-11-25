"""처음 쓰는 사람의 환경에서 막히지 않는지: Python 버전 안내, python3 만 있는 PATH, 가상환경 무시."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_old_python_gets_korean_instructions(monkeypatch):
    """3.11 미만이면 알 수 없는 ImportError 대신 무엇을 설치할지 알려 주고 멈춘다."""
    import radar

    monkeypatch.setattr(sys, "version_info", (3, 9, 6))
    sys.modules.pop("radar", None)
    with pytest.raises(SystemExit, match="Python 3.11 이상이 필요합니다"):
        import radar as _  # noqa: F401
    sys.modules["radar"] = radar


def test_daily_sh_uses_python3_when_python_is_missing(tmp_path):
    """macOS 처럼 python 없이 python3 만 있어도 daily.sh 가 돈다."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "python3").symlink_to(sys.executable)
    for tool in ("bash", "dirname", "env"):
        (bindir / tool).symlink_to(shutil.which(tool))
    env = {"PATH": str(bindir), "RADAR_DATE": "2026-11-24", "RADAR_DRY_RUN": "1", "HOME": str(tmp_path)}
    r = subprocess.run([str(bindir / "bash"), str(ROOT / "scripts/daily.sh")], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith("python3 -m radar.cli")


def test_daily_sh_explains_missing_python(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for tool in ("bash", "dirname"):
        (bindir / tool).symlink_to(shutil.which(tool))
    r = subprocess.run([str(bindir / "bash"), str(ROOT / "scripts/daily.sh")],
                       env={"PATH": str(bindir), "HOME": str(tmp_path)}, capture_output=True, text=True)
    assert r.returncode == 64 and "python (3.11+) not found" in r.stderr


def test_venv_folder_is_ignored():
    assert ".venv/" in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
