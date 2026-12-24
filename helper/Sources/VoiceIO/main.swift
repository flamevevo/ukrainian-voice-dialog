// Мікрофон із прибиранням луни, відтворення, детектор голосу й розпізнавання.
// Протокол: рядки JSON на stdin (команди) і stdout (події).
import AVFoundation
import FluidAudio
import Foundation

setvbuf(stdout, nil, _IOLBF, 0)
let outLock = NSLock()
func emit(_ o: [String: Any]) {
    guard let d = try? JSONSerialization.data(withJSONObject: o) else { return }
    outLock.lock(); FileHandle.standardOutput.write(d + Data([10])); outLock.unlock()
}
func argument(_ n: String) -> String? {
    let a = CommandLine.arguments
    guard let i = a.firstIndex(of: n), i + 1 < a.count else { return nil }
    return a[i + 1]
}

// MARK: Відтворення

protocol Output: AnyObject {
    func play(_ s: [Float], id: Int)
    func duck(_ on: Bool)
    func pause()
    func resume()
    func stop()
}

/// Без звукової карти: «грає» за годинником, для перевірок.
final class ClockOutput: Output {
    private let q = DispatchQueue(label: "clock")
    private var items: [(Int, Double)] = []
    private var paused = false
    private var timer: DispatchSourceTimer?
    init() {
        let t = DispatchSource.makeTimerSource(queue: q)
        t.schedule(deadline: .now(), repeating: 0.02)
        t.setEventHandler { [unowned self] in
            guard !paused, !items.isEmpty else { return }
            items[0].1 -= 0.02
            if items[0].1 <= 0 { emit(["ev": "played", "id": items.removeFirst().0]) }
        }
        t.resume(); timer = t
    }
    func play(_ s: [Float], id: Int) { q.async { self.items.append((id, Double(s.count) / 24000)) } }
    func duck(_ on: Bool) {}
    func pause() { q.async { self.paused = true } }
    func resume() { q.async { self.paused = false } }
    func stop() { q.async { self.items = []; self.paused = false } }
}

final class LiveAudio: Output {
    private var engine = AVAudioEngine()
    private var player = AVAudioPlayerNode()
    private let format = AVAudioFormat(standardFormatWithSampleRate: 24000, channels: 1)!
    private let q = DispatchQueue(label: "audio")
    private var generation = 0
    private var pending: [(Int, [Float])] = []
    private var paused = false
    private let onMic: ([Float]) -> Void
    private var observer: NSObjectProtocol?

    private let heardLock = NSLock()
    private var heard = 0

    init(onMic: @escaping ([Float]) -> Void) throws {
        self.onMic = onMic
        try startAny()
        watch(tries: 3)
    }

    /// Частота динаміків має збігатися з частотою обробки голосу, інакше macOS відмовляє (−10875).
    private func startAny() throws {
        var last: Error?
        for rate in [48000.0, 44100, 24000, 16000] {
            do { return try start(rate: rate) } catch {
                last = error
                if let observer { NotificationCenter.default.removeObserver(observer) }
                engine.inputNode.removeTap(onBus: 0); engine.stop()
            }
        }
        throw last!
    }

    /// Звук запустився, а мікрофон мовчить: піднімаємо наново.
    private func watch(tries: Int) {
        heardLock.withLock { heard = 0 }
        q.asyncAfter(deadline: .now() + 2) { [weak self] in
            guard let self else { return }
            let n = self.heardLock.withLock { self.heard }
            if n > 0 { return }
            if tries == 0 { emit(["ev": "error", "message": "Мікрофон не дає звуку"]); return }
            self.restart(); self.watch(tries: tries - 1)
        }
    }

    private func start(rate: Double) throws {
        engine = AVAudioEngine(); player = AVAudioPlayerNode()
        let input = engine.inputNode
        try input.setVoiceProcessingEnabled(true)
        input.voiceProcessingOtherAudioDuckingConfiguration = .init(enableAdvancedDucking: false, duckingLevel: .min)
        engine.attach(player)
        engine.connect(player, to: engine.mainMixerNode, format: format)
        engine.connect(engine.mainMixerNode, to: engine.outputNode,
                       format: AVAudioFormat(standardFormatWithSampleRate: rate, channels: 1)!)
        // Формат мікрофона читаємо лише тепер: з'єднання його змінює.
        let native = input.outputFormat(forBus: 0)
        guard native.sampleRate > 0, native.channelCount > 0 else {
            throw NSError(domain: "voice", code: 1, userInfo: [NSLocalizedDescriptionKey: "Мікрофон недоступний"])
        }
        // Обробка голосу може віддавати кілька каналів; очищений голос у першому.
        let mono = AVAudioFormat(standardFormatWithSampleRate: native.sampleRate, channels: 1)!
        let target = AVAudioFormat(standardFormatWithSampleRate: 16000, channels: 1)!
        guard let converter = AVAudioConverter(from: mono, to: target) else {
            throw NSError(domain: "voice", code: 2, userInfo: [NSLocalizedDescriptionKey: "Непідтримуваний формат мікрофона"])
        }
        input.installTap(onBus: 0, bufferSize: 2048, format: native) { [weak self, onMic] buffer, _ in
            if let self { self.heardLock.withLock { self.heard += Int(buffer.frameLength) } }
            guard let source = buffer.floatChannelData, buffer.frameLength > 0,
                let one = AVAudioPCMBuffer(pcmFormat: mono, frameCapacity: buffer.frameLength)
            else { return }
            one.frameLength = buffer.frameLength
            memcpy(one.floatChannelData![0], source[0], Int(buffer.frameLength) * 4)
            let capacity = AVAudioFrameCount(Double(buffer.frameLength) * 16000 / mono.sampleRate) + 32
            guard let out = AVAudioPCMBuffer(pcmFormat: target, frameCapacity: capacity) else { return }
            var given = false
            converter.convert(to: out, error: nil) { _, status in
                if given { status.pointee = .noDataNow; return nil }
                given = true; status.pointee = .haveData; return one
            }
            if out.frameLength > 0 {
                onMic(Array(UnsafeBufferPointer(start: out.floatChannelData![0], count: Int(out.frameLength))))
            }
        }
        observer = NotificationCenter.default.addObserver(
            forName: .AVAudioEngineConfigurationChange, object: engine, queue: nil
        ) { [weak self] _ in self?.q.asyncAfter(deadline: .now() + 0.4) { self?.restart() } }
        engine.prepare()
        try engine.start()
        player.play()
    }

    /// Підключили навушники чи змінили мікрофон: піднімаємо звук наново.
    private func restart() {
        if let observer { NotificationCenter.default.removeObserver(observer) }
        engine.inputNode.removeTap(onBus: 0); engine.stop()
        generation += 1
        do {
            try startAny()
            let left = pending; pending = []
            for (id, s) in left { enqueue(s, id) }
            if paused { player.pause() }
        } catch { emit(["ev": "error", "message": "Звук: \(error.localizedDescription)"]) }
    }

    private func enqueue(_ s: [Float], _ id: Int) {
        guard let b = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(max(1, s.count))) else { return }
        b.frameLength = AVAudioFrameCount(s.count)
        s.withUnsafeBufferPointer { if let p = $0.baseAddress { memcpy(b.floatChannelData![0], p, s.count * 4) } }
        pending.append((id, s))
        let g = generation
        player.scheduleBuffer(b, completionCallbackType: .dataPlayedBack) { [weak self] _ in
            self?.q.async {
                guard let self, self.generation == g else { return }
                self.pending.removeAll { $0.0 == id }
                emit(["ev": "played", "id": id])
            }
        }
    }
    func play(_ s: [Float], id: Int) { q.async { self.enqueue(s, id) } }
    func duck(_ on: Bool) { q.async { self.player.volume = on ? 0.25 : 1 } }
    func pause() { q.async { self.paused = true; self.player.pause() } }
    func resume() { q.async { self.paused = false; self.player.volume = 1; self.player.play() } }
    func stop() {
        q.async {
            self.generation += 1; self.pending = []; self.paused = false
            self.player.stop(); self.player.volume = 1; self.player.play()
        }
    }
}

// MARK: Слухання

/// Ділить мікрофон на репліки. Рішення «думку завершено» ухвалює керівний процес.
actor Listener {
    let vad: VadManager
    let asr: AsrManager
    var state: VadStreamState
    var rest: [Float] = []
    var before: [[Float]] = []
    var speech: [Float] = []
    var active = false
    var voiced = 0
    var silent = 0
    var utterance = 0
    var asked = false
    let hop = 4096  // 256 мс
    let on: Float = 0.6
    let off: Float = 0.35

    init(vad: VadManager, asr: AsrManager) async {
        self.vad = vad; self.asr = asr
        state = await vad.makeStreamState()
    }

    func feed(_ s: [Float]) async {
        rest += s
        while rest.count >= hop {
            let chunk = Array(rest.prefix(hop)); rest.removeFirst(hop)
            await step(chunk)
        }
    }

    private func step(_ chunk: [Float]) async {
        guard let r = try? await vad.processStreamingChunk(chunk, state: state) else { return }
        state = r.state
        let p = r.probability
        if !active {
            before.append(chunk); if before.count > 3 { before.removeFirst() }
            guard p >= on else { return }
            active = true; voiced = 1; silent = 0; asked = false; utterance += 1
            speech = before.flatMap { $0 }; before = []
            emit(["ev": "voice", "u": utterance, "n": 1])
            return
        }
        speech += chunk
        if p >= off {
            if asked { emit(["ev": "more", "u": utterance]) }
            voiced += 1; silent = 0; asked = false
            emit(["ev": "voice", "u": utterance, "n": voiced])
        } else {
            silent += 1
            if !asked {
                asked = true
                let audio = speech, u = utterance
                let tail = audio.suffix(128_000)
                emit(["ev": "pause", "u": u, "voiced": voiced, "pcm": tail.withUnsafeBytes { Data($0) }.base64EncodedString()])
                Task { await self.transcribe(audio, u) }
            }
            emit(["ev": "silence", "u": utterance, "ms": silent * 256])
        }
    }

    private func transcribe(_ audio: [Float], _ u: Int) async {
        do {
            var padded = audio
            if padded.count < 24_000 { padded += [Float](repeating: 0, count: 24_000 - padded.count) }
            var d = TdtDecoderState.make(decoderLayers: await asr.decoderLayerCount)
            let started = Date()
            let r = try await asr.transcribe(padded, decoderState: &d, language: .ukrainian)
            emit(["ev": "text", "u": u, "len": audio.count, "text": r.text, "ms": Int(Date().timeIntervalSince(started) * 1000)])
        } catch { emit(["ev": "text", "u": u, "len": audio.count, "text": "", "error": "\(error)"]) }
    }

    /// Репліку прийнято: далі починається нова.
    func finish(_ u: Int) {
        guard u == utterance else { return }
        active = false; speech = []; before = []
    }
}

func samples(_ b64: String) -> [Float] {
    guard let d = Data(base64Encoded: b64) else { return [] }
    return d.withUnsafeBytes { Array($0.bindMemory(to: Float.self)) }
}

setenv("HF_HUB_DISABLE_TELEMETRY", "1", 1)
Task {
    do {
        let vad = try await VadManager(config: VadConfig(defaultThreshold: 0.6))
        let models = try await AsrModels.downloadAndLoad(version: .v3)
        let asr = AsrManager(config: .default)
        try await asr.loadModels(models)
        let listener = await Listener(vad: vad, asr: asr)
        let (stream, mic) = AsyncStream.makeStream(of: [Float].self)
        Task { for await s in stream { await listener.feed(s) } }

        let output: Output
        let file = argument("--file")
        if file != nil {
            output = ClockOutput()
        } else {
            guard await AVCaptureDevice.requestAccess(for: .audio) else {
                emit(["ev": "fatal", "message": "Немає доступу до мікрофона. Дозвольте його для Claude в Системних параметрах → Приватність і безпека → Мікрофон."])
                exit(2)
            }
            output = try LiveAudio { mic.yield($0) }
        }
        Thread.detachNewThread {
            while let line = readLine() {
                guard let o = try? JSONSerialization.jsonObject(with: Data(line.utf8)) as? [String: Any],
                    let op = o["op"] as? String
                else { continue }
                switch op {
                case "play": output.play(samples(o["pcm"] as? String ?? ""), id: o["id"] as? Int ?? 0)
                case "duck": output.duck(o["on"] as? Bool ?? false)
                case "pause": output.pause()
                case "resume": output.resume()
                case "stop": output.stop()
                case "finish": let u = o["u"] as? Int ?? 0; Task { await listener.finish(u) }
                case "say_file":  // лише для перевірок: «вимовити» файл у мікрофон
                    if file != nil, let p = o["path"] as? String,
                        let s = try? AudioConverter().resampleAudioFile(URL(fileURLWithPath: p))
                    { Injected.shared.add(s) }
                default: break
                }
            }
            exit(0)
        }
        if file != nil {
            Task.detached {
                while true { mic.yield(Injected.shared.next(1600)); try? await Task.sleep(nanoseconds: 100_000_000) }
            }
        }
        emit(["ev": "ready"])
    } catch {
        emit(["ev": "fatal", "message": "\(error.localizedDescription)"])
        exit(3)
    }
}

final class Injected: @unchecked Sendable {
    static let shared = Injected()
    private let lock = NSLock()
    private var data: [Float] = []
    func add(_ s: [Float]) { lock.lock(); data += s; lock.unlock() }
    func next(_ n: Int) -> [Float] {
        lock.lock(); defer { lock.unlock() }
        let k = min(n, data.count)
        let head = Array(data.prefix(k)); data.removeFirst(k)
        return head + (0..<(n - k)).map { _ in Float.random(in: -0.0005...0.0005) }
    }
}
dispatchMain()
