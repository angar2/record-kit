"""음성 인식(whisper.cpp) 호출, 인식 글 다듬기, 용어 교정, 대화 기록 파일 쓰기."""
import argparse, shutil, collections, datetime, io, json, os, re, shlex, signal, socket, subprocess
import sys, threading, queue, time, uuid, wave, urllib.request, math, unicodedata
import numpy as np

from audio import FRAME, secs_of_day
from common import GAP_RE, SR, hms, now
from paths import CORRECTED_DIR, HINTS, LIVE, IMPORT_RULES, MISHEARD, TRANSCRIPT

HALLU_EXACT = {
    "감사합니다", "시청해주셔서감사합니다", "시청해주셔서", "구독과좋아요", "구독과좋아요부탁드립니다",
    "다음영상에서만나요", "한글자막", "자막제공", "thankyou", "thanksforwatching", "mbc뉴스",
    "음악", "박수", "bgm", "네", "아", "음", "어",
}
HALLU_SUB = ["시청해 주셔서", "시청해주셔서", "구독과 좋아요", "자막 제공", "자막제작", "자막 by", "한글자막", "MBC 뉴스", "다음 영상에서", "이 시각 세계", "이시각세계", "광고를 포함하고", "한효정"]


def norm(s):
    return re.sub(r"[^0-9A-Za-z가-힣]", "", s).lower()


LONE_THANKS = {"감사합니다", "고맙습니다", "네감사합니다", "네고맙습니다", "감사합니다감사합니다", "예감사합니다"}


def looped(text):
    """같은 낱말, 구절이 한 줄에서 되풀이되는 환각인지 본다."""
    n = norm(text)
    if len(n) < 6:
        return False
    # 같은 구절(2~15자)이 바로 이어서 3번 이상
    if re.search(r"(.{2,15}?)(?:[\s,.]*\1){2,}", re.sub(r"[^0-9A-Za-z가-힣\s]", "", text)):
        return True
    # 같은 낱말이 3번 이상이고 줄의 40% 이상을 차지
    words = [norm(w) for w in text.split()]
    cnt = collections.Counter(w for w in words if len(w) >= 2)
    for w, c in cnt.items():
        if c >= 3 and c * len(w) >= 0.4 * len(n):
            return True
    return False


def is_hallucination(text, seg_sec):
    n = norm(text)
    if not n:
        return True
    if re.fullmatch(r"[\W_♪♬\[\]\(\)]*", text):
        return True
    if re.match(r"^[\[\(（].*[\]\)）]$", text.strip()) and len(n) <= 8:   # (음악) [박수] 류
        return True
    if n in LONE_THANKS:      # 홀로 선 감사 인사는 길이와 상관없이 환각으로 본다
        return True
    if n in HALLU_EXACT:
        # 한두 글자 맞장구는 짧은 조각에서만 환각으로 본다
        return seg_sec < 2.0 or n not in {"네", "아", "음", "어"}
    if any(norm(h) in n for h in HALLU_SUB) and len(n) < 30:
        return True
    if looped(text):
        return True
    return False


def split_dialog(text):
    """whisper가 한 줄에 `- 말 - 말`로 뭉쳐 낸 여러 발언을 발언 하나씩으로 나눈다."""
    if not re.search(r"(?:^|\s)-\s?\S", text):
        return [text]
    parts = [p.strip() for p in re.split(r"(?:^|\s)-\s?", text)]
    return [p for p in parts if p]


def collapse_repeats(text):
    """같은 말이 4번 넘게 이어지는 반복 환각을 3번까지만 남긴다."""
    text = re.sub(r"(.{1,12}?)(?:[\s,.]*\1){3,}", lambda m: m.group(0)[: len(m.group(1)) * 3 + 2], text)
    return text.strip()


SENT_RE = re.compile(r"[^.?!。]+[.?!。]*")
LIST_ITEM_RE = re.compile(r"[^,.?!]+[,.?!]*\s*")


def dice(a, b):
    """두 글(norm한 것)의 글자 두 개씩 묶음이 얼마나 겹치는지(0~1)."""
    ga, gb = {a[i:i + 2] for i in range(len(a) - 1)}, {b[i:i + 2] for i in range(len(b) - 1)}
    return 2 * len(ga & gb) / (len(ga) + len(gb)) if ga and gb else 0.0


def strip_hint_list(text, prompt):
    """글 안에 힌트 낱말이 쉼표로 줄줄이 나열된 대목(힌트가 새어 나온 것)만 걷어 낸다."""
    terms = [norm(x) for x in prompt.split(":", 1)[-1].strip(" .").split(",") if norm(x)]
    items = LIST_ITEM_RE.findall(text)

    def hit(n, exact=False):
        return n in terms or (not exact and any(t in n or (len(n) >= 2 and n in t) or dice(n, t) >= 0.5 for t in terms))

    out, i = [], 0
    while i < len(items):
        j = i
        while j < len(items) and items[j].rstrip().endswith(",") and len(norm(items[j])) <= 6:
            j += 1
        if j < len(items) and j > i and len(norm(items[j])) <= 6 and hit(norm(items[j])):
            j += 1                                    # 나열의 마지막 낱말(마침표로 끝남)
        run = [norm(x) for x in items[i:j]]
        if run and ((len(run) >= 3 and sum(hit(n) for n in run) >= max(2, (len(run) + 1) // 2))
                    or (len(run) >= 2 and all(hit(n, True) for n in run))):
            i = j
            continue
        out.append(items[i])
        i += 1
    return "".join(out).strip()


def clean_text(text, prompt=None):
    """whisper 글에서 되풀이 고장, 힌트 나열, 'Q.' 표식만 걷어 내고 진짜 말은 남긴다. (글, 되풀이 고장 여부)"""
    t = re.sub(r"\s+", " ", text).strip()
    t = re.sub(r"(?:^|(?<=\s))Q\.\s*", "", t)
    before = len(norm(t))
    # 1) 바로 이어 세 번 넘게 나온 구절(2~60자)은 한 번만 남긴다
    t = re.sub(r"(.{2,60}?)(?:[\s,.?!]*\1){2,}", r"\1", t)
    # 2) 앞 두 문장과 거의 같은 문장, 앞 문장의 앞부분만 다시 쓴 꼬리는 버린다
    kept = []
    for s in (x.strip() for x in SENT_RE.findall(t)):
        n = norm(s)
        if not n:
            continue
        if len(n) >= 6 and any(dice(n, norm(k)) >= 0.6 for k in kept[-2:]):
            continue
        if len(n) >= 4 and any(norm(k).startswith(n) for k in kept):
            continue
        kept.append(s)
    t = " ".join(kept)
    loop = before > 0 and len(norm(t)) < before * 0.7
    # 3) 유튜브 자막 류 환각 문장("자막 제공", "시청해 주셔서" 등)은 그 문장만 뺀다
    t = " ".join(s.strip() for s in SENT_RE.findall(t) if not any(norm(h) in norm(s) for h in HALLU_SUB))
    if prompt:
        t = strip_hint_list(t, prompt)
    return t.strip(), loop


def accept(raw, prompt, seg_sec):
    """받아쓴 원문을 다듬고 버릴지 정한다. (글, 쓸지 여부, 되풀이 고장 여부)"""
    text, loop = clean_text(raw, prompt)
    ok = not is_hallucination(text, seg_sec) and not (loop and len(norm(text)) < 15)
    return text, ok, loop


def term_list():
    """hints.txt의 이름, 용어 목록(빈 줄, # 줄과 파일, 식별자형 이름 제외)."""
    if not os.path.isfile(HINTS):
        return []
    out = []
    for line in open(HINTS, encoding="utf-8"):
        line = line.strip().lstrip("-*•").strip()
        if not line or line.startswith("#"):
            continue
        line = re.split(r"\s+[-–—:]\s+|[:：]", line)[0].strip().strip("`*")
        if line and line not in out and not re.search(r"[-_/]", line):   # 파일, 식별자형 이름은 힌트에서 뺀다(전사에 그대로 새어 나옴)
            out.append(line)
    return out


def load_terms():
    """받아쓰기 서버에 거는 용어 힌트 문장(420자까지). `record --hint`일 때만 쓴다."""
    out = term_list()
    if not out:
        return None
    s = "회의에서 쓰는 용어: " + ", ".join(out) + "."
    return s[:420]
MIS_SKIP_NOTE = ("추정", "⚠", "맥락", "문맥", "미상", "잡음", "폐기", "…")


def load_import_rules():
    """팀마다 다른 교정 규칙(data/config/import-rules.json). 사람 이름과 회사 용어가 들어가므로 코드에 두지 않는다.
    short_ok: 두 글자라도 바꿔도 되는 말 / block: 흔한 낱말이라 바꾸면 안 되는 말 / override: 바른 말을 이것으로 /
    extra: 용어집에 없지만 더할 쌍 / nick: 사람 이름 → 닉네임 / name_prefix_ok: "~님" 오인식 중 바꿔도 되는 이름 앞말"""
    try:
        d = json.load(open(IMPORT_RULES, encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    return {"short_ok": set(d.get("short_ok", [])), "block": set(d.get("block", [])), "override": d.get("override", {}),
            "extra": d.get("extra", {}), "nick": d.get("nick", {}), "name_prefix_ok": tuple(d.get("name_prefix_ok", []))}


def parse_misheard(glossary_text):
    """용어집 7절 표에서 (잘못 들은 말, 바른 말) 쌍 중 자동 교정해도 안전한 것만 뽑는다."""
    R = load_import_rules()
    lines = glossary_text.splitlines()
    try:
        a = next(i for i, l in enumerate(lines) if l.startswith("## 7."))
        b = next(i for i, l in enumerate(lines) if i > a and l.startswith("## ") and not l.startswith("## 7."))
    except StopIteration:
        return []
    pairs = {}
    for l in lines[a:b]:
        cells = [c.strip() for c in l.strip().strip("|").split("|")]
        if not l.startswith("| ") or len(cells) < 2 or "녹취 표기" in l or not cells[1].startswith("**"):
            continue
        wrong_cell, right_cell = cells[0], cells[1]
        if any(k in right_cell for k in MIS_SKIP_NOTE):
            continue
        m = re.search(r"회의록에는 \*\*(.+?)\*\*", right_cell)
        bolds = re.findall(r"\*\*(.+?)\*\*", right_cell)
        right = m.group(1) if m else (bolds[0] if len(bolds) == 1 else ", ".join(bolds))
        right = re.sub(r"\s*\(.*?\)", "", right.replace("`", "").replace("\\", "")).strip()
        alts = [x.strip() for x in re.split(r",\s+|\s+/\s+|\s+·\s+", right) if x.strip()]
        wrongs = [w.strip() for w in re.split(r",\s+", wrong_cell) if w.strip()]
        for k, w in enumerate(wrongs):
            if re.search(r"[()\[\]*/`]", w) or w in R["block"]:
                continue
            if len(norm(w)) < 3 and w not in R["short_ok"]:
                continue
            if w.endswith("님") and not (R["name_prefix_ok"] and w.startswith(R["name_prefix_ok"])):     # 이름 오인식은 그 회의에서만 맞을 수 있다
                continue
            r = alts[k] if len(alts) == len(wrongs) else alts[0]
            r = R["override"].get(w, R["nick"].get(r, r))
            if r and norm(r) != norm(w) and len(r) <= 20:
                pairs[w] = r
    pairs.update({w: r for w, r in R["extra"].items() if w not in pairs})
    return sorted(pairs.items(), key=lambda p: -len(p[0]))


def run_import_terms(args):
    src = os.path.abspath(os.path.expanduser(args.glossary))
    try:
        pairs = parse_misheard(open(src, encoding="utf-8").read())
    except OSError as e:
        print(f"용어집을 읽지 못했습니다: {e}", file=sys.stderr)
        return 1
    if not pairs:
        print("용어집에서 '## 7.' 오인식 사전 표를 찾지 못했습니다.", file=sys.stderr)
        return 1
    with open(MISHEARD, "w", encoding="utf-8") as f:
        f.write(f"# 받아쓴 글 자동 교정표(잘못 들은 말<TAB>바른 말). {src} 7절에서 {hms(now())[:5]}에 가져옴. 다시 가져오면 덮어씀\n")
        for w, r in pairs:
            f.write(f"{w}\t{r}\n")
    print(f"{len(pairs)}쌍을 {MISHEARD}에 저장했습니다.")
    return 0


_mis_cache = {"mtime": None, "rules": []}


def load_misheard():
    try:
        mt = os.path.getmtime(MISHEARD)
    except OSError:
        return []
    if _mis_cache["mtime"] != mt:
        rules = []
        for line in open(MISHEARD, encoding="utf-8"):
            if line.startswith("#") or "\t" not in line:
                continue
            w, r = line.rstrip("\n").split("\t", 1)
            if not w or not r:
                continue
            esc = re.escape(w)
            pat = re.compile(rf"(?<![A-Za-z0-9]){esc}(?![A-Za-z0-9])" if re.search(r"[A-Za-z0-9]", w) else esc)
            rules.append((pat, r))
        _mis_cache.update(mtime=mt, rules=rules)
    return _mis_cache["rules"]


def fix_terms(text):
    """misheard.tsv의 잘못 들은 말을 바른 말로 바꾼다. 이미 바른 말의 일부인 자리는 건드리지 않는다."""
    for pat, right in load_misheard():
        if not pat.search(text):
            continue
        keep = [(m.start(), m.end()) for m in re.finditer(re.escape(right), text)]
        text = pat.sub(lambda m: m.group(0) if any(a <= m.start() and m.end() <= b for a, b in keep) else right, text)
    return text


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def pcm_to_wav(pcm_bytes):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm_bytes)
    return buf.getvalue()


def hint_leaked(text, prompt):
    """받아쓴 글이 힌트 낱말 나열로 채워졌는지(용어 4번 이상이 글자의 절반 이상) 본다."""
    if not prompt:
        return False
    terms = [norm(t) for t in prompt.split(":", 1)[-1].strip(" .").split(",")]
    rest = body = norm(text)
    hits = 0
    for t in sorted(filter(None, terms), key=len, reverse=True):
        hits += rest.count(t)
        rest = rest.replace(t, "")
    return hits >= 4 and len(rest) <= len(body) * 0.5


def post_inference(port, wav_bytes, prompt=None):
    boundary = uuid.uuid4().hex
    parts = []
    def field(name, value):
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    field("response_format", "json")
    field("temperature", "0.0")
    field("temperature_inc", "0.2")
    if prompt is not None:        # ""을 주면 서버에 건 힌트를 이 요청에서만 끈다
        field("prompt", prompt)
    parts.append(
        (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="seg.wav"\r\n'
         f'Content-Type: audio/wav\r\n\r\n').encode() + wav_bytes + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/inference", data=b"".join(parts),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode("utf-8")).get("text", "").strip()


def quiet_point(pcm):
    """소리 조각의 가운데(35~65%)에서 가장 조용한 곳의 바이트 위치."""
    a = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    n = len(a) // FRAME
    r = np.sqrt((a[: n * FRAME].reshape(n, FRAME) ** 2).mean(1))
    lo, hi = int(n * 0.35), max(int(n * 0.65), int(n * 0.35) + 1)
    sm = np.convolve(r, np.ones(5) / 5, mode="same")[lo:hi]
    return (lo + int(np.argmin(sm))) * FRAME * 2


def transcribe_pcm(port, pcm, prompt=None, split=True):
    """소리 조각 하나를 받아쓰고 다듬는다. 되풀이 고장이 나면 조용한 곳에서 둘로 나눠 다시 받아쓴다. (글, 쓸지 여부)
    prompt는 서버에 건 용어 힌트(서버 시작 때 --prompt로 줌)로, 새어 나옴 감지, 걷어 내기에만 쓴다."""
    seg_sec = len(pcm) / 2 / SR
    text = post_inference(port, pcm_to_wav(pcm))
    if hint_leaked(text, prompt):
        text = post_inference(port, pcm_to_wav(pcm), prompt="")
    text, ok, loop = accept(text, prompt, seg_sec)
    if loop and split and seg_sec >= 8:
        cut = quiet_point(pcm)
        parts = [transcribe_pcm(port, p, prompt, split=False) for p in (pcm[:cut], pcm[cut:])]
        alt = " ".join(t for t, o in parts if o)
        if len(norm(alt)) > (len(norm(text)) if ok else 0):
            return alt, True
    return text, ok


class Transcript:
    """live.md(덧붙이기 전용)와 corrected/*.md(교정 구간)를 합쳐 transcript.md를 만든다."""
    RANGE_RE = re.compile(r"^<!-- range (\d\d:\d\d:\d\d) (\d\d:\d\d:\d\d) -->")

    def __init__(self, folder, title):
        self.folder = folder
        self.title = title
        self.live = os.path.join(folder, LIVE)
        self.cdir = os.path.join(folder, CORRECTED_DIR)
        self.tpath = os.path.join(folder, TRANSCRIPT)
        os.makedirs(self.cdir, exist_ok=True)
        self.lock = threading.Lock()
        if not os.path.isfile(self.live):          # 이어 녹음이면 앞 기록을 그대로 둔다
            with open(self.live, "w", encoding="utf-8"):
                pass
        if not os.path.isfile(self.tpath):
            with open(self.tpath, "w", encoding="utf-8") as f:
                f.write(f"# 대화 기록: {title}\n")

    def add_live(self, line):
        with self.lock:
            with open(self.live, "a", encoding="utf-8") as f:
                f.write(line + "\n")
            with open(self.tpath, "a", encoding="utf-8") as f:
                f.write(line + "\n")

    def corrected_files(self):
        out = []
        for fn in sorted(os.listdir(self.cdir)):
            if not fn.endswith(".md"):
                continue
            lines = open(os.path.join(self.cdir, fn), encoding="utf-8").read().splitlines()
            m = self.RANGE_RE.match(lines[0]) if lines else None
            if m:
                out.append((secs_of_day(m.group(1)), secs_of_day(m.group(2)), fn, lines[1:]))
        return out

    def add_corrected(self, t_start, t_end, lines):
        """교정 구간 파일을 쓰고 transcript.md를 다시 합친다. 파일 이름을 돌려준다."""
        a, b = hms(t_start), hms(t_end)
        base = f"{a[:2]}{a[3:5]}-{b[:2]}{b[3:5]}"
        with self.lock:
            fn, k = base + ".md", 2
            while os.path.exists(os.path.join(self.cdir, fn)):
                fn = f"{base}-{k}.md"
                k += 1
            tmp = os.path.join(self.cdir, "." + fn + ".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(f"<!-- range {a} {b} -->\n")
                for ln in lines:
                    f.write(ln + "\n")
            os.replace(tmp, os.path.join(self.cdir, fn))
            self.rebuild()
        return fn, a, b

    def rebuild(self):
        ranges = self.corrected_files()
        items = []   # (초, 순서, 줄)
        order = 0
        for ln in open(self.live, encoding="utf-8").read().splitlines():
            m = re.match(r"^\[(\d\d:\d\d:\d\d)\]", ln)
            if not m:
                continue
            t = secs_of_day(m.group(1))
            if any(r[0] <= t < r[1] for r in ranges) and not GAP_RE.match(ln):
                continue
            items.append((t, order, ln))
            order += 1
        for r in ranges:
            for ln in r[3]:
                m = re.match(r"^\[(\d\d:\d\d:\d\d)\]", ln)
                if m:
                    items.append((secs_of_day(m.group(1)), order, ln))
                    order += 1
        items.sort(key=lambda x: (x[0], x[1]))
        tmp = self.tpath + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(f"# 대화 기록: {self.title}\n")
            for it in items:
                f.write(it[2] + "\n")
        os.replace(tmp, self.tpath)


WHISPER_LINE = re.compile(r"^\[(\d\d):(\d\d):(\d\d)\.(\d\d\d) --> (\d\d):(\d\d):(\d\d)\.(\d\d\d)\]\s*(.*)$")


def run_whisper_cli(wav_path, model, prompt):
    """긴 소리를 whisper 기본 방식(30초 창, 앞 글을 문맥으로)으로 전사한다. [(시작초, 끝초, 글)]"""
    # -mc 0: 앞 글을 문맥으로 쓰지 않는다. 기본(문맥 사용)에서는 같은 문장이 수백 번 되풀이되는 고장이 났다(2차 재생 시험 실측)
    cmd = ["nice", "-n", "10", "whisper-cli", "-m", model, "-f", wav_path, "-l", "ko", "-t", "4", "-np", "-mc", "0"]
    if prompt:
        cmd += ["--prompt", prompt]
    r = subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    segs = []
    for ln in r.stdout.splitlines():
        m = WHISPER_LINE.match(ln.strip())
        if not m:
            continue
        g = m.groups()
        st = int(g[0]) * 3600 + int(g[1]) * 60 + int(g[2]) + int(g[3]) / 1000
        en = int(g[4]) * 3600 + int(g[5]) * 60 + int(g[6]) + int(g[7]) / 1000
        segs.append((st, en, g[8].strip()))
    return segs, r.returncode


def start_whisper_server(model, extra, prompt, log):
    port = free_port()
    cmd = ["whisper-server", "-m", model, "-l", "ko", "-sns", "-nth", "0.6", "-bs", "5", "-bo", "5",
           "-t", "4", "--port", str(port), "--host", "127.0.0.1"] + list(extra) + (["--prompt", prompt] if prompt else [])
    proc = subprocess.Popen(cmd, stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
    t0 = now()
    while now() - t0 < 120:
        if proc.poll() is not None:
            return proc, None
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.3).close()
            try:
                post_inference(port, pcm_to_wav(b"\x00\x00" * SR))     # 첫 호출은 느리므로 무음으로 데운다
            except Exception:
                pass
            return proc, port
        except OSError:
            time.sleep(0.2)
    return proc, None
