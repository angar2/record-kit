#!/bin/bash
# SessionStart 훅: 어시스턴트 대화 파일 경로를 기록 폴더에 남기고, 배경 자료 목차(record-kit background-map)와 이번 자리 종류, 정리 칸을 컨텍스트에 넣고(자료가 없으면 "배경 자료 없음"),
# 대화 기록 주입 메모를 비운다(다음 첫 질문에 transcript.md 전체와 현재 회의록이 넘어간다).
HERE="$(cd "$(dirname "$0")" && pwd)"
. "$HERE/_common.sh"
IN="$(cat)"      # 훅 입력(JSON). source가 startup·resume·clear·compact 중 무엇이든 같은 동작.
DIR="$(find_record_dir)"
# 어시스턴트 대화 파일 경로를 기록 폴더에 한 줄씩 남긴다(/clear마다 새 파일이 생긴다). 회의 뒤 정리 세션이 Q&A를 뽑아 쓴다.
if [ -n "$DIR" ]; then
  printf '%s' "$IN" | /usr/bin/python3 -c '
import json, sys, datetime
try:
    d = json.load(sys.stdin)
except ValueError:
    sys.exit(0)
if d.get("transcript_path"):
    print("\t".join([datetime.datetime.now().isoformat(timespec="seconds"), d.get("source", ""), d.get("session_id", ""), d["transcript_path"]]))
' >> "$DIR/$P_SESSIONS" 2>/dev/null
fi
# 배경 자료: 환경 변수 RK_BACKGROUND → 기록 폴더의 state/background
C="${RK_BACKGROUND:-}"
if [ -z "$C" ] && [ -n "$DIR" ] && [ -f "$DIR/$P_BACKGROUND" ]; then
  C="$(head -n 1 "$DIR/$P_BACKGROUND" | tr -d '\r\n')"
fi
if [ -z "$C" ]; then
  echo "[배경 자료 없음 — 이번 자리에는 연결한 자료가 없다. 근거는 대화 기록과 회의록뿐이다]"
elif [ ! -e "$C" ]; then
  echo "[배경 자료($C)를 찾지 못했다. 자료 없이 진행한다. 근거는 대화 기록과 회의록뿐이다]"
else
  # 목차(8,000자 이하). 훅 출력이 1만 자를 넘으면 앞 2KB만 들어가므로 문서 본문을 통째로 내보내지 않는다.
  "$RK_LAUNCHER" background-map "$C" 2>/dev/null || echo "[배경 자료($C)는 연결됐지만 목차를 만들지 못했다. Glob으로 훑어 근거를 찾되, 확인 못 한 내용은 말하지 마라]"
fi
# 이번 자리 종류(state/kind, 없으면 회의)와 그 정리 칸: 어시스턴트가 "내용정리 대기" 줄의 종류로 칸 이름을 쓴다
K="회의"
[ -n "$DIR" ] && [ -f "$DIR/$P_KIND" ] && K="$(head -n 1 "$DIR/$P_KIND" | tr -d '\r\n')"
T="$RK_TEMPLATES/$K.md"
[ -f "$T" ] || { K="회의"; T="$RK_TEMPLATES/회의.md"; }
if [ -f "$T" ]; then
  DESC="$(sed -n '2p' "$T")"
  SECS="$(awk '/^\[출력 모양\]/{f=1;next} /^\[/{f=0} f && /^## /{sub(/^## /,""); printf "%s%s", (n++?", ":""), $0}' "$T")"
  echo "[이번 자리 종류: $K. $DESC 내용정리 칸: $SECS. \"내용정리 대기\" 줄의 종류는 이 칸 이름 중 하나이거나 확인 답, 제목, 고침, 빼기 중 하나다]"
fi
# 주입 메모를 비운다 → 다음 첫 질문에 합친 transcript.md 전체와 현재 회의록이 넘어간다
[ -n "$DIR" ] && rm -f "$DIR/$P_SENT_LIVE" "$DIR/$P_SENT_CORRECTED" "$DIR/$P_SENT_SUMMARY"
exit 0
