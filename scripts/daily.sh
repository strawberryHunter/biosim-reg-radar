#!/usr/bin/env bash
# 매일 아침 실행 스크립트. .github/workflows/daily.yml 이 호출하고, 로컬에서도 똑같이 돌릴 수 있다.
# 운영 전환(합성 → 실제, 발송 켜기)은 이 파일이 아니라 환경변수(저장소 변수)로 한다.
#
# 환경변수
#   RADAR_SOURCE      synthetic(기본) | live
#   RADAR_POST        true 일 때만 Slack 발송. 빈 값·false 는 발송 안 함
#   RADAR_SINCE_DAYS  최근 며칠치를 볼지 (기본 7). 이미 보낸 공지는 state 로 걸러진다
#   RADAR_STATE_DIR   실행 간 상태 폴더 (기본 .radar-state). seen-<모드>.json 을 둔다
#   RADAR_OUT         다이제스트 출력 폴더 (기본 reports)
#   RADAR_DATE        실행일 YYYY-MM-DD (기본: live 는 오늘(KST), synthetic 은 합성 데이터의 마지막 날)
#   ANTHROPIC_API_KEY 있으면 --llm 을 켠다. 값은 어디에도 출력하지 않는다
#   SLACK_WEBHOOK_URL --post 일 때 사용 (radar.cli 가 직접 읽음)
#   RADAR_DRY_RUN=1   실행하지 않고 조립한 명령만 출력 (테스트용)
set -euo pipefail

cd "$(dirname "$0")/.."
fail() { echo "daily.sh: $*" >&2; exit 64; }

# python 이 없고 python3 만 있는 환경(macOS 기본 등)도 그대로 돌게 한다. 가상환경을 켜면 그 python 을 쓴다.
if [[ -z "${PYTHON:-}" ]]; then
  if command -v python >/dev/null 2>&1; then PYTHON=python
  elif command -v python3 >/dev/null 2>&1; then PYTHON=python3
  else fail "python (3.11+) not found; see docs/TUTORIAL.md section 1"; fi
fi

source_mode="${RADAR_SOURCE:-synthetic}"
case "$source_mode" in synthetic|live) ;; *) fail "RADAR_SOURCE must be synthetic or live (got: $source_mode)";; esac

post="${RADAR_POST:-}"
case "$post" in true|false|"") ;; *) fail "RADAR_POST must be true or false (got: $post)";; esac

since_days="${RADAR_SINCE_DAYS:-7}"
[[ "$since_days" =~ ^[0-9]+$ ]] || fail "RADAR_SINCE_DAYS must be a number (got: $since_days)"

state_dir="${RADAR_STATE_DIR:-.radar-state}"
out="${RADAR_OUT:-reports}"
# 합성 모드의 기본 실행일은 합성 데이터의 마지막 날이다. 오늘 날짜로 하면 데이터가 끝난 뒤
# (2026-12 이후) 처음 돌리는 사람도 "최근 7일" 이 비어 0건만 보게 된다.
if [[ -n "${RADAR_DATE:-}" ]]; then run_date="$RADAR_DATE"
elif [[ "$source_mode" == "synthetic" ]]; then
  run_date="$("$PYTHON" -c 'from pathlib import Path; from radar.sources import FixtureSource
print(max(a.published for a in FixtureSource(Path("data/synthetic/feeds")).fetch()))')"
else run_date="$("$PYTHON" -c 'from radar.cli import today_kst; print(today_kst())')"; fi
since="$("$PYTHON" -c 'import sys; from datetime import date, timedelta
print((date.fromisoformat(sys.argv[1]) - timedelta(days=int(sys.argv[2]))).isoformat())' "$run_date" "$since_days")"

args=(-m radar.cli --source "$source_mode" --date "$run_date" --since "$since"
      --state "$state_dir/seen-$source_mode.json" --out "$out")
if [[ -n "${ANTHROPIC_API_KEY:-}" ]]; then args+=(--llm); fi
if [[ "$post" == "true" ]]; then args+=(--post); fi

if [[ "${RADAR_DRY_RUN:-}" == "1" ]]; then
  echo "$PYTHON ${args[*]}"
  exit 0
fi
mkdir -p "$state_dir"
code=0
"$PYTHON" "${args[@]}" || code=$?

# 홈페이지: 실행마다 items JSON 을 상태 폴더에 쌓고(최근 90개), 쌓인 것으로 $out/site/index.html 을 만든다.
# 모든 피드가 실패한 날(종료 코드 2)도 수집 상태를 보여 주려고 쌓는다.
history="$state_dir/history-$source_mode"
if [[ -f "$out/items_$run_date.json" ]]; then
  mkdir -p "$history"
  # 같은 날 여러 번 돌아도 앞 실행 기록을 덮지 않게 시각을 붙인다
  cp "$out/items_$run_date.json" "$history/items_${run_date}_$(date -u +%Y%m%dT%H%M%S).json"
  kept=("$history"/items_*.json)
  if (( ${#kept[@]} > 90 )); then rm -f "${kept[@]:0:${#kept[@]}-90}"; fi
  "$PYTHON" -m radar.site --reports "$history" --out "$out/site/index.html" >/dev/null
fi
exit "$code"
