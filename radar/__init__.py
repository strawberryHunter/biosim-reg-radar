"""biosim-reg-radar: 바이오시밀러 규제기관 공지 모니터링.

Python 3.11 미만에서는 설정 파일을 읽는 tomllib 이 없어 중간에 알 수 없는 오류로 멈춘다.
패키지를 처음 불러올 때 버전을 확인해 무엇을 하면 되는지 한국어로 알려 준다.
"""
import sys

MIN_PYTHON = (3, 11)

if sys.version_info < MIN_PYTHON:
    raise SystemExit(
        f"Python {sys.version.split()[0]} 으로 실행했습니다. Python 3.11 이상이 필요합니다.\n"
        "  macOS:   brew install python@3.12  (그 뒤 python3.12 -m venv .venv)\n"
        "  Windows: https://www.python.org/downloads/ 에서 3.12 설치\n"
        "자세히: docs/TUTORIAL.md 1장 '준비'"
    )
