"""운영 실행 관련 테스트."""
from __future__ import annotations

from datetime import datetime

from radar.cli import _parser, today_kst
from radar.feedparse import KST


def test_cli_default_date_is_kst_today():
    assert _parser().parse_args([]).date == today_kst() == datetime.now(KST).date().isoformat()
