"""record-kit 명령 입구. 하위 명령을 각 파일의 run_* 함수로 보낸다. 보통은 installed/record-kit 실행기로 부른다.

  record-kit start [이름] [--kind 종류] [--context 폴더|파일] [--source mic|system|both]   회의 창 칸 넷 열기
  record-kit context-check 경로        배경 자료가 쓸 만한지 확인
  record-kit context-map 경로          배경 자료 목차 출력(어시스턴트 시작 훅이 씀)
  record-kit record [--dir 기록폴더] [--input 소리파일] ...   녹음과 실시간 음성 인식(보통 대화 기록 칸이 띄움)
  record-kit summarize [--dir 기록폴더]                       노트테이커(보통 대화 기록 칸이 띄움)
  record-kit correct [--dir 기록폴더]                         보정: 녹음 전부를 다시 인식해 대화 기록을 바꾼다
  record-kit pane ask|notes|log [--dir 기록폴더]              회의 창 칸 하나
  record-kit title "제목"      지금 기록의 제목 고정
  record-kit stop [--close]    녹음기를 끈다(--close: 회의 창도 닫는다)
  record-kit check             설치 점검
  record-kit build-recorder    녹음기(src/recorder/recorder.swift)를 만들고 서명한다. 설치 때와 녹음기 코드를 고친 뒤에만
  record-kit settings assistant|notetaker   클로드에 넘길 설정 JSON 출력
  record-kit import-terms glossary.md       용어집 오인식 사전 → data/config/misheard.tsv

음성 인식은 맥에서 직접 도는 whisper.cpp(whisper-server)로 한다. 소리는 녹음기(recorder: 마이크, 컴퓨터 소리, 마이크+컴퓨터)로 받아
에너지 기반 무음 감지로 문장 단위로 자른 뒤 보낸다. 대화 기록 칸의 ❖를 누르면 저장한 녹음 전체를
다시 인식해(보정) transcript.md를 바꾸고, 노트테이커가 그 기록으로 다시 정리한다.
"""
import argparse, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(os.path.realpath(__file__))))   # src/app
from audio import DEFAULT_REPASS_MIN
from check import run_check
from common import SOURCES, SOURCES_ALL
from context import run_context_check, run_context_map
from correct import run_correct
from folder import current_folder
from notetaker import run_summarize
from paths import TITLE_LOCK, ensure_layout
from record import run_build_recorder, run_record
from settings import run_settings
from screen import run_pane
from transcribe import run_import_terms
from window import run_start, run_stop

def run_title(args):
    folder = current_folder()
    if not folder:
        print("지금 회의 폴더가 없습니다.", file=sys.stderr)
        return 1
    with open(os.path.join(folder, TITLE_LOCK), "w", encoding="utf-8") as f:
        f.write(args.title.strip() + "\n")
    print(f"제목을 고정했습니다: {args.title.strip()}")
    return 0


def main():
    ap = argparse.ArgumentParser(prog="record-kit")
    sub = ap.add_subparsers(dest="cmd", required=True)
    st = sub.add_parser("start", help="회의 폴더를 만들고 새 창을 칸 넷(동료, 확인 필요, 내용 정리, 대화 기록)으로 연다")
    st.add_argument("name", nargs="?")
    st.add_argument("--context", help="배경 자료(폴더나 파일 하나). 주지 않으면 자료 없이")
    st.add_argument("--kind", help="정리 종류: templates/ 파일 이름(회의, 브리핑, 대화, 강의, 발표). 기본 회의")
    st.add_argument("--terminal", choices=["ghostty", "manual"], help="기본: Ghostty.app이 있으면 ghostty, 없으면 manual")
    st.add_argument("--source", choices=SOURCES, help="소리 입력: mic 마이크, system 컴퓨터 소리, both 마이크+컴퓨터(이어폰 권장). 기본: 강의·발표는 system, 그 밖은 mic")
    st.add_argument("--input", help="시험용: 마이크 대신 소리 파일(record에 넘김)")
    st.add_argument("--lavfi", help="시험용: record에 넘김")
    st.add_argument("--repass-min", type=float, default=None, help="record에 넘김")
    st.add_argument("--interval", type=float, default=None, help="정리 간격(초), summarize에 넘김")
    s = sub.add_parser("record", help="녹음, 전사를 앞에서 돈다")
    s.add_argument("--dir", help="회의 폴더(start가 만든 것). 없으면 새로 만든다")
    s.add_argument("--name", help="--dir 이 없을 때 새 폴더 이름")
    s.add_argument("--source", choices=SOURCES_ALL, default="mic", help="소리 입력: mic 마이크, system 컴퓨터 소리, both 마이크+컴퓨터")
    s.add_argument("--input", help="마이크 대신 소리 파일을 실제 재생 속도로 흘린다")
    s.add_argument("--lavfi", help="시험용: 마이크 대신 ffmpeg lavfi 소스(예: sine=frequency=300:sample_rate=16000)를 실시간 속도로 흘린다")
    s.add_argument("--model", help="whisper.cpp 모델 파일")
    s.add_argument("--repass-min", type=float, default=DEFAULT_REPASS_MIN, help="N분마다 지난 구간을 다시 전사해 교정본으로 바꾼다(소수 가능, 0이면 끔, 기본 0=끔). 꺼져 있어도 녹음(audio/)은 저장한다")
    s.add_argument("--repass-model", help="재전사에 쓸 모델 파일(기본: 실시간과 같은 모델)")
    s.add_argument("--repass-prompt", choices=["hint", "none"], default="none", help="재전사에 용어 힌트를 쓸지(기본 none)")
    s.add_argument("--hint", action="store_true", help="시험용: 받아쓰기 서버에 hints.txt 용어 힌트를 건다(기본 끔, 말이 더 빠짐)")
    s.add_argument("--keep-audio", action="store_true", help="재전사 끝난 구간 소리를 지우지 않는다(audio/seg-NNN.pcm)")
    m = sub.add_parser("summarize", help="회의록 노트테이커를 앞에서 돈다")
    m.add_argument("--dir", help="회의 폴더(없으면 .current)")
    m.add_argument("--interval", type=float, default=180.0, help="정리 간격(초, 기본 180)")
    m.add_argument("--model", default="sonnet")
    m.add_argument("--effort", default="low", choices=["low", "medium", "high"])
    sp = sub.add_parser("stop", help="녹음기를 끈다")
    sp.add_argument("--close", action="store_true", help="끈 뒤 현재 회의 창도 닫는다(클로드는 /exit 로 먼저 끝낸다)")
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
    sub.add_parser("check", help="설치 점검(whisper, ffmpeg, numpy, 모델, claude, Ghostty). 마이크는 열지 않는다")
    sub.add_parser("build-recorder", help="녹음기를 만들고 서명한다(설치 때와 녹음기 코드를 고친 뒤에만)")
    se = sub.add_parser("settings", help="어시스턴트·노트테이커에 넘길 클로드 설정 JSON을 출력한다")
    se.add_argument("which", choices=["assistant", "notetaker"])
    se.add_argument("--context", help="배경 자료(주면 어시스턴트에 읽기 허용을 더한다. 없으면 RK_CONTEXT)")
    cc = sub.add_parser("context-check", help="배경 자료 경로가 쓸 만한지 확인한다(없음, 문서 수, 목차 잘림)")
    cc.add_argument("path")
    cm = sub.add_parser("context-map", help="배경 자료 목차(8,000자 이하)를 출력한다")
    cm.add_argument("path")
    it = sub.add_parser("import-terms", help="회의록 용어집 7절(STT 오인식 사전)에서 자동 교정해도 안전한 것만 misheard.tsv로 가져온다(용어집은 읽기만)")
    it.add_argument("glossary", help="glossary.md 경로")
    args = ap.parse_args()
    if getattr(args, "dir", None):
        args.dir = ensure_layout(os.path.abspath(args.dir))
    fn = {"start": run_start, "record": run_record, "summarize": run_summarize, "stop": run_stop, "check": run_check,
          "build-recorder": run_build_recorder, "settings": run_settings, "context-check": run_context_check,
          "context-map": run_context_map, "import-terms": run_import_terms, "pane": run_pane, "correct": run_correct,
          "title": run_title}[args.cmd]
    sys.exit(fn(args))


if __name__ == "__main__":
    main()
