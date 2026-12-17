"""설치 점검(check)."""
import argparse, shutil, collections, datetime, io, json, os, re, shlex, signal, socket, subprocess
import sys, threading, queue, time, uuid, wave, urllib.request, math, unicodedata
import numpy as np

from common import MODEL_SIZE
from paths import DEFAULT_MODEL, LAUNCHER, RECORDER
from record import recorder_stale

def run_check(args):
    bad = 0
    def line(ok, msg, hint=""):
        nonlocal bad
        if not ok:
            bad += 1
        print(("✅ " if ok else "❌ ") + msg + (f"  → {hint}" if (hint and not ok) else ""))
    for c in ("whisper-server", "whisper-cli", "ffmpeg", "claude"):
        path = shutil.which(c)
        line(bool(path), f"{c}: {path or 'PATH에 없음'}", "이 리포에서 클로드 코드를 열고 '설치해줘'")
    why = recorder_stale()
    line(why is None, f"녹음기(마이크, 컴퓨터 소리): {RECORDER}" if why is None else f"녹음기: {why}", f"{LAUNCHER} build-recorder 로 만드세요(swiftc 필요: xcode-select --install)")
    line(True, f"numpy {np.__version__}: {sys.executable}")
    try:
        import yaml
        line(True, f"PyYAML {yaml.__version__}(맥락 사전)")
    except ImportError:
        line(False, "PyYAML 없음(맥락 사전을 못 읽음)", "이 리포에서 클로드 코드를 열고 '설치해줘'")
    mp = DEFAULT_MODEL
    sz = os.path.getsize(mp) if os.path.isfile(mp) else -1
    line(sz == MODEL_SIZE, f"모델 파일 {mp} ({sz:,}바이트)" if sz >= 0 else f"모델 파일 없음: {mp}",
         f"{MODEL_SIZE:,}바이트여야 합니다. 다시 내려받으세요" if sz >= 0 else "installed/ 폴더에 넣으세요(설치해줘)")
    app = os.path.isdir("/Applications/Ghostty.app")
    line(app, "Ghostty.app" if app else "Ghostty.app 없음", "없으면 `record-kit start --terminal manual`로 칸을 손으로 엽니다")
    if app:
        r = subprocess.run(["timeout", "20", "osascript", "-e", 'tell application "Ghostty" to count windows'], capture_output=True, text=True)
        line(r.returncode == 0, f"Ghostty 제어(osascript): 창 {r.stdout.strip()}개 확인" if r.returncode == 0 else "Ghostty 제어 실패",
             "맥이 '제어 허용' 창을 띄우면 허용을 누르고 다시 점검하세요(처음 한 번). 시스템 설정 > 개인정보 보호 및 보안 > 자동화에서도 켤 수 있습니다")
    try:
        from context import meeting_note
        print("ℹ️  " + meeting_note())
    except ImportError as e:
        print(f"ℹ️  맥락 사전을 읽지 못했습니다({e}). '설치해줘'로 PyYAML을 설치하세요")
    print("ℹ️  마이크는 열지 않았습니다. 첫 녹음 때 맥이 마이크 허용을 물으면 허용하세요.")
    print("모두 통과" if not bad else f"실패 {bad}건")
    return 1 if bad else 0
