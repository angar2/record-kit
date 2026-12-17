"""record-kit 명령 입구. 하위 명령을 각 파일의 run_* 함수로 보낸다. 보통은 installed/record-kit 실행기로 부른다.

  record-kit start [이름] [--kind 종류] [--background 폴더|파일] [--source mic|system|both]   회의 창 칸 넷 열기
  record-kit background-check 경로     배경 자료가 쓸 만한지 확인
  record-kit background-map 경로       배경 자료 목차 출력(어시스턴트 시작 훅이 씀)
  record-kit record [--dir 기록폴더] [--input 소리파일] ...   녹음과 실시간 음성 인식(보통 대화 기록 칸이 띄움)
  record-kit summarize [--dir 기록폴더]                       노트테이커(보통 대화 기록 칸이 띄움)
  record-kit correct [--dir 기록폴더]                         보정: 녹음 전부를 다시 인식해 대화 기록을 바꾼다
  record-kit pane ask|notes|log [--dir 기록폴더]              회의 창 칸 하나
  record-kit title "제목"      지금 기록의 제목 고정
  record-kit index             기록 목록 data/records/INDEX.md 다시 만들기
  record-kit context find|pick|apply|lint   맥락 사전(data/context/) 찾기·고르기·반영·점검
  record-kit stop [--close] [--detach]   녹음기를 끈다(--close: 회의 창도 닫는다, --detach: 떨어져 돌고 바로 돌아옴)
  record-kit check             설치 점검
  record-kit build-recorder    녹음기(src/recorder/recorder.swift)를 만들고 서명한다. 설치 때와 녹음기 코드를 고친 뒤에만
  record-kit settings assistant|notetaker|organizer   클로드에 넘길 설정 JSON 출력
  record-kit approvals         단계별 승인 설정(ask 물어요 / auto 알아서 해요)
  record-kit organize input|start|done|status [--dir 기록폴더]   회의 뒤 정리 세션
  record-kit wait closed|correct|organizer [--dir 기록폴더]   회의 끝·보정 끝·정리 끝까지 기다림

음성 인식은 맥에서 직접 도는 whisper.cpp(whisper-server)로 한다. 소리는 녹음기(recorder: 마이크, 컴퓨터 소리, 마이크+컴퓨터)로 받아
에너지 기반 무음 감지로 문장 단위로 자른 뒤 보낸다. 대화 기록 칸의 ❖를 누르면 저장한 녹음 전체를
다시 인식해(보정) transcript.md를 바꾸고, 노트테이커가 그 기록으로 다시 정리한다.
"""
import argparse, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(os.path.realpath(__file__))))   # src/app
from audio import DEFAULT_REPASS_MIN
from check import run_check
from common import SOURCES, SOURCES_ALL
from background import run_background_check, run_background_map
from correct import run_correct
from folder import current_folder, write_index
from notetaker import run_summarize
from paths import INDEX, TITLE_LOCK, ensure_layout
from record import run_build_recorder, run_record
from settings import run_approvals, run_settings
from screen import run_pane
from window import run_start, run_stop

def run_title(args):
    folder = current_folder()
    if not folder:
        print("지금 회의 폴더가 없습니다.", file=sys.stderr)
        return 1
    with open(os.path.join(folder, TITLE_LOCK), "w", encoding="utf-8") as f:
        f.write(args.title.strip() + "\n")
    write_index()
    print(f"제목을 고정했습니다: {args.title.strip()}")
    return 0


def run_context(args):
    from context import run_context as run          # PyYAML이 없어도 다른 명령은 돌게 여기서 부른다
    return run(args)


def run_organize(args):
    from organizer import run_organize as run
    return run(args)


def run_wait(args):
    from organizer import run_wait as run
    return run(args)


def run_index(args):
    write_index()
    print(f"기록 목록을 다시 만들었습니다: {INDEX}")
    return 0


def main():
    ap = argparse.ArgumentParser(prog="record-kit")
    sub = ap.add_subparsers(dest="cmd", required=True)
    st = sub.add_parser("start", help="회의 폴더를 만들고 새 창을 칸 넷(동료, 확인 필요, 내용 정리, 대화 기록)으로 연다")
    st.add_argument("name", nargs="?", help="회의록 제목(주면 고정). 폴더 이름은 늘 날짜_시작시각")
    st.add_argument("--background", help="배경 자료(폴더나 파일 하나). 주지 않으면 자료 없이")
    st.add_argument("--kind", help="정리 종류: templates/ 파일 이름(회의, 브리핑, 대화, 강의, 발표). 기본 회의")
    st.add_argument("--terminal", choices=["ghostty", "manual"], help="기본: Ghostty.app이 있으면 ghostty, 없으면 manual")
    st.add_argument("--source", choices=SOURCES, help="소리 입력: mic 마이크, system 컴퓨터 소리, both 마이크+컴퓨터(이어폰 권장). 기본: 강의·발표는 system, 그 밖은 mic")
    st.add_argument("--input", help="시험용: 마이크 대신 소리 파일(record에 넘김)")
    st.add_argument("--lavfi", help="시험용: record에 넘김")
    st.add_argument("--repass-min", type=float, default=None, help="record에 넘김")
    st.add_argument("--interval", type=float, default=None, help="정리 간격(초), summarize에 넘김")
    s = sub.add_parser("record", help="녹음, 전사를 앞에서 돈다")
    s.add_argument("--dir", help="회의 폴더(start가 만든 것). 없으면 새로 만든다")
    s.add_argument("--name", help="--dir 이 없을 때 새 폴더의 회의록 제목(폴더 이름은 날짜_시작시각)")
    s.add_argument("--source", choices=SOURCES_ALL, default="mic", help="소리 입력: mic 마이크, system 컴퓨터 소리, both 마이크+컴퓨터")
    s.add_argument("--input", help="마이크 대신 소리 파일을 실제 재생 속도로 흘린다")
    s.add_argument("--lavfi", help="시험용: 마이크 대신 ffmpeg lavfi 소스(예: sine=frequency=300:sample_rate=16000)를 실시간 속도로 흘린다")
    s.add_argument("--model", help="whisper.cpp 모델 파일")
    s.add_argument("--repass-min", type=float, default=DEFAULT_REPASS_MIN, help="N분마다 지난 구간을 다시 전사해 교정본으로 바꾼다(소수 가능, 0이면 끔, 기본 0=끔). 꺼져 있어도 녹음(audio/)은 저장한다")
    s.add_argument("--repass-model", help="재전사에 쓸 모델 파일(기본: 실시간과 같은 모델)")
    s.add_argument("--keep-audio", action="store_true", help="재전사 끝난 구간 소리를 지우지 않는다(audio/seg-NNN.pcm)")
    m = sub.add_parser("summarize", help="회의록 노트테이커를 앞에서 돈다")
    m.add_argument("--dir", help="회의 폴더(없으면 .current)")
    m.add_argument("--interval", type=float, default=180.0, help="정리 간격(초, 기본 180)")
    m.add_argument("--once", action="store_true", help="한 번만 정리하고 끝낸다(창이 닫힌 뒤 보정했을 때: 보정본으로 다시 정리)")
    m.add_argument("--model", default="sonnet")
    m.add_argument("--effort", default="low", choices=["low", "medium", "high"])
    sp = sub.add_parser("stop", help="녹음기를 끈다")
    sp.add_argument("--close", action="store_true", help="끈 뒤 현재 회의 창도 닫는다(클로드는 /exit 로 먼저 끝낸다)")
    sp.add_argument("--detach", action="store_true", help="따로 떨어진 프로세스로 돌리고 바로 돌아온다(어시스턴트가 자기 창을 닫을 때)")
    pn = sub.add_parser("pane", help="회의 창 칸 하나를 띄운다: ask 확인 필요, notes 내용 정리, log 대화 기록(녹음 버튼)")
    pn.add_argument("which", choices=["ask", "notes", "log"])
    pn.add_argument("--dir", help="회의 폴더(없으면 .current)")
    pn.add_argument("--fit", action="store_true", help="칸 높이를 창 세로 비율로 맞춘다(start가 쓴다, 고스티)")
    pn.add_argument("--spawn", action="store_true", help="log: 새 회의로 보고 바로 녹음을 시작한다(start가 쓴다)")
    pn.add_argument("--source", choices=SOURCES_ALL, help="log: 소리 입력(record에 넘김)")
    pn.add_argument("--input", help="log 시험용: 마이크 대신 소리 파일(record에 넘김)")
    pn.add_argument("--lavfi", help="log 시험용: record에 넘김")
    pn.add_argument("--repass-min", type=float, default=None, help="log: record에 넘김")
    pn.add_argument("--interval", type=float, default=None, help="log: 정리 간격(초), summarize에 넘김")
    co = sub.add_parser("correct", help="보정: 이 회의의 녹음 전부를 다시 받아써 대화 기록을 바꾼다(보정 전 기록은 versions/에 남김)")
    co.add_argument("--dir", help="회의 폴더(없으면 .current)")
    co.add_argument("--model", help="whisper.cpp 모델 파일")
    tl = sub.add_parser("title", help="지금 회의의 제목을 고정한다(노트테이커가 바꾸지 않는다)")
    tl.add_argument("title")
    sub.add_parser("index", help="기록 목록(data/records/INDEX.md)을 각 기록 폴더의 머리 정보에서 다시 만든다")
    og = sub.add_parser("organize", help="회의 뒤 정리 세션: input 입력 묶기 / start 옆에 띄우기 / done 끝 표시 / status 상태")
    og.add_argument("action", choices=["input", "start", "done", "status"])
    og.add_argument("--dir", help="기록 폴더(없으면 .current)")
    og.add_argument("--force", action="store_true", help="start: 떠 있다고 나와도 다시 띄운다")
    wt = sub.add_parser("wait", help="기다린다: closed 회의 창 닫힘 / correct 보정 끝 / organizer 정리 세션 끝(done·exited). 결과 한 줄 출력")
    wt.add_argument("what", choices=["closed", "correct", "organizer"])
    wt.add_argument("--dir", help="기록 폴더(없으면 .current, 시작할 때 정함)")
    wt.add_argument("--every", type=float, default=5, help="확인 간격(초)")
    wt.add_argument("--timeout", type=float, default=0, help="이만큼(초) 기다려도 안 끝나면 timeout을 찍고 3으로 끝낸다(0 = 끝없이)")
    sub.add_parser("approvals", help="단계별 승인 설정을 출력한다(키, ask|auto, 묻는 말)")
    cx = sub.add_parser("context", help="맥락 사전(data/context/): find 말… / pick 대화기록 / apply 변경목록.yaml [--check] / lint")
    cx.add_argument("action", choices=["find", "pick", "apply", "lint"])
    cx.add_argument("words", nargs="*", help="find: 찾을 말들 / pick: 대화 기록 파일 / apply: 변경 목록 YAML 파일")
    cx.add_argument("--check", action="store_true", help="apply: 저장하지 않고 확인만")
    sub.add_parser("check", help="설치 점검(whisper, ffmpeg, numpy, PyYAML, 모델, claude, Ghostty). 마이크는 열지 않는다")
    sub.add_parser("build-recorder", help="녹음기를 만들고 서명한다(설치 때와 녹음기 코드를 고친 뒤에만)")
    se = sub.add_parser("settings", help="어시스턴트·노트테이커·정리 세션에 넘길 클로드 설정 JSON을 출력한다")
    se.add_argument("which", choices=["assistant", "notetaker", "organizer"])
    se.add_argument("--background", help="배경 자료(주면 어시스턴트에 읽기 허용을 더한다. 없으면 RK_BACKGROUND)")
    cc = sub.add_parser("background-check", help="배경 자료 경로가 쓸 만한지 확인한다(없음, 문서 수, 목차 잘림)")
    cc.add_argument("path")
    cm = sub.add_parser("background-map", help="배경 자료 목차(8,000자 이하)를 출력한다")
    cm.add_argument("path")
    args = ap.parse_args()
    if args.cmd == "context":
        if args.action in ("pick", "apply") and len(args.words) != 1:
            ap.error(f"context {args.action}에는 파일 하나를 줍니다")
        if args.action == "find" and not args.words:
            ap.error("context find에는 찾을 말을 줍니다")
        args.file = args.words[0] if args.words else None
    if getattr(args, "dir", None):
        args.dir = ensure_layout(os.path.abspath(args.dir))
    fn = {"start": run_start, "record": run_record, "summarize": run_summarize, "stop": run_stop, "check": run_check,
          "build-recorder": run_build_recorder, "settings": run_settings, "background-check": run_background_check,
          "background-map": run_background_map, "pane": run_pane, "correct": run_correct,
          "title": run_title, "index": run_index, "context": run_context,
          "organize": run_organize, "wait": run_wait, "approvals": run_approvals}[args.cmd]
    sys.exit(fn(args))


if __name__ == "__main__":
    main()
