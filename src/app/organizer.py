"""정리 세션: 회의가 끝난 뒤 draft.md·final.md를 쓰는 대화형 클로드 세션의 입력 묶기, 띄우기, 상태.
입력은 코드가 고정한다(클로드가 고르지 않음). 리포 세션이 떠 있는 환경(Orca, herdr, 고스티) 바로 옆에 띄운다.

  record-kit organize input [기록폴더]    입력 묶음(.internal/state/organizer/input.md)만 만든다
  record-kit organize start [기록폴더] [--force]   입력을 묶고 정리 세션을 옆에 띄운다(닫혔던 세션이면 이어서 연다)
  record-kit organize done [기록폴더]     정리 끝 표시(정리 세션이 마지막에 부른다). 기록 목록도 다시 만든다
  record-kit organize status [기록폴더]   닫힘·보정·정리 상태 한 줄씩(리포 세션이 본다)"""
import datetime, glob, json, os, re, shlex, subprocess, sys, time

from common import pid_alive, read_json
from folder import current_folder, folder_kind, head_info, record_info, write_index
from paths import (ANSWERS, APPROVALS, ASSISTANT_SESSIONS, BACKGROUND_FILE, CLOSED, CONTEXT_DIR, DRAFT, FINAL, FINAL_STATE,
                   INDEX, LAUNCHER, ORG_CHANGES, ORG_DONE, ORG_EXITED, ORG_INPUT, ORG_PID, ORG_SESSION, ORGANIZER_SCRIPT, PUBLICATION,
                   QUEUE, RECORDS, ROOT, SUMMARY, TRANSCRIPT, CORRECT_STATUS, ensure_layout)
from settings import load_approvals, user_name

PREV_SECTIONS = ("회의 요약", "실행 항목")          # 직전 같은 회의 final에서 가져올 절(이 말이 든 제목)
LIVE_SECTIONS = ("결정 사항", "할 일")              # final이 없을 때 summary.md에서 가져올 칸


def read(path, default=""):
    try:
        return open(path, encoding="utf-8").read()
    except OSError:
        return default


# ── 어시스턴트 Q&A ──

def assistant_qa(folder):
    """어시스턴트 대화 파일(시작 훅이 적은 목록)에서 사용자가 친 질문과 어시스턴트의 글 답만 뽑는다.
    훅이 붙인 대화 기록·도구 호출·생각은 뺀다. 반환: [(시각, 질문, 답)]."""
    out, seen = [], set()
    for line in read(os.path.join(folder, ASSISTANT_SESSIONS)).splitlines():
        parts = line.split("\t")
        if len(parts) < 4 or parts[3] in seen:
            continue
        seen.add(parts[3])
        try:
            rows = [json.loads(l) for l in open(parts[3], encoding="utf-8") if l.strip()]
        except (OSError, ValueError):
            continue
        q = None
        for d in rows:
            m = d.get("message") or {}
            c = m.get("content")
            if d.get("type") == "user" and isinstance(c, str) and not d.get("isMeta"):
                if c.lstrip().startswith(("<command-", "<local-command", "<bash-")):
                    continue
                q = [d.get("timestamp", "")[11:19], c.strip(), []]
                out.append(q)
            elif d.get("type") == "assistant" and q is not None and isinstance(c, list):
                q[2] += [b.get("text", "").strip() for b in c if b.get("type") == "text" and b.get("text", "").strip()]
    return [(t, qq, "\n".join(a)) for t, qq, a in out]


def utc_to_local(ts):
    """대화 파일 시각(UTC HH:MM:SS) → 이 맥의 시각."""
    try:
        t = datetime.datetime.strptime(ts, "%H:%M:%S").replace(year=2000, tzinfo=datetime.timezone.utc)
        return t.astimezone().strftime("%H:%M:%S")
    except ValueError:
        return ts


# ── 직전 같은 회의 ──

def title_key(t):
    """제목 비교용: 날짜·숫자·괄호·기호를 빼고 붙인다. '주간회의 (12/1)' → '주간회의'."""
    t = re.sub(r"\(.*?\)|\[.*?\]", "", t or "")
    return re.sub(r"[^가-힣A-Za-z]", "", t).lower()


def meeting_title(folder):
    return record_info(folder).get("제목", "")


def prev_meeting(folder):
    """기록 목록과 같은 근거(각 폴더 머리 정보)로, 이 회의보다 앞선 같은 종류·같은 제목 회의 중 가장 최근 것. 없으면 None."""
    me, kind = title_key(meeting_title(folder)), folder_kind(folder)
    if not me:
        return None
    name = os.path.basename(folder.rstrip("/"))
    try:
        names = sorted((n for n in os.listdir(RECORDS) if not n.startswith(".") and n < name
                        and os.path.isdir(os.path.join(RECORDS, n))), reverse=True)
    except OSError:
        return None
    for n in names:
        d = os.path.join(RECORDS, n)
        if folder_kind(d) == kind and title_key(meeting_title(d)) == me:
            return d
    return None


def sections(md, words, max_level=6):
    """제목에 words 중 하나가 든 절을 그 절 끝(같거나 높은 단계의 다음 제목)까지 뽑는다."""
    lines, out, i = md.splitlines(), [], 0
    while i < len(lines):
        m = re.match(r"^(#{1,6})\s+(.*)", lines[i])
        if m and len(m.group(1)) <= max_level and any(w in m.group(2) for w in words):
            lvl, j = len(m.group(1)), i + 1
            while j < len(lines):
                n = re.match(r"^(#{1,6})\s", lines[j])
                if n and len(n.group(1)) <= lvl:
                    break
                j += 1
            out.append("\n".join(lines[i:j]).strip())
            i = j
        else:
            i += 1
    return "\n\n".join(out)


def prev_excerpt(folder):
    """(설명 한 줄, 본문). final이 있으면 회의 요약·실행 항목 절, 없으면 실시간 정리본의 결정 사항·할 일(확정 아님 표시)."""
    d = prev_meeting(folder)
    if not d:
        return "지난 같은 회의 없음", ""
    name = os.path.basename(d)
    fin = read(os.path.join(d, FINAL))
    if fin:
        body = sections(fin, PREV_SECTIONS)
        if body:
            return f"{name}/final.md의 '회의 요약'·'실행 항목' 절", body
    live = sections(read(os.path.join(d, SUMMARY)), LIVE_SECTIONS)
    if live:
        return f"{name}/summary.md(실시간 정리본, 확정 아님)의 '결정 사항'·'할 일'", live
    return f"지난 같은 회의({name})는 있지만 가져올 요약이 없음", ""


# ── 입력 묶음 ──

def background_map(folder):
    p = read(os.path.join(folder, BACKGROUND_FILE)).strip()
    if not p:
        return "배경 자료 없음"
    if not os.path.exists(p):
        return f"배경 자료({p})를 찾지 못함"
    try:
        from background import build_background_map
        return build_background_map(p)[0]
    except Exception as e:
        return f"배경 자료({p}) 목차를 만들지 못함({e}). Glob으로 찾는다"


def context_pick(folder):
    try:
        from context import Book, describe, pick
        book = Book()
        if not book.exists():
            return "맥락 사전이 비어 있음"
        found = pick(book, read(os.path.join(folder, TRANSCRIPT)))
        rows = []
        for i in sorted(found, key=lambda i: -sum(found[i].values())):
            kind, item, rel, org = book.items[i]
            seen = ", ".join(f"{w}({c})" for w, c in found[i].most_common(6))
            rows.append(describe(kind, item, rel, org, f"  ← 나온 형태: {seen}"))
        return "\n".join(rows) or "오늘 대화 기록에 나온 항목 없음"
    except Exception as e:
        return f"맥락 사전을 읽지 못함({e})"


def build_input(folder):
    """정리 세션 입력 묶음을 쓰고 경로를 돌려준다. 필수는 대화 기록 하나뿐, 나머지는 없으면 '없음'."""
    ensure_layout(folder)
    f = lambda rel: os.path.join(folder, rel)
    info = head_info(f(SUMMARY))
    fin = read(f(FINAL_STATE)).split()
    corrected = {"done": "함", "running": "진행 중", "failed": "실패", "skipped": "건너뜀"}.get(fin[0] if fin else "", "안 함")
    qa = assistant_qa(folder)
    prev_what, prev_body = prev_excerpt(folder)
    ap = load_approvals()
    me = user_name()
    out = [
        "# 정리 세션 입력 (record-kit이 만든 것)", "",
        f"- 사용자 이름: {me} (사용자를 이 이름 그대로 부른다)",
        f"- 기록 폴더: {folder}",
        f"- 종류: {folder_kind(folder)}",
        f"- 날짜: {info.get('날짜') or os.path.basename(folder)[:10]}",
        f"- 시간: {info.get('시간', '-')}",
        f"- 임시 제목(노트테이커): {meeting_title(folder) or '없음'}",
        f"- 보정: {corrected}" + ("" if corrected == "함" else " (대화 기록이 실시간 인식 그대로라 틀린 글자가 더 많다)"),
        f"- 쓸 파일: {f(DRAFT)}, {f(FINAL)} (읽기용 html을 만들면 {f(PUBLICATION)}/)",
        f"- 맥락 사전 변경 목록: {f(ORG_CHANGES)}",
        f"- 승인 설정({APPROVALS}): final로 넘어가기 = {ap['finalize']}, 정리 끝내기 = {ap['finish']} (ask = 사용자에게 묻고 답을 기다림, auto = 묻지 않고 진행)",
        "",
        "## 1. 통째로 읽을 파일 (Read로 끝까지. 길면 offset으로 나눠 읽는다)", "",
        f"- 대화 기록(필수): {f(TRANSCRIPT)}",
        f"- 실시간 정리본(노트테이커): {f(SUMMARY) if os.path.isfile(f(SUMMARY)) else '없음'}",
        f"- 확인 필요 답(회의 중 사용자가 버튼으로 답한 것): {f(ANSWERS) if read(f(ANSWERS)).strip() else '없음'}",
        f"- 어시스턴트 대기(회의 중 사용자 요청으로 어시스턴트가 올린 것): {f(QUEUE) if read(f(QUEUE)).strip() else '없음'}",
        "",
        f"## 2. 회의 중 사용자가 어시스턴트에게 물은 것과 답 ({len(qa)}건, 시각은 이 맥 기준)", "",
    ]
    for t, q, a in qa:
        out += [f"### [{utc_to_local(t)}] {me}: {q}", a or "(답 없음)", ""]
    if not qa:
        out += ["없음", ""]
    out += ["## 3. 오늘 대화 기록에 나온 맥락 사전 항목 (record-kit context pick)", "",
            "들린 형태(횟수)는 받아쓴 그대로다. 소리가 비슷해서 잡힌 것은 틀릴 수 있다. 여기 없는 말은 `record-kit context find 말`로 찾는다.", "",
            context_pick(folder), "",
            f"## 4. 직전 같은 회의: {prev_what}", "",
            "오늘 녹취에 근거가 있을 때만 연결한다(오늘 애매한 말을 지난 내용에 끼워 맞추지 않는다).", "",
            prev_body or "없음", "",
            "## 5. 목차만 (필요할 때 열어 본다)", "",
            f"- 지난 기록 목록: {INDEX if os.path.isfile(INDEX) else '없음'} (지난 회의 녹취·draft는 읽지 않는다)",
            f"- 맥락 사전: {CONTEXT_DIR} — 파일을 직접 열지 말고 `{LAUNCHER} context find 말`로 찾는다", "",
            "### 배경 자료", "", background_map(folder), ""]
    path = f(ORG_INPUT)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(out))
    return path


# ── 옆에 띄우기 ──

def detect_env(env=None):
    """리포 세션이 떠 있는 환경: orca | herdr | ghostty | None."""
    env = env or os.environ
    if env.get("HERDR_ENV") == "1":
        return "herdr"
    if env.get("TERM_PROGRAM") == "Orca" or env.get("ORCA_TERMINAL_HANDLE"):
        return "orca"
    if env.get("TERM_PROGRAM", "").lower() == "ghostty":
        return "ghostty"
    return None


GHOSTTY_SPLIT = '''on run argv
  tell application "Ghostty"
    set t to focused terminal of selected tab of front window
    set n to split t direction right
    input text (item 1 of argv) to n
    send key "enter" to n
    focus n
    return id of n
  end tell
end run'''


def launch_beside(cmd, title="회의 정리"):
    """cmd를 리포 세션 옆에 띄운다. 반환: (환경, 결과 글). 띄우지 못하면 환경 None."""
    where = detect_env()
    run = lambda a: subprocess.run(a, capture_output=True, text=True, timeout=30)
    try:
        if where == "orca":
            r = run(["orca", "terminal", "create", "--worktree", f"path:{ROOT}", "--title", title, "--command", cmd, "--focus", "--json"])
            if r.returncode != 0:
                r = run(["orca", "terminal", "create", "--worktree", "active", "--title", title, "--command", cmd, "--focus", "--json"])
            return (where, r.stdout.strip()) if r.returncode == 0 else (None, f"Orca 탭 열기 실패: {(r.stderr or r.stdout).strip()[:300]}")
        if where == "herdr":
            r = run(["herdr", "pane", "split", "--current", "--direction", "right", "--cwd", ROOT])
            if r.returncode != 0:
                return None, f"herdr 칸 나누기 실패: {(r.stderr or r.stdout).strip()[:300]}"
            try:
                d = json.loads(r.stdout)
                pid = str(d.get("pane_id") or d.get("id") or (d.get("pane") or {}).get("id") or "")
            except ValueError:
                m = re.search(r"\S+", r.stdout)
                pid = m.group(0) if m else ""
            r = run(["herdr", "pane", "run", pid, "--focus", "bash", "-lc", cmd])
            return (where, f"herdr 칸 {pid}") if r.returncode == 0 else (None, f"herdr 실행 실패: {(r.stderr or r.stdout).strip()[:300]}")
        if where == "ghostty":
            r = run(["osascript", "-e", GHOSTTY_SPLIT, cmd])
            return (where, f"고스티 칸 {r.stdout.strip()}") if r.returncode == 0 else (None, f"고스티 칸 나누기 실패: {r.stderr.strip()[:300]}")
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, f"{where} 띄우기 실패: {e}"
    return None, "Orca·herdr·고스티 안이 아니라 옆에 띄우지 못했습니다"


# ── 상태 ──

def org_state(folder):
    """정리 세션 상태: none(안 띄움) / running / done / exited(끝내지 않고 꺼짐)."""
    f = lambda rel: os.path.join(folder, rel)
    if os.path.isfile(f(ORG_DONE)):
        return "done"
    if not os.path.isfile(f(ORG_SESSION)):
        return "none"
    if os.path.isfile(f(ORG_EXITED)) and os.path.getmtime(f(ORG_EXITED)) >= os.path.getmtime(f(ORG_SESSION)):
        return "exited"
    try:
        if not pid_alive(int(read(f(ORG_PID)).strip())):
            return "exited"                       # 탭이 강제로 닫혀 exited를 못 남긴 경우
    except ValueError:
        pass                                      # PID 기록 전(막 띄운 참)
    return "running"


def status_lines(folder):
    f = lambda rel: os.path.join(folder, rel)
    fin = read(f(FINAL_STATE)).split()
    return [f"folder\t{folder}",
            f"closed\t{read(f(CLOSED)).strip() or 'no'}",
            f"correct\t{fin[0] if fin else 'none'}",
            f"organizer\t{org_state(folder)}",
            f"draft\t{'yes' if os.path.isfile(f(DRAFT)) else 'no'}",
            f"final\t{'yes' if os.path.isfile(f(FINAL)) else 'no'}"]


def last_folder():
    """폴더를 안 줬을 때: 진행 중 표시(.current)가 가리키는 기록."""
    return current_folder()


def run_organize(args):
    folder = os.path.abspath(args.dir) if args.dir else last_folder()
    if not folder or not os.path.isdir(folder):
        print("기록 폴더가 없습니다(폴더를 주세요).", file=sys.stderr)
        return 1
    if args.action == "status":
        print("\n".join(status_lines(folder)))
        return 0
    if args.action == "done":
        os.makedirs(os.path.dirname(os.path.join(folder, ORG_DONE)), exist_ok=True)
        with open(os.path.join(folder, ORG_DONE), "w") as fh:
            fh.write(datetime.datetime.now().isoformat(timespec="seconds") + "\n")
        write_index()
        print(f"정리 끝 표시를 남기고 기록 목록을 다시 만들었습니다: {folder}")
        return 0
    if not os.path.isfile(os.path.join(folder, TRANSCRIPT)):
        print(f"대화 기록이 없어 정리할 수 없습니다: {os.path.join(folder, TRANSCRIPT)}", file=sys.stderr)
        return 1
    path = build_input(folder)
    print(f"입력 묶음: {path}")
    if args.action == "input":
        return 0
    if org_state(folder) == "running" and not args.force:
        print("정리 세션이 이미 떠 있습니다. 닫혔는데 이렇게 나오면 --force로 다시 띄웁니다(이어서 열림).")
        return 1
    # 옆 탭·칸은 이 프로세스의 환경을 물려받지 않아 시험용 위치(RK_RECORDS·RK_DATA)를 명령에 붙여 넘긴다
    env = " ".join(f"{k}={shlex.quote(os.environ[k])}" for k in ("RK_RECORDS", "RK_DATA") if os.environ.get(k))
    cmd = f"{'env ' + env + ' ' if env else ''}{shlex.quote(ORGANIZER_SCRIPT)} {shlex.quote(folder)}"
    where, msg = launch_beside(cmd)
    if not where:
        print(f"{msg}\n직접 여세요: {cmd}")
        return 1
    print(f"정리 세션을 {where} 옆에 띄웠습니다. {msg}")
    return 0


# ── 기다리기: 리포 세션이 회의 끝·보정 끝·정리 끝을 기다린다 ──

def correcting(folder):
    """보정이 돌고 있나(결과가 running이고 보정 프로세스가 살아 있음)."""
    st = read(os.path.join(folder, FINAL_STATE)).split()
    return bool(st) and st[0] == "running" and pid_alive((read_json(os.path.join(folder, CORRECT_STATUS)) or {}).get("pid"))


def wait_done(folder, what):
    """what이 끝났으면 (끝, 한 줄 결과)."""
    f = lambda rel: os.path.join(folder, rel)
    if what == "closed":
        t = read(f(CLOSED)).strip()
        return bool(t), f"closed\t{t}"
    if what == "correct":
        if correcting(folder):
            return False, ""
        st = read(f(FINAL_STATE)).split()
        return True, f"correct\t{st[0] if st else 'none'}"
    s = org_state(folder)
    return s in ("done", "exited", "none"), f"organizer\t{s}"


def run_wait(args):
    """closed(회의 창 닫힘) / correct(보정 끝) / organizer(정리 세션 끝남·꺼짐)까지 기다렸다가 결과 한 줄을 찍는다.
    폴더는 처음에 정한다(기다리는 사이 새 회의가 열려 .current가 바뀌어도 따라가지 않는다)."""
    folder = os.path.abspath(args.dir) if args.dir else last_folder()
    if not folder or not os.path.isdir(folder):
        print("기록 폴더가 없습니다(폴더를 주세요).", file=sys.stderr)
        return 1
    deadline = time.time() + args.timeout if args.timeout else None
    while True:
        done, line = wait_done(folder, args.what)
        if done:
            print(f"{line}\t{folder}", flush=True)
            return 0
        if deadline and time.time() >= deadline:
            print(f"timeout\t{args.what}\t{folder}", flush=True)
            return 3
        time.sleep(args.every)
