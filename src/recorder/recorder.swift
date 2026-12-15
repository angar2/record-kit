// record-kit 녹음기(recorder): 마이크, 컴퓨터 소리(스피커로 나가는 소리), 또는 마이크+컴퓨터를 섞어 16kHz 모노 s16le로 표준출력에 쓴다.
// 인자: [--mic | --system | --both | --none] [--ctl 파일] [초(0이면 끝없이)]. 기본 --mic.
// --none: 아무 소리도 받지 않고 무음만 쓴다(회의 창에서 마이크 음소거와 컴퓨터 소리 끔을 함께 고른 때. 녹음 시계는 계속 간다).
// --ctl 파일: 녹음 중에 소리를 바꾸는 통로. 첫 줄은 소리(mic, system, both, none), 둘째 줄은 마이크 장치 UID(비면 맥 기본 마이크).
// 바뀌면 0.5초 안에 그 소리·마이크로 갈아끼운다(녹음기와 받아쓰기는 끊지 않는다). 회의 창의 소리 버튼이 이 파일을 고친다.
// 고른 마이크가 사라지면(이어폰 빼기, 아이폰이 멀어짐) 맥 기본 마이크로 넘어가고, 다시 나타나면 되돌아간다.
// --list-mics: 쓸 수 있는 마이크를 "UID<탭>이름" 줄로 쓰고 끝낸다. 맥 기본 마이크 줄은 앞에 "*"를 붙인다(권한 필요 없음).
// 컴퓨터 소리는 Core Audio 프로세스 탭(macOS 14.2+)으로 받는다. 화면 녹화 권한이 아니라 "시스템 오디오 녹음" 권한을 쓴다.
// 터미널(Ghostty 등)에 권한 설명이 없어 권한 창이 뜨지 않는 문제를 피하려고, --system·--both는 자기 자신을
// "책임 앱 넘기기(disclaim)"로 다시 띄워 이 프로그램이 직접 권한을 받게 한다(권한 설명은 실행 파일에 넣은 Info.plist).
// --ctl이 있으면 녹음 중에 컴퓨터 소리로 바뀔 수 있으므로 --mic이어도 넘기기를 한다(마이크 권한도 이 프로그램이 받는다).
import AVFoundation
import CoreAudio
import Foundation

let clockFmt: DateFormatter = { let f = DateFormatter(); f.dateFormat = "HH:mm:ss"; return f }()
func say(_ s: String) { FileHandle.standardError.write(("[\(clockFmt.string(from: Date()))] " + s + "\n").data(using: .utf8)!) }

var mode = "mic"
var seconds = 0.0
var ctlPath: String? = nil
var listMics = false
let MODES = ["mic", "system", "both", "none"]
do {
    var it = CommandLine.arguments.dropFirst().makeIterator()
    while let a = it.next() {
        switch a {
        case "--mic": mode = "mic"
        case "--system": mode = "system"
        case "--both": mode = "both"
        case "--none": mode = "none"
        case "--ctl": ctlPath = it.next()
        case "--list-mics": listMics = true
        default: seconds = Double(a) ?? 0
        }
    }
}

// ── 0. 마이크 장치 목록 (Core Audio) ──
func propAddr(_ sel: AudioObjectPropertySelector, _ scope: AudioObjectPropertyScope = kAudioObjectPropertyScopeGlobal) -> AudioObjectPropertyAddress {
    AudioObjectPropertyAddress(mSelector: sel, mScope: scope, mElement: kAudioObjectPropertyElementMain)
}
func devString(_ d: AudioObjectID, _ sel: AudioObjectPropertySelector) -> String {
    var a = propAddr(sel)
    var v: CFString = "" as CFString
    var size = UInt32(MemoryLayout<CFString>.size)
    return AudioObjectGetPropertyData(d, &a, 0, nil, &size, &v) == noErr ? v as String : ""
}
func defaultInput() -> AudioObjectID {
    var a = propAddr(kAudioHardwarePropertyDefaultInputDevice)
    var d = AudioObjectID(kAudioObjectUnknown)
    var size = UInt32(MemoryLayout<AudioObjectID>.size)
    AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &a, 0, nil, &size, &d)
    return d
}
/// 입력 채널이 있는 장치(마이크). 이 프로그램이 만드는 컴퓨터 소리 묶음 장치는 뺀다
func inputDevices() -> [(id: AudioObjectID, uid: String, name: String)] {
    var a = propAddr(kAudioHardwarePropertyDevices)
    var size: UInt32 = 0
    guard AudioObjectGetPropertyDataSize(AudioObjectID(kAudioObjectSystemObject), &a, 0, nil, &size) == noErr else { return [] }
    var ids = [AudioObjectID](repeating: 0, count: Int(size) / MemoryLayout<AudioObjectID>.size)
    guard AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &a, 0, nil, &size, &ids) == noErr else { return [] }
    var res: [(id: AudioObjectID, uid: String, name: String)] = []
    for d in ids {
        var sa = propAddr(kAudioDevicePropertyStreams, kAudioObjectPropertyScopeInput)
        var ss: UInt32 = 0
        guard AudioObjectGetPropertyDataSize(d, &sa, 0, nil, &ss) == noErr, ss > 0 else { continue }
        let name = devString(d, kAudioObjectPropertyName)
        if name == "record-kit-system-audio" { continue }
        res.append((d, devString(d, kAudioDevicePropertyDeviceUID), name))
    }
    return res
}
if listMics {
    let def = defaultInput()
    for m in inputDevices() { print((m.id == def ? "*" : "") + m.uid + "\t" + m.name) }
    exit(0)
}

// ── 1. 책임 앱 넘기기: 부모는 자식을 띄우고 신호만 넘긴 뒤 자식의 끝을 기다린다 ──
var childPid: pid_t = 0
if (mode != "mic" || ctlPath != nil) && getenv("AUDIOCAP_CHILD") == nil {
    typealias DisclaimFn = @convention(c) (UnsafeMutablePointer<posix_spawnattr_t?>, Int32) -> Int32
    var attr: posix_spawnattr_t? = nil
    posix_spawnattr_init(&attr)
    if let sym = dlsym(UnsafeMutableRawPointer(bitPattern: -2), "responsibility_spawnattrs_setdisclaim") {
        _ = unsafeBitCast(sym, to: DisclaimFn.self)(&attr, 1)
    } else {
        say("책임 앱 넘기기를 쓸 수 없어 그대로 띄웁니다")
    }
    setenv("AUDIOCAP_CHILD", "1", 1)
    let exe = Bundle.main.executablePath ?? CommandLine.arguments[0]
    var cargs: [UnsafeMutablePointer<CChar>?] = CommandLine.arguments.map { strdup($0) }
    cargs.append(nil)
    let rc = posix_spawn(&childPid, exe, nil, &attr, cargs, environ)
    if rc != 0 { say("다시 띄우기 실패: \(rc)"); exit(1) }
    signal(SIGTERM) { _ in kill(childPid, SIGTERM) }
    signal(SIGINT) { _ in kill(childPid, SIGTERM) }
    var status: Int32 = 0
    while waitpid(childPid, &status, 0) < 0 && errno == EINTR {}
    exit((status & 0x7f) == 0 ? (status >> 8) & 0xff : 1)
}

// ── 2. 출력: 소리 하나면 그대로, 둘이면 같은 길이만큼 더해서 쓴다 ──
let out = FileHandle.standardOutput
let outFmt = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 16000, channels: 1, interleaved: true)!
let mixLock = NSLock()
var pend: [[Int16]] = [[], []]          // 0 = 마이크, 1 = 컴퓨터
var frames: [Int64] = [0, 0]
// 컴퓨터 소리 탭은 맥에서 아무 소리도 안 나면 조각을 하나도 주지 않는다(2026-12-13 실측: 재생 없이 6초에 0프레임).
// 그러면 녹음이 흐른 시간보다 짧아지므로, 컴퓨터 소리만 받거나 아무 소리도 받지 않을 때(none) 모자란 만큼 무음을 채운다(아래 filler)
var filled: Int64 = 0
// 소리를 바꾸는 동안(옛 장치 끄기~새 장치 첫 조각) 흐른 시간은 아무것도 안 나가 녹음이 그만큼 짧아진다(2026-12-14 실측: 한 번에 0.05~0.15초).
// 바꾸기 직전의 뒤처짐(흐른 시간 - 내보낸 소리)을 적어 두고, 새 소리의 첫 조각이 오면 늘어난 뒤처짐만큼 무음을 먼저 내보낸다
let launch = Date()
var wrote: Int64 = 0                 // 지금까지 내보낸 표본 수(실제 소리 + 채운 무음)
var lagBefore: Double? = nil         // 바꾸기 직전의 뒤처짐(초), 새 마이크 조각을 기다리는 동안만 값이 있다
func lagNow(_ upcoming: Int) -> Double { Date().timeIntervalSince(launch) - Double(upcoming) / 16000 - Double(wrote) / 16000 }
func put(_ a: [Int16]) { a.withUnsafeBufferPointer { out.write(Data(buffer: $0)) }; wrote += Int64(a.count) }

func emit(_ src: Int, _ samples: [Int16]) {
    mixLock.lock(); defer { mixLock.unlock() }
    if mode == "none" || (mode == "mic" && src == 1) || (mode == "system" && src == 0) { return }   // 바꾸는 중 꺼지는 쪽의 마지막 조각은 버린다
    frames[src] += Int64(samples.count)
    if let lb = lagBefore {
        lagBefore = nil
        let gap = Int((lagNow(samples.count) - lb) * 16000)
        if gap > 0 && gap <= 32000 { put([Int16](repeating: 0, count: gap)); filled += Int64(gap) }
    }
    if mode != "both" {
        put(samples)
        return
    }
    pend[src] += samples
    var n = min(pend[0].count, pend[1].count)
    // 한쪽이 1초 넘게 끊기면 다른 쪽만이라도 흘린다(빈 쪽은 무음으로 본다)
    let other = 1 - src
    if pend[src].count - pend[other].count > 16000 {
        pend[other] += [Int16](repeating: 0, count: pend[src].count - pend[other].count - 8000)
        n = min(pend[0].count, pend[1].count)
    }
    if n == 0 { return }
    var mixed = [Int16](repeating: 0, count: n)
    for i in 0..<n {
        let v = Int32(pend[0][i]) + Int32(pend[1][i])
        mixed[i] = Int16(clamping: v)
    }
    pend[0].removeFirst(n); pend[1].removeFirst(n)
    put(mixed)
}

final class Resampler {
    let conv: AVAudioConverter
    let inRate: Double
    init?(_ from: AVAudioFormat) {
        guard let c = AVAudioConverter(from: from, to: outFmt) else { return nil }
        conv = c; inRate = from.sampleRate
    }
    func run(_ buf: AVAudioPCMBuffer) -> [Int16] {
        let cap = AVAudioFrameCount(Double(buf.frameLength) * 16000 / inRate) + 32
        guard let ob = AVAudioPCMBuffer(pcmFormat: outFmt, frameCapacity: cap) else { return [] }
        var fed = false
        var err: NSError?
        conv.convert(to: ob, error: &err) { _, status in
            if fed { status.pointee = .noDataNow; return nil }
            fed = true; status.pointee = .haveData; return buf
        }
        guard ob.frameLength > 0, let p = ob.int16ChannelData else { return [] }
        return Array(UnsafeBufferPointer(start: p[0], count: Int(ob.frameLength)))
    }
}

// ── 3. 마이크: AVAudioEngine 방식(AVAudioEngine). 고른 장치가 있으면 그 장치, 없거나 사라졌으면 맥 기본 마이크 ──
var engine = AVAudioEngine()
var micUID = ""                                  // 고른 마이크(빈 글자 = 맥 기본 마이크)
var micDev = AudioObjectID(kAudioObjectUnknown)  // 지금 받고 있는 장치
var micAsked = AudioObjectID(kAudioObjectUnknown)  // 마지막으로 고르려 한 장치(고르기가 실패해도 같은 장치로 거듭 다시 잡지 않게)
var missSaid = ""
func wantedMic() -> AudioObjectID {
    if !micUID.isEmpty {
        if let m = inputDevices().first(where: { $0.uid == micUID }) { missSaid = ""; return m.id }
        if missSaid != micUID { missSaid = micUID; say("고른 마이크가 지금 없어 맥 기본 마이크로 받습니다(나타나면 되돌아갑니다)") }
    }
    return defaultInput()
}
func startMic() {
    if engine.isRunning { return }
    engine = AVAudioEngine()                     // 장치마다 형식이 달라 엔진을 새로 만든다
    let input = engine.inputNode
    var dev = wantedMic()
    micAsked = dev
    var cur = AudioObjectID(kAudioObjectUnknown)
    var csz = UInt32(MemoryLayout<AudioObjectID>.size)
    if let au = input.audioUnit {
        AudioUnitGetProperty(au, kAudioOutputUnitProperty_CurrentDevice, kAudioUnitScope_Global, 0, &cur, &csz)
    }
    // 새 엔진은 맥 기본 마이크에 붙어 있다. 같은 장치를 다시 고르면 실패('nope')가 나므로 다를 때만 고른다
    if dev != kAudioObjectUnknown, dev != cur, let au = input.audioUnit {
        let st = AudioUnitSetProperty(au, kAudioOutputUnitProperty_CurrentDevice, kAudioUnitScope_Global, 0,
                                      &dev, UInt32(MemoryLayout<AudioObjectID>.size))
        if st != noErr { say("마이크 장치 고르기 실패: \(st) (맥 기본 마이크로 받습니다)"); dev = cur }
    }
    let inFmt = input.outputFormat(forBus: 0)
    guard inFmt.sampleRate > 0, let rs = Resampler(inFmt) else { say("마이크 변환기 생성 실패"); exit(1) }
    say("마이크: \(devString(dev, kAudioObjectPropertyName)) \(inFmt)")
    input.installTap(onBus: 0, bufferSize: 4800, format: inFmt) { buf, _ in emit(0, rs.run(buf)) }
    do { try engine.start() } catch { say("마이크 시작 실패: \(error)"); exit(1) }
    micDev = dev
}

// ── 4. 컴퓨터 소리: 전체 출력 탭 → 비공개 묶음 장치 → 입력 콜백 ──
var tapID = AudioObjectID(kAudioObjectUnknown)
var aggID = AudioObjectID(kAudioObjectUnknown)
var procID: AudioDeviceIOProcID?
var dbgCount = 0

func getProp<T>(_ obj: AudioObjectID, _ sel: AudioObjectPropertySelector, _ value: inout T) -> OSStatus {
    var addr = AudioObjectPropertyAddress(mSelector: sel, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
    var size = UInt32(MemoryLayout<T>.size)
    return AudioObjectGetPropertyData(obj, &addr, 0, nil, &size, &value)
}

func startSystem() {
    // 시험용: AUDIOCAP_EXCLUDE_PIDS="123,456" 이면 그 프로그램 소리는 빼고 받는다(예: 시험 중 다른 앱이 내는 소리)
    var excl: [AudioObjectID] = []
    for t in (ProcessInfo.processInfo.environment["AUDIOCAP_EXCLUDE_PIDS"] ?? "").split(separator: ",") {
        guard var pid = pid_t(t.trimmingCharacters(in: .whitespaces)) else { continue }
        var addr = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyTranslatePIDToProcessObject,
                                              mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
        var obj = AudioObjectID(kAudioObjectUnknown)
        var size = UInt32(MemoryLayout<AudioObjectID>.size)
        if AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &addr, UInt32(MemoryLayout<pid_t>.size), &pid, &size, &obj) == noErr,
           obj != kAudioObjectUnknown { excl.append(obj) }
    }
    if !excl.isEmpty { say("소리를 뺄 프로그램: \(excl.count)개") }
    let desc = CATapDescription(stereoGlobalTapButExcludeProcesses: excl)
    desc.uuid = UUID()
    desc.isPrivate = true
    desc.muteBehavior = .unmuted
    var st = AudioHardwareCreateProcessTap(desc, &tapID)
    guard st == noErr else { say("컴퓨터 소리 탭 만들기 실패: \(st) (시스템 오디오 녹음 권한을 확인하세요)"); exit(1) }

    var outDev = AudioObjectID(kAudioObjectUnknown)
    st = getProp(AudioObjectID(kAudioObjectSystemObject), kAudioHardwarePropertyDefaultSystemOutputDevice, &outDev)
    guard st == noErr else { say("기본 출력 장치를 찾지 못함: \(st)"); exit(1) }
    var outUID: CFString = "" as CFString
    st = getProp(outDev, kAudioDevicePropertyDeviceUID, &outUID)
    guard st == noErr else { say("출력 장치 UID를 읽지 못함: \(st)"); exit(1) }

    let dict: [String: Any] = [
        kAudioAggregateDeviceNameKey: "record-kit-system-audio",
        kAudioAggregateDeviceUIDKey: UUID().uuidString,
        kAudioAggregateDeviceMainSubDeviceKey: outUID as String,
        kAudioAggregateDeviceIsPrivateKey: true,
        kAudioAggregateDeviceIsStackedKey: false,
        kAudioAggregateDeviceTapAutoStartKey: true,
        kAudioAggregateDeviceSubDeviceListKey: [[kAudioSubDeviceUIDKey: outUID as String]],
        kAudioAggregateDeviceTapListKey: [[kAudioSubTapDriftCompensationKey: true,
                                          kAudioSubTapUIDKey: desc.uuid.uuidString]],
    ]
    st = AudioHardwareCreateAggregateDevice(dict as CFDictionary, &aggID)
    guard st == noErr else { say("묶음 장치 만들기 실패: \(st)"); exit(1) }

    var asbd = AudioStreamBasicDescription()
    st = getProp(tapID, kAudioTapPropertyFormat, &asbd)
    guard st == noErr, let tapFmt = AVAudioFormat(streamDescription: &asbd) else { say("탭 형식을 읽지 못함: \(st)"); exit(1) }
    guard let rs = Resampler(tapFmt) else { say("컴퓨터 소리 변환기 생성 실패"); exit(1) }
    say("컴퓨터 소리 형식: \(tapFmt)")

    st = AudioDeviceCreateIOProcIDWithBlock(&procID, aggID, nil) { _, inData, _, _, _ in
        if getenv("AUDIOCAP_DEBUG") != nil && dbgCount < 3 {
            dbgCount += 1
            let abl = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: inData))
            say("콜백: 버퍼 \(abl.count)개 " + abl.map { "ch\($0.mNumberChannels) \($0.mDataByteSize)B" }.joined(separator: ", "))
        }
        // 콜백이 끝나면 장치가 이 메모리를 다시 쓴다. 변환기는 앞뒤 표본을 붙잡아 두므로 반드시 복사본을 넘긴다
        // (복사 없이 넘기면 몇 초 뒤부터 소리가 잡음으로 깨졌다, 2026-12-13 실측)
        let src = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: inData))
        guard src.count > 0, let p = src[0].mData else { return }
        let bpf = Int(tapFmt.streamDescription.pointee.mBytesPerFrame)
        let n = Int(src[0].mDataByteSize) / max(bpf, 1)
        guard n > 0, let buf = AVAudioPCMBuffer(pcmFormat: tapFmt, frameCapacity: AVAudioFrameCount(n)) else { return }
        buf.frameLength = AVAudioFrameCount(n)
        let dst = UnsafeMutableAudioBufferListPointer(buf.mutableAudioBufferList)
        memcpy(dst[0].mData, p, n * bpf)
        for i in 1..<min(src.count, dst.count) where src[i].mData != nil {   // 채널이 버퍼마다 따로인 형식이면 나머지도 복사
            memcpy(dst[i].mData, src[i].mData, min(Int(src[i].mDataByteSize), n * bpf))
        }
        emit(1, rs.run(buf))
    }
    guard st == noErr else { say("입력 콜백 만들기 실패: \(st)"); exit(1) }
    st = AudioDeviceStart(aggID, procID)
    guard st == noErr else { say("컴퓨터 소리 시작 실패: \(st)"); exit(1) }
}

func stopMic() {
    if engine.isRunning { engine.stop() }
    engine.inputNode.removeTap(onBus: 0)
}

func stopSystem() {
    if aggID != kAudioObjectUnknown {
        if let p = procID { AudioDeviceStop(aggID, p); AudioDeviceDestroyIOProcID(aggID, p) }
        AudioHardwareDestroyAggregateDevice(aggID)
    }
    if tapID != kAudioObjectUnknown { AudioHardwareDestroyProcessTap(tapID) }
    procID = nil; aggID = AudioObjectID(kAudioObjectUnknown); tapID = AudioObjectID(kAudioObjectUnknown)
}

// ── 5. 녹음 중 소리 바꾸기: 빠지는 쪽을 먼저 끄고, 섞던 조각을 비운 뒤, 새로 필요한 쪽을 켠다 ──
func switchMode(_ to: String) {
    let from = mode
    if from == to { return }
    mixLock.lock(); let t0 = Date(); var lb = lagNow(0); mixLock.unlock()
    let micOn = { (m: String) in m == "mic" || m == "both" }
    let sysOn = { (m: String) in m == "system" || m == "both" }
    if micOn(from) && !micOn(to) { stopMic() }
    if sysOn(from) && !sysOn(to) { stopSystem() }
    // 마이크가 들어가는 쪽은 새 마이크가 첫 조각을 줄 때까지의 빈 시간도 첫 조각에서 lagBefore로 맞춘다
    mixLock.lock()
    if from == "both" {   // 섞다 남은 조각(한쪽이 앞선 만큼)은 버리지 않고 빈 쪽을 무음으로 보고 내보낸다
        let k = max(pend[0].count, pend[1].count)
        if k > 0 {
            let a0 = pend[0] + [Int16](repeating: 0, count: k - pend[0].count), a1 = pend[1] + [Int16](repeating: 0, count: k - pend[1].count)
            put((0..<k).map { Int16(clamping: Int32(a0[$0]) + Int32(a1[$0])) })
        }
        lb = lagNow(0) - Date().timeIntervalSince(t0)   // 둘 다일 때 lb에는 섞으려고 쥐고 있던 조각이 끼어 있어, 내보낸 뒤 기준으로 다시 잰다
    }
    // 옛 장치를 끄는 동안 늘어난 뒤처짐(끄기 직전 장치 안에 남아 있던 조각 포함)을 무음으로 메워 바꾸기 전 뒤처짐으로 되돌린다
    let gap = Int((lagNow(0) - lb) * 16000)
    if gap > 0 && gap <= 32000 { put([Int16](repeating: 0, count: gap)); filled += Int64(gap) }
    mode = to; pend = [[], []]
    lagBefore = (to == "mic" || to == "both") ? lb : nil; mixLock.unlock()
    if !micOn(from) && micOn(to) { startMic() }
    if !sysOn(from) && sysOn(to) { startSystem() }
    say("소리 바꿈: \(from) → \(to)")
}

func readCtl() -> (mode: String, mic: String)? {
    guard let p = ctlPath, let s = try? String(contentsOfFile: p, encoding: .utf8) else { return nil }
    let ls = s.components(separatedBy: "\n").map { $0.trimmingCharacters(in: .whitespaces) }
    guard MODES.contains(ls[0]) else { return nil }
    return (ls[0], ls.count > 1 ? ls[1] : "")
}

/// 마이크를 다시 잡는다: 고른 마이크가 바뀌었거나, 그 장치가 사라졌다 돌아왔거나, 맥 기본 마이크가 바뀌었거나, 엔진이 멈췄을 때
func checkMic() {
    guard mode == "mic" || mode == "both" else { return }
    let want = wantedMic()
    if want == micAsked && engine.isRunning { return }
    let old = devString(micDev, kAudioObjectPropertyName)
    mixLock.lock(); lagBefore = lagNow(0); mixLock.unlock()   // 다시 잡는 동안 빈 시간은 첫 조각에서 무음으로 메운다
    stopMic()
    mixLock.lock(); pend[0] = []; mixLock.unlock()
    startMic()
    say("마이크 바꿈: \(old) → \(devString(micDev, kAudioObjectPropertyName))")
}

func finish() -> Never {
    stopMic()
    stopSystem()
    say("받은 프레임(16kHz): 마이크 \(frames[0]), 컴퓨터 \(frames[1]), 채운 무음 \(filled)")
    exit(0)
}

if let c = readCtl() { micUID = c.mic }
if mode == "mic" || mode == "both" { startMic() }
if mode == "system" || mode == "both" { startSystem() }

signal(SIGTERM, SIG_IGN); signal(SIGINT, SIG_IGN); signal(SIGPIPE, SIG_DFL)
var ctlTimer: DispatchSourceTimer? = nil
let sTerm = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
sTerm.setEventHandler { finish() }; sTerm.resume()
let sInt = DispatchSource.makeSignalSource(signal: SIGINT, queue: .main)
sInt.setEventHandler { finish() }; sInt.resume()
let filler = DispatchSource.makeTimerSource(queue: .global())
filler.schedule(deadline: .now() + 0.1, repeating: 0.1)
filler.setEventHandler {
    // 녹음 길이를 실제 흐른 시간(녹음기를 띄운 때부터)에 맞춘다: 내보낸 소리 + 섞으려고 쥐고 있는 조각이 흐른 시간보다
    // 컴퓨터 소리만·음소거면 0.15초, 마이크가 들어가면 0.5초 넘게 모자랄 때 모자란 만큼 무음을 채운다.
    // 컴퓨터 소리 탭은 소리가 없으면 조각을 안 주고, 에어팟은 통화용↔음악용으로 바뀌는 1~3초 동안 소리가 끊긴다(2026-12-14 실측)
    mixLock.lock(); defer { mixLock.unlock() }
    let held = Double(max(pend[0].count, pend[1].count)) / 16000
    let need = lagNow(0) - held
    if need < ((mode == "system" || mode == "none") ? 0.15 : 0.5) { return }
    let n = Int(need * 16000)
    if mode == "both" {   // 섞는 중이면 두 쪽 모두의 앞에 무음을 넣어야 순서가 맞다
        let z = [Int16](repeating: 0, count: n)
        pend[0] = z + pend[0]; pend[1] = z + pend[1]
        let k = min(pend[0].count, pend[1].count)
        if k > 0 { put((0..<k).map { Int16(clamping: Int32(pend[0][$0]) + Int32(pend[1][$0])) }); pend[0].removeFirst(k); pend[1].removeFirst(k) }
    } else {
        put([Int16](repeating: 0, count: n))
    }
    filled += Int64(n)
}
filler.resume()
if ctlPath != nil {
    let poll = DispatchSource.makeTimerSource(queue: .main)
    poll.schedule(deadline: .now() + 0.5, repeating: 0.5)
    poll.setEventHandler {
        if let c = readCtl() {
            micUID = c.mic
            if c.mode != mode { switchMode(c.mode) }
        }
        checkMic()
    }
    poll.resume()
    ctlTimer = poll
}
if seconds > 0 {
    DispatchQueue.main.asyncAfter(deadline: .now() + seconds) { finish() }
}
dispatchMain()
