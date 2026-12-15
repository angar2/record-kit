"""녹음기(recorder) 만들기·서명, 녹음과 실시간 인식(record), 녹음 멈추기(stop)."""
import argparse, shutil, collections, datetime, io, json, os, re, shlex, signal, socket, subprocess
import hashlib, sys, threading, queue, time, uuid, wave, urllib.request, math, unicodedata

from audio import AudioStore, BORDER, FRAME, OVERLAP, Segmenter
from common import SOURCE_NAME, SR, hms, now, read_json, write_json
from folder import new_meeting_folder
from paths import LAUNCHER, RECORDER, RECORDER_HASH, RECORDER_ID, RECORDER_PLIST, RECORDER_SRC, RECORDS, ensure_layout, AUDIO_DIR, CURRENT, DEFAULT_MODEL, INPUT_POS, LOG_LATENCY, LOG_RECORDER, LOG_STT_LIVE, LOG_STT_REPASS, PIDFILE, REC_ARGS, REC_STATUS, SOURCE_CTL
from transcribe import Transcript, collapse_repeats, fix_terms, free_port, is_hallucination, load_misheard, load_terms, norm, pcm_to_wav, post_inference, run_whisper_cli, split_dialog, transcribe_pcm

def recorder_src_hash():
    """녹음기 소스(recorder.swift, Info.plist) 내용의 해시. 파일 시각은 git 브랜치를 바꿀 때마다 바뀌어 쓰지 않는다."""
    h = hashlib.sha256()
    for p in (RECORDER_SRC, RECORDER_PLIST):
        with open(p, "rb") as f:
            h.update(f.read())
    return h.hexdigest()


def recorder_stale():
    """녹음기 실행 파일이 없거나 지금 소스로 만든 것이 아니면 그 이유, 아니면 None."""
    if not os.path.isfile(RECORDER):
        return "녹음기가 없습니다"
    try:
        built = open(RECORDER_HASH).read().strip()
    except OSError:
        built = ""
    if built != recorder_src_hash():
        return "녹음기 소스가 바뀌었습니다(또는 만든 기록이 없습니다)"
    return None


def ensure_recorder(quiet=False):
    """녹음기를 확인만 한다(만들지 않는다). 회의 직전에 만들면 허용 창과 지연이 생기기 때문이다.
    쓸 수 있으면 경로, 아니면 None과 함께 다시 만들라는 안내를 낸다."""
    why = recorder_stale()
    if why is None:
        return RECORDER
    if not quiet:
        print(f"{why}. 녹음기를 다시 만들어야 합니다 → {LAUNCHER} build-recorder", file=sys.stderr)
    return None


def build_recorder():
    """녹음기(recorder.swift)를 swiftc로 만들고 서명한다. 설치 때와 녹음기 코드를 고친 뒤에만 부른다.
    권한 설명(Info.plist)을 실행 파일에 넣고 고정 이름으로 서명해, 이 프로그램이 직접 시스템 오디오 녹음 권한을 받는다."""
    if not shutil.which("swiftc"):
        print("녹음기를 만들 swiftc가 없습니다 → xcode-select --install", file=sys.stderr)
        return None
    os.makedirs(os.path.dirname(RECORDER), exist_ok=True)
    r = subprocess.run(["swiftc", "-O", RECORDER_SRC, "-o", RECORDER, "-Xlinker", "-sectcreate", "-Xlinker", "__TEXT",
                        "-Xlinker", "__info_plist", "-Xlinker", RECORDER_PLIST], capture_output=True, text=True)
    if r.returncode != 0:
        print("녹음기 만들기 실패:\n" + r.stderr[-2000:], file=sys.stderr)
        return None
    # 서명: 임시 서명(-)이면 맥이 프로그램 지문으로만 알아봐서, 다시 만들 때마다 마이크·컴퓨터 소리 허용을 또 묻는다.
    # 키체인에 애플 개발자 인증서가 있으면 그것으로 서명해 "이 개발자의 이 이름" 으로 알아보게 한다(한 번 허용하면 다시 묻지 않음)
    ident = signing_identity()
    r = subprocess.run(["codesign", "-s", ident, "-f", "-i", RECORDER_ID, RECORDER], capture_output=True)
    if r.returncode != 0:      # 인증서를 못 쓰면(키체인이 잠김 등) 임시 서명으로
        ident = "-"
        subprocess.run(["codesign", "-s", "-", "-f", "-i", RECORDER_ID, RECORDER], capture_output=True)
    with open(RECORDER_HASH, "w") as f:
        f.write(recorder_src_hash() + "\n")
    return RECORDER, ident


def run_build_recorder(args):
    res = build_recorder()
    if not res:
        return 1
    path, ident = res
    print(f"녹음기를 만들었습니다: {path}")
    print("서명: " + ("임시 서명(인증서 없음 또는 키체인 잠김). 다시 만들 때마다 허용 창이 뜰 수 있습니다" if ident == "-" else f"인증서 {ident[:8]}…"))
    print("첫 녹음 때 마이크·컴퓨터 소리 허용 창이 뜨면 허용을 누르세요.")
    return 0


def signing_identity():
    """키체인의 코드 서명 인증서: Developer ID Application → Apple Development 순, 없으면 임시 서명("-")."""
    try:
        out = subprocess.run(["security", "find-identity", "-v", "-p", "codesigning"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return "-"
    for kind in ("Developer ID Application", "Apple Development"):
        m = re.search(r"\)\s+([0-9A-F]{40})\s+\"" + kind, out)
        if m:
            return m.group(1)
    return "-"


def run_record(args):
    os.makedirs(RECORDS, exist_ok=True)
    if os.path.isfile(PIDFILE):
        try:
            old = int(open(PIDFILE).read().strip())
            os.kill(old, 0)
            print(f"이미 돌고 있는 녹음이 있습니다(PID {old}). 먼저 `record-kit stop`을 하세요.", file=sys.stderr)
            return 1
        except (ValueError, ProcessLookupError, PermissionError):
            pass
    if args.dir:
        folder = ensure_layout(os.path.abspath(args.dir))
    else:
        folder = new_meeting_folder(args.name)
    with open(CURRENT, "w") as f:
        f.write(folder + "\n")
    with open(PIDFILE, "w") as f:
        f.write(str(os.getpid()))
    tr = Transcript(folder, os.path.basename(folder))
    latlog = open(os.path.join(folder, LOG_LATENCY), "a")     # 이어 녹음이면 덧붙인다
    latlog.write("start\tspeech_end\tout\tdelay_sec\tseg_sec\trepass\ttext\n")
    repass_sec = float(args.repass_min) * 60
    repass_on = repass_sec > 0
    rmodel = args.repass_model or DEFAULT_MODEL
    if repass_on and not os.path.isfile(rmodel):
        print(f"재전사 모델 파일이 없습니다: {rmodel}", file=sys.stderr)
        return 1

    model = args.model or DEFAULT_MODEL
    if not os.path.isfile(model):
        print(f"모델 파일이 없습니다: {model}", file=sys.stderr)
        return 1
    in_pos_f = os.path.join(folder, INPUT_POS)      # 시험용 소리 파일을 어디까지 흘렸나(초). 일시정지 뒤 다시 녹음하면 그 자리부터 잇는다
    in_pos0 = 0.0
    if args.input:
        try:
            in_pos0 = max(0.0, float(open(in_pos_f).read().strip()))
        except (OSError, ValueError):
            in_pos0 = 0.0
        fcmd = ["ffmpeg", "-nostdin", "-loglevel", "warning", "-re"] + (["-ss", f"{in_pos0:.2f}"] if in_pos0 > 0 else []) + ["-i", args.input]
    elif args.lavfi:
        fcmd = ["ffmpeg", "-nostdin", "-loglevel", "warning", "-re", "-f", "lavfi", "-i", args.lavfi]
    else:
        fcmd = None
    if fcmd:
        fcmd += ["-ar", str(SR), "-ac", "1", "-f", "s16le", "-"]
    else:
        # 마이크: ffmpeg(avfoundation)는 소리 조각을 한 칸에만 받아 약 15%를 흘려버려서(2026-12-09 실측),
        # 맥 기본 녹음 기능(AVAudioEngine)으로 받는 입력기를 쓴다. 출력 형식은 같다(16kHz 모노 s16le)
        cap = ensure_recorder()
        if not cap:
            return 1
        # 소리 통로 파일: 회의 창의 소리 버튼이 이 파일을 고치면 입력기가 녹음을 끊지 않고 그 소리로 갈아끼운다
        # 첫 줄은 소리, 둘째 줄은 회의 창에서 고른 마이크 장치 UID(비면 맥 기본 마이크)
        ctl = os.path.join(folder, SOURCE_CTL)
        mic = (read_json(os.path.join(folder, REC_ARGS)) or {}).get("mic") or ""
        with open(ctl, "w") as f:
            f.write((args.source or "mic") + "\n" + mic + "\n")
        fcmd = [cap, "--" + (args.source or "mic"), "--ctl", ctl]

    # 용어 힌트는 기본으로 끈다: 3차 비교(2026-12-09)에서 힌트를 걸면 용어는 바르게 적혀도 말이 더 많이 빠지고
    # 힌트 낱말이 새어 나왔다. 용어는 misheard.tsv 자동 교정과 노트테이커의 용어 목록으로 바로잡는다
    prompt = load_terms() if args.hint else None
    port = free_port()
    scmd = ["whisper-server", "-m", model, "-l", "ko", "-sns", "-nth", "0.6", "-bs", "5", "-bo", "5",
            "-t", "4", "--port", str(port), "--host", "127.0.0.1"]
    if prompt:
        scmd += ["--prompt", prompt]
    slog = open(os.path.join(folder, LOG_STT_LIVE), "a")
    server = subprocess.Popen(scmd, stdout=slog, stderr=slog, stdin=subprocess.DEVNULL, start_new_session=True)
    ff = None

    state = {"stop": False, "repassing": False, "phase": "starting", "lost": 0, "lines": 0}
    live = {"seg": None, "q": None, "start": None}
    levels = collections.deque([0.0] * 64, maxlen=64)     # 대화 기록 칸 소리 막대(0.1초마다 하나)

    def write_status():
        sg = live["seg"]
        t = now()
        st = {"pid": os.getpid(), "t": t, "phase": state["phase"], "start": live["start"],
              "levels": list(levels), "thr": sg.last_thr if sg else BORDER,
              "speech": (t - sg.t_start) if (sg and sg.in_seg) else 0.0,
              "sound_at": (sg.t_last_sound or None) if sg else None,
              "voice_at": (sg.t_last_voice or None) if sg else None,
              "chunk_at": live.get("chunk_at"),
              "queue": live["q"].qsize() if live["q"] else 0,
              "lost": state["lost"], "drop_at": state.get("drop_at"), "drop_s": state.get("drop_s"), "lines": state["lines"]}
        try:
            write_json(os.path.join(folder, REC_STATUS), st)
        except OSError:
            pass

    def status_loop():
        while state["phase"] != "done":
            sg = live["seg"]
            levels.append(sg.last_rms if sg else 0.0)
            write_status()
            time.sleep(0.1)

    threading.Thread(target=status_loop, daemon=True).start()

    def on_signal(sig, frm):
        state["stop"] = True
    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)

    def cleanup():
        for p in (ff, server):
            if p is not None and p.poll() is None:
                p.terminate()
        for p in (ff, server):
            if p is not None:
                try:
                    p.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    p.kill()
        for fpath in (PIDFILE,):
            try:
                os.remove(fpath)
            except OSError:
                pass

    # 서버 준비 대기
    t0 = now()
    ready = False
    while now() - t0 < 120 and not state["stop"]:
        if server.poll() is not None:
            print("whisper-server가 시작 직후 끝났습니다. 로그:", os.path.join(folder, LOG_STT_LIVE), file=sys.stderr)
            cleanup()
            return 1
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.3).close()
            ready = True
            break
        except OSError:
            time.sleep(0.2)
    if not ready:
        cleanup()
        return 1
    # 첫 호출은 Metal 준비로 느리므로 무음으로 한 번 데워 둔다
    try:
        post_inference(port, pcm_to_wav(b"\x00\x00" * SR))
    except Exception:
        pass

    print(f"회의 폴더: {folder}")
    print(f"모델: {os.path.basename(model)} / 용어 힌트: {'있음(--hint)' if prompt else '끔'} / 오인식 자동 교정: {len(load_misheard())}쌍")
    if repass_on:
        print(f"구간 재전사: {args.repass_min}분마다, 모델 {os.path.basename(rmodel)}, 소리 파일 {'남김' if args.keep_audio else '재전사 뒤 지움'}")
    else:
        print("구간 재전사: 끔")

    q = queue.Queue()
    live["q"] = q
    out_lock = threading.Lock()
    last = {"text": ""}

    def emit(pcm, t_start, t_end):
        q.put((pcm, t_start, t_end))

    def worker():
        while True:
            item = q.get()
            if item is None:
                return
            pcm, t_start, t_end = item
            seg_sec = len(pcm) / 2 / SR
            try:
                text, ok = transcribe_pcm(port, pcm, prompt)
            except Exception as e:
                print(f"(전사 실패: {e})", file=sys.stderr)
                continue
            if not ok or norm(text) == norm(last["text"]):
                continue
            last["text"] = text
            text = fix_terms(text)
            t_out = now()
            line = f"[{hms(t_start)}] {text}"
            with out_lock:
                print(line, flush=True)
                tr.add_live(line)
                state["lines"] += 1
                latlog.write(f"{hms(t_start)}\t{hms(t_end)}\t{hms(t_out)}\t{t_out - t_end:.1f}\t{seg_sec:.1f}\t{1 if state.get('repassing') else 0}\t{text}\n")
                latlog.flush()

    wt = threading.Thread(target=worker, daemon=True)
    wt.start()

    rq = queue.Queue()
    def warn_line(msg, lost_s=0.0):
        # 회의 창 대화기록에는 넣지 않는다(회의 말만 남긴다). 녹음기 기록에 남기고, 제목 줄 칩이 drop_at으로 알린다
        with out_lock:
            print(f"[{hms(now())}] {msg}", flush=True)
            state["lost"] += 1
            state["drop_at"] = now()
            state["drop_s"] = lost_s

    # 녹음 저장은 재전사 켜짐 여부와 상관없이 항상 한다(꺼져 있으면 600초 구간으로 나눠 저장하고 지우지 않는다).
    # 녹음 한 번마다 audio/take-NN/ 에 따로 저장한다(이어 녹음이 앞 소리 파일에 덧붙지 않게)
    adir = os.path.join(folder, AUDIO_DIR)
    os.makedirs(adir, exist_ok=True)
    take_dir = os.path.join(adir, f"take-{1 + sum(1 for d in os.listdir(adir) if d.startswith('take-')):02d}")
    store = AudioStore(folder, repass_sec if repass_on else 600.0, OVERLAP,
                       (lambda i: rq.put(i)) if repass_on else (lambda i: None), warn=warn_line, take_dir=take_dir)
    rlog = open(os.path.join(folder, LOG_STT_REPASS), "a")
    done_idx = {"n": -1}

    def repass_one(i):
        total = store.total
        s0, e0 = i * store.n, min((i + 1) * store.n, total)
        if e0 - s0 < 3 * SR:        # 3초도 안 되는 꼬리는 처리하지 않는다
            return
        a, b = max(0, s0 - store.ov), min(total, e0 + store.ov)
        pcm = store.read(a, b)
        wavp = os.path.join(folder, AUDIO_DIR, f".repass-{i:03d}.wav")
        with open(wavp, "wb") as f:
            f.write(pcm_to_wav(pcm))
        state["repassing"] = True
        t_a = now()
        try:
            segs, rc = run_whisper_cli(wavp, rmodel, repass_prompt)
        finally:
            state["repassing"] = False
        took = now() - t_a
        try:
            os.remove(wavp)
        except OSError:
            pass
        lines = []
        recent = collections.deque(maxlen=6)    # 최근 줄(같은 말이 되풀이돼 나오는 고장을 거른다)
        for st, en, text in segs:
            pos = a / SR + st                  # 녹음 시작부터의 초(샘플 기준)
            if not (s0 / SR <= pos < e0 / SR):  # 겹친 앞뒤는 옆 구간 몫
                continue
            for part in split_dialog(re.sub(r"\s+", " ", text).strip()):
                part = collapse_repeats(part)
                if is_hallucination(part, en - st) or norm(part) in recent:
                    continue
                recent.append(norm(part))
                lines.append(f"[{hms(store.wall(int(pos * SR)))}] {part}")   # 샘플 위치 → 벽시계(손실이 있어도 어긋나지 않음)
        fn, ha, hb = tr.add_corrected(store.wall(s0), store.wall(e0), lines)
        rlog.write(f"{hms(now())}\tchunk {i}\t{ha}~{hb}\t소리 {(b - a) / SR:.0f}초\t걸린 {took:.1f}초\trc={rc}\t줄 {len(lines)}\t{fn}\n")
        rlog.flush()
        with out_lock:
            print(f"── {ha[:5]}~{hb[:5]} 교정본으로 바꿈 ──", flush=True)
        done_idx["n"] = i
        if not args.keep_audio:
            store.drop_before(i)     # 다음 구간이 앞 겹침으로 i 번 구간 꼬리를 쓰므로 i-1 까지만 지운다

    def repass_worker():
        while True:
            i = rq.get()
            if i is None:
                return
            try:
                repass_one(i)
            except Exception as e:
                print(f"(재전사 실패: {e})", file=sys.stderr)
                rlog.write(f"{hms(now())}\tchunk {i}\t실패 {e}\n")
                rlog.flush()

    repass_prompt = prompt if args.repass_prompt == "hint" else None
    rt2 = None
    if repass_on:
        rt2 = threading.Thread(target=repass_worker, daemon=True)
        rt2.start()
    seg = Segmenter(emit)
    live["seg"] = seg

    flog = open(os.path.join(folder, LOG_RECORDER), "a")
    ff = subprocess.Popen(fcmd, stdout=subprocess.PIPE, stderr=flog, stdin=subprocess.DEVNULL, start_new_session=True)
    src = "파일 " + args.input if args.input else ("시험 소리" if args.lavfi else SOURCE_NAME[args.source or "mic"] + "(맥 기본 기능)")
    print(f"듣는 중, 소리 입력: {src}. 끝내려면 Ctrl+C 또는 `record-kit stop`.", flush=True)
    live["start"] = now()
    state["phase"] = "listening"

    rd = ff.stdout
    fsz = FRAME * 2
    raw_q = queue.Queue()      # 읽는 스레드 → 처리 스레드. 읽기는 절대 막히지 않게 무제한 큐로 넘긴다

    def reader():
        """ffmpeg 출력만 읽어 큐에 넣는다. 처리(저장, 무음 감지, 자르기)가 느려도 파이프를 비우는 일은 멈추지 않는다."""
        fd = rd.fileno()
        got, saved = 0, 0.0
        while True:
            try:
                chunk = os.read(fd, 65536)
            except OSError:
                chunk = b""
            if args.input and chunk:
                got += len(chunk)
                if now() - saved >= 0.5:
                    saved = now()
                    write_json(in_pos_f, round(in_pos0 + got / 2 / SR, 2))
            if not chunk:
                if args.input:
                    write_json(in_pos_f, round(in_pos0 + got / 2 / SR, 2))
                raw_q.put(None)
                return
            live["chunk_at"] = now()          # 소리 입력에서 마지막으로 조각이 온 시각(소리 입력 미연결 칩용)
            raw_q.put((now(), chunk))

    def processor():
        buf = b""
        while True:
            item = raw_q.get()
            if item is None:
                state["eof"] = True
                return
            t, chunk = item
            backlog = now() - t
            if store.max_backlog < backlog:
                store.max_backlog = backlog
            store.add(chunk, t)
            buf += chunk
            n = len(buf) // fsz
            for k in range(n):
                end_t = t - (len(buf) - (k + 1) * fsz) / 2 / SR     # 이 프레임이 끝난 벽시계(조각을 받은 시각에서 뒤 남은 길이를 뺌)
                seg.feed(buf[k * fsz:(k + 1) * fsz], end_t)
            buf = buf[n * fsz:]

    state["eof"] = False
    rt = threading.Thread(target=reader, daemon=True)
    rt.start()
    pt = threading.Thread(target=processor, daemon=True)
    pt.start()
    while not state["stop"] and not state["eof"]:
        time.sleep(0.2)

    # 마무리: 입력을 끊고, 남은 조각을 처리한다
    state["phase"] = "ending"
    if ff.poll() is None:
        ff.terminate()
    rt.join(timeout=2)
    raw_q.put(None)
    pt.join(timeout=30)       # 큐에 남은 소리를 마저 처리
    seg.flush()
    q.put(None)
    wt.join(timeout=60)
    print(f"[{hms(now())}] 녹음을 멈췄습니다.", flush=True)
    store.close()
    if repass_on:
        # 남은 구간(아직 큐에 안 오른 것 포함)을 마저 재전사하고 끝낸다
        last_i = (store.total - 1) // store.n if store.total else -1
        for i in range(store.next_chunk, last_i + 1):
            rq.put(i)
        rq.put(None)
        print("남은 구간 재전사 중… 끝나면 종료합니다.", flush=True)
        rt2.join(timeout=900)
        if not args.keep_audio:
            store.drop_before(10 ** 6)
            try:
                os.rmdir(store.dir)
            except OSError:
                pass
    else:
        print(f"녹음 저장됨(재전사 꺼짐): {store.dir}", flush=True)
    latlog.close()
    rlog.close()
    state["phase"] = "done"
    write_status()
    cleanup()
    return 0


def stop_recorder():
    if not os.path.isfile(PIDFILE):
        print("돌고 있는 녹음이 없습니다.")
        return 0
    pid = int(open(PIDFILE).read().strip())
    try:
        cmdline = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True).stdout
    except Exception:
        cmdline = ""
    if "main.py" not in cmdline or "record" not in cmdline:
        print(f"PID {pid}는 record-kit record가 아니라서 건드리지 않습니다. 낡은 PID 파일을 지웁니다.")
        os.remove(PIDFILE)
        return 0
    os.kill(pid, signal.SIGTERM)
    print("녹음을 멈추는 중…", flush=True)
    for _ in range(600):
        time.sleep(0.3)
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            print("녹음을 멈췄습니다.")
            return 0
    print("3분 안에 끝나지 않았습니다. PID", pid, file=sys.stderr)
    return 1
