"""회의 창 칸 셋(확인 필요, 내용 정리, 대화 기록)을 ANSI로 그린다."""
import argparse, shutil, collections, datetime, io, json, os, re, shlex, signal, socket, subprocess
import sys, threading, queue, time, uuid, wave, urllib.request, math, unicodedata

from audio import BORDER, CLOCK_EVERY
from common import GAP_RE, hms, now, pid_alive, read_json, read_lines, write_json
from folder import current_folder, mark_closed, read_state, recorder_pid, title_lock
from notetaker import strip_info, SUM_TIME_RE, answer_lines, reflect_count, split_summary
from paths import ANSWERS, CORRECT_STATUS, FINAL_STATE, FOCUS, LIVE, LOG_CORRECT, LOG_NOTETAKER, LOG_RECORD, MAIN_PY, NOTE_PREV, OWNER, REC_ARGS, REC_STATUS, REFLECT, SOURCE_CTL, STATE, SUMMARY, SUM_STATUS, TRANSCRIPT
from record import ensure_recorder
from window import osa

def cw(ch):
    """글자 하나가 터미널에서 차지하는 칸 수(한글 등 넓은 글자 2, 결합 문자 0)."""
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in "WF" else 1


def dur_s(sec):
    """화면에 쓰는 짧은 시간: 45s, 2m 37s."""
    sec = int(sec)
    return f"{sec}s" if sec < 60 else f"{sec // 60}m {sec % 60:02d}s"


def dwidth(s):
    return sum(cw(c) for c in s)


def clip(s, width):
    out, w = "", 0
    for ch in s:
        if w + cw(ch) > width:
            break
        out += ch
        w += cw(ch)
    return out


def wrap_text(text, width):
    """글을 표시 폭 width 안의 줄들로 나눈다. 띄어쓰기에서 끊고, 너무 긴 낱말은 글자 단위로 끊는다."""
    width = max(4, width)
    rows, cur = [], ""
    for part in re.split(r"(\s+)", text):
        if not part:
            continue
        if part.isspace():
            if cur and dwidth(cur) < width:
                cur += " "
            continue
        if cur and dwidth(cur) + dwidth(part) > width:
            rows.append(cur.rstrip())
            cur = ""
        while dwidth(part) > width:
            cut = clip(part, width - dwidth(cur)) if cur else clip(part, width)
            if not cut:
                rows.append(cur.rstrip())
                cur = ""
                continue
            rows.append(cur + cut)
            cur, part = "", part[len(cut):]
        cur += part
    rows.append(cur.rstrip())
    return rows


def mmss(sec):
    sec = max(0, int(sec))
    return f"{sec // 3600}:{sec // 60 % 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60:02d}:{sec % 60:02d}"


def left_txt(sec):
    sec = max(0, int(sec))
    return f"{sec // 60}분 {sec % 60}초" if sec >= 60 else f"{sec}초"


# 색(목업 그대로)
def fg(h):
    return f"\033[38;2;{int(h[1:3], 16)};{int(h[3:5], 16)};{int(h[5:7], 16)}m"


def bgc(h):
    return f"\033[48;2;{int(h[1:3], 16)};{int(h[3:5], 16)};{int(h[5:7], 16)}m"


BOLD, STRIKE, RESET = "\033[1m", "\033[9m", "\033[0m"
BG_NOTE, BG_HEAD, BG_LOG, BG_EDIT = "#1a1c22", "#22252c", "#121317", "#2a2d36"
C_F, C_DIM, C_SUB, C_TXT, C_SEC, C_QID = "#f0f1f4", "#7f8591", "#c9ccd3", "#d6d8de", "#e2b86b", "#79c0d6"
C_TITLE, C_STAT, C_COPY, C_TRACK, C_DEL, C_WHITE = "#f6f7f9", "#9aa0ab", "#8a8f9a", "#2a2c33", "#6b7079", "#ffffff"
C_NEW, C_CHG, C_GONE, C_METER, C_REC = "#7fc98f", "#6ea8fe", "#e06c6c", "#8ea4b8", "#ef6b6b"
BTN = bgc("#3a3d45") + fg("#e8e9ec")
BTN_ON = bgc("#5a5e69") + fg(C_WHITE) + BOLD
BTN_STOP = bgc("#4a2626") + fg("#ffd6d6")
CHIP_WARN = bgc("#5c4214") + fg("#ffd99a")    # 제목 줄 경고 칩 주황: 음성 미감지
CHIP_BAD = bgc("#5a2323") + fg("#ffc4c4")     # 제목 줄 경고 칩 빨강: 소리 입력 미연결(녹음이 실제로 빠짐). 경고 칩은 한 번에 하나만
BTN_OFF = bgc("#1f2127") + fg("#5c606b")      # 누를 게 없는 버튼(흐림)
BTN_RF = bgc("#3a3d45") + fg(C_F)             # 반영할 것이 쌓인 반영 버튼(흰 글씨, 굵게 없음)
HOVER_PLAIN = {"copy"}                         # 바탕 없이 글자만 있는 버튼(마우스를 올리면 밝게)


def brighten(sty, k=1.45):
    """마우스를 올린 버튼: 글자색과 바탕색을 k배 밝게."""
    return re.sub(r"\033\[([34])8;2;(\d+);(\d+);(\d+)m",
                  lambda m: f"\033[{m[1]}8;2;" + ";".join(str(min(255, round(int(v) * k))) for v in m.groups()[1:]) + "m", sty)


def row(segs=(), right=None, bg=None):
    """화면 한 줄: 조각 (글, 모양[, 누를 이름]) 목록, 오른쪽 붙임 조각, 배경."""
    return (list(segs), right, bg)


def tall(r, under):
    """칸 이름 줄: 위아래에 반 칸 블록(▄ ▀)으로 반 줄씩 같은 바탕을 더해 보이는 높이 두 줄로, 글자는 가운데.
    터미널은 줄 높이를 바꿀 수 없어 위아래 한 줄씩을 쓰고 그 절반만 칠한다. under = 블록 나머지 절반의 바탕(칸 바탕)."""
    return [row([("▄" * 500, fg(r[2]))], None, under), r, row([("▀" * 500, fg(r[2]))], None, under)]


class Screen:
    """칸 하나의 화면: 머리(고정), 몸통(휠로 넘김), 발(고정)을 그리고 누를 자리를 기억한다."""

    def __init__(self):
        self.cols, self.rows, self.hits = 80, 24, []
        self.hover, self.pointer, self.btns = None, False, []   # 마우스 위치(x, y), 손 모양 포인터를 켰는지, 버튼 자리

    def _line(self, y, r, bg):
        segs, right, rbg = r
        bg = rbg or bg
        out, x = [], 1

        def put(segs, x):
            for sg in segs:
                t, sty = sg[0], sg[1]
                t = clip(t, max(0, self.cols - x + 1))
                w = dwidth(t)
                if len(sg) > 2 and sg[2] and w:
                    self.hits.append((y, x, x + w - 1, sg[2]))
                    if self.on_button(sg[2], sty):
                        self.btns.append((y, x, x + w - 1))
                        if self.hover and self.hover[1] == y and x <= self.hover[0] < x + w:
                            sty = brighten(sty)
                out.append(bgc(bg) + sty + t + RESET)
                x += w
            return x
        x = put(segs, x)
        if right:
            start = max(x, self.cols - sum(dwidth(sg[0]) for sg in right) + 1)
            out.append(bgc(bg) + " " * (start - x))
            x = put(right, start)
        out.append(bgc(bg) + " " * max(0, self.cols - x + 1) + RESET)
        return "".join(out)

    @staticmethod
    def on_button(name, sty):
        return name in HOVER_PLAIN or "\033[48;2" in (sty or "")

    def resize(self):
        try:
            self.cols, self.rows = os.get_terminal_size()
        except OSError:
            pass

    def paint(self, head, body, foot, off, tail, bg, cursor=None, overlay=None, popup=None):
        """off: 위에서(또는 tail이면 아래에서) 넘긴 줄 수. 실제로 쓴 off를 돌려준다.
        overlay: 몸통 맨 아래 줄 가운데에 얹는 버튼 [(글, 모양, 이름)].
        popup: 몸통 아래쪽 오른편에 덮어 그리는 상자 (줄 목록, 오른쪽 여백 칸 수). 줄 = [(글, 모양, 이름)].
        상자는 몸통 맨 아래 줄에 바닥을 대고 위로 열린다. 상자 안 누를 자리가 다른 누를 자리보다 먼저 잡힌다."""
        self.hits, self.btns = [], []
        room = max(1, self.rows - len(head) - len(foot))
        mx = max(0, len(body) - room)
        off = max(0, min(off, mx))
        start = (mx - off) if tail else off
        view = body[start:start + room]
        pad = [row()] * (room - len(view))
        view = pad + view if tail else view + pad
        out = ["\033[?2026h"]
        for i, r in enumerate((head + view + foot)[:self.rows]):
            out.append(f"\033[{i + 1};1H" + self._line(i + 1, r, bg))
        if overlay:                            # 몸통 맨 아래 줄 가운데에 얹음. 앞뒤 한 칸은 바탕색으로 비워 글 위에 떠 보이게
            y = len(head) + room
            segs, right, rbg = view[-1]
            cells = []                         # 한 칸에 (글자, 모양). 넓은 글자의 뒤 칸은 ("", 모양)
            for sg in segs + ([("", "")] if right else []):
                for ch in sg[0]:
                    cells.append((ch, sg[1]))
                    if cw(ch) == 2:
                        cells.append(("", sg[1]))
            if right:
                rw = sum(dwidth(sg[0]) for sg in right)
                cells = cells[:max(0, self.cols - rw)]
                cells += [(" ", "")] * (self.cols - rw - len(cells))
                for sg in right:
                    for ch in sg[0]:
                        cells.append((ch, sg[1]))
                        if cw(ch) == 2:
                            cells.append(("", sg[1]))
            cells = (cells + [(" ", "")] * self.cols)[:self.cols]
            w = sum(dwidth(sg[0]) for sg in overlay)
            x0 = max(1, (self.cols - w) // 2 - 1)       # 0부터 센 칸: x0 바탕, x0+1.. 버튼, 끝에 바탕
            ow = (x0 + 2, x0 + 1 + w)                    # 버튼이 차지하는 칸(1부터 셈)
            hov = self.hover and self.hover[1] == y and ow[0] <= self.hover[0] <= ow[1]
            self.btns = [b for b in self.btns if b[0] != y or b[2] < ow[0] - 1 or b[1] > ow[1] + 1] + [(y, *ow)]
            put = [(" ", "")] + [(ch, brighten(sg[1]) if hov else sg[1], sg[2] if len(sg) > 2 else None)
                                 for sg in overlay for ch in sg[0]] + [(" ", "")]
            k = x0
            for c in put:
                if len(c) > 2 and c[2]:
                    self.hits.append((y, k + 1, k + cw(c[0]), c[2]))
                cells[k] = (c[0], c[1] or None)
                if cw(c[0]) == 2 and k + 1 < len(cells):
                    cells[k + 1] = ("", None)
                k += cw(c[0])
            if x0 > 0 and cells[x0 - 1][0] and cw(cells[x0 - 1][0]) == 2:
                cells[x0 - 1] = (" ", cells[x0 - 1][1])  # 잘린 넓은 글자의 앞 절반
            if k < len(cells) and cells[k][0] == "":
                cells[k] = (" ", "")                     # 잘린 넓은 글자의 뒤 절반
            line = [f"\033[{y};1H"]
            for ch, sty in cells:
                if ch:
                    line.append(bgc(rbg or bg) + (sty or "") + ch + RESET if sty is not None else bgc(bg) + ch + RESET)
            out.append("".join(line))
        if len(body) > room:                   # 넘칠 때만 오른쪽 스크롤 막대
            a, b = int(start / len(body) * room), max(1, round(room / len(body) * room))
            for k in range(room):
                ch = (fg(C_DIM) + "┃") if a <= k < a + b else (fg(C_TRACK) + "│")
                out.append(f"\033[{len(head) + k + 1};{self.cols - 1}H" + bgc(view[k][2] or bg) + ch + RESET)
        if popup:
            rows, pr = popup
            y0 = len(head) + room - len(rows) + 1
            first = []
            for i, segs in enumerate(rows):
                y = y0 + i
                if y <= len(head):
                    continue
                x = max(1, self.cols - pr - sum(dwidth(sg[0]) for sg in segs) + 1)
                line = [f"\033[{y};{x}H"]
                for sg in segs:
                    t, sty = sg[0], sg[1]
                    w = dwidth(t)
                    if len(sg) > 2 and sg[2] and w:
                        first.append((y, x, x + w - 1, sg[2]))
                        self.btns.append((y, x, x + w - 1))
                        if self.hover and self.hover[1] == y and x <= self.hover[0] < x + w:
                            sty = brighten(sty)
                    line.append(sty + t + RESET)
                    x += w
                out.append("".join(line))
            self.hits = first + self.hits
        out.append(f"\033[{cursor[0]};{cursor[1]}H\033[?25h" if cursor else "\033[?25l")
        on = bool(self.hover) and any(b[0] == self.hover[1] and b[1] <= self.hover[0] <= b[2] for b in self.btns)
        if on != self.pointer:                 # 버튼 위면 손 모양 포인터(OSC 22)
            self.pointer = on
            out.append("\033]22;" + ("pointer" if on else "default") + "\033\\")
        out.append("\033[?2026l")
        sys.stdout.write("".join(out))
        sys.stdout.flush()
        return off

    def hit(self, x, y):
        for hy, x1, x2, name in self.hits:
            if hy == y and x1 <= x <= x2:
                return name
        return None


MOUSE_RE = re.compile(rb"\x1b\[<(\d+);(\d+);(\d+)([Mm])")


def parse_input(buf):
    """터미널 입력 바이트 → (사건 목록, 남은 바이트). 사건: click x y / move x y / wheel ±3 / esc / enter / back / text 글."""
    ev = []
    while buf:
        m = MOUSE_RE.match(buf)
        if m:
            b, x, y = int(m[1]), int(m[2]), int(m[3])
            if m[4] == b"M" and b & 32:                    # 마우스 움직임(모드 1003)
                ev.append(("move", x, y))
            elif m[4] == b"M":
                if b == 0:
                    ev.append(("click", x, y))
                elif b in (64, 65):
                    ev.append(("wheel", -3 if b == 64 else 3))
            buf = buf[m.end():]
            continue
        if re.fullmatch(rb"\x1b\[<[\d;]*", buf):          # 마우스 시퀀스가 덜 옴
            break
        if buf[:1] == b"\x1b":
            m = re.match(rb"\x1b(\[[0-9;?]*[ -/]*[@-~]|O.)", buf)
            if m:                                           # 화살표 같은 키는 쓰지 않는다
                buf = buf[m.end():]
                continue
            ev.append(("esc",))
            buf = buf[1:]
            continue
        c = buf[0]
        if c in (13, 10):
            ev.append(("enter",))
            buf = buf[1:]
            continue
        if c in (127, 8):
            ev.append(("back",))
            buf = buf[1:]
            continue
        if c < 32:
            buf = buf[1:]
            continue
        chunk = re.match(rb"[^\x00-\x1f\x7f]+", buf).group(0)
        try:
            ev.append(("text", chunk.decode()))
            buf = buf[len(chunk):]
        except UnicodeDecodeError as e:
            if e.start:
                ev.append(("text", chunk[:e.start].decode()))
                buf = buf[e.start:]
            elif len(chunk) < 4:
                break                                       # 한글 바이트가 덜 옴
            else:
                buf = buf[1:]
    return ev, buf


def run_tui(pane, tick=0.1):
    """원시 입력 모드와 대체 화면에서 칸을 돌린다. 창이 닫히면(SIGHUP) 끝난다."""
    import termios, tty, select
    stop = {"v": False}
    signal.signal(signal.SIGHUP, lambda *a: stop.__setitem__("v", True))
    signal.signal(signal.SIGTERM, lambda *a: stop.__setitem__("v", True))
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    tty.setraw(fd)
    sys.stdout.write("\033[?1049h\033[?25l\033[?1000h\033[?1003h\033[?1006h")   # 1003: 누르지 않은 움직임도 보고(버튼 호버)
    buf = b""
    try:
        while not stop["v"]:
            pane.draw()
            r, _, _ = select.select([fd], [], [], tick)
            if r:
                try:
                    data = os.read(fd, 4096)
                except OSError:
                    data = b""
                if not data:
                    break
                ev, buf = parse_input(buf + data)
                for e in ev:
                    if e[0] == "move":
                        pane.scr.hover = e[1:]
                    else:
                        pane.on(e)
    finally:
        try:
            sys.stdout.write("\033]22;default\033\\\033[?1003l\033[?1000l\033[?1006l\033[0m\033[?25h\033[?1049l")
            sys.stdout.flush()
            termios.tcsetattr(fd, termios.TCSADRAIN, old)
        except (OSError, termios.error):
            pass
    return stop


def copy_text(text):
    try:
        subprocess.run(["pbcopy"], input=text.encode("utf-8"), timeout=5)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def diff_key(s):
    s = re.sub(r"\s*\([^)]*\)\s*$", "", s.strip())
    s = re.sub(r"\[?\d{1,2}:\d{2}(:\d{2})?\]?", "", s)
    return re.sub(r"[\s•\-*]+", " ", s).strip()


def diff_marks(prev_secs, secs):
    """직전 정리와 비교: ({(항목, 줄번호): 'new'|'changed'}, {항목: [지워진 줄]}).
    같은 항목 안 일치 → 다른 항목에서 옮겨 온 일치(바뀜) → 비슷한 줄 1:1(점수 높은 순, 0.5 이상, 바뀜). 나머지는 새 줄과 지운 줄."""
    from difflib import SequenceMatcher
    O = [(n, l) for n, ls in prev_secs for l in ls]
    N = [(n, i, l) for n, ls in secs for i, l in enumerate(ls)]
    used, marks = set(), {}
    for j, (n, i, l) in enumerate(N):
        for k, (on, ol) in enumerate(O):
            if k not in used and on == n and diff_key(ol) == diff_key(l):
                used.add(k)
                marks[j] = None
                break
    for j, (n, i, l) in enumerate(N):
        if j in marks:
            continue
        for k, (on, ol) in enumerate(O):
            if k not in used and diff_key(ol) == diff_key(l):
                used.add(k)
                marks[j] = "changed"
                break
    cand = sorted(((SequenceMatcher(None, diff_key(O[k][1]), diff_key(N[j][2])).ratio(), k, j)
                   for j in range(len(N)) if j not in marks for k in range(len(O)) if k not in used), reverse=True)
    for r, k, j in cand:
        if r >= 0.5 and k not in used and j not in marks:
            used.add(k)
            marks[j] = "changed"
    out = {(N[j][0], N[j][1]): marks.get(j, "new") for j in range(len(N)) if marks.get(j, "new")}
    gone = {}
    for k, (on, ol) in enumerate(O):
        if k not in used:
            gone.setdefault(on, []).append(ol)
    return out, gone


def meeting_date(folder, start=None):
    """'12월 9일 (수) 12:00'"""
    m = re.match(r"^(\d{4})-(\d\d)-(\d\d)", os.path.basename(folder))
    d = datetime.date(int(m[1]), int(m[2]), int(m[3])) if m else datetime.date.today()
    return f"{d.month}월 {d.day}일 ({'월화수목금토일'[d.weekday()]})" + (f" {hms(start)[:5]}" if start else "")


def note_body(md, prev_md, width, folder="", start=None):
    """내용 정리 칸 몸통 줄들. 왼쪽 세로 막대: 초록 새 줄, 파랑 바뀐 줄, 빨강 지운 줄(회색 취소선으로 한 번 남김)."""
    title, secs, _ = split_summary(md)
    marks, gone = ({}, {}) if prev_md is None else diff_marks(split_summary(prev_md)[1], secs)
    title = title_lock(folder) if folder and title_lock(folder) else title
    rows = [row(), row([("  ", ""), (title or "제목 정하는 중", fg(C_TITLE) + BOLD)]),
            row([("  ", ""), (meeting_date(folder, start) if folder else "", fg(C_DIM))])]
    bar_col = {"new": C_NEW, "changed": C_CHG, "gone": C_GONE}

    def bar(mk):
        return (" ▎", fg(bar_col[mk])) if mk else ("  ", "")

    def item(mk, segs, indent, dele=False):
        """segs를 폭에 맞춰 줄바꿈해 넣는다. segs: [(글, 모양)], 끝 시각은 따로 붙인다."""
        text = "".join(t for t, _ in segs)
        sty = segs[0][1] if segs else ""
        if dele:
            sty = fg(C_DEL) + STRIKE
        for k, part in enumerate(wrap_text(text, width - 6 - indent)):
            rows.append(row([bar(mk), (" " + " " * indent, ""), (part, sty)]))
        return rows[-1]

    for name, lines in secs:
        rows.append(row())
        rows.append(row([("  ", ""), (name, fg(C_SEC) + BOLD)]))
        if not lines and not gone.get(name):
            rows.append(row([("   ", ""), ("없음", fg(C_DIM))]))
        for i, l in enumerate(lines):
            mk = marks.get((name, i))
            m = SUM_TIME_RE.search(l)
            tm = m.group(1) if m else None
            body = SUM_TIME_RE.sub("", l).rstrip()
            if name == "할 일":
                p = [x.strip() for x in re.sub(r"^\s*-\s*", "", body).split("|")]
                who, what, when = (p + ["", "", ""])[:3] if len(p) >= 3 else ("", body.lstrip("- "), "")
                left = [bar(mk), (" ☐ ", fg(C_TXT)), (who, fg(C_F) + BOLD), (" " * max(1, 6 - dwidth(who)), "")]
                lw = sum(dwidth(t) for t, _ in left)
                ww = max(8, width - lw - 16)
                parts = wrap_text(what, ww)
                rows.append(row(left + [(parts[0], fg(C_TXT)), (" " * max(1, ww - dwidth(parts[0]) + 2), ""),
                                       (when or "미정", fg(C_DIM if when in ("", "미정", "-") else C_TXT))]))
                for part in parts[1:]:
                    rows.append(row([bar(mk), (" " * (lw - 2), ""), (part, fg(C_TXT))]))
                continue
            sub = l.startswith((" ", "\t"))
            text = body.strip()
            if re.match(r"^\d+\.\s", text):                  # 내용의 번호 주제
                sty, indent = fg(C_F), 0
            elif sub:                                         # 주제 아래 요점
                text = "- " + re.sub(r"^[-•*]\s*", "", text)
                sty, indent = fg(C_SUB), 3
            else:
                text = "• " + re.sub(r"^[-•*]\s*", "", text)
                sty, indent = fg(C_TXT), 0
            parts = wrap_text(text + (f" {tm}" if tm else ""), width - 8 - indent)
            for k, part in enumerate(parts):
                segs = [bar(mk), (" " + " " * (indent if k == 0 else indent + 2), "")]
                if tm and k == len(parts) - 1 and part.endswith(tm):
                    segs += [(part[:-len(tm)], sty), (tm, fg(C_DIM))]
                else:
                    segs.append((part, sty))
                rows.append(row(segs))
        for l in gone.get(name, []):
            text = re.sub(r"^\s*[-•*]\s*", "", SUM_TIME_RE.sub("", l)).strip()
            item("gone", [(("• " if name != "내용" else "") + text, "")], 0, dele=True)
    return rows


# ── 칸: 내용 정리 ──

class NotesPane:
    def __init__(self, folder):
        self.folder, self.scr, self.off, self.copied = folder, Screen(), 0, 0

    def draw(self):
        f = self.folder
        md = "\n".join(read_lines(os.path.join(f, SUMMARY)))
        prev = os.path.join(f, NOTE_PREV)
        ss = read_json(os.path.join(f, SUM_STATUS)) or {}
        rs = read_state(f)
        self.scr.resize()
        w = self.scr.cols
        body = note_body(md, "\n".join(read_lines(prev)) if os.path.isfile(prev) else None, w, f, rs.get("first")) if md.strip() else \
            [row(), row([("  ", ""), ("첫 정리를 기다리는 중", fg(C_DIM))])]
        st = []
        if ss.get("err"):
            st.append("⚠ 업데이트 실패")
        elif ss.get("last"):
            st.append(f"✓ {ss['last']}")
        if rs.get("state") == "recording" and ss.get("next_at") and not ss.get("err"):
            st.append(f"다음 {left_txt(ss['next_at'] - now())} 후")
        elif ss.get("phase") == "final_done" and rs.get("state") == "corrected":
            st.append("최종")
        right = [("  |  ".join(st), fg(C_STAT)),
                 ("   ✓  " if now() - self.copied < 2 else "   ❏  ", fg(C_COPY), "copy")]
        head = tall(row([("  ", ""), ("내용정리", fg(C_QID) + BOLD), ("  ", ""), self.reflect_btn(ss)], right, BG_HEAD), BG_NOTE)
        self.off = self.scr.paint(head, body, [], self.off, False, BG_NOTE)

    def reflect_btn(self, ss):
        """반영 버튼: 쌓인 확인 필요 답과 동료에게 한 말이 있으면 '반영 N'(누름), 정리 중이면 '반영 중'(흐림), 없으면 흐린 '반영'."""
        n = reflect_count(self.folder)
        if n and (ss.get("busy") or os.path.isfile(os.path.join(self.folder, REFLECT))):
            return (" 반영 중 ", BTN_OFF)
        return (f" 반영 {n} ", BTN_RF, "reflect") if n else (" 반영 ", BTN_OFF)

    def on(self, e):
        if e[0] == "wheel":
            self.off += e[1]
        elif e[0] == "click" and self.scr.hit(e[1], e[2]) == "copy":
            md = "\n".join(read_lines(os.path.join(self.folder, SUMMARY)))
            if copy_text(re.split(r"(?m)^=====\s*$", strip_info(md), maxsplit=1)[0].strip() + "\n"):
                self.copied = now()
        elif e[0] == "click" and self.scr.hit(e[1], e[2]) == "reflect":     # 정리기가 보고 곧바로 정리한다
            open(os.path.join(self.folder, REFLECT), "w").close()


class AskPane:
    MARK = {"맞음": ("⚬", C_NEW), "무시": ("✕", C_GONE)}

    def __init__(self, folder):
        self.folder, self.scr, self.off = folder, Screen(), 0
        self.edit, self.buf, self.focus = None, "", None

    def answers(self):
        """아직 정리기가 반영하지 않은 답: {Q번호: (종류 표시, 색, answers.md 줄 번호)}"""
        lines, used = answer_lines(self.folder)
        out = {}
        for i, l in enumerate(lines):
            m = re.match(r"^(Q\d+)\s+(.*)$", l.strip())
            if m and i >= used:
                out[m[1]] = self.MARK.get(m[2].strip(), ("✎", C_CHG)) + (i,)
        return out

    def draw(self):
        md = "\n".join(read_lines(os.path.join(self.folder, SUMMARY)))
        qs = split_summary(md)[2]
        done = self.answers()
        self.scr.resize()
        w = self.scr.cols
        body = [row()]
        if not qs:
            body.append(row([("    ", ""), ("없음", fg(C_DIM))]))
        for q in qs:
            d = done.get(q["id"])
            guess = "추측하기 어려" not in q["op"]
            if d:
                btns = [(" ↻ ", BTN, f"undo:{q['id']}"), ("   ", "")]
            else:
                btns = ([(" ⚬ ", BTN + fg(C_NEW) + BOLD, f"ok:{q['id']}")] if guess else [("   ", "")]) + \
                       [(" ", ""), (" ✕ ", BTN, f"no:{q['id']}"), (" ", ""),
                        (" ✎ ", BTN_ON if self.edit == q["id"] else BTN, f"ed:{q['id']}"), ("   ", "")]
            bw = sum(dwidth(b[0]) for b in btns)
            tw = max(10, w - 18 - bw - 3)
            text = f"“{q['quote']}” - {q['op']}"
            on = self.focus == q["t"] or self.edit == q["id"]
            bg = BG_HEAD if on else None
            rk = f"row:{q['id']}:{q['t']}"
            tsty = fg(C_DEL) + STRIKE if d else fg(C_F)
            for k, part in enumerate(wrap_text(text, tw)):
                if k == 0:
                    lead = [("  ", ""), (d[0] + " ", fg(d[1]))] if d else [("    ", "")]
                    head = lead + [(q["id"] + " " * max(2, 4 - len(q["id"])), (fg(C_DEL) if d else fg(C_QID) + BOLD), rk),
                                   (q["t"] + "  ", fg(C_DEL if d else C_DIM), rk)]
                    hw = sum(dwidth(t[0]) for t in head)
                    body.append(row(head + [(" " * max(0, 18 - hw), "", rk), (part, tsty, rk)], btns, bg))
                else:
                    body.append(row([(" " * 18, "", rk), (part, tsty, rk)], None, bg))
        foot, cur = [], None
        if self.edit:
            foot = [row([("  ", ""), (self.edit + " ", fg(C_QID) + BOLD), (self.buf, fg(C_F))], [(" ↵ ", BTN, "enter"), ("  ", "")], BG_EDIT)]
            cur = (self.scr.rows, 3 + dwidth(self.edit) + 1 + dwidth(self.buf))
        head = tall(row([("  ", ""), ("확인필요", fg(C_QID) + BOLD)], None, BG_HEAD), BG_NOTE)
        self.off = self.scr.paint(head, body, foot, self.off, False, BG_NOTE, cur)

    def write_answer(self, qid, text):
        text = re.sub(r"\s+", " ", text).strip()
        if text:
            with open(os.path.join(self.folder, ANSWERS), "a", encoding="utf-8") as f:
                f.write(f"{qid} {text}\n")

    def undo(self, qid):
        d = self.answers().get(qid)
        ss = read_json(os.path.join(self.folder, SUM_STATUS)) or {}
        if not d or ss.get("busy"):                 # 정리 중에는 줄 번호가 어긋날 수 있어 되돌리지 않는다
            return
        lines, used = answer_lines(self.folder)
        if d[2] >= used and d[2] < len(lines):
            del lines[d[2]]
            p = os.path.join(self.folder, ANSWERS)
            with open(p + ".tmp", "w", encoding="utf-8") as f:
                f.write("".join(l + "\n" for l in lines))
            os.replace(p + ".tmp", p)

    def submit(self):
        if self.edit and self.buf.strip():
            self.write_answer(self.edit, self.buf)
        self.edit, self.buf = None, ""

    def on(self, e):
        k = e[0]
        if k == "wheel":
            self.off += e[1]
        elif k == "click":
            h = self.scr.hit(e[1], e[2]) or ""
            act, _, arg = h.partition(":")
            if act == "ok":
                self.write_answer(arg, "맞음")
            elif act == "no":
                self.write_answer(arg, "무시")
            elif act == "ed":
                self.edit, self.buf = (None if self.edit == arg else arg), ""
            elif act == "undo":
                self.undo(arg)
            elif act == "enter":
                self.submit()
            elif act == "row":
                self.focus = arg.split(":", 1)[1]
                with open(os.path.join(self.folder, FOCUS), "w") as f:
                    f.write(self.focus + "\n")
        elif self.edit:
            if k == "esc":
                self.edit, self.buf = None, ""
            elif k == "enter":
                self.submit()
            elif k == "back":
                self.buf = self.buf[:-1]
            elif k == "text":
                self.buf += e[1]


# ── 칸: 대화 기록(녹음, 정리기, 보정을 띄우고 끈다) ──

def tr_entries(folder):
    """transcript.md 줄을 시각 순으로: [(시각, 글, 종류 line|gap)]. 알림(.events)은 회의 말이 아니라 넣지 않는다."""
    out = []
    for l in read_lines(os.path.join(folder, TRANSCRIPT)):
        g = GAP_RE.match(l)
        m = re.match(r"^\[(\d\d:\d\d:\d\d)\]\s*(.*)$", l)
        if g:
            out.append((g[1], f"{g[2]} ~{g[3]}", "gap"))
        elif m:
            out.append((m[1], m[2], "line"))
    out.sort(key=lambda e: e[0])
    return out


def meter(levels, thr, n=32):
    """점자 글자 n칸에 막대 2n개(높이 1~4, 조용해도 바닥 점 하나)."""
    lv = ([0.0] * (2 * n) + list(levels))[-2 * n:]
    L, R = (0x40, 0x04, 0x02, 0x01), (0x80, 0x20, 0x10, 0x08)

    def h(v):
        if v <= max(thr, 1.0) * 0.6:
            return 1
        x = (math.log10(v) - math.log10(max(thr * 0.6, 1.0))) / max(0.1, math.log10(16000.0) - math.log10(max(thr * 0.6, 1.0)))
        return max(1, min(4, 1 + int(x * 4)))
    out = ""
    for i in range(n):
        a, b = h(lv[2 * i]), h(lv[2 * i + 1])
        out += chr(0x2800 + sum(L[:a]) + sum(R[:b]))
    return out


class LogPane:
    def __init__(self, folder, args):
        self.folder, self.args, self.scr = folder, args, Screen()
        self.off, self.seen, self.copied, self.confirm = 0, None, 0, False
        self.focus_m, self.focus = 0, None
        self.rec = self.cor = None
        self.menu = False                              # 마이크 고르는 상자가 열렸나
        self.mics = []                                 # 상자를 열 때 읽은 마이크 [(UID, 이름, 맥 기본인가)]
        with open(os.path.join(folder, OWNER), "w") as f:
            f.write(str(os.getpid()) + "\n")
        opts = read_json(os.path.join(folder, REC_ARGS)) or {}
        if args.spawn:
            opts = {k: getattr(args, k) for k in ("input", "lavfi", "source", "repass_min", "interval") if getattr(args, k, None) not in (None, "")}
            write_json(os.path.join(folder, REC_ARGS), opts)
        self.opts = opts
        st = self.state = read_state(folder)
        if not st and args.spawn:
            self.set_state("recording", first=now())
            self.start_recorder()
        elif not st:
            self.set_state("stopped")
        elif st.get("state") in ("recording", "paused") and not recorder_pid():
            self.set_state("stopped" if st.get("state") == "recording" else "paused", stop_at=st.get("stop_at") or now())
        elif st.get("state") == "correcting" and not pid_alive((read_json(os.path.join(folder, CORRECT_STATUS)) or {}).get("pid")):
            self.set_state("stopped")
        self.ensure_summarizer()

    # 상태와 프로세스
    def set_state(self, state, **kw):
        st = read_state(self.folder)
        st.update(kw, state=state)
        write_json(os.path.join(self.folder, STATE), st)
        self.state = st

    def spawn(self, sub, log, extra=()):
        cmd = [sys.executable, MAIN_PY, sub, "--dir", self.folder] + list(extra)
        return subprocess.Popen(cmd, stdout=open(os.path.join(self.folder, log), "a"), stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, start_new_session=True)

    def start_recorder(self):
        extra = []
        for k, flag in (("input", "--input"), ("lavfi", "--lavfi"), ("source", "--source"), ("repass_min", "--repass-min")):
            if self.opts.get(k) not in (None, ""):
                extra += [flag, str(self.opts[k])]
        self.rec = self.spawn("record", LOG_RECORD, extra)
        self.rec_t = now()

    def ensure_summarizer(self):
        ss = read_json(os.path.join(self.folder, SUM_STATUS)) or {}
        if not pid_alive(ss.get("pid")):
            iv = self.opts.get("interval")
            self.spawn("summarize", LOG_NOTETAKER, ["--interval", f"{iv:g}"] if iv else [])

    def rec_alive(self):
        return (self.rec is not None and self.rec.poll() is None) or bool(recorder_pid())

    def stop_recorder(self):
        pid = self.rec.pid if (self.rec and self.rec.poll() is None) else recorder_pid()
        if pid:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass

    def source(self):
        return self.opts.get("source") or "mic"

    def mic_on(self):
        return self.source() in ("mic", "both")

    def sys_on(self):
        return self.source() in ("system", "both")

    def set_sound(self, mic_on=None, sys_on=None, mic=None):
        """소리를 바꾼다. 다음 녹음(●)이 이 소리로 시작하고, 녹음 중이면 입력기가 끊지 않고 바로 갈아끼운다.
        마이크와 컴퓨터 소리를 둘 다 꺼도 녹음은 멈추지 않고 무음으로 이어진다(none)."""
        m = self.mic_on() if mic_on is None else mic_on
        y = self.sys_on() if sys_on is None else sys_on
        self.opts["source"] = "both" if m and y else ("mic" if m else ("system" if y else "none"))
        if mic is not None:
            self.opts["mic"] = mic
        write_json(os.path.join(self.folder, REC_ARGS), self.opts)
        if self.state.get("state") == "recording":
            with open(os.path.join(self.folder, SOURCE_CTL), "w") as f:
                f.write(self.opts["source"] + "\n" + (self.opts.get("mic") or "") + "\n")

    def read_mics(self):
        """지금 쓸 수 있는 마이크를 입력기에게 묻는다(아이폰 마이크처럼 나타났다 사라지는 장치가 있어 상자를 열 때마다 읽는다)."""
        cap = ensure_recorder(quiet=True)
        try:
            out = subprocess.run([cap, "--list-mics"], capture_output=True, text=True, timeout=5).stdout if cap else ""
        except (OSError, subprocess.SubprocessError):
            out = ""
        self.mics = []
        for ln in out.splitlines():
            if "\t" in ln:
                uid, name = ln.split("\t", 1)
                self.mics.append((uid.lstrip("*"), name, uid.startswith("*")))

    def press(self, act):
        s = self.state.get("state")
        if act == "mic":
            self.menu = not self.menu
            if self.menu:
                self.read_mics()
            return
        if self.menu:                                  # 상자가 열린 채 어디를 누르든 상자는 닫힌다
            self.menu = False
            if act == "mic:off":
                self.set_sound(mic_on=False)
            elif act and act.startswith("mic:"):
                self.set_sound(mic_on=True, mic=act[4:])
            return
        if act == "sys":
            self.set_sound(sys_on=not self.sys_on())
            return
        if act == "pause" and s == "recording":
            self.stop_recorder()
            self.set_state("paused", stop_at=now(), mark="⏸")
        elif act == "stop" and s in ("recording", "paused"):
            if s == "recording":
                self.stop_recorder()
            self.set_state("stopped", stop_at=self.state.get("stop_at") if s == "paused" else now(),
                           mark=self.state.get("mark") if s == "paused" else "■")
        elif act == "stop" and s == "correcting":
            pid = (read_json(os.path.join(self.folder, CORRECT_STATUS)) or {}).get("pid")
            if self.cor and self.cor.poll() is None:
                pid = self.cor.pid
            if pid_alive(pid):
                os.kill(int(pid), signal.SIGTERM)
            self.set_state("stopped")
        elif act == "record" and s in ("paused", "stopped", "corrected") and not self.rec_alive():
            a = self.state.get("stop_at")
            if a:                                     # 끊긴 구간 한 줄: [12:40:10] ■ ~12:45:00
                line = f"[{hms(a)}] {self.state.get('mark') or '■'} ~{hms(now())}"
                for fn in (LIVE, TRANSCRIPT):
                    with open(os.path.join(self.folder, fn), "a", encoding="utf-8") as f:
                        f.write(line + "\n")
            self.set_state("recording", stop_at=None, **({} if self.state.get("first") else {"first": now()}))
            self.start_recorder()
            self.ensure_summarizer()
        elif act == "correct" and s in ("stopped", "corrected"):
            self.confirm = True
        elif act == "yes" and self.confirm:
            self.confirm = False
            self.cor = self.spawn("correct", LOG_CORRECT)
            self.set_state("correcting")
            self.ensure_summarizer()
        elif act == "no":
            self.confirm = False
        elif act == "bottom":
            self.off = 0
        elif act == "copy":
            text = "\n".join(l for l in read_lines(os.path.join(self.folder, TRANSCRIPT)) if l.startswith("["))
            if copy_text(text + "\n"):
                self.copied = now()

    def watch(self):
        """녹음기나 보정이 스스로 끝났으면 상태를 맞춘다."""
        s = self.state.get("state")
        if s == "recording" and not self.rec_alive() and now() - getattr(self, "rec_t", 0) > 3:
            self.set_state("stopped", stop_at=now(), mark="■")
        elif s == "correcting" and not (self.cor and self.cor.poll() is None) and \
                not pid_alive((read_json(os.path.join(self.folder, CORRECT_STATUS)) or {}).get("pid")):
            try:
                fin = open(os.path.join(self.folder, FINAL_STATE)).read().split()[0]
            except (OSError, IndexError):
                fin = ""
            self.set_state("corrected" if fin == "done" else "stopped")

    # 그리기
    def draw(self):
        self.watch()
        self.scr.resize()
        f, w = self.folder, self.scr.cols
        s = self.state.get("state")
        rs = read_json(os.path.join(f, REC_STATUS)) or {}
        first = self.state.get("first")
        el = mmss(((self.state.get("stop_at") or now()) - first) if first else 0)
        head_l = [("  ", ""), ("대화기록", fg(C_QID) + BOLD), ("    ", "")]
        right = []
        if s == "recording":
            head_l.append((f"⏺ 녹음 중 {el}", fg(C_REC)))
            live = rs.get("phase") == "listening" and pid_alive(rs.get("pid"))
            rt = getattr(self, "rec_t", now())
            # 칩: 글자 앞뒤 한 칸을 띄운 색 바탕 꼬리표, 시간은 45s, 2m 37s처럼 쓴다. 경고 칩은 어떤 경우에도 하나만:
            # 1) 소리 입력 미연결: 녹음 중인데 소리 입력에서 조각이 2초 넘게 안 옴(시작 직후엔 10초까지 기다림),
            #    또는 1분 점검에서 받은 소리가 모자랐음(그 점검부터 다음 점검까지)
            # 2) 음성 미감지: 연결은 됐는데 20초 넘게 말소리 기준을 넘는 소리가 없음
            # 마이크 음소거 + 컴퓨터 소리 끔일 때는 음성 미감지를 세지 않는다
            ca = rs.get("chunk_at")
            gap = (now() - ca) if (live and ca) else (now() - rt if now() - rt > 10 else 0)
            dropped = live and rs.get("drop_at") and now() - rs["drop_at"] < CLOCK_EVERY + 10
            if gap > 2 or not live and now() - rt > 10:
                head_l += [("  ", ""), (f" ⊘ 소리 입력 미연결 {dur_s(gap)} ", CHIP_BAD)]
            elif dropped:
                head_l += [("  ", ""), (f" ⊘ 소리 입력 미연결 {dur_s(rs.get('drop_s') or 0)} ", CHIP_BAD)]
            elif self.source() == "none":
                pass                                  # 마이크 음소거 + 컴퓨터 소리 끔: 일부러 안 받는 것이라 음성 미감지를 세지 않는다(칩 없음)
            elif live:
                quiet = now() - (rs.get("voice_at") or rs.get("start") or rt)
                if quiet >= 20:
                    head_l += [("  ", ""), (f" ⚠ 음성 미감지 {dur_s(quiet)} ", CHIP_WARN)]
            if live:
                right.append((meter(rs.get("levels") or [], rs.get("thr") or BORDER), fg(C_METER)))
        elif s == "paused":
            head_l.append((f"⏸ 일시정지 {el}", fg(C_STAT)))
        elif s in ("stopped", "correcting", "corrected"):
            head_l.append((f"⏹ 녹음 종료 {el}", fg(C_STAT)))
            if s == "correcting":
                cs = read_json(os.path.join(f, CORRECT_STATUS)) or {}
                pct = int(cs.get("pct") or 0)
                n = pct // 20
                eta = cs.get("eta")
                head_l.append((f"  |  보정 중 {'▓' * n}{'░' * (5 - n)} {pct}%" + (f"  약 {max(1, round(eta / 60))}분 남음" if eta else ""), fg(C_STAT)))
            elif s == "corrected":
                head_l.append(("  |  ✓ 보정 완료", fg(C_STAT)))
        right.append(("   ✓  " if now() - self.copied < 2 else "   ❏  ", fg(C_COPY), "copy"))
        head = tall(row(head_l, right, BG_NOTE), BG_LOG)

        # 몸통: 대화 기록 줄(아래 기준), 말하는 중 표시
        ents = tr_entries(f)
        fm = 0
        try:
            fm = os.path.getmtime(os.path.join(f, FOCUS))
        except OSError:
            pass
        jump = fm > self.focus_m
        if jump:
            self.focus_m = fm
            self.focus = "\n".join(read_lines(os.path.join(f, FOCUS))).strip()
        last_line = max((i for i, e in enumerate(ents) if e[2] == "line"), default=-1)
        tw = max(10, w - 2 - 11 - 3)
        body, at = [], None
        for i, (t, text, kind) in enumerate(ents):
            hl = self.focus and t[:8] == self.focus[:8]
            if hl and at is None:
                at = len(body)
            if kind == "warn":
                sty = fg(C_GONE)
                text = f"⚠ {text}"
            elif kind == "gap":
                sty = fg(C_STAT)
            else:
                sty = fg(C_WHITE) if i == last_line else fg(C_SUB)
            if hl:
                sty += BOLD
            for k, part in enumerate(wrap_text(text, tw)):
                body.append(row([("  ", ""), ((t if k == 0 else "").ljust(11), fg(C_DIM)), (part, sty)], None, BG_HEAD if hl else None))
        if s == "recording":
            if rs.get("speech"):
                dots = ["···", "•··", "••·", "•••"][int(now() / 0.4) % 4]
                body.append(row([("  ", ""), (" " * 11, ""), (f"{dots} {int(rs['speech'])}s", fg(C_COPY))]))
            elif rs.get("queue"):
                body.append(row([("  ", ""), (" " * 11, ""), ("인식 중…", fg(C_COPY))]))
        if jump and at is not None:                   # 확인 필요 칸에서 누른 줄로
            room = max(1, self.scr.rows - 2)
            self.off = max(0, len(body) - room) - max(0, at - room // 3)
        if self.off == 0:
            self.seen = None
        elif self.seen is None:
            self.seen = len(ents)

        # 발: 버튼
        if self.confirm:
            q = split_summary("\n".join(read_lines(os.path.join(f, SUMMARY))))[2]
            done = {re.match(r"^(Q\d+)", l).group(1) for l in answer_lines(f)[0] if re.match(r"^(Q\d+)", l)}
            left = [x for x in q if x["id"] not in done]
            msg = "확인 필요한 항목이 남아있어요. 그래도 보정할까요?" if left else "보정할까요?"
            segs = [("  ", ""), (msg, fg(C_F)), ("  ", ""), (" ✓ ", BTN + fg(C_NEW), "yes"), (" ", ""), (" ✕ ", BTN, "no")]
        else:
            # ⏸ ⏹ ⏺는 같은 글꼴에서 나와 크기와 높이가 맞는다(■ ●은 다른 글꼴이라 ⏸ 옆에서 크고 처져 보였다, 2026-12-13 사용자 지적)
            B = {"pause": (" ⏸ ", BTN), "stop": (" ⏹ ", BTN_STOP), "record": (" ⏺ ", BTN + fg(C_REC)), "correct": (" ❖ ", BTN)}
            acts = {"recording": ["pause", "stop"], "paused": ["record", "stop"], "stopped": ["record", "correct"],
                    "correcting": ["stop"], "corrected": ["record", "correct"]}.get(s, [])
            segs = [("  ", "")]
            for a in acts:
                segs += [(B[a][0], B[a][1], a), (" ", "")]
        # 오른쪽: 마이크 고르기 상자 버튼 │ 컴퓨터 소리 체크(▪ 켬, ▫ 끔). 둘 다 꺼도 된다(무음으로 이어 녹음)
        src_btn = None
        popup = None
        if not self.confirm:
            mon, son = self.mic_on(), self.sys_on()
            mic_b = (" 마이크 ▲ " if mon else " 마이크 음소거 ▲ ", (BTN_ON if self.menu else BTN) + ("" if mon else fg(C_DEL)), "mic")
            sys_b = ((" ▪ 컴퓨터 소리 " if son else " ▫ 컴퓨터 소리 "), BTN + ("" if son else fg(C_DEL)), "sys")
            src_btn = [mic_b, ("  │  ", fg(C_DIM)), sys_b, ("  ", "")]
            if self.menu:
                cur = self.opts.get("mic") or ""
                dflt = next((n for u, n, d in self.mics if d), "")
                items = [("", "기본값" + (": " + dflt if dflt else ""))] + [(u, n) for u, n, d in self.mics]
                rows_ = [(("✓ " if mon and u == cur else "  ") + t, "mic:" + u, mon and u == cur) for u, t in items]
                rows_.append((("✓ " if not mon else "  ") + "마이크 음소거", "mic:off", not mon))
                iw = max(dwidth(t) for t, _, _ in rows_) + 4
                top = [("▄" * iw, bgc(BG_LOG) + fg(BG_HEAD))]      # 위아래 반 줄은 칸 바탕 위에 상자 색 반 칸
                lines = []
                for i, (t, name, on) in enumerate(rows_):
                    if i == len(rows_) - 1:
                        lines.append([(("  " + "─" * (iw - 4)).ljust(iw), bgc(BG_HEAD) + fg(C_DIM))])
                    sty = bgc(BG_HEAD) + (fg(C_WHITE) + BOLD if on else fg(C_SUB if name else C_DEL))
                    lines.append([(("  " + t).ljust(iw - dwidth(t) + len(t)), sty) + ((name,) if name else ())])
                # 상자 오른쪽 끝을 마이크 버튼 오른쪽 끝에 맞춘다
                pr = sum(dwidth(sg[0]) for sg in src_btn[1:])
                popup = ([top] + lines + [[("▀" * iw, bgc(BG_LOG) + fg(BG_HEAD))]], pr)
        n_new = max(0, len(ents) - self.seen) if self.seen is not None else 0     # 올려 보는 동안 아래에 새로 쌓인 줄 수
        more = [(f" ↓ {n_new} " if n_new else " ↓ ", BTN, "bottom")] if self.seen is not None else None   # 대화기록 맨 아래 가운데에 얹음
        foot = tall(row(segs, src_btn, BG_NOTE), BG_LOG)   # 버튼 바도 위아래 반 줄씩 넓힘
        self.off = self.scr.paint(head, body, foot, self.off, True, BG_LOG, overlay=more, popup=popup)

    def on(self, e):
        if e[0] == "wheel":
            self.off -= e[1]
        elif e[0] == "click":
            h = self.scr.hit(e[1], e[2])
            if h or self.menu:
                self.press(h)

    def close(self):
        """칸이 닫힘: 화면 없이 마이크가 켜져 있으면 안 되므로 녹음을 멈춘다(보정과 정리는 뒤에서 마저 끝난다).
        그리고 회의가 끝났다는 표시(state/closed)를 남긴다. 리포 세션이 이 표시를 보고 정리를 시작한다."""
        try:
            if self.state.get("state") == "recording":
                self.stop_recorder()
                self.set_state("stopped", stop_at=now(), mark="■")
        finally:
            mark_closed(self.folder)


PANE_FRAC = {"ask": 0.30, "log": 0.38}     # 창 세로에서 칸이 차지할 몫(목업 비율)


def fit_split(frac):
    """세로 절반으로 막 나뉜 아래 칸을 창 세로의 frac로 줄인다. 고스티 칸 크기 조절 명령을 이 칸의 tty로 찾아 보낸다.
    크기는 이 칸이 아는 픽셀 높이로 계산해서, 고해상도 화면이든 아니든 같은 비율이 된다."""
    import fcntl, termios, struct
    try:
        _, _, _, yp = struct.unpack("HHHH", fcntl.ioctl(sys.stdout.fileno(), termios.TIOCGWINSZ, b"\0" * 8))
        move = int(yp * (1 - 2 * frac))
        if yp and move > 0:
            osa('on run argv\n tell application "Ghostty" to perform action ("resize_split:down," & (item 1 of argv)) '
                'on (first terminal whose tty is (item 2 of argv))\nend run', [str(move), os.ttyname(sys.stdin.fileno())])
    except Exception as e:
        print(f"칸 크기 맞추기 실패(경계선을 끌어 맞추세요): {e}", file=sys.stderr)


def run_pane(args):
    folder = os.path.abspath(args.dir) if args.dir else current_folder()
    if not folder or not os.path.isdir(folder):
        print("회의 폴더가 없습니다(--dir 로 지정하세요).", file=sys.stderr)
        return 1
    if args.fit and args.which in PANE_FRAC:
        fit_split(PANE_FRAC[args.which])
    if args.which == "log":
        pane = LogPane(folder, args)
        try:
            run_tui(pane)
        finally:
            pane.close()
    else:
        run_tui(NotesPane(folder) if args.which == "notes" else AskPane(folder), tick=0.25)
    return 0
