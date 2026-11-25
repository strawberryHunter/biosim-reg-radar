"""테스트 전체 공통 설정.

테스트는 팀이 고치는 config/watchlist.toml 이 아니라 고정된 기준 설정(tests/fixtures/watchlist.toml)으로 돈다.
팀이 성분·가중치·기준값을 바꿔도 테스트와 CI 가 깨지지 않게 하기 위해서다.
실제 설정 파일은 tests/test_friendly_errors.py::test_repo_watchlist_has_no_problems 가 형식만 검사한다.
환경변수라서 테스트가 띄우는 하위 프로세스(daily.sh, trial_monitor)에도 그대로 전달된다.
"""
from __future__ import annotations

import os
from pathlib import Path

os.environ["RADAR_WATCHLIST"] = str(Path(__file__).resolve().parent / "fixtures" / "watchlist.toml")
