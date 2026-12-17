"""노트테이커: claude -p로 대화 기록을 회의록(summary.md)으로 정리한다."""
import argparse, shutil, collections, datetime, io, json, os, re, shlex, signal, socket, subprocess
import sys, threading, queue, time, uuid, wave, urllib.request, math, unicodedata

from common import hms, now, pid_alive, read_json, read_lines, write_json
from folder import current_folder, folder_kind, read_state, recorder_alive, title_lock, write_index
from paths import BACKGROUND_FILE, NOTETAKER_DIR, NOTETAKER_PROMPT, ANSWERS, CORRECT_STATUS, FINAL_STATE, LIVE, NOTE_PREV, NOTE_PROGRESS, OWNER, QUEUE, REFLECT, SUMMARY, SUM_STATUS, TEMPLATES_DIR, TITLE_LOCK, TRANSCRIPT
from settings import agent_settings

def load_template(kind):
    """templates/<종류>.md → {kind, desc, shape, secs, rules, ask}.
    파일 모양: '# 종류', 설명 줄, 그리고 [출력 모양], [종류 규칙], [확인 필요에 올릴 것] 덩어리."""
    text = open(os.path.join(TEMPLATES_DIR, kind + ".md"), encoding="utf-8").read()
    blocks, head, cur = {}, [], None
    for l in text.splitlines():
        m = re.fullmatch(r"\[(.+)\]\s*", l)
        if m:
            cur = m.group(1)
            blocks[cur] = []
        elif cur:
            blocks[cur].append(l)
        else:
            head.append(l)
    get = lambda k: "\n".join(blocks.get(k, [])).strip()
    shape = get("출력 모양")
    desc = next((l.strip() for l in head if l.strip() and not l.startswith("#")), "")
    return {"kind": kind, "desc": desc.split(".")[0],
            "shape": shape, "secs": [l[3:].strip() for l in shape.splitlines() if l.startswith("## ")],
            "rules": get("종류 규칙"), "ask": get("확인 필요에 올릴 것")}


def sum_system(tpl):
    """노트테이커 지침(src/agents/notetaker/PROMPT.md)에 종류별 양식을 채운다."""
    text = open(NOTETAKER_PROMPT, encoding="utf-8").read().rstrip("\n")
    return text.format(kind=tpl["kind"], desc=tpl["desc"], secs=", ".join(tpl["secs"]),
                             shape=tpl["shape"], ask=tpl["ask"], rules=tpl["rules"])


def transcript_lines(folder):
    return [l for l in read_lines(os.path.join(folder, TRANSCRIPT)) if l.startswith("[")]


def max_q(text):
    nums = [int(x) for x in re.findall(r"\bQ(\d+)\b", text)]
    return max(nums) if nums else 0


def call_claude(prompt, args, tpl, timeout=300):
    # --safe-mode: 전역 지침·스킬·훅·메모리·플러그인을 끈다. 없으면 그것들이 회의록에 섞인다(2026-12-10 실측).
    # 도구 막기와 CLAUDE.md 빼기는 노트테이커 설정 견본(settings.template.json)에 있고 --settings 로 넘긴다.
    cmd = ["claude", "-p", "--safe-mode", "--model", args.model, "--effort", args.effort,
           "--setting-sources", "project,local",
           "--settings", json.dumps(agent_settings("notetaker"), ensure_ascii=False),
           "--strict-mcp-config", "--disable-slash-commands",
           "--no-session-persistence", "--output-format", "text",
           "--system-prompt", sum_system(tpl)]
    r = subprocess.run(cmd, input=prompt, cwd=NOTETAKER_DIR, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"claude 종료 코드 {r.returncode}: {(r.stderr or r.stdout).strip()[:200]}")
    out = r.stdout.strip()
    out = re.sub(r"^```[a-z]*\n", "", out)
    out = re.sub(r"\n```\s*$", "", out).strip()
    if any(f"## {n}" not in out for n in tpl["secs"]):
        raise RuntimeError("정리 형식이 아닌 답이 왔습니다: " + out[:120].replace("\n", " "))
    return out


def run_summarize(args):
    """노트테이커: 녹음 중엔 interval초마다, 녹음이 멈추면 남은 대화 기록으로 한 번, 반영 버튼을 누르면 곧바로,
    보정이 끝나면 보정본으로 다시 정리한다. 녹음이 끝난 뒤 확인 필요 답과 동료가 올린 대기 목록(from-assistant.md)은 반영 버튼을 누를 때만 정리한다.
    녹음이 끝나도 끝내지 않는다(이어 녹음이 있을 수 있음). 대화 기록 칸(.owner)이 사라지면 마지막 정리 뒤 끝낸다."""
    folder = os.path.abspath(args.dir) if args.dir else current_folder()
    if not folder or not os.path.isdir(folder):
        print("회의 폴더가 없습니다(--dir 로 지정하세요).", file=sys.stderr)
        return 1
    name = os.path.basename(folder)
    tpl = load_template(folder_kind(folder))
    sumpath = os.path.join(folder, SUMMARY)
    queuepath = os.path.join(folder, QUEUE)
    anspath = os.path.join(folder, ANSWERS)
    statepath = os.path.join(folder, NOTE_PROGRESS)
    st = {"tr": 0, "queue": 0, "ans": 0, "maxq": 0, "final_at": 0}
    st.update(read_json(statepath) or {})
    stop = {"v": False}
    signal.signal(signal.SIGINT, lambda *a: stop.__setitem__("v", True))
    signal.signal(signal.SIGTERM, lambda *a: stop.__setitem__("v", True))
    sst = {"pid": os.getpid(), "phase": "live", "busy": False, "last": None, "took": None, "err": None,
           "next_at": None, "passes": 0, "interval": args.interval}

    def sstat(**kw):
        sst.update(kw)
        try:
            write_json(os.path.join(folder, SUM_STATUS), sst)
        except OSError:
            pass

    def pending():
        tl, ql, al = transcript_lines(folder), read_lines(queuepath), read_lines(anspath)
        n_tr = st["tr"] if st["tr"] <= len(tl) else 0
        return tl, ql, al, n_tr, len(tl) - n_tr + max(0, len(ql) - st["queue"]) + max(0, len(al) - st["ans"])

    def meeting_terms(tl):
        """대화 기록에 나온 사람·조직·용어를 맥락 사전에서 골라 한 줄씩. 사전이 없거나 깨지면 빈 목록."""
        try:
            from context import Book, brief
            book = Book()
            return brief(book, "\n".join(tl)) if book.exists() else []
        except Exception:
            return []

    def correcting():
        return pid_alive((read_json(os.path.join(folder, CORRECT_STATUS)) or {}).get("pid"))

    def do_pass(final=False):
        tl, ql, al, n_tr, _ = pending()
        prev = strip_info("\n".join(read_lines(sumpath))).strip()
        new_tr = tl if final else tl[n_tr:]
        new_q = ql[st["queue"]:] if st["queue"] <= len(ql) else ql
        new_ans = al[st["ans"]:] if st["ans"] <= len(al) else al
        next_q = max(st["maxq"], max_q(prev)) + 1
        asked = any(re.match(r"\[[\d:]+\]\s*제목\s*\|", l) for l in new_q)
        lock = None if asked else title_lock(folder)     # 사용자가 제목을 바꾸라고 했으면 이번만 고정을 풀고 새 제목을 받는다
        parts = [f"이름: {name}", f"종류: {tpl['kind']}", f"지금 시각: {hms(now())}", f"다음 Q 번호: Q{next_q}",
                 *([f"제목(고정): {lock}"] if lock else []),
                 "=== 회의 용어(맥락 사전에서 이 대화 기록에 나온 것) ===", "\n".join(meeting_terms(tl)) or "(없음)", "",
                 "=== 이전 정리 ===", prev or "(아직 없음)", "",
                 *(["=== 같은 회의의 실시간 기록(소리를 다르게 잘라 받아쓴 다른 기록. 아래 보정본에서 빠지거나 뭉개진 말을 보완하는 데만 쓴다) ===",
                     "\n".join(l for l in read_lines(os.path.join(folder, LIVE)) if l.startswith("[")) or "(없음)", ""] if final else []),
                 (f"=== 새 대화 기록 줄: 녹음 전체를 다시 받아쓴 보정본 {len(new_tr)}줄. 실시간 기록보다 이쪽을 믿고, "
                  "이전 정리를 이 기록에 맞춰 고쳐 쓴다(Q 번호는 유지) ===" if final else
                  f"=== 새 대화 기록 줄 ({len(new_tr)}줄{', 기록이 다시 쓰여 처음부터 전부 다시 줌' if n_tr == 0 and st['tr'] > len(tl) else ''}) ==="),
                 "\n".join(new_tr) or "(없음)", "",
                 f"=== 확인 필요 답 (새것 {len(new_ans)}줄) ===", "\n".join(new_ans) or "(없음)", "",
                 f"=== 대기 목록: 사용자 요청으로 어시스턴트가 올린 반영할 것 (새것 {len(new_q)}줄) ===", "\n".join(new_q) or "(없음)"]
        t0 = now()
        sstat(busy=True)
        out = call_claude("\n".join(parts), args, tpl, timeout=900 if final else 300)
        tmp = sumpath + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(info_block(folder, split_summary(out)[0], tpl["kind"]) + out + "\n")
        if os.path.isfile(sumpath):          # 내용 정리 칸이 바뀐 줄을 표시할 수 있게 직전 정리를 남긴다
            shutil.copyfile(sumpath, os.path.join(folder, NOTE_PREV))
        os.replace(tmp, sumpath)
        if asked:
            t = split_summary(out)[0]                 # 그 새 제목으로 고정한다
            if t:
                with open(os.path.join(folder, TITLE_LOCK), "w", encoding="utf-8") as f:
                    f.write(t + "\n")
        try:
            write_index()                             # 제목이 바뀌었을 수 있다
        except OSError:
            pass
        st["tr"], st["queue"], st["ans"] = len(tl), len(ql), len(al)
        st["maxq"] = max(next_q - 1, max_q(out))
        write_json(statepath, st)
        sstat(last=hms(now())[:5], took=round(now() - t0), err=None, passes=sst["passes"] + 1, busy=False)

    def final_done_at():
        p = os.path.join(folder, FINAL_STATE)
        try:
            return os.path.getmtime(p) if open(p).read().split()[0] == "done" else 0
        except (OSError, IndexError):
            return 0

    def owner_alive():
        try:
            return pid_alive(int(open(os.path.join(folder, OWNER)).read().strip()))
        except (OSError, ValueError):
            return True                       # 손으로 띄운 노트테이커(칸 없음)는 스스로 끝내지 않는다

    if getattr(args, "once", False):              # 창이 닫힌 뒤: 보정본이 새로 나왔으면 보정본으로, 아니면 남은 줄로 한 번
        fin = final_done_at()
        final = bool(fin and fin > st["final_at"])
        if not final and pending()[4] == 0:
            print("새로 정리할 것이 없습니다.", flush=True)
            return 0
        try:
            do_pass(final=final)
        except Exception as e:
            sstat(busy=False, err=str(e)[:120])
            print(f"정리 실패, 앞 정리 유지: {e}", flush=True)
            return 1
        if final:
            st["final_at"] = fin
            write_json(statepath, st)
        print(f"{hms(now())} 정리({'보정본으로 다시' if final else '남은 줄'}) 한 번 끝", flush=True)
        return 0
    print(f"노트테이커: 회의 폴더 {folder}, 종류 {tpl['kind']}, 녹음 중엔 {args.interval:.0f}초마다 정리(새 줄이 있을 때만)", flush=True)
    next_at = now() + args.interval
    sstat(next_at=next_at)
    final_fails = 0                               # 보정본 정리 연속 실패 수(FINAL_TRIES번이면 포기: 안 그러면 끝없이 다시 부르고 꺼지지도 않는다)
    while not stop["v"]:
        time.sleep(1)
        rec = read_state(folder).get("state")
        if rec == "recording" and sst["phase"] != "live":
            sstat(phase="live")
        tl, _, _, n_tr, new_n = pending()
        fin = final_done_at()
        req = os.path.isfile(os.path.join(folder, REFLECT))
        if req:
            try:
                os.remove(os.path.join(folder, REFLECT))
            except OSError:
                pass
        try:
            if fin and fin > st["final_at"]:            # 보정이 끝났다: 보정본으로 다시 정리
                sstat(phase="final")
                do_pass(final=True)
                st["final_at"] = fin
                write_json(statepath, st)
                sstat(phase="final_done")
                print(f"{hms(now())} 보정본으로 다시 정리", flush=True)
            elif req and reflect_count(folder) > 0:      # 반영 버튼: 녹음 중이든 아니든 곧바로
                do_pass()
                print(f"{hms(now())} 정리(반영 버튼)", flush=True)
            elif new_n > 0 and rec == "recording":
                if now() >= next_at:
                    do_pass()
                    print(f"{hms(now())} 정리", flush=True)
            elif len(tl) > n_tr and not recorder_alive() and not correcting():
                do_pass()                               # 녹음이 멈췄다: 녹음기가 마지막 조각까지 받아쓰고 끝나면 남은 대화 기록으로 한 번
                print(f"{hms(now())} 정리(녹음 멈춤)", flush=True)
        except Exception as e:
            sstat(busy=False, err=str(e)[:120])
            print(f"{hms(now())} 정리 실패, 앞 정리 유지: {e}", flush=True)
            if sst["phase"] == "final":
                final_fails += 1
                if final_fails >= FINAL_TRIES:
                    st["final_at"] = fin
                    write_json(statepath, st)
                    sstat(phase="live")
                    final_fails = 0
                    print(f"{hms(now())} 보정본 정리를 {FINAL_TRIES}번 실패해 그만둡니다(대화 기록은 보정본, 회의록은 앞 정리)", flush=True)
            next_at = now() + args.interval
            time.sleep(10)
        if now() >= next_at:
            next_at = now() + args.interval
            sstat(next_at=next_at)
        if not owner_alive() and not recorder_alive() and final_done_at() <= st["final_at"] and not correcting():
            if pending()[4] > 0:
                try:
                    do_pass()
                except Exception as e:
                    print(f"마지막 정리 실패: {e}", flush=True)
            break
    print("노트테이커를 끕니다.", flush=True)
    sstat(busy=False)
    return 0


FINAL_TRIES = 3


# ── 정리 해석과 바뀐 줄 판정 ──

SUM_TIME_RE = re.compile(r"\s*\[(\d\d:\d\d)(?::\d\d)?\]\s*$")
EMPTY_ITEMS = {"-", "- 없음", "- (없음)", "없음", "(없음)"}


INFO_RE = re.compile(r"\A---\n.*?\n---\n+", re.S)
FINAL_NAME = {"done": "함", "running": "진행 중", "failed": "실패", "skipped": "건너뜀"}


def strip_info(md):
    """summary.md 맨 위 정보 칸(--- 로 감싼 줄들)을 뗀 본문."""
    return INFO_RE.sub("", md or "", count=1)


def info_block(folder, title, kind):
    """회의록 맨 위 정보 칸. 노트테이커는 본문만 쓰고 프로그램이 저장할 때 붙인다.
    시간은 대화 기록 첫 줄과 끝 줄의 시각, 날짜는 기록 폴더 이름 앞의 YYYY-MM-DD."""
    name = os.path.basename(folder.rstrip("/"))
    m = re.match(r"(\d{4}-\d{2}-\d{2})", name)
    day = m.group(1) if m else datetime.date.today().isoformat()
    ts = [l[1:9] for l in transcript_lines(folder) if re.match(r"\[\d\d:\d\d:\d\d\]", l)]
    span = "-"
    if ts:
        a, b = ts[0], ts[-1]
        mins = max(0, (int(b[:2]) * 60 + int(b[3:5])) - (int(a[:2]) * 60 + int(a[3:5])))
        span = f"{a[:5]} ~ {b[:5]} (" + (f"{mins // 60}시간 {mins % 60}분" if mins >= 60 else f"{mins}분") + ")"
    try:
        ctx = open(os.path.join(folder, BACKGROUND_FILE), encoding="utf-8").read().strip() or "없음"
    except OSError:
        ctx = "없음"
    try:
        fin = FINAL_NAME.get(open(os.path.join(folder, FINAL_STATE)).read().split()[0], "안 함")
    except (OSError, IndexError):
        fin = "안 함"
    return (f"---\n제목: {title or '-'}\n종류: {kind}\n날짜: {day}\n시간: {span}\n"
            f"배경 자료: {ctx}\n보정: {fin}\n---\n\n")


def split_summary(md):
    """summary.md → (제목, [(항목 이름, [줄])], [확인 필요 dict]). 확인 필요 줄: Q번호|시각|원문|의견."""
    parts = re.split(r"(?m)^=====\s*$", strip_info(md), maxsplit=1)
    title, secs = "", []
    for l in parts[0].splitlines():
        if l.startswith("# ") and not title and not secs:
            title = l[2:].strip()
        elif l.startswith("## "):
            secs.append((l[3:].strip(), []))
        elif secs and l.strip() and l.strip() not in EMPTY_ITEMS:
            secs[-1][1].append(l.rstrip())
    qs = []
    for l in (parts[1] if len(parts) > 1 else "").splitlines():
        p = [x.strip() for x in l.split("|")]
        if len(p) >= 4 and re.fullmatch(r"Q\d+", p[0]):
            qs.append({"id": p[0], "t": p[1], "quote": p[2].strip('“”"'), "op": "|".join(p[3:])})
    return title, secs, qs


# ── 칸: 확인 필요 ──

def answer_lines(folder):
    """(from-checks.md 줄들, 노트테이커가 이미 읽은 줄 수)"""
    st = read_json(os.path.join(folder, NOTE_PROGRESS)) or {}
    return read_lines(os.path.join(folder, ANSWERS)), st.get("ans", 0)


def reflect_count(folder):
    """반영 버튼 숫자: 노트테이커가 아직 읽지 않은 확인 필요 답(from-checks.md 줄) + 대기 목록(from-assistant.md 줄)."""
    st = read_json(os.path.join(folder, NOTE_PROGRESS)) or {}
    al, ql = read_lines(os.path.join(folder, ANSWERS)), read_lines(os.path.join(folder, QUEUE))
    return max(0, len(al) - st.get("ans", 0)) + max(0, len(ql) - st.get("queue", 0))
