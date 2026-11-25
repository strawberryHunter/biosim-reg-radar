"""사용자가 고칠 수 있는 오류(없는 파일, 설정 형식 오류)를 traceback 대신 한국어 한두 줄로 알린다.

예외를 숨기지 않는다: 무엇이 왜 실패했는지 그대로 적고 0 이 아닌 종료 코드를 돌려준다.
RADAR_DEBUG=1 이면 원래 traceback 을 그대로 보여 준다.
"""
from __future__ import annotations

import os
import sys
from collections.abc import Callable

EXIT_USAGE = 2
USER_ERRORS = (OSError, ValueError)


def describe(e: BaseException) -> str:
    """예외 → 읽는 사람용 문장."""
    if isinstance(e, FileNotFoundError):
        return f"파일을 찾을 수 없습니다: {e.filename}"
    if isinstance(e, PermissionError):
        return f"파일을 열 권한이 없습니다: {e.filename}"
    return str(e)


def run_cli(main: Callable[[], int]) -> int:
    """main 을 실행하고, 사용자가 고칠 수 있는 오류면 안내를 출력한 뒤 종료 코드 2 를 돌려준다."""
    try:
        return main()
    except USER_ERRORS as e:
        if os.getenv("RADAR_DEBUG"):
            raise
        print(f"오류: {describe(e)}", file=sys.stderr)
        print("  (자세한 원인: RADAR_DEBUG=1 을 붙여 다시 실행)", file=sys.stderr)
        return EXIT_USAGE
