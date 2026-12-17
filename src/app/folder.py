"""기록 폴더 만들기·찾기와 폴더 상태 읽기."""
import argparse, shutil, collections, datetime, io, json, os, re, shlex, signal, socket, subprocess
import sys, threading, queue, time, uuid, wave, urllib.request, math, unicodedata

from common import DEFAULT_KIND, read_json, read_lines
from paths import RECORDS, ensure_layout, CLOSED, CURRENT, INDEX, KIND, PIDFILE, STATE, SUMMARY, TEMPLATES_DIR, TITLE_LOCK

def new_meeting_folder(title=None, kind=None):
    """기록 폴더 <날짜>_<시작 시각 HHMM>을 만든다(같은 분에 또 만들면 -2, -3). 폴더 이름은 바뀌지 않는다.
    title을 주면 회의록 제목으로 고정한다(노트테이커가 바꾸지 않음). kind = 정리 종류. INDEX.md에 줄이 생긴다."""
    os.makedirs(RECORDS, exist_ok=True)
    base = os.path.join(RECORDS, datetime.datetime.now().strftime("%Y-%m-%d_%H%M"))
    folder, k = base, 2
    while os.path.exists(folder):
        folder = f"{base}-{k}"
        k += 1
    os.makedirs(folder)
    folder = ensure_layout(folder)
    if title:
        with open(os.path.join(folder, TITLE_LOCK), "w", encoding="utf-8") as f:
            f.write(title.strip() + "\n")
    if kind:
        with open(os.path.join(folder, KIND), "w", encoding="utf-8") as f:
            f.write(kind + "\n")
    write_index()
    return folder


def mark_closed(folder):
    """회의 창이 닫혔다는 표시를 남긴다(이미 있으면 그대로). 어느 길로 닫든(창 닫기 버튼, ⌘W, stop --close) 한 번."""
    p = os.path.join(folder, CLOSED)
    if not os.path.isfile(p):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(datetime.datetime.now().isoformat(timespec="seconds") + "\n")


def head_info(path):
    """회의록 맨 위 정보 칸(--- 사이 `키: 값` 줄)을 dict로. 없으면 빈 dict."""
    try:
        lines = open(path, encoding="utf-8").read(4000).split("\n")
    except OSError:
        return {}
    out = {}
    if lines and lines[0].strip() == "---":
        for ln in lines[1:]:
            if ln.strip() == "---":
                break
            k, sep, v = ln.partition(":")
            if sep:
                out[k.strip()] = v.strip()
    return out


def first_heading(path):
    """파일 첫 `# ` 제목(머리 정보가 없는 옛 회의록용). 없으면 빈 글."""
    try:
        m = re.search(r"^#\s+(.+)$", open(path, encoding="utf-8").read(4000), re.M)
    except OSError:
        return ""
    return m.group(1).strip() if m else ""


def final_topic(path):
    """final.md 개요 표의 '주제' 칸(기록 목록의 한 줄 요약). 없으면 빈 글."""
    try:
        m = re.search(r"^\|\s*\**주제\**\s*\|\s*(.+?)\s*\|\s*$", open(path, encoding="utf-8").read(8000), re.M)
    except OSError:
        return ""
    return m.group(1).strip() if m else ""


def record_info(d):
    """기록 폴더 정보: 날짜·종류는 summary.md 머리 정보, 제목은 final.md 첫 제목(정리 세션이 다듬은 것) → summary.md 머리 제목
    → 고정 제목 → summary.md 첫 제목 순, 한 줄 요약은 final.md 개요 표의 주제 칸."""
    fin = os.path.join(d, "final.md")
    info = head_info(os.path.join(d, SUMMARY))
    t = re.sub(r"\s*\(\d{4}-\d\d-\d\d\)\s*$", "", first_heading(fin))
    if not t:
        t = info.get("제목") if info.get("제목") not in (None, "", "-") else ""
        t = t or title_lock(d) or first_heading(os.path.join(d, SUMMARY))
    info["제목"] = t
    info["요약"] = final_topic(fin)
    return info


def write_index():
    """data/records/INDEX.md를 기록 폴더들의 머리 정보에서 다시 만든다(최신이 위). 한 줄 = 기록 하나.
    제목·종류·요약은 final.md → summary.md 머리 정보 순으로 찾고, 없으면 고정 제목·종류 파일을 쓴다."""
    rows = []
    try:
        names = sorted((n for n in os.listdir(RECORDS) if not n.startswith(".") and os.path.isdir(os.path.join(RECORDS, n))), reverse=True)
    except OSError:
        return
    for n in names:
        d = os.path.join(RECORDS, n)
        fin = os.path.isfile(os.path.join(d, "final.md"))
        info = record_info(d)
        title = info.get("제목") or "(제목 정하는 중)"
        m = re.match(r"(\d{4}-\d\d-\d\d)", n)
        cells = [info.get("날짜") or (m.group(1) if m else "-"), title, info.get("종류") or folder_kind(d),
                 "정리 끝" if fin else "정리 전", f"[{n}]({n}/)", info.get("요약") or "-"]
        rows.append("| " + " | ".join(c.replace("|", "/").replace("\n", " ") for c in cells) + " |")
    body = ["# 기록 목록", "",
            "> 프로그램이 각 기록 폴더의 머리 정보에서 다시 만든다. 손으로 고치지 않는다. 정리 끝 = final.md 있음(공유용 회의록).", "",
            "| 날짜 | 제목 | 종류 | 상태 | 폴더 | 한 줄 요약 |", "|---|---|---|---|---|---|", *rows, ""]
    tmp = INDEX + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(body))
    os.replace(tmp, INDEX)


def current_folder():
    try:
        d = open(CURRENT, encoding="utf-8").read().strip()
    except OSError:
        return None
    return ensure_layout(d) if d and os.path.isdir(d) else None


def kinds():
    """templates/ 의 종류 이름들(회의가 맨 앞)."""
    try:
        ks = sorted(unicodedata.normalize("NFC", f[:-3]) for f in os.listdir(TEMPLATES_DIR) if f.endswith(".md"))   # zip을 푼 맥에서 이름이 NFD로 올 수 있다
    except OSError:
        ks = []
    return sorted(ks, key=lambda k: k != DEFAULT_KIND)


def folder_kind(folder):
    """회의 폴더의 종류(.kind). 없거나 템플릿이 없으면 회의."""
    try:
        k = unicodedata.normalize("NFC", open(os.path.join(folder, KIND), encoding="utf-8").read().strip())
    except OSError:
        k = ""
    return k if k in kinds() else DEFAULT_KIND


def recorder_alive():
    try:
        pid = int(open(PIDFILE).read().strip())
        os.kill(pid, 0)
        return True
    except (OSError, ValueError):
        return False


def read_state(folder):
    return read_json(os.path.join(folder, STATE)) or {}


def title_lock(folder):
    return "\n".join(read_lines(os.path.join(folder, TITLE_LOCK))).strip()


def recorder_pid():
    """돌고 있는 record-kit record의 PID(아니면 None)."""
    try:
        pid = int(open(PIDFILE).read().strip())
        cmd = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True).stdout
    except (OSError, ValueError):
        return None
    return pid if ("main.py" in cmd and "record" in cmd) else None
