"""HTTP 다운로드: 일시적 오류 재시도와 조건부 요청.

- 재시도: 연결 실패·시간 초과·HTTP 429/5xx 만 다시 시도한다. 간격은 backoff_seconds × 2^n,
  서버가 Retry-After(초)를 주면 그 값을 따르되 retry_after_max_seconds 를 넘지 않는다.
  404·형식 오류처럼 다시 해도 같은 결과인 오류는 바로 올린다.
- 조건부 요청: 지난번 응답의 ETag / Last-Modified 를 기억해 두었다가 If-None-Match /
  If-Modified-Since 로 보낸다. 바뀐 것이 없으면 서버가 304 를 주고 본문을 보내지 않는다
  (기관 서버 부담을 줄인다 — 일부 기관 약관이 과도한 다운로드를 금지한다).

네트워크 접근은 RSSSource 가 이 모듈을 부를 때만 일어난다. 테스트는 opener 를 바꿔 끼워 네트워크 없이 돈다.
"""
from __future__ import annotations

import json
import socket
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

TRANSIENT_HTTP = {429, 500, 502, 503, 504}


@dataclass
class RetryPolicy:
    retries: int = 2                    # 처음 시도 뒤 추가로 몇 번 더
    backoff_seconds: float = 5          # 첫 재시도 전 대기. 이후 두 배씩
    retry_after_max_seconds: float = 60


@dataclass
class Response:
    status: str                         # "ok" | "not_modified"
    body: bytes = b""
    charset: str | None = None
    etag: str | None = None
    last_modified: str | None = None


class ValidatorCache:
    """URL → {etag, last_modified}. path 가 None 이면 실행 안에서만 기억한다 (조건부 요청이 사실상 꺼짐)."""

    def __init__(self, path: str | Path | None):
        self.path = Path(path) if path is not None else None
        self.data: dict[str, dict] = {}
        if self.path is not None and self.path.exists():
            self.data = json.loads(self.path.read_text())

    def get(self, url: str) -> dict:
        return self.data.get(url, {})

    def remember(self, url: str, resp: Response) -> None:
        if resp.etag or resp.last_modified:
            self.data[url] = {"etag": resp.etag, "last_modified": resp.last_modified}

    def save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=1, sort_keys=True))


def validators_path_for(state: Path | None) -> Path | None:
    """--state seen.json 이면 같은 폴더의 seen.http.json."""
    return state.with_name(f"{state.stem}.http.json") if state is not None else None


NETWORK_ERRORS = (TimeoutError, ConnectionError, socket.gaierror)


def is_transient(e: Exception) -> bool:
    """다시 시도할 만한 오류인가. HTTP 오류는 429·5xx 만, 그 밖에는 연결·시간 초과·DNS 계열만.

    URLError 는 원인(reason)을 본다. 파일 없음·잘못된 주소처럼 다시 해도 같은 결과인 원인은 재시도하지 않는다.
    """
    if isinstance(e, urllib.error.HTTPError):
        return e.code in TRANSIENT_HTTP
    if isinstance(e, urllib.error.URLError):
        return isinstance(e.reason, NETWORK_ERRORS)
    return isinstance(e, NETWORK_ERRORS)


def retry_delay(e: Exception, attempt: int, policy: RetryPolicy) -> float:
    """attempt 번째(0부터) 재시도 전 대기 시간."""
    header = e.headers.get("Retry-After") if isinstance(e, urllib.error.HTTPError) and e.headers else None
    if header and header.strip().isdigit():
        return min(float(header), policy.retry_after_max_seconds)
    return policy.backoff_seconds * (2 ** attempt)


def _request(url: str, user_agent: str, validators: dict) -> urllib.request.Request:
    headers = {"User-Agent": user_agent}
    if validators.get("etag"):
        headers["If-None-Match"] = validators["etag"]
    if validators.get("last_modified"):
        headers["If-Modified-Since"] = validators["last_modified"]
    return urllib.request.Request(url, headers=headers)


def _get_once(req: urllib.request.Request, timeout: float, opener: Callable) -> Response:
    try:
        with opener(req, timeout=timeout) as r:
            h = r.headers
            return Response("ok", r.read(), h.get_content_charset(), h.get("ETag"), h.get("Last-Modified"))
    except urllib.error.HTTPError as e:
        if e.code == 304:  # urllib 은 304 를 오류로 올린다
            return Response("not_modified")
        raise


def download(url: str, *, timeout: float, user_agent: str, validators: dict | None = None,
             policy: RetryPolicy | None = None, sleep: Callable[[float], None] = time.sleep,
             opener: Callable = urllib.request.urlopen) -> Response:
    """한 URL 을 받는다. 일시적 오류는 policy 대로 다시 시도하고, 끝내 실패하면 마지막 오류를 올린다."""
    policy = policy or RetryPolicy()
    req = _request(url, user_agent, validators or {})
    for attempt in range(policy.retries + 1):
        try:
            return _get_once(req, timeout, opener)
        except Exception as e:  # 일시적 오류만 다시 시도하고 나머지는 그대로 올린다
            if attempt == policy.retries or not is_transient(e):
                raise
            sleep(retry_delay(e, attempt, policy))
    raise AssertionError("unreachable")
