"""배경 자료 목차 만들기. 회의마다 사용자가 준 폴더나 파일 하나를 어시스턴트가 시작부터 알게 한다.
목차(문서 제목과 경로)만 넣고, 본문은 어시스턴트가 질문을 받았을 때 직접 연다. 폴더 구조를 미리 알 필요가 없다."""
import datetime, os, re, sys

MAP_LIMIT = 8000          # 훅 출력이 1만 자를 넘으면 클로드 코드가 앞 2KB만 넣으므로 그 아래로 맞춘다
STALE_DAYS = 90


def parse_frontmatter(text):
    """맨 위 --- 블록에서 한 줄짜리 `키: 값`만 단순 파싱한다(따옴표 제거). yaml 라이브러리는 쓰지 않는다."""
    out = {}
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return out
    for ln in lines[1:]:
        if ln.strip() == "---":
            break
        m = re.match(r"^([A-Za-z_][\w-]*)\s*:\s*(.*)$", ln)
        if m:
            v = m.group(2).strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            out[m.group(1)] = v.strip()
    return out


def page_info(path, rel):
    """(제목, 상태, updated). frontmatter 가 없으면 첫 `# ` 제목, 그것도 없으면 파일 이름."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read(6000)
    except OSError:
        text = ""
    fm = parse_frontmatter(text)
    title = fm.get("title", "")
    if not title:
        m = re.search(r"^#\s+(.+)$", text, re.M)
        title = m.group(1).strip() if m else os.path.splitext(os.path.basename(rel))[0]
    return title.replace("|", "/"), fm.get("status", "").replace("|", "/"), fm.get("updated", "")[:10]


def list_md(root, base):
    """root 아래 .md 상대경로(base 기준) 목록. 숨김 폴더, node_modules 는 건너뛴다."""
    found = []
    for dp, dns, fns in os.walk(root):
        dns[:] = sorted(d for d in dns if not d.startswith(".") and d != "node_modules")
        for fn in sorted(fns):
            if fn.lower().endswith(".md") and not fn.startswith("."):
                found.append(os.path.relpath(os.path.join(dp, fn), base))
    return found


BACKGROUND_RULES = """[배경 자료: {p}]
이번 자리에 사용자가 연결한 배경 자료다. 오늘 날짜: {today}.
{what}
쓰는 규칙:
1. 목차뿐이다. 답에 쓰려면 해당 문서를 Read로 열어 읽고 답한다. 목차만 보고 아는 척하지 않는다.
2. 답에 근거 파일 경로를 적는다.
3. 자료에 없으면 "배경 자료에 기록이 없다"고 말한다. 지어내지 않는다.
4. 문서의 "(추정)", "확인 필요" 표시는 그대로 전한다.
5. 상태가 진행중류이거나 날짜가 {stale}일 넘게 지난 문서는 "현재와 다를 수 있다"고 알린다.
6. 자료는 과거 기록이다. 지금 자리에서 나온 말이 더 새것이다. 둘이 다르면 지금 말을 따르고 자료와 다르다고 짚는다.
7. .env 파일은 읽지 않는다.
"""
CUT_NOTE = "(목차가 잘림, 나머지는 Glob으로 찾는다)"


def _head(p, what):
    return BACKGROUND_RULES.format(p=p, today=datetime.date.today().isoformat(), what=what, stale=STALE_DAYS)


def build_background_map(path, limit=MAP_LIMIT):
    """배경 자료 목차 글을 만든다. 반환: (글, 문서 수, 잘림 여부). 네트워크·쓰기 없음.
    폴더: .md 문서를 하위 폴더 이름으로 묶어 `제목 | 경로 | 상태 | 날짜`(있을 때만) 한 줄씩. 넘치면 상태·날짜를 빼고, 그래도 넘치면 자른다.
    파일 하나: limit 이하면 본문을 넣고, 넘치면 경로만 넣는다."""
    p = os.path.abspath(os.path.expanduser(path))
    if os.path.isfile(p):
        try:
            body = open(p, encoding="utf-8", errors="replace").read()
        except OSError as e:
            raise RuntimeError(f"읽지 못함: {e}")
        pre = _head(p, "파일 하나다.")
        if len(pre) + len(body) + 40 <= limit:
            return pre + "\n=== 본문 ===\n" + body.rstrip("\n") + "\n=== 본문 끝 ===\n", 1, False
        return pre + f"\n파일이 길어({len(body):,}자) 본문은 넣지 않았다. 필요한 부분을 Read로 열어 읽는다: {p}\n", 1, True
    rels = list_md(p, p)
    groups = {}
    for r in rels:
        parts = r.split(os.sep)
        g = os.sep.join(parts[:-1]) or "(맨 위)"
        groups.setdefault(g, []).append((r,) + page_info(os.path.join(p, r), r))
    order = sorted(groups, key=lambda g: (g != "(맨 위)", g))
    pre_full = _head(p, f"폴더다. 아래는 .md 문서 {len(rels)}개의 목차다(하위 폴더별). 형식: 제목 | 경로 | 상태 | 날짜(있을 때만)")
    pre_short = _head(p, f"폴더다. 아래는 .md 문서 {len(rels)}개의 목차다(하위 폴더별). 형식: 제목 | 경로")

    def render(full):
        body = []
        for g in order:
            body.append(f"\n## {g}")
            for r, t, st, up in groups[g]:
                extra = [x for x in (st, up) if x] if full else []
                body.append(f"- {t} | {r}" + "".join(f" | {x}" for x in extra))
        return body
    for full, pre in ((True, pre_full), (False, pre_short)):
        body = render(full)
        txt = pre + "\n".join(body) + "\n"
        if len(txt) <= limit:
            return txt, len(rels), False
    room = limit - len(pre_short) - len(CUT_NOTE) - 2
    keep, used = [], 0
    for ln in body:
        if used + len(ln) + 1 > room:
            break
        keep.append(ln)
        used += len(ln) + 1
    return pre_short + "\n".join(keep) + "\n" + CUT_NOTE + "\n", len(rels), True


def run_background_map(args):
    """record-kit background-map 경로: 목차 글을 출력한다(inject-context.sh가 쓴다)."""
    p = os.path.abspath(os.path.expanduser(args.path))
    if not os.path.exists(p):
        print(f"배경 자료가 없습니다: {p}", file=sys.stderr)
        return 1
    txt, _, _ = build_background_map(p)
    sys.stdout.write(txt)
    return 0


def run_background_check(args):
    """record-kit background-check 경로: 회의 시작 전에 받은 경로가 쓸 만한지 알려 준다. 0 = 연결 가능, 1 = 연결 불가."""
    p = os.path.abspath(os.path.expanduser(args.path))
    if not os.path.exists(p):
        print(f"❌ 없음: {p}")
        return 1
    try:
        txt, n, cut = build_background_map(p)
    except Exception as e:
        print(f"❌ 읽지 못함: {p} ({e})")
        return 1
    if os.path.isfile(p):
        size = os.path.getsize(p)
        how = "목차 대신 경로만 넣음(본문이 8,000자를 넘음), 어시스턴트가 필요할 때 열어 읽음" if cut else "본문을 그대로 넣음"
        print(f"✅ 파일 하나: {p} ({size:,}바이트), {how}")
        return 0
    if n == 0:
        print(f"❌ 폴더에 .md 문서가 없음: {p}")
        return 1
    print(f"✅ 폴더: {p}, .md 문서 {n}개, 목차 {len(txt):,}자" + (", 목차가 8,000자를 넘어 뒤쪽이 잘림(어시스턴트가 Glob으로 찾음)" if cut else ""))
    return 0
