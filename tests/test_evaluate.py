"""분류기 정확도 측정 도구(radar.evaluate) 테스트. 라벨 파일은 전부 합성."""
from __future__ import annotations

from pathlib import Path

import pytest

from radar.classify import load_watchlist
from radar.evaluate import evaluate, load_labels, main, render

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = Path(__file__).resolve().parent / "fixtures" / "eval_labels_example.csv"
WL = load_watchlist(ROOT / "tests/fixtures/watchlist.toml")
TOPICS = set(WL["topics"])


def test_example_report_counts():
    rep = evaluate(load_labels(EXAMPLE, TOPICS), WL)
    assert (rep.total, rep.correct) == (10, 8)
    assert rep.missed["safety"] == 1                         # 시판후 조사 → other 로 빠짐
    assert rep.confused[("guidance_final", "safety")] == 1   # labelling 이 safety 로 잡힘
    assert rep.false_pos["safety"] == 1 and rep.false_pos["other"] == 1


def test_render_hides_titles_by_default():
    rep = evaluate(load_labels(EXAMPLE, TOPICS), WL)
    plain, full = render(rep), render(rep, show_titles=True)
    assert "전체 10건 · 맞힘 8건 (80%)" in plain
    assert "| safety | 2 | 1 | 1 | 0 | 1 | 50% |" in plain
    assert "labelling standard" not in plain
    assert "labelling standard" in full and "저장하지 말 것" in full


def test_unknown_topic_is_rejected_with_line_number(tmp_path):
    p = tmp_path / "bad.csv"
    p.write_text("agency,region,title,expected_topic\nFDA,US,x,approval\nFDA,US,y,launch\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"bad\.csv:3: unknown expected_topic 'launch'"):
        load_labels(p, TOPICS)


def test_missing_column_is_rejected(tmp_path):
    p = tmp_path / "bad.csv"
    p.write_text("agency,title\nFDA,x\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing columns"):
        load_labels(p, TOPICS)


def test_bom_csv_from_spreadsheet_is_accepted(tmp_path):
    """엑셀에서 저장한 CSV(UTF-8 BOM)도 읽는다."""
    p = tmp_path / "bom.csv"
    p.write_bytes("agency,region,title,expected_topic\nPMDA,JP,薬価基準の一部改正について,pricing\n".encode("utf-8-sig"))
    rep = evaluate(load_labels(p, TOPICS), WL)
    assert rep.correct == 1


def test_cli_prints_to_stdout_and_writes_nothing(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["--labels", str(EXAMPLE)]) == 0
    assert capsys.readouterr().out.startswith("# 분류기 정확도")
    assert list(tmp_path.iterdir()) == []
