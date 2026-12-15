"""여러 파일이 같이 쓰는 작은 도구와 상수."""
import argparse, shutil, collections, datetime, io, json, os, re, shlex, signal, socket, subprocess
import sys, threading, queue, time, uuid, wave, urllib.request, math, unicodedata

from paths import EVENTS

SOURCES = ("mic", "system", "both")                  # 소리 입력: 마이크, 컴퓨터 소리, 마이크+컴퓨터
SOURCE_NAME = {"mic": "마이크", "system": "컴퓨터 소리", "both": "마이크+컴퓨터 소리", "none": "소리 없음(마이크 음소거, 컴퓨터 소리 끔)"}
SOURCES_ALL = SOURCES + ("none",)                    # 회의 창에서 둘 다 끈 상태까지: 녹음은 무음으로 이어진다
SYSTEM_KINDS = ("강의", "발표")                       # 소리를 말하지 않으면 컴퓨터 소리로 받는 정리 종류(온라인 강의·영상)
MODEL_SIZE = 574041195

SR = 16000


def now():
    return time.time()


def hms(t):
    return time.strftime("%H:%M:%S", time.localtime(t))
DEFAULT_KIND = "회의"


def write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, path)


def add_event(folder, kind, msg, t=None):
    with open(os.path.join(folder, EVENTS), "a", encoding="utf-8") as f:
        f.write(f"{hms(t or now())}\t{kind}\t{msg}\n")


def read_lines(path):
    try:
        return open(path, encoding="utf-8").read().splitlines()
    except OSError:
        return []
GAP_RE = re.compile(r"^\[(\d\d:\d\d:\d\d)\] ([⏸■]) ~(\d\d:\d\d:\d\d)$")   # 녹음이 끊긴 구간 줄


def read_json(path):
    try:
        return json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return None


def pid_alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError):
        return False
