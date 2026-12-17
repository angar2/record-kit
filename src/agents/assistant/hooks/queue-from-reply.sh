#!/bin/bash
# Stop 훅: 어시스턴트가 이번 답에 쓴 "내용정리 대기: 종류 | 내용" 줄을 기록 폴더 .internal/pending/from-assistant.md에 [HH:MM:SS] 종류 | 내용 으로 옮긴다.
#  - 어시스턴트는 파일 쓰기 권한이 없다. 대기 목록에 올리는 길은 이 줄 하나뿐이다.
#  - 노트테이커가 from-assistant.md 새 줄을 읽어 반영한다(녹음 중엔 정기 정리, 녹음 뒤엔 반영 버튼).
#  - 메모: 기록 폴더의 .internal/state/assistant/queue-last(이미 옮긴 턴의 사용자 말 uuid). 같은 턴을 두 번 옮기지 않는다.
HERE="$(cd "$(dirname "$0")" && pwd)"
. "$HERE/_common.sh"
INPUT="$(cat)"
DIR="$(find_record_dir)"
[ -n "$DIR" ] || exit 0
printf '%s' "$INPUT" | python3 -I -c '
import sys, json, re, time, os
d, q_rel, memo_rel = sys.argv[1], sys.argv[2], sys.argv[3]
try:
    inp = json.load(sys.stdin)
except Exception:
    sys.exit(0)
tp = inp.get("transcript_path") or ""
turn, texts = None, []
try:
    rows = [json.loads(l) for l in open(tp, encoding="utf-8") if l.strip()]
except (OSError, ValueError):
    rows = []
for r in reversed(rows):                      # 마지막 사용자 말 뒤의 동료 글을 모은다
    m = r.get("message") or {}
    c = m.get("content")
    if r.get("type") == "user" and not r.get("isSidechain"):
        if isinstance(c, str) or (isinstance(c, list) and any(x.get("type") == "text" for x in c)):
            turn = r.get("uuid")
            break
    if r.get("type") == "assistant" and isinstance(c, list):
        texts[:0] = [x.get("text", "") for x in c if x.get("type") == "text"]
if not texts and inp.get("last_assistant_message"):
    texts = [str(inp["last_assistant_message"])]
memo = os.path.join(d, memo_rel)
if turn:
    try:
        if open(memo).read().strip() == turn:
            sys.exit(0)
    except OSError:
        pass
items = []
for t in texts:
    for l in t.splitlines():
        m = re.match(r"^[\s>*_`-]*내용정리 대기\s*[:：]\s*(.+?)[\s*_`]*$", l)
        if m and "|" in m.group(1):
            items.append(" ".join(m.group(1).split()))
if items:
    ts = time.strftime("%H:%M:%S")
    with open(os.path.join(d, q_rel), "a", encoding="utf-8") as f:
        f.writelines(f"[{ts}] {i}\n" for i in items)
if turn:
    open(memo, "w").write(turn + "\n")
' "$DIR" "$P_QUEUE" "$P_QUEUE_LAST" 2>/dev/null
exit 0
