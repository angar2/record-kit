#!/bin/bash
# 훅 공통: 경로와 기록 폴더 찾기. 위치는 src/app/paths.py와 맞출 것(거기를 바꾸면 여기도 바꾼다).
_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd)"     # 리포 루트
RK_RECORDS="${RK_RECORDS:-$_ROOT/data/records}"
RK_LAUNCHER="$_ROOT/installed/record-kit"
RK_TEMPLATES="$_ROOT/src/agents/notetaker/templates"

# 기록 폴더 안 위치(폴더 기준)
P_SUMMARY="summary.md"
P_TRANSCRIPT="transcript.md"
P_LIVE=".internal/stt/live.md"
P_CORRECTED=".internal/stt/corrected"
P_QUEUE=".internal/pending/from-assistant.md"
P_KIND=".internal/state/kind"
P_BACKGROUND=".internal/state/background"
P_SENT_LIVE=".internal/state/assistant/sent-live"
P_SENT_CORRECTED=".internal/state/assistant/sent-corrected"
P_SENT_SUMMARY=".internal/state/assistant/sent-summary"
P_QUEUE_LAST=".internal/state/assistant/queue-last"
P_SESSIONS=".internal/state/assistant/sessions"

# 기록 폴더 찾기: RK_RECORD_DIR 환경 변수 → $RK_RECORDS/.current 파일 순서
find_record_dir() {
  local d="${RK_RECORD_DIR:-}"
  if [ -z "$d" ]; then
    local cur="$RK_RECORDS/.current"
    [ -f "$cur" ] && d="$(head -n 1 "$cur" | tr -d '\r\n')"
  fi
  if [ -n "$d" ] && [ -d "$d" ]; then
    mkdir -p "$d/.internal/state/assistant" "$d/.internal/pending"
    printf '%s' "$d"
  fi
}
