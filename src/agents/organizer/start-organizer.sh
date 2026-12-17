#!/bin/bash
# 정리 세션(회의 뒤 draft·final을 쓰는 대화형 클로드)을 연다. 인자: 기록 폴더. 전에 열었다 닫힌 세션이면 이어서 연다.
# 보통은 `record-kit organize start`가 리포 세션 옆(Orca 탭, herdr 칸, 고스티 칸)에 띄운다.
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../../.." && pwd)"
F="${1:?기록 폴더를 주세요}"
F="$(cd "$F" && pwd)" || exit 1
RK="$ROOT/installed/record-kit"
S="$F/.internal/state/organizer"
mkdir -p "$S"

# 설정은 견본을 채운 JSON을 바로 넘긴다(전역 설정·지침·훅을 넣지 않는다: --setting-sources project,local + claudeMdExcludes)
SETTINGS="$("$RK" settings organizer)" || { echo "설정을 만들지 못했습니다. 이 리포에서 '설치해줘'를 먼저 하세요." >&2; exit 1; }

# 읽을 곳: data(기록·맥락 사전·설정), 스킬(참고 문서), 배경 자료
ADD=(--add-dir "$ROOT/data" --add-dir "$ROOT/.agents")
BG="$(head -n 1 "$F/.internal/state/background" 2>/dev/null | tr -d '\r\n')"
if [ -d "$BG" ]; then ADD+=(--add-dir "$BG"); elif [ -f "$BG" ]; then ADD+=(--add-dir "$(dirname "$BG")"); fi

export RK_RECORD_DIR="$F" RK_LAUNCHER="$RK" RK_ROOT="$ROOT"   # 스킬이 스크립트를 $RK_ROOT 기준으로 부른다
cd "$HERE" || exit 1
echo $$ > "$S/pid"
trap 'date +%Y-%m-%dT%H:%M:%S > "$S/exited"' EXIT
trap 'exit 129' HUP TERM INT                                   # 탭을 닫아도 EXIT 트랩으로 exited를 남긴다
ARGS=(--model opus --setting-sources project,local --settings "$SETTINGS" --append-system-prompt-file "$HERE/PROMPT.md" "${ADD[@]}")

ID="$(head -n 1 "$S/session" 2>/dev/null | tr -d '\r\n')"
if [ -n "$ID" ] && ls "${CLAUDE_CONFIG_DIR:-$HOME/.claude}"/projects/*/"$ID.jsonl" >/dev/null 2>&1; then
  touch "$S/session"
  claude "${ARGS[@]}" --resume "$ID" "다시 열렸어요. 하던 정리를 이어서 해요. 지금 어디까지 했는지 사용자에게 한 줄로 알려요."
else
  ID="$(uuidgen | tr 'A-Z' 'a-z')"
  echo "$ID" > "$S/session"
  claude "${ARGS[@]}" --session-id "$ID" -n "회의 정리 $(basename "$F")" "입력 묶음 $F/.internal/state/organizer/input.md 를 읽고 지침대로 정리를 시작해요."
fi
