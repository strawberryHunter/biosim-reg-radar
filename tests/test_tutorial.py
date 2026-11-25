"""튜토리얼(docs/TUTORIAL.md)이 코드와 어긋나지 않는지 확인한다."""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"


def load_demo():
    spec = importlib.util.spec_from_file_location("tutorial_demo", ROOT / "scripts" / "tutorial_demo.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_demo_reproduces_committed_tutorial_output(tmp_path):
    """튜토리얼 5장이 보여 주는 출력은 scripts/tutorial_demo.py 로 언제든 똑같이 다시 만들어진다."""
    assert load_demo().run(tmp_path) == 0
    committed = sorted(p.name for p in (DOCS / "tutorial_output").iterdir())
    assert sorted(p.name for p in tmp_path.iterdir()) == committed
    for name in committed:
        assert (tmp_path / name).read_bytes() == (DOCS / "tutorial_output" / name).read_bytes(), name


def test_tutorial_output_has_no_machine_specific_paths():
    for f in (DOCS / "tutorial_output").iterdir():
        text = f.read_text(encoding="utf-8")
        assert str(ROOT) not in text and "file://<repo>/" in text or "file://" not in text, f.name


def test_tutorial_links_point_to_existing_files():
    text = (DOCS / "TUTORIAL.md").read_text(encoding="utf-8")
    links = [m for m in re.findall(r"\]\(([^)#]+)\)", text) if not m.startswith(("http", "…"))]
    assert links
    for link in links:
        assert (DOCS / link).resolve().exists(), link


def test_tutorial_quotes_current_demo_output():
    """튜토리얼에 옮겨 적은 데모 출력 줄이 실제 출력에 그대로 있다."""
    tut = (DOCS / "TUTORIAL.md").read_text(encoding="utf-8")
    out = (DOCS / "tutorial_output" / "digest_2026-11-24.md").read_text(encoding="utf-8")
    for line in ("신규 24건 · 높음 14 · 보통 6 · 낮음 4", "> 실제 피드: FDA, MFDS, PMDA, EMA",
                 "- 수집 실패: PMDA — 피드 형식 오류 · ParseError: no element found: line 4, column 0"):
        assert line in tut and line in out
