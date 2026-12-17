"""모든 파일 위치를 한 곳에 둔다. 다른 파일은 경로 글자를 직접 쓰지 않고 여기 이름만 쓴다.
훅(bash)은 같은 위치를 src/agents/assistant/hooks/_common.sh 에 따로 적는다. 여기를 바꾸면 거기도 맞춘다."""
import os

APP_DIR = os.path.dirname(os.path.abspath(os.path.realpath(__file__)))   # src/app
ROOT = os.path.dirname(os.path.dirname(APP_DIR))                          # 리포 루트
SRC = os.path.join(ROOT, "src")
MAIN_PY = os.path.join(APP_DIR, "main.py")

# 설치가 받거나 만든 것(git 제외)
INSTALLED = os.path.join(ROOT, "installed")
LAUNCHER = os.path.join(INSTALLED, "record-kit")          # 실행기: venv 파이썬으로 main.py를 실행
VENV = os.path.join(INSTALLED, "venv")
RECORDER = os.path.join(INSTALLED, "recorder")            # 녹음기 실행 파일(build-recorder가 만든다)
RECORDER_HASH = os.path.join(INSTALLED, "recorder.src-hash")   # 그 녹음기를 만든 소스의 해시
DEFAULT_MODEL = os.path.join(INSTALLED, "ggml-large-v3-turbo-q5_0.bin")

# 프로그램
RECORDER_SRC = os.path.join(SRC, "recorder", "recorder.swift")
RECORDER_PLIST = os.path.join(SRC, "recorder", "Info.plist")
RECORDER_ID = "local.record-kit.recorder"
ASSISTANT_DIR = os.path.join(SRC, "agents", "assistant")
AGENT_SCRIPT = os.path.join(ASSISTANT_DIR, "start-agent.sh")
ASSISTANT_PROMPT = os.path.join(ASSISTANT_DIR, "PROMPT.md")
ASSISTANT_SETTINGS = os.path.join(ASSISTANT_DIR, "settings.template.json")
ORGANIZER_DIR = os.path.join(SRC, "agents", "organizer")    # 정리 세션(회의 뒤 draft·final을 쓰는 대화형 클로드)
ORGANIZER_SCRIPT = os.path.join(ORGANIZER_DIR, "start-organizer.sh")
ORGANIZER_SETTINGS = os.path.join(ORGANIZER_DIR, "settings.template.json")
HOOKS_DIR = os.path.join(ASSISTANT_DIR, "hooks")
NOTETAKER_DIR = os.path.join(SRC, "agents", "notetaker")
NOTETAKER_PROMPT = os.path.join(NOTETAKER_DIR, "PROMPT.md")
NOTETAKER_SETTINGS = os.path.join(NOTETAKER_DIR, "settings.template.json")
TEMPLATES_DIR = os.path.join(NOTETAKER_DIR, "templates")  # 종류별 정리 양식(회의.md, 강의.md ...)

# 쓰는 사람의 것
DATA = os.path.abspath(os.environ.get("RK_DATA") or os.path.join(ROOT, "data"))   # 시험 때는 RK_DATA로 임시 폴더
CONFIG = os.path.join(DATA, "config")
CONTEXT_DIR = os.path.join(DATA, "context")               # 맥락 사전(사람·조직·용어). 자동 교정·회의 용어를 여기서 바로 뽑는다
APPROVALS = os.path.join(CONFIG, "approvals.yaml")       # 승인 설정: 단계마다 ask(물어요) / auto(알아서 해요). 없으면 전부 ask
USER_FILE = os.path.join(CONFIG, "user.yaml")            # 사용자 설정: name(세션이 사용자를 부를 이름). 없으면 「사용자」
RECORDS = os.path.abspath(os.environ.get("RK_RECORDS") or os.path.join(DATA, "records"))   # 기록 폴더들
CURRENT = os.path.join(RECORDS, ".current")               # 진행 중인 기록 폴더 경로 한 줄
PIDFILE = os.path.join(RECORDS, ".pid")                   # 돌고 있는 record의 PID
INDEX = os.path.join(RECORDS, "INDEX.md")                 # 기록 목록(폴더 머리 정보에서 다시 만든다)

# ── 기록 폴더 안 (폴더 기준 상대 경로) ──
SUMMARY = "summary.md"                                    # 회의록(맨 위 정보 칸)
TRANSCRIPT = "transcript.md"                              # 대화 기록 완성본
OUTPUTS = "outputs"                                       # 어시스턴트가 사용자 요청으로 만든 결과물
INTERNAL = ".internal"
_P, _S, _L = ".internal/pending", ".internal/state", ".internal/logs"
ANSWERS = f"{_P}/from-checks.md"        # 확인 필요 칸의 답 한 줄씩: Q2 맞음 / Q1 무시 / Q3 직접 쓴 말. 노트테이커가 읽는다
QUEUE = f"{_P}/from-assistant.md"       # 어시스턴트가 올린 반영할 것(Stop 훅 queue-from-reply.sh가 적음)
AUDIO_DIR = ".internal/audio"           # take-NN/ 녹음 원본
LIVE = ".internal/stt/live.md"          # 실시간 인식 줄
CORRECTED_DIR = ".internal/stt/corrected"   # 구간 다시 인식본
VERSIONS_DIR = ".internal/versions"     # 보정 전 백업
LOG_RECORDER = f"{_L}/recorder.log"
LOG_RECORD = f"{_L}/record.log"
LOG_STT_LIVE = f"{_L}/stt-live.log"
LOG_STT_REPASS = f"{_L}/stt-repass.log"
LOG_STT_CORRECT = f"{_L}/stt-correct.log"
LOG_LATENCY = f"{_L}/stt-latency.tsv"   # 개발용 지연 측정(쓰기만 함)
LOG_CORRECT = f"{_L}/correct.log"
LOG_NOTETAKER = f"{_L}/notetaker.log"
KIND = f"{_S}/kind"                     # 정리 종류(templates/ 파일 이름). 없으면 회의
BACKGROUND_FILE = f"{_S}/background"    # 배경 자료 경로 한 줄(없으면 자료 없음)
TITLE_LOCK = f"{_S}/title-lock"         # 고정한 제목(노트테이커가 바꾸지 않는다)
PANES = f"{_S}/window/panes.json"       # 고스티 창·칸 id(창 닫기에 씀)
OWNER = f"{_S}/window/owner"            # 대화 기록 칸의 PID(노트테이커는 이 칸이 사라지면 마지막 정리 뒤 끝낸다)
FOCUS = f"{_S}/window/focus"            # 확인 필요 칸에서 누른 줄의 시각(대화 기록 칸이 그 줄로 간다)
REFLECT = f"{_S}/window/reflect"        # 반영 버튼을 누르면 생김: 노트테이커가 보고 지우며 곧바로 정리
CLOSED = f"{_S}/closed"                 # 회의 창(대화 기록 칸)이 닫힌 시각. 회의가 끝났다는 유일한 표시(리포 세션이 기다린다)
ASSISTANT_SESSIONS = f"{_S}/assistant/sessions"   # 어시스턴트 대화 파일 목록(시각, 시작 방식, 세션 id, jsonl 경로). 시작 훅이 적는다
ORG_DIR = f"{_S}/organizer"             # 정리 세션 상태
ORG_INPUT = f"{ORG_DIR}/input.md"       # 정리 세션 입력 묶음(코드가 만든다)
ORG_SESSION = f"{ORG_DIR}/session"      # 정리 세션의 클로드 세션 id(닫혀도 --resume으로 이어 연다)
ORG_CHANGES = f"{ORG_DIR}/context-changes.yaml"   # 정리 세션이 낸 맥락 사전 변경 목록
ORG_DONE = f"{ORG_DIR}/done"            # 정리 끝(정리 세션이 organize done으로 남김). 리포 세션이 기다린다
ORG_EXITED = f"{ORG_DIR}/exited"        # 정리 세션 클로드가 꺼진 시각(끝나지 않고 꺼졌는지 가리는 데 씀)
ORG_PID = f"{ORG_DIR}/pid"              # 정리 세션 실행 스크립트의 PID(탭을 그냥 닫아 exited가 안 남아도 꺼진 걸 안다)
DRAFT = "draft.md"                                        # 원본 정리본(정본). 정리 세션이 쓴다
FINAL = "final.md"                                        # 공유용 회의록. 정리 세션이 draft 다음에 쓴다
PUBLICATION = "publication"                               # 게시용 html(draft.html, final.html)
STATE = f"{_S}/record/state.json"       # 녹음 상태: recording / paused / stopped / correcting / corrected
REC_ARGS = f"{_S}/record/args.json"     # 처음 녹음에 쓴 옵션(이어 녹음 때 같은 옵션으로 띄운다)
REC_STATUS = f"{_S}/record/status.json" # 녹음기 상태(0.1초마다): 대화 기록 칸이 상태, 소리 막대, 경고를 그린다
SOURCE_CTL = f"{_S}/record/source"      # 녹음 중 소리(mic, system, both)와 마이크 장치 UID 두 줄
EVENTS = f"{_S}/record/events"          # 알림 줄(시각\t종류\t글): 소리 빠짐 등
INPUT_POS = f"{_S}/record/input-pos"    # 시험용 소리 파일을 어디까지 흘렸나(초)
SUM_STATUS = f"{_S}/notetaker/status.json"
NOTE_PROGRESS = f"{_S}/notetaker/progress.json"   # 노트테이커가 어디까지 읽었나(줄 수)
NOTE_PREV = f"{_S}/notetaker/prev.md"   # 직전 정리(바뀐 줄 표시용)
CORRECT_STATUS = f"{_S}/correct/status.json"      # 보정 진행(pid, pct, eta)
FINAL_STATE = f"{_S}/correct/result"    # 보정 결과: running / done / skipped / failed

LAYOUT_DIRS = [OUTPUTS, _P, AUDIO_DIR, CORRECTED_DIR, VERSIONS_DIR, _L,
               f"{_S}/window", f"{_S}/record", f"{_S}/notetaker", f"{_S}/correct", f"{_S}/assistant", ORG_DIR]


def ensure_layout(folder):
    """기록 폴더 안 하위 폴더를 만든다(이미 있으면 그대로). 기록 폴더를 쓰기 전에 부른다."""
    for d in LAYOUT_DIRS:
        os.makedirs(os.path.join(folder, d), exist_ok=True)
    return folder
