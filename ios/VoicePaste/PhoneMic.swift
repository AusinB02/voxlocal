import AVFoundation
import Foundation

final class PhoneMicRecorder {
    private var recorder: AVAudioRecorder?
    private var url: URL?

    /// A normal iPhone app may write only inside its own container. A
    /// jailbreak install has no container, so that falls back to /tmp.
    private static let folder: URL = {
        let manager = FileManager.default
        var candidates: [URL] = []
        if let caches = manager.urls(for: .cachesDirectory, in: .userDomainMask).first {
            candidates.append(caches)
        }
        candidates.append(URL(fileURLWithPath: NSTemporaryDirectory(), isDirectory: true))
        candidates.append(URL(fileURLWithPath: "/tmp", isDirectory: true))
        for folder in candidates {
            if manager.isWritableFile(atPath: folder.path) { return folder }
            try? manager.createDirectory(at: folder, withIntermediateDirectories: true)
            if manager.isWritableFile(atPath: folder.path) { return folder }
        }
        return candidates[0]
    }()

    func requestPermission(_ completion: @escaping (Bool) -> Void) {
        AVAudioSession.sharedInstance().requestRecordPermission { granted in
            DispatchQueue.main.async { completion(granted) }
        }
    }

    func start() -> String? {
        let session = AVAudioSession.sharedInstance()
        do {
            try session.setCategory(
                .playAndRecord,
                mode: .default,
                options: [.defaultToSpeaker, .allowBluetooth]
            )
            try session.setActive(true)
            let inputs = session.availableInputs?.map { $0.portType.rawValue } ?? []
            log("inputs: \(inputs)")
            if let builtIn = session.availableInputs?.first(where: { $0.portType == .builtInMic }) {
                try? session.setPreferredInput(builtIn)
                log("preferred input: built-in mic")
            } else {
                log("no built-in mic input found")
            }
            log("session ready")
        } catch {
            log("session failed: \(describe(error))")
            return "Could not open the phone microphone."
        }

        let url = Self.folder.appendingPathComponent("phone-mic-\(UUID().uuidString).wav")
        var lastError = "Could not start recording."
        for rate in [44100.0, 48000.0] {
            try? FileManager.default.removeItem(at: url)
            let settings: [String: Any] = [
                AVFormatIDKey: Int(kAudioFormatLinearPCM),
                AVSampleRateKey: rate,
                AVNumberOfChannelsKey: 1,
                AVLinearPCMBitDepthKey: 16,
                AVLinearPCMIsFloatKey: false,
                AVLinearPCMIsBigEndianKey: false
            ]
            do {
                let recorder = try AVAudioRecorder(url: url, settings: settings)
                guard recorder.prepareToRecord() else {
                    lastError = "Could not prepare recording."
                    log("prepare failed at \(rate)")
                    continue
                }
                guard recorder.record() else {
                    lastError = "Could not start recording."
                    log("record returned false at \(rate)")
                    continue
                }
                self.recorder = recorder
                self.url = url
                log("recording started at \(rate)")
                return nil
            } catch {
                lastError = "Could not start recording (\(describe(error)))."
                log("recorder failed at \(rate): \(describe(error))")
            }
        }
        try? session.setActive(false, options: [.notifyOthersOnDeactivation])
        return lastError
    }

    func stop() -> (URL, TimeInterval)? {
        guard let recorder, let url else { return nil }
        let duration = recorder.currentTime
        recorder.stop()
        try? AVAudioSession.sharedInstance().setActive(
            false,
            options: [.notifyOthersOnDeactivation]
        )
        self.recorder = nil
        self.url = nil
        log("recording stopped \(duration)")
        return (url, duration)
    }

    private func describe(_ error: Error) -> String {
        let nsError = error as NSError
        return "\(nsError.domain) \(nsError.code)"
    }

    private func log(_ text: String) {
        let url = Self.folder.appendingPathComponent("voicepaste-mic.log")
        let line = "\(Date()) \(text)\n"
        if let handle = try? FileHandle(forWritingTo: url) {
            handle.seekToEndOfFile()
            handle.write(line.data(using: .utf8)!)
            try? handle.close()
        } else {
            try? line.write(to: url, atomically: true, encoding: .utf8)
        }
    }
}
