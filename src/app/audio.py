"""소리 자르기(무음 감지)와 녹음 소리 저장."""
import argparse, shutil, collections, datetime, io, json, os, re, shlex, signal, socket, subprocess
import sys, threading, queue, time, uuid, wave, urllib.request, math, unicodedata
import numpy as np

from common import SR, hms, read_json, read_lines, write_json
from paths import AUDIO_DIR

FRAME = 480                 # 30ms
FR_SEC = FRAME / SR
PREROLL = 0.30              # 말 시작 앞쪽에 붙이는 여유(초)
END_SIL = 0.50              # MIN_SEG를 넘긴 뒤 이만큼 조용하면 자른다
LONG_SIL = 3.0              # MIN_SEG 전이라도 이만큼 조용하면 말이 멈춘 것으로 보고 자른다
MIN_SEG = 15.0              # 이보다 짧은 동안에는 잠깐 쉬어도 자르지 않는다
MIN_SPEECH = 0.35           # 말소리가 이보다 짧으면 버린다
MAX_SEG = 20.0              # 이보다 길어지면 가장 조용한 지점에서 강제로 자른다
CUT_WINDOW = 5.0            # 강제 자를 때 뒤쪽 이 구간에서 가장 조용한 지점을 찾는다
MIN_ABS = 120               # 마이크 잡음 바닥 하한(RMS, 16비트 기준)
BORDER = 220                # 말소리 판정 하한
THR_CAP = 700               # 말소리 판정 문턱 상한


class Segmenter:
    """30ms 프레임을 받아 문장 단위 조각을 내보낸다."""

    def __init__(self, emit, cfg=None):
        self.emit = emit
        # 자르기 설정: 기본은 실시간용 상수, 회의 뒤 다시 받아쓰기는 cfg로 바꿔 쓴다
        self.c = {**dict(END_SIL=END_SIL, LONG_SIL=LONG_SIL, MIN_SEG=MIN_SEG, MAX_SEG=MAX_SEG, CUT_WINDOW=CUT_WINDOW), **(cfg or {})}
        self.recent = collections.deque(maxlen=int(10 / FR_SEC))   # 잡음 바닥 추정용
        self.pre = collections.deque(maxlen=int(PREROLL / FR_SEC))
        self.in_seg = False
        self.frames = []          # (pcm, rms)
        self.sil = 0
        self.speech_frames = 0
        self.t_start = 0.0
        self.t_last_speech = 0.0
        self.last_rms = 0.0       # 화면의 소리 막대용(다른 스레드가 읽기만 한다)
        self.last_thr = BORDER
        self.t_last_sound = 0.0   # 0이 아닌 소리가 마지막으로 들어온 시각
        self.t_last_voice = 0.0   # 말소리 기준(thr)을 넘는 소리가 마지막으로 들어온 시각(음성 미감지 칩용. 방 잡음은 기준을 넘지 않는다)

    def threshold(self):
        if len(self.recent) < 30:
            return BORDER
        floor = float(np.percentile(self.recent, 5))
        # 쉼 없이 길게 말해도 문턱이 말소리 위로 올라가지 않도록 상한을 둔다
        return min(THR_CAP, max(BORDER, floor * 3.0 + MIN_ABS))

    def feed(self, pcm, t):
        a = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
        rms = float(np.sqrt(np.mean(a * a))) if len(a) else 0.0
        thr = self.threshold()
        voiced = rms > thr
        self.recent.append(rms)
        self.last_rms, self.last_thr = rms, thr
        if rms > 2.0:
            self.t_last_sound = t
        if voiced:
            self.t_last_voice = t
        if not self.in_seg:
            self.pre.append((pcm, rms))
            if voiced:
                self.in_seg = True
                self.frames = list(self.pre)
                self.pre.clear()
                self.sil = 0
                self.speech_frames = 1
                self.t_start = t - len(self.frames) * FR_SEC
                self.t_last_speech = t
            return
        self.frames.append((pcm, rms))
        if voiced:
            self.sil = 0
            self.speech_frames += 1
            self.t_last_speech = t
        else:
            self.sil += 1
        quiet, dur = self.sil * FR_SEC, len(self.frames) * FR_SEC
        c = self.c
        if quiet >= c["LONG_SIL"] or (quiet >= c["END_SIL"] and dur >= c["MIN_SEG"]):
            self.finish()
        elif dur >= c["MAX_SEG"]:
            self.force_cut(t)

    def finish(self):
        if self.speech_frames * FR_SEC >= MIN_SPEECH:
            keep = self.frames[: len(self.frames) - max(0, self.sil - int(0.25 / FR_SEC))]
            self.emit(b"".join(f[0] for f in keep), self.t_start, self.t_last_speech)
        self.in_seg = False
        self.frames = []
        self.pre.clear()

    def force_cut(self, t):
        n = len(self.frames)
        w = int(self.c["CUT_WINDOW"] / FR_SEC)
        lo = n - w
        sm = [np.mean([f[1] for f in self.frames[max(0, i - 2): i + 3]]) for i in range(lo, n - 2)]
        cut = lo + int(np.argmin(sm)) + 1
        head, tail = self.frames[:cut], self.frames[cut:]
        self.emit(b"".join(f[0] for f in head), self.t_start, t - len(tail) * FR_SEC)
        self.frames = tail
        self.t_start = t - len(tail) * FR_SEC
        self.sil = 0
        self.speech_frames = sum(1 for f in tail if f[1] > self.threshold())

    def flush(self):
        if self.in_seg:
            self.finish()


OVERLAP = 3.0               # 재전사 구간 앞뒤로 겹쳐 읽는 초
DEFAULT_REPASS_MIN = 0.0         # 기본은 끔(2차 재생 시험에서 되풀이 고장). 녹음 저장은 따로 계속한다
CLOCK_TOL = 0.02             # 벽시계 대비 받은 샘플이 이만큼(2%) 모자라면 경고
CLOCK_EVERY = 60.0           # audio-clock.tsv에 남기는 간격(초)


def secs_of_day(hms_str):
    h, m, sec = hms_str.split(":")
    return int(h) * 3600 + int(m) * 60 + int(sec)


class AudioStore:
    """받은 소리를 구간 파일(audio/seg-NNN.pcm, 16kHz 16비트 모노 raw)로 나눠 저장한다."""

    def __init__(self, folder, seg_sec, overlap, on_ready, warn=None, take_dir=None):
        self.folder = folder
        self.warn = warn
        self.pts = []                        # (벽시계, 그때까지 받은 샘플 수), 샘플 위치를 벽시계로 바꾸는 표
        self.clk_f = None
        self.clk_last = None                 # 직전 기록 행의 (벽시계, 샘플)
        self.max_backlog = 0.0
        self.dir = take_dir or os.path.join(folder, AUDIO_DIR)
        os.makedirs(self.dir, exist_ok=True)
        write_json(os.path.join(self.dir, "take.json"), {"seg_sec": seg_sec})
        self.pts_f = None
        self.n = int(seg_sec * SR)           # 구간 하나의 샘플 수
        self.ov = int(overlap * SR)
        self.total = 0
        self.t0 = None                       # 첫 샘플을 받은 벽시계
        self.fh = None
        self.fh_idx = -1
        self.next_chunk = 0                  # 아직 재전사 요청을 안 낸 첫 구간
        self.on_ready = on_ready
        self.lock = threading.Lock()

    @classmethod
    def load(cls, d):
        """보정용: 저장된 녹음 폴더 하나를 읽기 전용으로 연다(구간 길이, 받은 샘플 수, 시각표)."""
        st = cls.__new__(cls)
        st.dir = d
        st.n = int((read_json(os.path.join(d, "take.json")) or {}).get("seg_sec", 600.0) * SR)
        st.total = sum(os.path.getsize(os.path.join(d, f)) for f in os.listdir(d) if f.startswith("seg-") and f.endswith(".pcm")) // 2
        st.pts = [(float(a), int(b)) for a, b in (l.split("\t") for l in read_lines(os.path.join(d, "pts.tsv")) if l.strip())]
        return st

    def path(self, i):
        return os.path.join(self.dir, f"seg-{i:03d}.pcm")

    def _pt(self, wall, sample):
        """시각표에 한 점을 더하고 pts.tsv에도 남긴다(보정이 샘플 위치를 벽시계로 바꿀 때 쓴다)."""
        self.pts.append((wall, sample))
        self.pts_f.write(f"{wall:.3f}\t{sample}\n")
        self.pts_f.flush()

    def add(self, data, t_now):
        with self.lock:
            if self.t0 is None:
                self.t0 = t_now - len(data) / 2 / SR     # 첫 조각의 시작 시각(받은 시각에서 조각 길이를 뺌)
                self.pts_f = open(os.path.join(self.dir, "pts.tsv"), "w")
                self._pt(self.t0, 0)
                self.clk_f = open(os.path.join(self.dir, "audio-clock.tsv"), "w")
                self.clk_f.write("time\twall_sec\tsamples_sec\tlost_cum_pct\tlost_interval_pct\tmax_backlog_sec\n")
                self.clk_last = (self.t0, 0)
            pos = 0
            while pos < len(data):
                idx = self.total // self.n
                if idx != self.fh_idx:
                    if self.fh:
                        self.fh.close()
                    self.fh = open(self.path(idx), "ab")
                    self.fh_idx = idx
                room = (idx + 1) * self.n - self.total
                take = min(room, (len(data) - pos) // 2)
                if take <= 0:
                    break
                self.fh.write(data[pos:pos + take * 2])
                pos += take * 2
                self.total += take
            if self.fh:
                self.fh.flush()
            self._clock(t_now)
            while self.total >= (self.next_chunk + 1) * self.n + self.ov:
                self.on_ready(self.next_chunk)
                self.next_chunk += 1

    def _clock(self, t_now):
        """벽시계 대 받은 샘플 수를 표에 쌓고, 1분마다 audio-clock.tsv에 한 줄 남긴다. 2%를 넘게 모자라면 경고."""
        if t_now - self.pts[-1][0] >= 5.0:
            self._pt(t_now, self.total)
        w0, s0 = self.clk_last
        if t_now - w0 < CLOCK_EVERY:
            return
        wall = t_now - self.t0
        got = self.total / SR
        cum = (1 - got / wall) * 100 if wall > 0 else 0.0
        iv_w = t_now - w0
        iv = (1 - (self.total - s0) / SR / iv_w) * 100 if iv_w > 0 else 0.0
        self.clk_f.write(f"{hms(t_now)}\t{wall:.1f}\t{got:.1f}\t{cum:.2f}\t{iv:.2f}\t{self.max_backlog:.2f}\n")
        self.clk_f.flush()
        self.clk_last = (t_now, self.total)
        self.max_backlog = 0.0
        if iv > CLOCK_TOL * 100 and self.warn:     # 지금 빠지고 있을 때만(앞에서 빠진 양이 쌓여 계속 울리지 않게)
            self.warn(f"소리 입력 미연결: 최근 {iv_w:.0f}s 중 {iv_w * iv / 100:.0f}s 못 받음", iv_w * iv / 100)

    def wall(self, sample):
        """샘플 위치(녹음 시작부터)를 벽시계 시각으로 바꾼다. 손실이 있어도 시각이 어긋나지 않게 표를 보간한다."""
        pts = self.pts
        if not pts:
            return 0.0
        if sample <= pts[0][1]:
            return pts[0][0] + (sample - pts[0][1]) / SR
        for (wa, sa), (wb, sb) in zip(pts, pts[1:]):
            if sa <= sample <= sb:
                return wb if sb == sa else wa + (sample - sa) / (sb - sa) * (wb - wa)
        wl, sl = pts[-1]
        return wl + (sample - sl) / SR

    def read(self, a, b):
        """샘플 위치 [a, b) 의 소리를 돌려준다."""
        out = []
        i = a // self.n
        while i * self.n < b:
            fp = self.path(i)
            if os.path.isfile(fp):
                lo = max(a, i * self.n) - i * self.n
                hi = min(b, (i + 1) * self.n) - i * self.n
                with open(fp, "rb") as f:
                    f.seek(lo * 2)
                    out.append(f.read((hi - lo) * 2))
            i += 1
        return b"".join(out)

    def drop_before(self, idx):
        """idx 번 구간보다 앞 파일을 지운다."""
        for i in range(idx):
            try:
                os.remove(self.path(i))
            except OSError:
                pass

    def close(self):
        with self.lock:
            if self.fh:
                self.fh.close()
                self.fh = None
            if self.clk_f:
                self.clk_f.close()
                self.clk_f = None
            if self.pts_f:
                self._pt(self.wall(self.total), self.total)
                self.pts_f.close()
                self.pts_f = None
