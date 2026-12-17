"""어시스턴트·노트테이커에 넘길 클로드 설정(JSON) 만들기.
설정은 파일로 남기지 않는다. 견본(settings.template.json)의 자리 표시를 이 리포 위치로 채운 JSON 글을
claude --settings '<JSON>' 으로 바로 넘긴다(리포를 옮겨도 다시 만들 것이 없다)."""
import json, os, sys

from paths import APPROVALS, USER_FILE, ASSISTANT_DIR, ASSISTANT_SETTINGS, HOOKS_DIR, NOTETAKER_DIR, NOTETAKER_SETTINGS, ORGANIZER_DIR, ORGANIZER_SETTINGS, RECORDS


def claude_md_excludes(start):
    """전역 CLAUDE.md, 규칙, start 위 폴더들(이 리포 루트 포함)의 CLAUDE.md, AGENTS.md 를 클로드에 읽히지 않게 빼는 목록.
    리포 루트의 AGENTS.md는 이 리포를 고치는 세션용 안내서라 회의 중 클로드에게는 섞이면 안 된다."""
    home = os.path.expanduser("~")
    out = [os.path.join(home, ".claude", "CLAUDE.md"), os.path.join(home, ".claude", "rules", "**")]
    d = os.path.abspath(start)
    while d and d != "/":
        for fn in ("CLAUDE.md", "AGENTS.md"):
            fp = os.path.join(d, fn)
            if os.path.isfile(fp) and fp not in out:
                out.append(fp)
        d = os.path.dirname(d)
    return out


def fill_template(tpl, start):
    """견본의 __HOOKS__, __RECORDS__, "__EXCLUDES__" 를 채워 설정(dict)을 돌려준다. 깨진 JSON이면 여기서 멈춘다."""
    text = open(tpl, encoding="utf-8").read()
    text = text.replace("__HOOKS__", HOOKS_DIR).replace("__RECORDS__", RECORDS)
    text = text.replace('"__EXCLUDES__"', json.dumps(claude_md_excludes(start), ensure_ascii=False))
    return json.loads(text)


def agent_settings(which, background=None):
    """which = assistant | notetaker. background(배경 자료 경로)를 주면 어시스턴트가 그 자료를 읽을 수 있게 허용을 더한다."""
    if which == "notetaker":
        return fill_template(NOTETAKER_SETTINGS, NOTETAKER_DIR)
    if which == "organizer":
        cfg = fill_template(ORGANIZER_SETTINGS, ORGANIZER_DIR)
    else:
        cfg = fill_template(ASSISTANT_SETTINGS, ASSISTANT_DIR)
    if background:
        c = os.path.abspath(os.path.expanduser(background))
        rule = "/" + c + ("/**" if os.path.isdir(c) else "")   # 권한 규칙에서 절대 경로는 `//`로 시작한다
        cfg.setdefault("permissions", {}).setdefault("allow", []).append(f"Read({rule})")
    return cfg


def run_settings(args):
    """record-kit settings assistant|notetaker|organizer [--background 경로]: 설정 JSON 한 줄을 출력한다(start-agent.sh가 쓴다)."""
    ctx = args.background if args.background is not None else os.environ.get("RK_BACKGROUND")
    sys.stdout.write(json.dumps(agent_settings(args.which, ctx or None), ensure_ascii=False) + "\n")
    return 0


APPROVAL_STEPS = {                      # 승인 설정 키 → 사용자에게 묻는 말(ask일 때)
    "close_meeting": "회의를 끝내고 창을 닫을까요?",
    "correct": "보정이 안 됐어요. 보정할까요?",
    "organize": "회의록을 정리할까요?",
    "finalize": "draft를 다 썼어요. final로 넘어갈까요?",
    "finish": "정리를 끝낼까요?",
}


def load_approvals():
    """data/config/approvals.yaml을 읽어 {키: 'ask' | 'auto'}. 파일·키가 없거나 값이 이상하면 ask(물어요)."""
    out = {k: "ask" for k in APPROVAL_STEPS}
    try:
        import yaml
        d = yaml.safe_load(open(APPROVALS, encoding="utf-8")) or {}
    except Exception:
        d = {}
    for k in out:
        if isinstance(d, dict) and d.get(k) in ("ask", "auto"):
            out[k] = d[k]
    return out


def user_name():
    """data/config/user.yaml의 name(세션이 사용자를 부를 이름). 파일·값이 없으면 '사용자'."""
    try:
        import yaml
        d = yaml.safe_load(open(USER_FILE, encoding="utf-8")) or {}
    except Exception:
        d = {}
    name = d.get("name") if isinstance(d, dict) else None
    return str(name).strip() if name and str(name).strip() else "사용자"


def run_approvals(args):
    """record-kit approvals: 단계별 승인 설정(ask 물어요 / auto 알아서 해요)을 출력한다. 세션들이 게이트마다 본다."""
    for k, v in load_approvals().items():
        print(f"{k}\t{v}\t{APPROVAL_STEPS[k]}")
    return 0
