"""고스티 새 창을 칸 넷으로 열기(start)와 닫기."""
import argparse, shutil, collections, datetime, io, json, os, re, shlex, signal, socket, subprocess
import sys, threading, queue, time, uuid, wave, urllib.request, math, unicodedata

from common import DEFAULT_KIND, SOURCE_NAME, SYSTEM_KINDS
from folder import current_folder, kinds, mark_closed, new_meeting_folder, recorder_alive
from notetaker import load_template
from paths import BACKGROUND_FILE, CURRENT, LAUNCHER, MAIN_PY, PANES, RECORDS
from assistant import assistant_cmd
from record import ensure_recorder, stop_recorder

GHOSTTY_CLOSE = '''on run argv
  tell application "Ghostty"
    set wid to item 1 of argv
    set ids to rest of argv
    set found to false
    repeat with w in windows
      if (id of w) is wid then set found to true
    end repeat
    if not found then return "gone"
    -- 왼쪽 칸 클로드는 /exit 로 먼저 끝낸다
    try
      set t1 to first terminal whose id is (item 1 of ids)
      input text "/exit" to t1
      send key "enter" to t1
    end try
    return "ok"
  end tell
end run'''

GHOSTTY_EXIT_SHELLS = '''on run argv
  tell application "Ghostty"
    repeat with tid in argv
      try
        set t to first terminal whose id is tid
        input text "exit" to t
        send key "enter" to t
      end try
    end repeat
  end tell
end run'''

GHOSTTY_CLOSE_WIN = '''on run argv
  tell application "Ghostty"
    repeat with w in windows
      if (id of w) is (item 1 of argv) then
        close window w
        return "closed"
      end if
    end repeat
    return "gone"
  end tell
end run'''


def run_stop(args):
    """녹음기를 끈다. --close면 이 회의 창도 닫는다. --detach면 따로 떨어진 프로세스로 돌리고 바로 돌아온다
    (어시스턴트가 자기 창을 닫을 때: 창이 닫히며 어시스턴트가 꺼져도 닫기가 끝까지 간다)."""
    if getattr(args, "detach", False):
        cmd = [sys.executable, MAIN_PY, "stop"] + (["--close"] if getattr(args, "close", False) else [])
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        print("녹음을 멈추고" + (" 회의 창을 닫습니다." if getattr(args, "close", False) else "니다."))
        return 0
    rc = stop_recorder()
    if getattr(args, "close", False):
        return close_meeting_window(rc)
    return rc


def close_meeting_window(rc):
    """녹음기를 끈 뒤(이미 stop_recorder 가 기다렸다) 이 회의의 창만 조용히 닫는다."""
    folder = current_folder()
    pj = os.path.join(folder, PANES) if folder else None
    if not pj or not os.path.isfile(pj):
        print("닫을 창 기록(state/window/panes.json)이 없습니다. 창은 직접 닫으세요.")
        return rc
    info = json.load(open(pj))
    if info.get("terminal") != "ghostty" or "panes" not in info:
        print("이 회의는 자동으로 닫을 수 없는 창입니다. 직접 닫으세요.")
        return rc
    w, p = info["window"], info["panes"]
    try:
        # 노트테이커와 보정은 창과 따로 돈다: 대화 기록 칸이 닫히면 노트테이커는 마지막 정리를 하고 스스로 끝낸다
        # 1) 왼쪽 칸 클로드에 /exit, 모든 칸의 셸에 exit (예전 칸 기록도 그대로 닫힌다)
        ids = [p["agent"]] + [v for k, v in p.items() if k != "agent"]
        if osa(GHOSTTY_CLOSE, [w] + ids) == "gone":
            print("창이 이미 닫혀 있습니다.")
            return rc
        time.sleep(4)
        osa(GHOSTTY_EXIT_SHELLS, ids)
        time.sleep(2)
        # 2) 그래도 남아 있으면 창을 닫는다(칸 프로그램은 창이 닫힐 때 끝난다)
        res = osa(GHOSTTY_CLOSE_WIN, [w])
        print("회의 창을 닫았습니다." if res in ("closed", "gone") else f"창 닫기 결과: {res}")
        if res in ("closed", "gone"):
            mark_closed(folder)                   # 대화 기록 칸이 남기지만, 못 남겼을 때를 대비
    except Exception as e:
        print(f"창 닫기 실패: {e} (창은 직접 닫으세요)", file=sys.stderr)
    return rc


# ───────────────────────── 칸 넷 열기 (start) ─────────────────────────

def detect_terminal():
    return "ghostty" if os.path.isdir("/Applications/Ghostty.app") else "manual"


def osa(script, argv):
    r = subprocess.run(["timeout", "20", "osascript", "-e", script] + list(argv), capture_output=True, text=True)
    if r.returncode != 0:
        why = "20초 안에 끝나지 않음(제어 허용 창 대기 가능)" if r.returncode == 124 else (r.stderr.strip() or r.stdout.strip())
        raise RuntimeError(why[:300])
    return r.stdout.strip()


GHOSTTY_SCRIPT = '''on run argv
  tell application "Ghostty"
    set w to new window
    set t1 to focused terminal of selected tab of w
    set t3 to split t1 direction right
    set t2 to split t1 direction down
    set t4 to split t3 direction down
    set ts to {t1, t2, t3, t4}
    repeat with i from 1 to 4
      input text (item i of argv) to (item i of ts)
      send key "enter" to (item i of ts)
    end repeat
    focus t1
    return (id of w) & "|" & (id of t1) & "|" & (id of t2) & "|" & (id of t3) & "|" & (id of t4)
  end tell
end run'''

def open_ghostty(cmds):
    w, t1, t2, t3, t4 = osa(GHOSTTY_SCRIPT, cmds).split("|")
    return {"terminal": "ghostty", "window": w, "panes": {"agent": t1, "ask": t2, "notes": t3, "log": t4}}


def run_start(args):
    kind = unicodedata.normalize("NFC", args.kind or DEFAULT_KIND)
    if kind not in kinds():
        print(f"없는 종류입니다: {kind} (있는 종류: {', '.join(kinds())})", file=sys.stderr)
        return 1
    tpl = load_template(kind)
    ctx = None
    if args.background:
        ctx = os.path.abspath(os.path.expanduser(args.background))
        if not os.path.exists(ctx):
            print(f"배경 자료가 없습니다: {ctx}", file=sys.stderr)
            return 1
    if recorder_alive():
        print("이미 돌고 있는 녹음이 있습니다. 먼저 `record-kit stop`을 하세요.", file=sys.stderr)
        return 1
    if not (args.input or args.lavfi) and not ensure_recorder():
        return 1
    term = args.terminal or detect_terminal()
    folder = new_meeting_folder(args.name, kind)    # 이름을 주면 그것이 제목(폴더 이름은 날짜_시각)
    with open(CURRENT, "w") as f:
        f.write(folder + "\n")
    if ctx:
        with open(os.path.join(folder, BACKGROUND_FILE), "w", encoding="utf-8") as f:
            f.write(ctx + "\n")
    env = f"RK_RECORDS={shlex.quote(RECORDS)} RK_RECORD_DIR={shlex.quote(folder)}"
    if os.environ.get("RK_DATA"):   # 시험용 데이터 위치: 칸의 녹음·노트테이커가 이 위치의 교정표·용어를 읽게
        env += f" RK_DATA={shlex.quote(os.environ['RK_DATA'])}"
    if ctx:
        env += f" RK_BACKGROUND={shlex.quote(ctx)}"
    me = shlex.quote(LAUNCHER)
    source = args.source or ("system" if kind in SYSTEM_KINDS else "mic")
    rec_opts = ""
    for flag, val in (("--input", args.input), ("--lavfi", args.lavfi), ("--source", source), ("--repass-min", args.repass_min)):
        if val is not None and val != "":
            rec_opts += f" {flag} {shlex.quote(str(val))}"
    sum_opts = f" --interval {args.interval:g}" if args.interval else ""
    # 칸 넷: 왼쪽 위 어시스턴트, 왼쪽 아래 확인 필요, 오른쪽 위 내용 정리, 오른쪽 아래 대화 기록(녹음기와 노트테이커를 이 칸이 띄운다)
    d = shlex.quote(folder)
    cmds = [assistant_cmd(env),
            f"env {env} {me} pane ask --dir {d} --fit",
            f"env {env} {me} pane notes --dir {d}",
            f"env {env} {me} pane log --dir {d} --fit --spawn{rec_opts}{sum_opts}"]
    print(f"회의 폴더: {folder}")
    print(f"종류: {kind}")
    print(f"소리: {'시험용 ' + ('파일' if args.input else '신호') if (args.input or args.lavfi) else SOURCE_NAME[source]}")
    print(f"배경 자료: {ctx or '없음'}")
    try:
        from context import meeting_note            # 받아쓰기·노트테이커가 각자 맥락 사전을 바로 읽는다. 여기서는 알림만
        print(meeting_note())
    except ImportError as e:
        print(f"⚠️ 맥락 사전을 쓰지 못했습니다({e}). 이 리포에서 '설치해줘'로 PyYAML을 설치하세요")
    opened = None
    if term != "manual":
        try:
            if term == "ghostty":
                opened = open_ghostty(cmds)
            else:
                print(f"알 수 없는 터미널: {term}", file=sys.stderr)
        except Exception as e:
            print(f"경고: {term} 자동 칸 나누기 실패, 손으로 여는 방법으로 내려갑니다. 이유: {e}", file=sys.stderr)
    if opened:
        with open(os.path.join(folder, PANES), "w") as f:
            json.dump(opened, f, ensure_ascii=False)
        print(f"{opened['terminal']}에서 칸 넷을 열었습니다: {json.dumps({k: v for k, v in opened.items() if k != 'terminal'}, ensure_ascii=False)}")
        print("왼쪽 위 어시스턴트, 왼쪽 아래 확인 필요, 오른쪽 위 내용 정리, 오른쪽 아래 대화 기록. 녹음은 대화 기록 칸 아래 버튼으로 다룹니다. 창을 닫을 때는 `record-kit stop --close`.")
        return 0
    print("\n칸 넷을 직접 여세요. 칸마다 아래 한 줄을 붙여 넣습니다(1 어시스턴트, 2 확인 필요, 3 내용 정리, 4 대화 기록).")
    for i, c in enumerate(cmds, 1):
        print(f"\n[{i}] {c}")
    print()
    return 0
