"""맥락 사전(data/context/): 사람·조직·용어를 찾고(find), 대화 기록에 나온 것을 고르고(pick), 회의에 넣을 자동 교정 쌍·간략 설명을 뽑고,
변경 목록을 반영하고(apply), 점검한다(lint). 파일은 프로그램과 AI가 읽고 쓰는 YAML이다. 사용자는 변경 목록만 본다.

  people.yaml       조직 목록. 조직마다 people 아래에 사람
  terms/*.yaml      용어. 파일(그릇)은 글롭으로 전부 읽어 새로 더해도 된다
  ignore.yaml       비슷한 소리 찾기에서 뺄 흔한 말 목록

항목 칸은 고정이다(FIELDS). 한 칸 한 줄. 이름(name)은 모든 파일을 통틀어 하나뿐이다.
heard_as에는 소리로 찾을 수 없는 들린 형태만 넣는다(비슷한 소리는 자모 편집 거리로 찾는다).
들린 형태는 `들린 형태 → 원래 말`로 적으면 받아쓰기·보정이 자동 교정한다(같은 말의 바른 표기로만).
화살표가 없으면 찾기 단서로만 쓰고 고치지 않는다. 실명·별칭·정식 명칭은 들린 형태가 아니라 real_name·sound에 둔다."""
import collections, glob, os, re, sys, unicodedata

import yaml

from paths import CONTEXT_DIR

PEOPLE = "people.yaml"
IGNORE = "ignore.yaml"
TERMS_DIR = "terms"
COMMON = ["name", "sound", "about", "heard_as", "guess"]
FIELDS = {
    "org": COMMON + ["people"],
    "person": ["name", "sound", "real_name", "role", "speaker_hint", "emoji", "about", "heard_as", "guess"],
    "term": COMMON,
}
LIST_FIELDS = ("heard_as", "guess")
LABEL = {"name": "이름", "sound": "소리", "real_name": "실명", "role": "역할", "speaker_hint": "말투·단서",
         "emoji": "이모지", "about": "설명", "heard_as": "들린 형태", "guess": "추정인 칸"}
KIND_NAME = {"org": "조직", "person": "사람", "term": "용어"}
LONG_VALUE = 150          # 한 칸이 이보다 길면 lint가 알린다
SMALL_FILE, BIG_FILE = 3, 200


# ── 읽기 ──

def nfc(s):
    return unicodedata.normalize("NFC", str(s)).strip()


def key(s):
    """이름 비교용: NFC, 소문자, 공백·기호 제거."""
    return re.sub(r"[^0-9a-z가-힣]", "", nfc(s).lower())


def read_yaml(path):
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8") as f:
        try:
            return yaml.safe_load(f)
        except yaml.YAMLError as e:
            raise ValueError(f"{path}: YAML이 깨짐({str(e).splitlines()[0]})") from None


class Dumper(yaml.SafeDumper):
    """항목은 칸마다 한 줄(블록), 들린 형태 같은 짧은 목록은 [a, b] 한 줄로 쓴다."""


Dumper.add_representer(list, lambda d, v: d.represent_sequence(
    "tag:yaml.org,2002:seq", v, flow_style=all(not isinstance(x, (dict, list)) for x in v) and bool(v)))


def term_files(root):
    return sorted(glob.glob(os.path.join(root, TERMS_DIR, "*.yaml")))


class Book:
    """맥락 사전 전체. files = {상대 경로: 읽은 내용}, items = [(종류, 항목 dict, 상대 경로, 조직 이름)]."""

    def __init__(self, root=None):
        self.root = root or CONTEXT_DIR
        self.files = {}
        p = os.path.join(self.root, PEOPLE)
        self.files[PEOPLE] = read_yaml(p) or []
        for f in term_files(self.root):
            self.files[os.path.relpath(f, self.root)] = read_yaml(f) or []
        self.ignore = {key(w) for w in (read_yaml(os.path.join(self.root, IGNORE)) or []) if w}
        self.reindex()

    def reindex(self):
        self.items = []
        for org in self.files.get(PEOPLE) or []:
            if isinstance(org, dict):
                self.items.append(("org", org, PEOPLE, None))
                for p in org.get("people") or []:
                    if isinstance(p, dict):
                        self.items.append(("person", p, PEOPLE, org.get("name")))
        for rel, data in self.files.items():
            if rel != PEOPLE:
                for t in data or []:
                    if isinstance(t, dict):
                        self.items.append(("term", t, rel, None))

    def exists(self):
        return bool(self.items)

    def by_name(self, name):
        k = key(name)
        return [it for it in self.items if key(it[1].get("name", "")) == k]

    def save(self, rels):
        for rel in rels:
            path = os.path.join(self.root, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                yaml.dump(self.files[rel], f, Dumper=Dumper, allow_unicode=True, sort_keys=False, width=1000, default_flow_style=False)
            os.replace(tmp, path)


def names_of(item):
    """항목을 부르는 말들: 이름, 실명(세 글자 한글 실명이면 성을 뺀 이름도), 소리('/'로 나눈 각각)."""
    out = [nfc(item["name"])] if item.get("name") else []
    real = nfc(item.get("real_name") or "").strip()
    if real:
        out.append(real)
        if re.fullmatch(r"[가-힣]{3}", real):
            out.append(real[1:])
    out += [x.strip() for x in nfc(str(item.get("sound") or "")).split("/") if x.strip()]
    return out


ARROW = "→"


def split_heard(w):
    """들린 형태 한 칸: "들린 형태 → 원래 말"이면 (들린 형태, 원래 말), 화살표가 없으면 (들린 형태, None)."""
    w = nfc(str(w))
    if ARROW in w:
        a, b = (x.strip() for x in w.split(ARROW, 1))
        return a, (b or None)
    return w.strip(), None


def heard_of(item):
    """들린 형태들(화살표 앞쪽). 찾기·고르기 단서로 쓴다."""
    return [a for a in (split_heard(w)[0] for w in item.get("heard_as") or [] if w) if a]


def heard_pairs(item):
    """원래 말이 적힌 들린 형태만 [(들린 형태, 원래 말)]. 자동 교정은 이것만 쓴다."""
    return [(a, b) for a, b in (split_heard(w) for w in item.get("heard_as") or [] if w) if a and b]


def same_word(heard, right, item):
    """원래 말이 들린 형태와 같은 말(글자 수가 같고 소리가 비슷함)인지. 다른 말로 바꾸는 쌍(예: 별칭 → 대표 이름)과
    조사를 잃는 쌍(예: 이름 뒤 조사가 빠지는 쌍)을 막는다. 원래 말이 영문이면 항목의 소리(sound) 표기와도 견준다(예: 히로 → Kiro는 '키로'와 견줌)."""
    h = key(heard)
    targets = [key(right)]
    if not re.search(r"[가-힣]", right):
        targets += [key(x) for x in str(item.get("sound") or "").split("/") if x.strip()]
    for t in targets:
        if re.search(r"[가-힣]", h) and re.search(r"[가-힣]", t):
            if len(re.findall(r"[가-힣]", h)) != len(re.findall(r"[가-힣]", t)) or re.sub(r"[가-힣]", "", h) != re.sub(r"[가-힣]", "", t):
                continue
            jh, jt = jamo(h), jamo(t)
            lim = max(2, round(len(jt) * 0.4))
            if dist(jh, jt, lim) <= lim:
                return True
        elif not re.search(r"[가-힣]", h + t):
            lim = max(1, len(t) // 3)
            if dist(h.lower(), t.lower(), lim) <= lim:
                return True
    return False


# ── 비슷한 소리(자모 편집 거리) ──

CHO = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"
JUNG = "ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ"
JONG = " ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ"


def jamo(s):
    out = []
    for ch in s:
        c = ord(ch) - 0xAC00
        if 0 <= c < 11172:
            out += [CHO[c // 588], JUNG[(c % 588) // 28]] + ([JONG[c % 28]] if c % 28 else [])
        else:
            out.append(ch)
    return tuple(out)


def dist(a, b, limit):
    """편집 거리. limit를 넘는 게 확실하면 limit+1."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    d = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        p, d[0] = d[0], i
        best = d[0]
        for j, y in enumerate(b, 1):
            p, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, p + (x != y))
            best = min(best, d[j])
        if best > limit:
            return limit + 1
    return d[-1]


def limit_for(word):
    """짧은 말일수록 엄격하게. 한 글자(한글)나 세 글자 이하(영문)는 비슷한 소리로 찾지 않는다(0이면 안 찾음)."""
    k = key(word)
    if re.search(r"[가-힣]", k):
        return 0 if len(k) < 2 else max(1, len(jamo(k)) // 4)
    return 0 if len(k) < 4 else max(1, len(k) // 5)


class Sound:
    """이름들의 자모를 미리 만들어 두고, 말 하나가 어느 이름과 소리가 비슷한지 찾는다."""

    def __init__(self, book):
        self.book = book
        self.by_len = collections.defaultdict(list)      # 글자 수 → [(이름 key, 자모, 허용 거리, 항목 번호)]
        for i, (_, item, _, _) in enumerate(book.items):
            for w in names_of(item):
                k = key(w)
                lim = limit_for(k)
                if lim:
                    self.by_len[len(k)].append((k, jamo(k), lim, i))

    def match(self, word):
        """word(조사가 붙어 있을 수 있음)의 앞부분이 어떤 이름과 비슷하면 [(항목 번호, 들린 형태, 거리)]."""
        w = key(word)
        if not w or w in self.book.ignore:
            return []
        out = []
        for n in (len(w), len(w) - 1, len(w) - 2):          # 조사(가, 님, 에서)가 붙은 형태도 앞부분으로 본다
            if n < 2:
                continue
            for k, jm, lim, i in self.by_len.get(n, ()):
                cand = w[:n]
                if cand == k or cand in self.book.ignore:
                    continue
                d = dist(jamo(cand), jm, lim)
                if d <= lim:
                    out.append((i, cand, d))
        return out


# ── find ──

def describe(kind, item, rel, org, extra=""):
    head = f"{item.get('name', '?')}  [{KIND_NAME[kind]}{' · ' + org if org else ''} · {rel}]{extra}"
    lines = [head]
    for f in FIELDS[kind]:
        if f in ("name", "people") or not item.get(f):
            continue
        v = item[f]
        v = ", ".join(map(str, v)) if isinstance(v, list) else str(v)
        lines.append(f"  {LABEL[f]}: {v}")
    if kind == "org" and item.get("people"):
        lines.append("  사람: " + ", ".join(p.get("name", "?") for p in item["people"] if isinstance(p, dict)))
    return "\n".join(lines)


def find(book, word, limit=5):
    """말 하나로 항목 찾기. 순서: 이름·실명·소리가 같음 → 들린 형태가 같음 → 한쪽이 다른 쪽을 품음 → 소리가 비슷함."""
    w = key(word)
    if not w:
        return []
    ranked = {}

    def put(i, rank, why):
        if i not in ranked or ranked[i][0] > rank:
            ranked[i] = (rank, why)
    for i, (kind, item, rel, org) in enumerate(book.items):
        ns = [key(x) for x in names_of(item)]
        if w in ns:
            put(i, 0, "같은 이름")
        elif w in (key(x) for x in heard_of(item)):
            put(i, 1, "들린 형태")
        elif len(w) >= 2 and any(len(n) >= 2 and (w in n or n in w) for n in ns):
            put(i, 2, "이름 일부")
    for i, cand, d in Sound(book).match(word):
        put(i, 3, f"소리 비슷({cand}, 거리 {d})")
    order = sorted(ranked.items(), key=lambda x: (x[1][0], len(book.items[x[0]][1].get("name", ""))))
    return [(book.items[i], why) for i, (_, why) in order[:limit]]


# ── pick ──

def pick(book, text):
    """대화 기록에 나온 항목: {항목 번호: Counter(들린 형태)}. 이름·실명·소리·들린 형태가 그대로 있거나, 소리가 비슷한 말."""
    found = collections.defaultdict(collections.Counter)
    words = collections.Counter(re.findall(r"[가-힣]+|[A-Za-z][A-Za-z0-9.]+", nfc(text)))
    low = nfc(text).lower()
    for i, (_, item, _, _) in enumerate(book.items):
        for w in names_of(item) + heard_of(item):
            n = low.count(w.lower()) if len(key(w)) >= 2 else 0
            if n:
                found[i][w] += n
    snd = Sound(book)
    for w, c in words.items():
        for i, cand, _ in snd.match(w):
            found[i][cand] += c
    return found


# ── 회의에 넣을 것: 자동 교정 쌍(받아쓰기·보정), 간략 설명(노트테이커) ──

def misheard_pairs(book):
    """받아쓰기·보정 자동 교정용 (들린 형태, 원래 말) 목록, 긴 형태부터. 사전에 원래 말이 적힌 것(`들린 형태 → 원래 말`)만,
    그중 위험한 것은 뺀다. 같은 말의 바른 표기로만 고치고, 다른 말(실명, 별칭, 대표 이름)로 바꾸지 않는다.
    반환: (쌍 목록, 뺀 들린 형태 [(형태, 이유)])."""
    all_names = {key(n) for _, item, _, _ in book.items for n in names_of(item)}
    owners = collections.defaultdict(set)
    for _, item, _, _ in book.items:
        for w in heard_of(item):
            owners[key(w)].add(nfc(item.get("name", "")))
    pairs, skipped = {}, []
    for _, item, _, _ in book.items:
        guessed = "heard_as" in (item.get("guess") or [])
        for w, r in heard_pairs(item):
            k = key(w)
            why = ("추정" if guessed else "두 글자 이하" if len(k) < 3 else "다른 항목 이름과 같음" if k in all_names else
                   "두 항목에 있음" if len(owners[k]) > 1 else "잡음 목록에 있음" if k in book.ignore else
                   "원래 말과 소리가 다름" if not same_word(w, r, item) else "")
            if why:
                skipped.append((w, why))
            elif k != key(r):
                pairs[w] = nfc(r)
    return sorted(pairs.items(), key=lambda p: -len(p[0])), skipped


BRIEF_ABOUT = 80          # 노트테이커에 넘기는 설명 한 줄 길이


def brief(book, text, limit=80):
    """대화 기록에 나온 항목을 한 줄씩(노트테이커 '회의 용어'), 많이 나온 것부터.
    예: 이름 — 사람 · 소속 · 역할 · 실명 X: … (대화에서: 부른 말 2, 이름 1)"""
    found = pick(book, text)
    out = []
    for i in sorted(found, key=lambda i: -sum(found[i].values()))[:limit]:
        kind, item, _, org = book.items[i]
        about = str(item.get("about") or "").replace("\n", " ")
        about = about[:BRIEF_ABOUT] + ("…" if len(about) > BRIEF_ABOUT else "")
        also = [f"실명 {item['real_name']}" if item.get("real_name") else "", f"부르는 말 {item['sound']}" if item.get("sound") else ""]
        head = " · ".join(x for x in (KIND_NAME[kind], org, item.get("role"), *also) if x)
        seen = ", ".join(f"{w} {c}" for w, c in found[i].most_common(2))
        out.append(f"{item.get('name', '?')} — {head}{': ' + about if about else ''} (대화에서: {seen})")
    return out


def meeting_note():
    """회의 시작 때 보이는 한 줄 알림. 사전이 깨져도 회의는 연다."""
    try:
        book = Book()
        if not book.exists():
            return "맥락 사전: 없음(자동 교정·회의 용어 없이 진행)"
        return f"맥락 사전: 항목 {len(book.items)}개, 자동 교정 {len(misheard_pairs(book)[0])}쌍"
    except Exception as e:
        return f"⚠️ 맥락 사전을 읽지 못해 자동 교정·회의 용어 없이 진행합니다({str(e).splitlines()[0]}). `record-kit context lint`로 확인하세요"


# ── lint ──

def lint(book):
    """문제 목록 [(파일, 내용)]. 중복 이름, 들린 형태 충돌, 정해진 칸 밖, 여러 줄·긴 값, 추정 칸 오류, 너무 작은·큰 그릇."""
    out = []
    seen = collections.defaultdict(list)
    heard = collections.defaultdict(list)
    for kind, item, rel, org in book.items:
        name = item.get("name")
        where = f"{rel} {name or '(이름 없음)'}"
        if not name:
            out.append((rel, f"이름(name)이 없는 {KIND_NAME[kind]} 항목: {item}"))
            continue
        seen[key(name)].append(where)
        for f, v in item.items():
            if f not in FIELDS[kind]:
                out.append((rel, f"{where}: 정해진 칸이 아님 `{f}` (쓸 수 있는 칸: {', '.join(FIELDS[kind])})"))
            elif f in LIST_FIELDS:
                if not isinstance(v, list):
                    out.append((rel, f"{where}: `{f}`는 목록이어야 함"))
            elif f != "people" and v is not None:
                s = str(v)
                if "\n" in s:
                    out.append((rel, f"{where}: `{f}`가 여러 줄(한 칸 한 줄)"))
                elif len(s) > LONG_VALUE:
                    out.append((rel, f"{where}: `{f}`가 {len(s)}자(길면 회의 사건이 섞였는지 봄, 회의 사건은 회의록에)"))
        for g in item.get("guess") or []:
            if g not in FIELDS[kind] or not item.get(g):
                out.append((rel, f"{where}: 추정 표시 `{g}`가 비었거나 없는 칸"))
        for w in heard_of(item):
            heard[key(w)].append(f"{where}({w})")
        for raw in item.get("heard_as") or []:
            a, b = split_heard(raw)
            if not a or (ARROW in str(raw) and not b):
                out.append((rel, f"{where}: 들린 형태 `{raw}`의 한쪽이 비었음(`들린 형태 → 원래 말`)"))
            elif b and not same_word(a, b, item):
                out.append((rel, f"{where}: `{raw}`는 다른 말로 바꾸는 쌍으로 보임(원래 말은 들린 형태와 같은 말의 바른 표기여야 함. 실명·별칭이면 real_name·sound로)"))
    for k, ws in seen.items():
        if len(ws) > 1:
            out.append(("전체", "이름이 겹침: " + " / ".join(ws)))
    for k, ws in heard.items():
        if len(ws) > 1:
            out.append(("전체", "같은 들린 형태가 여러 항목에: " + " / ".join(ws)))
        if k in seen:
            out.append(("전체", f"들린 형태가 다른 항목 이름과 같음: {ws[0]} ↔ {seen[k][0]}"))
    for rel, data in book.files.items():
        if rel != PEOPLE:
            n = len(data or [])
            if n < SMALL_FILE:
                out.append((rel, f"그릇이 작음({n}개): 다른 그릇에 합칠지 봄"))
            elif n > BIG_FILE:
                out.append((rel, f"그릇이 큼({n}개): 나눌지 봄"))
    for w in book.ignore:
        if w in seen:
            out.append((IGNORE, f"잡음 목록에 항목 이름이 있음: {w}"))
    return out


# ── apply ──

def check_item(kind, item):
    errs = []
    if not isinstance(item, dict) or not item.get("name"):
        return ["item에 name이 없음"]
    for f, v in item.items():
        if f not in FIELDS[kind]:
            errs.append(f"정해진 칸이 아님 `{f}`")
        elif f in LIST_FIELDS and not isinstance(v, list):
            errs.append(f"`{f}`는 목록이어야 함")
        elif f not in LIST_FIELDS and f != "people" and isinstance(v, str) and "\n" in v:
            errs.append(f"`{f}`가 여러 줄")
    return errs


def apply_changes(book, changes):
    """변경 목록을 book에 차례로 적용한다. 반환: (설명 줄들, 오류 줄들, 바뀐 파일들). 오류가 하나라도 있으면 저장하지 않는다.
    op: add(file, org?, item) / heard(name, add) / fix(name, set, org?) / drop(name). 모든 op에 why(이유)를 달 수 있다."""
    done, errs, touched = [], [], set()
    if not isinstance(changes, list):
        return [], ["변경 목록은 YAML 목록이어야 합니다"], set()
    for n, ch in enumerate(changes, 1):
        tag = f"{n}."
        if not isinstance(ch, dict) or ch.get("op") not in ("add", "heard", "fix", "drop"):
            errs.append(f"{tag} op는 add, heard, fix, drop 중 하나: {ch}")
            continue
        op, why = ch["op"], f" (이유: {ch['why']})" if ch.get("why") else ""
        if op == "add":
            rel, item, org = ch.get("file", ""), ch.get("item"), ch.get("org")
            is_people = rel == PEOPLE
            if not (is_people or re.fullmatch(r"terms/[a-z0-9-]+\.yaml", rel or "")):
                errs.append(f"{tag} file은 people.yaml 또는 terms/<영문 소문자>.yaml: {rel}")
                continue
            kind = ("person" if org else "org") if is_people else "term"
            e = check_item(kind, item)
            if e:
                errs += [f"{tag} {x}" for x in e]
                continue
            if book.by_name(item["name"]):
                errs.append(f"{tag} 이미 있는 이름: {item['name']} → 같은 대상이면 fix·heard, 다른 대상이면 구분되는 이름으로")
                continue
            if kind == "person":
                orgs = [o for k, o, _, _ in book.items if k == "org" and key(o["name"]) == key(org)]
                if not orgs:
                    errs.append(f"{tag} 없는 조직: {org} (조직부터 add)")
                    continue
                orgs[0].setdefault("people", []).append(item)
            else:
                if rel not in book.files:
                    book.files[rel] = []
                    done.append(f"{tag} 새 그릇 {rel}")
                book.files[rel].append(item)
            touched.add(rel)
            done.append(f"{tag} 추가: {item['name']} [{KIND_NAME[kind]}{' · ' + org if org else ''} · {rel}]{why}")
        else:
            hits = book.by_name(ch.get("name", ""))
            if len(hits) != 1:
                errs.append(f"{tag} 이름 '{ch.get('name')}' 항목이 {len(hits)}개(1개여야 함)")
                continue
            kind, item, rel, org = hits[0]
            if op == "heard":
                have = set(map(key, heard_of(item)))
                new = [nfc(str(w)).strip() for w in ch.get("add") or [] if w and key(split_heard(w)[0]) not in have]
                bad = [w for w in new if not split_heard(w)[0] or (split_heard(w)[1] and not same_word(*split_heard(w), item))]
                if bad:
                    errs.append(f"{tag} 원래 말이 들린 형태와 다른 말임(같은 말의 바른 표기만, 실명·별칭은 fix로 real_name·sound에): {', '.join(bad)}")
                    continue
                clash = [w for w in new for k2, it2, _, _ in book.items
                         if it2 is not item and (key(split_heard(w)[0]) in map(key, heard_of(it2)) or key(split_heard(w)[0]) in map(key, names_of(it2)))]
                if clash:
                    errs.append(f"{tag} 들린 형태가 다른 항목에 이미 있음: {', '.join(clash)}")
                    continue
                if not new:
                    done.append(f"{tag} {item['name']}: 더할 들린 형태 없음(이미 있음)")
                    continue
                item["heard_as"] = list(item.get("heard_as") or []) + new
                done.append(f"{tag} 들린 형태: {item['name']} ← {', '.join(new)}{why}")
            elif op == "fix":
                sets = ch.get("set") or {}
                bad = [f for f in sets if f not in FIELDS[kind] or f in ("people",)]
                if bad or not isinstance(sets, dict):
                    errs.append(f"{tag} 고칠 수 없는 칸: {', '.join(bad)} ({KIND_NAME[kind]} 칸: {', '.join(FIELDS[kind])})")
                    continue
                if "name" in sets and sets["name"] and key(sets["name"]) != key(item["name"]) and book.by_name(sets["name"]):
                    errs.append(f"{tag} 바꾸려는 이름이 이미 있음: {sets['name']}")
                    continue
                desc = []
                for f, v in sets.items():
                    old = item.get(f)
                    old = ", ".join(map(str, old)) if isinstance(old, list) else old
                    if v in (None, "", []):
                        item.pop(f, None)
                        desc.append(f"{LABEL[f]} 지움(전: {old})")
                    else:
                        item[f] = v
                        desc.append(f"{LABEL[f]} {old or '없음'} → {v}")
                e = check_item(kind, item)
                if e:
                    errs += [f"{tag} {x}" for x in e]
                    continue
                if ch.get("org") and kind == "person":
                    dest = [o for k2, o, _, _ in book.items if k2 == "org" and key(o["name"]) == key(ch["org"])]
                    if not dest:
                        errs.append(f"{tag} 없는 조직: {ch['org']}")
                        continue
                    src = [o for k2, o, _, _ in book.items if k2 == "org" and o.get("name") == org][0]
                    src["people"].remove(item)
                    dest[0].setdefault("people", []).append(item)
                    desc.append(f"조직 {org} → {ch['org']}")
                done.append(f"{tag} 정정: {item['name']}: " + ", ".join(desc) + why)
            else:  # drop
                if kind == "org" and item.get("people"):
                    errs.append(f"{tag} 사람이 남은 조직은 지울 수 없음: {item['name']} (사람부터 옮기거나 지움)")
                    continue
                if kind == "person":
                    src = [o for k2, o, _, _ in book.items if k2 == "org" and o.get("name") == org][0]
                    src["people"].remove(item)
                else:
                    book.files[rel].remove(item)
                done.append(f"{tag} 폐기: {item['name']} [{KIND_NAME[kind]} · {rel}]{why}")
            touched.add(rel)
        book.reindex()
    return done, errs, touched


# ── 명령 ──

def run_context(args):
    """record-kit context find|pick|apply|lint."""
    try:
        book = Book()
    except ValueError as e:
        print(f"❌ 맥락 사전을 읽지 못했습니다: {e}")
        return 2
    if args.action == "find":
        if not book.exists():
            print(f"맥락 사전이 비어 있습니다: {book.root}")
            return 1
        rc = 1
        for w in args.words:
            hits = find(book, w)
            print(f"■ {w}: " + (f"{len(hits)}건" if hits else "없음"))
            for (kind, item, rel, org), why in hits:
                print(describe(kind, item, rel, org, f"  ← {why}"))
                rc = 0
        return rc
    if args.action == "pick":
        try:
            text = open(args.file, encoding="utf-8").read()
        except OSError as e:
            print(f"대화 기록을 읽지 못했습니다: {e}", file=sys.stderr)
            return 1
        found = pick(book, text)
        order = sorted(found, key=lambda i: -sum(found[i].values()))
        print(f"[오늘 대화 기록에 나온 맥락 항목 {len(order)}개. 들린 형태(횟수)는 받아쓴 그대로다. 소리가 비슷해서 잡힌 것은 틀릴 수 있다]")
        for i in order:
            kind, item, rel, org = book.items[i]
            seen = ", ".join(f"{w}({c})" for w, c in found[i].most_common(6))
            print(describe(kind, item, rel, org, f"  ← 나온 형태: {seen}"))
        return 0
    if args.action == "lint":
        probs = lint(book)
        print("문제 없음" if not probs else f"문제 {len(probs)}건")
        for rel, msg in probs:
            print(f"- [{rel}] {msg}")
        return 1 if probs else 0
    if args.action == "apply":
        try:
            changes = read_yaml(os.path.abspath(args.file))
        except (OSError, ValueError) as e:
            print(f"변경 목록을 읽지 못했습니다: {e}", file=sys.stderr)
            return 2
        before = {(r, m) for r, m in lint(book)}
        done, errs, touched = apply_changes(book, changes)
        print("\n".join(done) if done else "(바꿀 것 없음)")
        if errs:
            print(f"\n❌ 반영하지 않았습니다. 확인할 것 {len(errs)}건:")
            print("\n".join(f"- {e}" for e in errs))
            return 2
        if args.check:
            print("\n(확인만 함: 저장하지 않았습니다)")
            return 0
        book.save(sorted(touched))
        print(f"\n✅ 반영함: {', '.join(sorted(touched)) or '없음'}")
        new = [p for p in lint(book) if p not in before]
        if new:
            print(f"\n점검(lint)에서 새로 걸린 것 {len(new)}건(다듬기 변경 목록을 만들어 다시 apply):")
            print("\n".join(f"- [{r}] {m}" for r, m in new))
        return 0
    return 1
