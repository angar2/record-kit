#!/bin/bash
# 어시스턴트(회의 창 왼쪽 위 칸의 클로드 세션)를 연다. 추가 인자는 claude에 그대로 넘긴다.
# 환경 변수:
#   RK_RECORD_DIR  기록 폴더(없으면 $RK_RECORDS/.current 를 훅이 찾는다)
#   RK_RECORDS     기록 폴더 루트(기본: 리포/data/records)
#   RK_BACKGROUND  배경 자료(폴더나 파일 하나. 주면 읽기를 허용하고, 없으면 자료 없이 간다)
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../../.." && pwd)"
RK_RECORDS="${RK_RECORDS:-$ROOT/data/records}"
RK_LAUNCHER="$ROOT/installed/record-kit"     # 어시스턴트가 회의를 끝낼 때 부른다(stop --close --detach)
export RK_RECORDS RK_LAUNCHER
cd "$HERE" || exit 1

# 설정은 파일로 남기지 않고 견본을 채운 JSON을 바로 넘긴다(훅 경로, CLAUDE.md 빼기, 배경 자료 읽기 허용)
SETTINGS="$("$ROOT/installed/record-kit" settings assistant)" || { echo "설정을 만들지 못했습니다. 이 리포에서 '설치해줘'를 먼저 하세요." >&2; exit 1; }

ADD=(--add-dir "$RK_RECORDS")
if [ -n "${RK_BACKGROUND:-}" ]; then
  if [ -d "$RK_BACKGROUND" ]; then ADD+=(--add-dir "$RK_BACKGROUND")
  elif [ -f "$RK_BACKGROUND" ]; then ADD+=(--add-dir "$(dirname "$RK_BACKGROUND")")
  fi
fi

# --setting-sources project,local : 사용자 전역 설정(~/.claude/settings.json)의 훅을 읽지 않는다.
# 전역 CLAUDE.md와 이 리포의 AGENTS.md·CLAUDE.md는 설정의 claudeMdExcludes 가 뺀다. 지침은 PROMPT.md를 시스템 프롬프트 뒤에 붙인다.
exec claude \
  --model sonnet \
  --effort medium \
  --setting-sources project,local \
  --settings "$SETTINGS" \
  --append-system-prompt-file "$HERE/PROMPT.md" \
  "${ADD[@]}" \
  "$@"
