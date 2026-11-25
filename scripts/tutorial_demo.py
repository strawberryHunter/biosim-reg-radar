"""튜토리얼용 데모: 네트워크 없이 "실제 피드 모드(--source live)" 를 체험한다.

tests/fixtures 의 합성 파일을 file:// 주소로 가리키는 sources.toml 을 임시로 만들고,
RSS(FDA·MFDS) + 깨진 피드(PMDA) + FDA Purple Book 월간 파일 + EMA 의약품·DHPC·공급 부족 JSON 을 한 번에 돌린다.
결과는 docs/tutorial_output/ 에 쓴다 (튜토리얼 본문이 이 파일들을 보여 준다).

    python scripts/tutorial_demo.py                     # docs/tutorial_output/ 갱신
    python scripts/tutorial_demo.py --out /tmp/demo     # 다른 곳에 쓰기

모든 데이터는 합성이다. 출력 안의 저장소 절대 경로는 <repo> 로 바꿔서, 어느 컴퓨터에서 돌려도 같은 파일이 나온다.
"""
from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from radar.cli import main  # noqa: E402

FX = ROOT / "tests" / "fixtures"
RUN_DATE, SINCE = "2026-11-24", "2026-11-10"


def _uri(p: Path) -> str:
    return p.as_uri().replace("%7B", "{").replace("%7D", "}")


def sources_toml() -> str:
    feeds = [
        ("rss", "FDA", "US", "en", _uri(FX / "feeds" / "rss2_basic.xml")),
        ("rss", "MFDS", "KR", "ko", _uri(FX / "feeds" / "euc_kr.xml")),
        ("rss", "PMDA", "JP", "en", _uri(FX / "feeds" / "broken.xml")),   # 일부러 깨진 피드 → "수집 실패" 표시
        ("purplebook", "FDA", "US", "en", _uri(FX / "purplebook" / "purplebook_{year}_{month}.csv")),
        ("ema_medicines", "EMA", "EU", "en", _uri(FX / "ema" / "medicines_synthetic.json")),
        ("ema_dhpc", "EMA", "EU", "en", _uri(FX / "ema" / "dhpc_synthetic.json")),
        ("ema_shortages", "EMA", "EU", "en", _uri(FX / "ema" / "shortages_synthetic.json")),
    ]
    blocks = [f'[[sources]]\ntype = "{t}"\nagency = "{a}"\nregion = "{r}"\nlanguage = "{lang}"\nurl = "{u}"\nenabled = true\n'
              for t, a, r, lang, u in feeds]
    return "[settings]\ndelay_seconds = 0\nretries = 0\ndata_lookback_days = 14\n\n" + "\n".join(blocks)


def scrub(folder: Path) -> None:
    """출력 속 저장소 절대 경로를 <repo> 로 바꾼다."""
    root_uri = ROOT.as_uri()
    for f in folder.iterdir():
        f.write_text(f.read_text(encoding="utf-8").replace(root_uri, "file://<repo>"), encoding="utf-8")


def run(out: Path) -> int:
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Path(tmp) / "sources.toml"
        cfg.write_text(sources_toml(), encoding="utf-8")
        code = main(["--source", "live", "--sources", str(cfg), "--date", RUN_DATE, "--since", SINCE,
                     "--out", str(out)])
    scrub(out)
    return code


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=ROOT / "docs" / "tutorial_output")
    sys.exit(run(ap.parse_args().out))
