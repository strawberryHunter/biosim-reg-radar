"""피드의 조용한 고장 감지.

피드 URL 이나 형식이 바뀌면 에러 없이 0건이 돌아오는 경우가 많다. 기관별로
"연속 몇 번의 실행에서 피드 원본이 0건이었는지" 를 기록해 두고, 임계값을 넘으면 알린다.

- 0건이면 zero_runs +1, 1건 이상이면 0 으로 되돌리고 last_nonzero 를 실행일로 갱신
- 수집에 실패한 기관은 그대로 둔다 (실패는 따로 표시되므로 0건과 섞지 않는다)
- 건수는 --since·중복 제거 전의 원본 기준이다. 필터 후 0건은 정상일 수 있다.

건수 급변도 본다. 피드가 갑자기 평소의 몇 배로 늘거나(피드 범위가 바뀌었거나 전체를 다시 내보냄)
몇 분의 1로 줄면(일부만 나옴) 고장의 신호일 수 있다. 최근 건수 기록의 중앙값과 비교한다.
"""
from __future__ import annotations

import json
from pathlib import Path
from statistics import median

HISTORY_KEEP = 20  # 기관별로 기억할 최근 원본 건수 개수


class SourceHealth:
    """path 가 None 이면 실행 안에서만 기억한다."""

    def __init__(self, path: str | Path | None):
        self.path = Path(path) if path is not None else None
        self.state: dict[str, dict] = {}
        if self.path is not None and self.path.exists():
            self.state = json.loads(self.path.read_text())

    def update(self, counts: dict[str, int], run_date: str) -> None:
        """성공한 기관의 원본 건수로 상태를 갱신한다."""
        for agency, n in counts.items():
            rec = self.state.setdefault(agency, {"zero_runs": 0, "last_nonzero": None})
            rec["history"] = (rec.get("history", []) + [n])[-HISTORY_KEEP:]
            if n:
                rec["zero_runs"], rec["last_nonzero"] = 0, run_date
            else:
                rec["zero_runs"] += 1

    def stale(self, threshold: int) -> dict[str, int]:
        """연속 0건 횟수가 threshold 이상인 기관 → 횟수."""
        return {a: r["zero_runs"] for a, r in sorted(self.state.items()) if r["zero_runs"] >= threshold}

    def volume_changes(self, factor: float, min_history: int) -> dict[str, tuple[int, float]]:
        """이번 원본 건수가 직전 기록 중앙값의 factor 배 이상이거나 1/factor 이하인 기관 → (이번, 중앙값).

        0건은 stale() 이 따로 보므로 여기서는 뺀다. 직전 기록이 min_history 개보다 적으면 판단하지 않는다.
        """
        out = {}
        for agency, rec in sorted(self.state.items()):
            hist = rec.get("history", [])
            prev, today = hist[:-1], hist[-1] if hist else 0
            if len(prev) < min_history or not today:
                continue
            mid = median(prev)
            if mid and (today >= mid * factor or today <= mid / factor):
                out[agency] = (today, mid)
        return out

    def save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.state, indent=1, sort_keys=True))


def health_path_for(state: Path | None) -> Path | None:
    """--state seen.json 이면 같은 폴더의 seen.health.json."""
    return state.with_name(f"{state.stem}.health.json") if state is not None else None
