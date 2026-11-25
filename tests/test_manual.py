"""PDF 매뉴얼 원본(docs/manual/manual.html)이 실제 출력·옵션과 어긋나지 않는지 확인한다."""
from __future__ import annotations

import re
from pathlib import Path

from radar.cli import _parser

ROOT = Path(__file__).resolve().parents[1]
MANUAL = (ROOT / "docs/manual/manual.html").read_text(encoding="utf-8")


def test_manual_counts_match_sample_output():
    """매뉴얼에 적은 건수는 sample_output 다이제스트 첫 줄과 같아야 한다."""
    md = (ROOT / "sample_output/digest_2026-11-24.md").read_text(encoding="utf-8")
    m = re.search(r"신규 (\d+)건 · 높음 (\d+) · 보통 (\d+) · 낮음 (\d+)", md)
    assert m, "sample digest summary line not found"
    assert f"신규 {m[1]}건 · 높음 {m[2]} · 보통 {m[3]} · 낮음 {m[4]}" in MANUAL


def test_manual_cli_options_exist():
    """매뉴얼에 적은 radar.cli 옵션은 실제로 있어야 한다."""
    known = {o for a in _parser()._actions for o in a.option_strings}
    used = set(re.findall(r"radar\.cli[^\n<]*", MANUAL))
    for line in used:
        for opt in re.findall(r"--[a-z]+", line):
            assert opt in known, opt


def test_manual_pdf_is_committed():
    pdf = ROOT / "docs/MANUAL.pdf"
    assert pdf.read_bytes()[:5] == b"%PDF-"
