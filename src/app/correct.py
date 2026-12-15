"""보정: 저장한 녹음 전체를 다시 인식해 대화 기록을 바꾼다."""
import argparse, shutil, collections, datetime, io, json, os, re, shlex, signal, socket, subprocess
import sys, threading, queue, time, uuid, wave, urllib.request, math, unicodedata

from audio import AudioStore, FRAME, FR_SEC, Segmenter
from common import GAP_RE, SR, hms, now, read_lines, write_json
from folder import current_folder
from paths import AUDIO_DIR, CORRECT_STATUS, DEFAULT_MODEL, FINAL_STATE, LOG_STT_CORRECT, SUMMARY, TRANSCRIPT, VERSIONS_DIR
from transcribe import Transcript, fix_terms, norm, start_whisper_server, transcribe_pcm

# ───────────────────────── 회의 뒤 다시 받아쓰기 (final_pass) ─────────────────────────
# 회의가 끝나면 저장한 녹음 전체를 시간 제약 없이 다시 받아써 transcript.md를 바꾼다(실시간 줄은 live.md에 그대로 남음).
FINAL_CFG = dict(END_SIL=0.5, LONG_SIL=3.0, MIN_SEG=20.0, MAX_SEG=30.0, CUT_WINDOW=6.0)   # 자르기: 20~30초
FINAL_SERVER_ARGS = []      # 회의 뒤 서버에만 더 거는 whisper-server 옵션
FINAL_RTF = 0.1             # 녹음 1분당 다시 받아쓰는 데 걸리는 분(실측 약 0.08)
FINAL_MIN_KEEP = 0.5        # 다시 받아쓴 글이 실시간 글의 이 비율보다 적으면 고장으로 보고 바꾸지 않는다


def final_pass(folder, stores, tr, model, prompt, state):
    """저장한 녹음(이어 녹음이면 여러 개) 전체를 다시 자르고 받아써 transcript.md를 바꾼다.
    상태는 .final-pass, 진행은 .correct-status.json에 남긴다. 다 끝나야 바꾸므로 도중에 멈추면 원래 기록이 그대로 남는다."""
    statep = os.path.join(folder, FINAL_STATE)
    cstat = {"pid": os.getpid(), "pct": 0, "eta": None}
    def mark(v):
        with open(statep, "w") as f:
            f.write(v + "\n")
    def prog(**kw):
        cstat.update(kw)
        try:
            write_json(os.path.join(folder, CORRECT_STATUS), cstat)
        except OSError:
            pass
    mark("running")
    prog()
    total = sum(st.total for st in stores)
    print(f"보정: 녹음 {len(stores)}개, {total / SR / 60:.1f}분 전체를 다시 받아씁니다(예상 약 {max(1, round(total / SR / 60 * FINAL_RTF))}분).", flush=True)
    log = open(os.path.join(folder, LOG_STT_CORRECT), "w")
    srv, port = start_whisper_server(model, FINAL_SERVER_ARGS, prompt, log)
    out, last = [], {"t": ""}
    try:
        if not port:
            raise RuntimeError("보정용 whisper-server가 뜨지 않았습니다(whisper-final.log)")
        step = int(60 * SR)                          # 1분씩 읽어 자른다
        fsz = FRAME * 2
        gone, t_start = 0, now()
        for store in stores:
            lines, buf = [], []
            seg = Segmenter(lambda p, t0, t1: buf.append((p, t0)), FINAL_CFG)
            done = 0
            while done < store.total and not state.get("final_abort"):
                data = store.read(done, min(store.total, done + step))
                if not data:
                    break
                for k in range(len(data) // fsz):
                    seg.feed(data[k * fsz:(k + 1) * fsz], (done // FRAME + k + 1) * FR_SEC)
                done += len(data) // 2
                if done >= store.total:
                    seg.flush()
                while buf and not state.get("final_abort"):
                    pcm, t0 = buf.pop(0)
                    text, ok = transcribe_pcm(port, pcm, prompt)
                    if not ok or norm(text) == norm(last["t"]):
                        continue
                    last["t"] = text
                    lines.append(f"[{hms(store.wall(int(t0 * SR)))}] {fix_terms(text)}")
                took = now() - t_start
                did = gone + done
                prog(pct=int(did * 100 / max(1, total)), eta=(took / did * (total - did)) if did else None)
            gone += store.total
            out.append((store, lines))
            if state.get("final_abort"):
                break
        if state.get("final_abort"):
            mark("skipped")
            print("보정을 멈췄습니다. 대화 기록은 보정 전 그대로입니다.", flush=True)
            return 1
        live_chars = sum(len(norm(l)) for l in read_lines(tr.live) if l.startswith("[") and not GAP_RE.match(l))
        new_chars = sum(len(norm(l)) for _, ls in out for l in ls)
        if new_chars < live_chars * FINAL_MIN_KEEP:
            mark("failed")
            print(f"다시 받아쓴 글({new_chars}자)이 실시간 글({live_chars}자)보다 너무 적어 바꾸지 않았습니다.", flush=True)
            return 1
        for fn in os.listdir(tr.cdir):               # 앞선 보정본은 이번 보정이 대신한다(보정 전 기록은 versions/에 있음)
            if fn.endswith(".md"):
                os.remove(os.path.join(tr.cdir, fn))
        for store, lines in out:
            if store.total:
                tr.add_corrected(store.wall(0), store.wall(store.total) + 1, lines)
        mark("done")
        prog(pct=100, eta=0)
        print(f"보정 끝: {sum(len(ls) for _, ls in out)}줄(실시간 {live_chars}자 → {new_chars}자). transcript.md를 바꿨습니다.", flush=True)
        return 0
    except Exception as e:
        mark("failed")
        print(f"보정 실패, 대화 기록을 그대로 둡니다: {e}", file=sys.stderr, flush=True)
        return 1
    finally:
        if srv.poll() is None:
            srv.terminate()
            try:
                srv.wait(timeout=5)
            except subprocess.TimeoutExpired:
                srv.kill()
        log.close()


def run_correct(args):
    """`❖` 보정: 보정 전 기록을 versions/에 남기고, 이 회의의 녹음 전부를 다시 받아쓴다."""
    folder = os.path.abspath(args.dir) if args.dir else current_folder()
    adir = os.path.join(folder or "", AUDIO_DIR)
    takes = sorted(os.path.join(adir, d) for d in os.listdir(adir) if d.startswith("take-")) if os.path.isdir(adir) else []
    stores = [st for st in (AudioStore.load(d) for d in takes) if st.total and st.pts]
    if not stores:
        print("보정할 녹음이 없습니다.", file=sys.stderr)
        with open(os.path.join(folder, FINAL_STATE), "w") as f:
            f.write("failed\n")
        return 1
    vdir = os.path.join(folder, VERSIONS_DIR, "보정전-" + datetime.datetime.now().strftime("%H%M%S"))
    os.makedirs(vdir, exist_ok=True)
    for fn in (SUMMARY, TRANSCRIPT):
        if os.path.isfile(os.path.join(folder, fn)):
            shutil.copyfile(os.path.join(folder, fn), os.path.join(vdir, fn))
    state = {}
    stop = lambda *a: state.__setitem__("final_abort", True)
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    tr = Transcript(folder, os.path.basename(folder))
    return final_pass(folder, stores, tr, args.model or DEFAULT_MODEL, None, state)
