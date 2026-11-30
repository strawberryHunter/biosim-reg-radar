"""조용히 놓치지 않는다: 잘못된 입력은 0건으로 끝나지 않고, 못 보낸 공지는 보낸 것으로 기록되지 않는다.

네트워크에 접속하지 않는다 (Slack 전송은 가짜 urlopen 으로 바꿔 끼운다).
"""
from __future__ import annotations

import json
import urllib.error
from pathlib import Path

import pytest

from radar import cli
from radar.sources import FixtureSource, is_iso_date, read_fixture

ROOT = Path(__file__).resolve().parents[1]
WL = str(ROOT / "tests/fixtures/watchlist.toml")
FEEDS = ROOT / "data/synthetic/feeds"
RUN = ["--watchlist", WL, "--since", "2026-11-18", "--date", "2026-11-24"]


def run(tmp_path: Path, *extra: str) -> int:
    return cli.main([*RUN, "--out", str(tmp_path / "out"), *extra])


def feed_copy(tmp_path: Path, change) -> Path:
    """합성 피드 하나를 복사해 한 곳만 고친 폴더."""
    src = sorted(FEEDS.glob("*.json"))[0]
    data = json.loads(src.read_text(encoding="utf-8"))
    change(data)
    folder = tmp_path / "feeds"
    folder.mkdir()
    (folder / src.name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return folder


# ---------- 입력 ----------

def test_since_after_run_date_is_rejected(tmp_path, capsys):
    """예전: 0건으로 정상 종료."""
    with pytest.raises(SystemExit) as exc:
        cli.main(["--watchlist", WL, "--since", "2026-12-01", "--date", "2026-11-24", "--out", str(tmp_path / "out")])
    assert exc.value.code == 2 and "보다 늦습니다" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("make,expect", [
    (lambda t: t / "nope", "피드 폴더가 없습니다"),                      # 예전: 0건으로 정상 종료
    (lambda t: (t / "empty").mkdir() or t / "empty", ".json 파일이 없습니다"),  # 예전: 0건으로 정상 종료
])
def test_missing_or_empty_feed_folder_is_an_error(tmp_path, capsys, make, expect):
    assert run(tmp_path, "--feeds", str(make(tmp_path))) == 2
    err = capsys.readouterr().err
    assert expect in err and "Traceback" not in err and not (tmp_path / "out").exists()


def test_broken_feed_file_names_the_file_and_position(tmp_path, capsys):
    """예전: 파일 이름 없이 "Expecting property name ..." 만 나옴."""
    folder = tmp_path / "feeds"
    folder.mkdir()
    (folder / "fda.json").write_text("{not json", encoding="utf-8")
    assert run(tmp_path, "--feeds", str(folder)) == 2
    err = capsys.readouterr().err
    assert "fda.json" in err and "1행 2열" in err


@pytest.mark.parametrize("change,expect", [
    (lambda d: d["items"][0].pop("title"), "필수 항목이 빠졌습니다"),                      # 예전: Python 오류 화면
    (lambda d: d["items"][0].update(published="2026/11/24"), "YYYY-MM-DD 형식이 아닙니다"),  # 예전: 그대로 받아 결과에 실림
    (lambda d: d.pop("items"), '"items" 목록이 없습니다'),
])
def test_bad_feed_content_is_explained(tmp_path, capsys, change, expect):
    assert run(tmp_path, "--feeds", str(feed_copy(tmp_path, change))) == 2
    err = capsys.readouterr().err
    assert expect in err and "feeds/" in err and "Traceback" not in err


def test_feed_checks_as_functions(tmp_path):
    assert is_iso_date("2026-11-24") and not is_iso_date("2026-13-01") and not is_iso_date("2026/11/24")
    assert not is_iso_date(None) and not is_iso_date("")
    assert len(FixtureSource(FEEDS).files()) == len(list(FEEDS.glob("*.json")))
    assert read_fixture(sorted(FEEDS.glob("*.json"))[0])[0].published[:4] == "2026"
    bad = feed_copy(tmp_path, lambda d: d["items"][0].update(published="24 Nov 2026"))
    with pytest.raises(ValueError, match=r"id .+"):
        read_fixture(next(bad.glob("*.json")))


@pytest.mark.parametrize("text,expect", [
    ("oops{", "손상됐습니다"),            # 예전: 파일 이름 없이 "Expecting value ..."
    ('"text"', "형식이 다릅니다"),         # 예전: "dictionary update sequence element ..."
])
def test_broken_state_file_names_the_file(tmp_path, capsys, text, expect):
    state = tmp_path / "seen.json"
    state.write_text(text, encoding="utf-8")
    assert run(tmp_path, "--state", str(state)) == 2
    err = capsys.readouterr().err
    assert expect in err and "seen.json" in err
    assert state.read_text(encoding="utf-8") == text       # 손상된 파일을 덮어쓰지 않는다


# ---------- 한 줄 요약 (선택 기능) ----------

def test_llm_without_key_says_so(tmp_path, capsys, monkeypatch):
    """예전: 아무 말 없이 요약 없는 다이제스트."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert run(tmp_path, "--llm") == 0
    assert "알림: ANTHROPIC_API_KEY 가 없어" in capsys.readouterr().err


def test_partly_failed_summaries_are_counted(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    monkeypatch.setattr(cli, "summarize", lambda items: {a.id: "요약" for a in items[:5]})
    assert run(tmp_path, "--llm") == 0
    assert "알림: 한 줄 요약 12건 실패" in capsys.readouterr().err


# ---------- 전달이 끝난 뒤에만 "보낸 공지" 로 기록 ----------

class FakeSlack:
    """urlopen 대신 끼운다. fail 이면 연결 실패를 흉내 낸다."""

    def __init__(self, fail: bool = False):
        self.fail, self.sent = fail, []

    def __call__(self, req, timeout=None):
        if self.fail:
            raise urllib.error.URLError("connection refused")
        self.sent.append(json.loads(req.data))
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def seen(state: Path) -> int:
    return len(json.loads(state.read_text(encoding="utf-8"))) if state.exists() else 0


def test_failed_post_does_not_record_items_as_sent(tmp_path, capsys, monkeypatch):
    """예전: 전송이 실패해도 보낸 것으로 기록돼 다음 실행에 0건 — 그 공지는 채널에 오지 않았다."""
    state = tmp_path / "seen.json"
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.example.invalid/x")
    monkeypatch.setattr(cli.urllib.request, "urlopen", FakeSlack(fail=True))
    assert run(tmp_path, "--state", str(state), "--post") == 2
    err = capsys.readouterr().err
    assert "Slack 전송 실패" in err and "다시 실행하면" in err and seen(state) == 0

    ok = FakeSlack()
    monkeypatch.setattr(cli.urllib.request, "urlopen", ok)
    assert run(tmp_path, "--state", str(state), "--post") == 0
    assert "17 new items, 9 high priority" in capsys.readouterr().out      # 못 보낸 공지가 다시 나온다
    assert len(ok.sent) == 1 and "높음 9건" in ok.sent[0]["text"] and seen(state) > 0

    assert run(tmp_path, "--state", str(state), "--post") == 0
    assert "0 new items" in capsys.readouterr().out                        # 보낸 뒤에는 다시 보내지 않는다


def test_post_without_webhook_keeps_items_for_the_next_run(tmp_path, capsys, monkeypatch):
    """예전: 보내지 않았는데 보낸 것으로 기록."""
    state = tmp_path / "seen.json"
    monkeypatch.delenv("SLACK_WEBHOOK_URL", raising=False)
    assert run(tmp_path, "--state", str(state), "--post") == 0
    io = capsys.readouterr()
    assert "skipped posting (dry run)" in io.out and "알림: Slack 으로 보내지 않아" in io.err and seen(state) == 0
    assert (tmp_path / "out/digest_2026-11-24.md").exists()                # 다이제스트 파일은 그대로 만든다


def test_without_post_the_digest_file_counts_as_delivered(tmp_path, capsys):
    state = tmp_path / "seen.json"
    assert run(tmp_path, "--state", str(state)) == 0 and seen(state) > 0
    assert run(tmp_path, "--state", str(state)) == 0
    assert "0 new items" in capsys.readouterr().out


def test_live_run_keeps_request_cache_until_delivered(tmp_path, monkeypatch):
    """실제 피드 모드: 못 보냈으면 조건부 요청 캐시도 저장하지 않는다 (다음 실행에서 304 로 빠지지 않게)."""
    fx = ROOT / "tests/fixtures/purplebook"
    template = (fx / "purplebook_{year}_{month}.csv").as_uri().replace("%7B", "{").replace("%7D", "}")
    cfg = tmp_path / "s.toml"
    cfg.write_text('[settings]\ndelay_seconds = 0\nretries = 0\n[[sources]]\ntype = "purplebook"\nagency = "FDA"\n'
                   f'region = "US"\nlanguage = "en"\nurl = "{template}"\nenabled = true\n', encoding="utf-8")
    state, http = tmp_path / "seen.json", tmp_path / "seen.http.json"
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.example.invalid/x")
    monkeypatch.setattr(cli, "post_slack", lambda path: (_ for _ in ()).throw(ConnectionError("Slack 전송 실패")))
    with pytest.raises(ConnectionError):
        cli.run_live(cfg, Path(WL), tmp_path / "out", None, state, "2026-11-05", post=True)
    assert seen(state) == 0 and not http.exists()

    monkeypatch.setattr(cli, "post_slack", lambda path: True)
    items, _ = cli.run_live(cfg, Path(WL), tmp_path / "out", None, state, "2026-11-05", post=True)
    assert len(items) == 7 and seen(state) > 0 and http.exists()
