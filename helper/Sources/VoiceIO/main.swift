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

/// Коли звук востаннє почав грати після тиші чи паузи. У перші секунди глушіння луни ще підлаштовується,
/// і залишок власного голосу схожий на репліку людини. Пише черга звуку, читає Listener.
final class PlaybackStart: @unchecked Sendable {
    static let shared = PlaybackStart()
    private let lock = NSLock()
    private var at: UInt64?
    func mark() { lock.withLock { at = DispatchTime.now().uptimeNanoseconds } }
    /// Секунд від початку відтворення; nil, якщо ще нічого не грало.
    var age: Double? {
        lock.withLock { at.map { Double(DispatchTime.now().uptimeNanoseconds - $0) / 1e9 } }
    }
}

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
    private var items: [(id: Int, pcm: [Float], at: Int)] = []
    private var paused = false
    /// Імітація луни (--echo ДБ): перші 0,75 с відтворення тихо повертаються в «мікрофон».
    private let echo = argument("--echo").flatMap { Float($0) }.map { powf(10, $0 / 20) }
    private var timer: DispatchSourceTimer?
    init() {
        let t = DispatchSource.makeTimerSource(queue: q)
        t.schedule(deadline: .now(), repeating: 0.02)
        t.setEventHandler { [unowned self] in
            guard !paused, !items.isEmpty else { return }
            if let echo, let age = PlaybackStart.shared.age, age < 0.75 {
                let pcm = items[0].pcm, at = items[0].at
                Injected.shared.addEcho((0..<320).map { i in
                    let k = at + i * 3 / 2
                    return k < pcm.count ? pcm[k] * echo : 0
                })
            }
            items[0].at += 480
            if items[0].at >= items[0].pcm.count { emit(["ev": "played", "id": items.removeFirst().id]) }
        }
        t.resume(); timer = t
    }
    func play(_ s: [Float], id: Int) {
        q.async {
            if self.items.isEmpty, !self.paused { PlaybackStart.shared.mark() }
            self.items.append((id, s, 0))
        }
    }
    func duck(_ on: Bool) {}
    func pause() { q.async { self.paused = true } }
    func resume() {
        q.async {
            if self.paused, !self.items.isEmpty { PlaybackStart.shared.mark() }
            self.paused = false
        }
    }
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
        if pending.isEmpty, !paused { PlaybackStart.shared.mark() }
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
    func resume() {
        q.async {
            if self.paused, !self.pending.isEmpty { PlaybackStart.shared.mark() }
            self.paused = false; self.player.volume = 1; self.player.play()
        }
    }
    func stop() {
        q.async {
            self.generation += 1; self.pending = []; self.paused = false
            self.player.stop(); self.player.volume = 1; self.player.play()
        }
    }
}

// MARK: Лише українська

/// Модель знає кілька мов, а бібліотека відсіює для української тільки латинку. Тож токени, яких в українській
/// не буває, позначаємо невидимим знаком: фільтр їх відкидає, і декодер бере найімовірніший з решти.
enum UkrainianOnly {
    static let mark: Character = "\u{E000}"
    static let letters = Set("ыэёъЫЭЁЪ")
    static let words: Set<String> = [
        " и", " что", " если", " или", " есть", " только", " сейчас", " еще", " когда", " как", " его", "ются",
    ]

    static func vocabulary(_ v: [Int: String]) -> [Int: String] {
        v.mapValues { t in
            let plain = t.replacingOccurrences(of: "\u{2581}", with: " ").lowercased()
            return t.contains(where: letters.contains) || words.contains(plain) ? t + String(mark) : t
        }
    }

    /// Слова, яких в українській немає: декодер міг скласти їх із дрібних токенів.
    static let same = [
        "что": "що", "чтобы": "щоб", "если": "якщо", "или": "або", "и": "і", "есть": "є", "только": "тільки", "сейчас": "зараз",
        "еще": "ще", "ещё": "ще", "когда": "коли", "как": "як", "его": "його", "это": "це", "привет": "привіт",
    ]
    static let near: [Character: String] = ["ы": "и", "Ы": "И", "э": "е", "Э": "Е", "ё": "йо", "Ё": "Йо", "ъ": "", "Ъ": ""]

    /// Позначений токен лишається, коли іншого варіанта не було: тоді замінюємо слово або літери на українські.
    static func text(_ s: String) -> String {
        var out = "", word = ""
        func close() {
            if let w = same[word.lowercased()] {
                out += word.first!.isUppercase ? w.prefix(1).uppercased() + w.dropFirst() : w
            } else { out += word.reduce(into: "") { $0 += near[$1] ?? String($1) } }
            word = ""
        }
        for c in s where c != mark { if c.isLetter { word.append(c) } else { close(); out.append(c) } }
        close()
        return out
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
    /// Щойно відсіяний шматок: якщо одразу за ним гучна мова, там міг бути її тихий перший звук («с» у «стоп»).
    var onset: [Float] = []
    var speech: [Float] = []
    var active = false
    var voiced = 0
    var silent = 0
    var utterance = 0
    var asked = false
    let hop = 4096  // 256 мс
    let on: Float = 0.6
    let off: Float = 0.35
    /// Скільки після початку відтворення не довіряти тихим звукам, секунд.
    let settling = argument("--settle").flatMap { Double($0) } ?? 2.0
    /// Заміри з вбудованими динаміками: луна зазвичай -38…-55 dBFS, людина під час перебивання -14…-22.
    /// Поріг ближче до луни, щоб не губити тихий голос; що проскочить, відсіює is_echo у voice.py.
    /// Для конкретного Mac обидва значення підбирає engine/tune.py.
    let echoGate = argument("--gate").flatMap { Float($0) } ?? -35
    let levels = argument("--levels") != nil  // для живих перевірок: рівень кожного шматка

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
        let db = 10 * log10f(max(1e-10, chunk.reduce(0) { $0 + $1 * $1 } / Float(chunk.count)))
        let age = PlaybackStart.shared.age
        if levels { emit(["ev": "level", "db": Double(db), "p": Double(p), "age": age ?? -1]) }
        if !active {
            // Шматок накопичувався 256 мс, тож вікно довше на його тривалість.
            if p >= on, let age, age < settling + Double(hop) / 16000, db <= echoGate {
                emit(["ev": "echo", "db": Double(db), "p": Double(p)])
                onset = chunk
                return  // і не в before: інакше луна потрапить у розпізнавання наступної репліки
            }
            if !onset.isEmpty {
                if p >= on { before.append(onset) }
                onset = []
            }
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
                ask(speech, last: false)
            }
            emit(["ev": "silence", "u": utterance, "ms": silent * 256])
        }
    }

    private func ask(_ audio: [Float], last: Bool) {
        let u = utterance
        let tail = audio.suffix(128_000)
        emit(["ev": "pause", "u": u, "voiced": voiced, "last": last, "pcm": tail.withUnsafeBytes { Data($0) }.base64EncodedString()])
        Task { await self.transcribe(audio, u, last) }
    }

    /// Мікрофон вимикають посеред репліки: розпізнаємо сказане до цієї миті, далі не слухаємо.
    func flush(_ u: Int) {
        guard active, u == utterance else { return }
        ask(speech + rest, last: true)
        rest = []; finish(u)
    }

    private func transcribe(_ audio: [Float], _ u: Int, _ last: Bool) async {
        do {
            var padded = audio
            if padded.count < 24_000 { padded += [Float](repeating: 0, count: 24_000 - padded.count) }
            var d = TdtDecoderState.make(decoderLayers: await asr.decoderLayerCount)
            let started = Date()
            let r = try await asr.transcribe(padded, decoderState: &d, language: .ukrainian)
            emit(["ev": "text", "u": u, "len": audio.count, "last": last, "conf": Double(r.confidence), "text": UkrainianOnly.text(r.text), "ms": Int(Date().timeIntervalSince(started) * 1000)])
        } catch { emit(["ev": "text", "u": u, "len": audio.count, "last": last, "text": "", "error": "\(error)"]) }
    }

    /// Репліку прийнято: далі починається нова.
    func finish(_ u: Int) {
        guard u == utterance else { return }
        active = false; speech = []; before = []; onset = []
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
        try await asr.loadModels(AsrModels(
            encoder: models.encoder, preprocessor: models.preprocessor, decoder: models.decoder, joint: models.joint,
            ctcHead: models.ctcHead, encoderLadder: models.encoderLadder, configuration: models.configuration,
            vocabulary: UkrainianOnly.vocabulary(models.vocabulary), version: models.version))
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
                case "flush": let u = o["u"] as? Int ?? 0; Task { await listener.flush(u) }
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
    private var echo: [Float] = []
    func addEcho(_ s: [Float]) { lock.lock(); echo += s; lock.unlock() }
    func add(_ s: [Float]) { lock.lock(); data += s; lock.unlock() }
    func next(_ n: Int) -> [Float] {
        lock.lock(); defer { lock.unlock() }
        let k = min(n, data.count)
        let head = Array(data.prefix(k)); data.removeFirst(k)
        var all = head + (0..<(n - k)).map { _ in Float.random(in: -0.0005...0.0005) }
        let e = min(n, echo.count)
        for i in 0..<e { all[i] += echo[i] }
        echo.removeFirst(e)
        return all
    }
}
dispatchMain()
