#!/bin/bash
# UserPromptSubmit 훅 — 질문 앞에 회의 전사를 붙인다.
#  - 평소: 지난 질문 이후 .internal/stt/live.md(실시간 줄)에 새로 붙은 줄 + 새로 생긴 교정 구간 파일(.internal/stt/corrected/*.md)
#  - 컴팩트·세션 재시작 직후(inject-context.sh가 메모를 비움): 합친 transcript.md 전체
# 메모: 기록 폴더의 .internal/state/assistant/sent-live(넘긴 live.md 줄 수), sent-corrected(넘긴 교정 파일 이름들), sent-summary
HERE="$(cd "$(dirname "$0")" && pwd)"
. "$HERE/_common.sh"
INPUT="$(cat)"
DIR="$(find_record_dir)"
[ -n "$DIR" ] || exit 0

# 현재 회의록: summary.md가 지난번 넘긴 뒤 바뀌었으면 머리를 붙여 넘긴다
S="$DIR/$P_SUMMARY"
if [ -f "$S" ]; then
  SIG="$(stat -f '%m:%z' "$S" 2>/dev/null)"
  if [ "$SIG" != "$(cat "$DIR/$P_SENT_SUMMARY" 2>/dev/null)" ]; then
    echo "=== 현재 회의록($(date -r "${SIG%%:*}" +%H:%M)): 노트테이커가 대화 기록에서 정리한 것이다. 근거로 쓸 수 있고, 불분명한 것은 ===== 아래 확인 필요 목록에 있다 ==="
    cat "$S"
    echo "=== 회의록 끝 ==="
    printf '%s\n' "$SIG" > "$DIR/$P_SENT_SUMMARY"
  fi
fi

T="$DIR/$P_TRANSCRIPT"
[ -f "$T" ] || exit 0
LIVE="$DIR/$P_LIVE"
CDIR="$DIR/$P_CORRECTED"
M1="$DIR/$P_SENT_LIVE"
M2="$DIR/$P_SENT_CORRECTED"

# 줄 수·교정 파일 목록을 한 번만 잡는다. 그 뒤 생기는 것은 다음 질문 몫이다.
if [ -f "$LIVE" ]; then
  TOTAL="$(wc -l < "$LIVE" | tr -d ' ')"
else
  TOTAL=0
fi
CFILES=""
if [ -d "$CDIR" ]; then
  CFILES="$(ls "$CDIR" 2>/dev/null | grep -E '\.md$' | sort)"
fi

# 메모가 없으면(첫 질문·컴팩트·재시작) 합친 전체를 넘긴다
if [ ! -f "$M1" ] || [ ! -f "$M2" ] || [ ! -f "$LIVE" ]; then
  N="$(grep -c '^\[' "$T" 2>/dev/null)"
  echo "=== 회의 전사 전체 (교정본이 있는 구간은 교정본, 나머지는 실시간 전사, ${N:-0}줄) ==="
  tail -n +2 "$T"
  echo "=== 전사 끝 ==="
  printf '%s\n' "$TOTAL" > "$M1"
  printf '%s\n' "$CFILES" > "$M2"
  exit 0
fi

LAST="$(head -n 1 "$M1" | tr -dc '0-9')"
LAST="${LAST:-0}"
[ "$LAST" -gt "$TOTAL" ] && LAST=0
SENT="$(cat "$M2")"

# 새 교정 파일
NEWC=""
for f in $CFILES; do
  printf '%s\n' "$SENT" | grep -qxF "$f" || NEWC="$NEWC $f"
done

NEWLIVE=$((TOTAL-LAST))
if [ "$NEWLIVE" -le 0 ] && [ -z "$NEWC" ]; then
  echo "[새 전사 없음 (지난 질문 이후 추가된 줄·교정본 없음, 실시간 전사 ${TOTAL}줄)]"
  exit 0
fi

# 새 교정본이 덮는 시간대의 새 실시간 줄은 빼고 출력한다
RANGES=""
for f in $NEWC; do
  RANGES="$RANGES $(head -n 1 "$CDIR/$f" | sed -nE 's/^<!-- range ([0-9:]+) ([0-9:]+) -->$/\1-\2/p')"
done
if [ "$NEWLIVE" -gt 0 ]; then
  BODY="$(sed -n "$((LAST+1)),${TOTAL}p" "$LIVE" | awk -v ranges="$RANGES" '
    function sec(s,  p){split(s,p,":");return p[1]*3600+p[2]*60+p[3]}
    BEGIN{n=split(ranges,r," ");for(i=1;i<=n;i++){split(r[i],q,"-");lo[i]=sec(q[1]);hi[i]=sec(q[2])}}
    { if (match($0,/^\[[0-9][0-9]:[0-9][0-9]:[0-9][0-9]\]/)) {t=sec(substr($0,2,8));skip=0;for(i=1;i<=n;i++) if(t>=lo[i]&&t<hi[i]) skip=1; if(skip) next} print }')"
  if [ -n "$BODY" ]; then
    CNT="$(printf '%s\n' "$BODY" | wc -l | tr -d ' ')"
    FIRST="$(printf '%s\n' "$BODY" | grep -oE -m1 '^\[[0-9:]{8}\]' | tr -d '[]')"
    LASTT="$(printf '%s\n' "$BODY" | grep -oE '^\[[0-9:]{8}\]' | tail -n 1 | tr -d '[]')"
    echo "=== 회의 전사 새 부분 — 실시간 전사 (지난 질문 이후, ${CNT}줄, ${FIRST:-?}~${LASTT:-?}) ==="
    printf '%s\n' "$BODY"
    echo "=== 전사 끝 ==="
  fi
fi
for f in $NEWC; do
  RG="$(head -n 1 "$CDIR/$f" | sed -nE 's/^<!-- range ([0-9]{2}:[0-9]{2}):[0-9]{2} ([0-9]{2}:[0-9]{2}):[0-9]{2} -->$/\1~\2/p')"
  echo "=== ${RG:-${f%.md}} 구간 교정본 — 앞서 받은 같은 시간대의 거친 실시간 전사 대신 이것을 믿어라 ==="
  tail -n +2 "$CDIR/$f"
  echo "=== 교정본 끝 ==="
done
printf '%s\n' "$TOTAL" > "$M1"
printf '%s\n' "$CFILES" > "$M2"
exit 0
