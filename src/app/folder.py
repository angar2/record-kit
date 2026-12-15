"""기록 폴더 만들기·찾기와 폴더 상태 읽기."""
import argparse, shutil, collections, datetime, io, json, os, re, shlex, signal, socket, subprocess
import sys, threading, queue, time, uuid, wave, urllib.request, math, unicodedata

from common import DEFAULT_KIND, read_json, read_lines
from paths import RECORDS, ensure_layout, CURRENT, KIND, PIDFILE, STATE, TEMPLATES_DIR, TITLE_LOCK

def new_meeting_folder(name):
    os.makedirs(RECORDS, exist_ok=True)
    name = name or "meeting"
    day = datetime.date.today().isoformat()
    folder = os.path.join(RECORDS, f"{day}-{name}")
    k = 2
    while os.path.exists(folder):
        folder = os.path.join(RECORDS, f"{day}-{name}-{k}")
        k += 1
    os.makedirs(folder)
    return ensure_layout(folder)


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
