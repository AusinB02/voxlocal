import Foundation
import Combine

@MainActor
final class RemoteModel: ObservableObject {
    @Published private(set) var mode = "idle"
    @Published private(set) var shots = 0
    @Published private(set) var connected = false
    @Published private(set) var busy = false
    @Published private(set) var searching = false
    @Published private(set) var phoneMicActive = false
    @Published private(set) var message = "Tap the gear to connect your PC."
    @Published private(set) var link = ""

    private var endpoint: Endpoint?
    private var pollTask: Task<Void, Never>?
    private var transientUntil: Date?
    private let phoneMic = PhoneMicRecorder()
    private var phoneMicWanted = false
    private static let linkKey = "voicepaste.pcLink"

    var isPaired: Bool { endpoint != nil }
    var isRecording: Bool { mode == "recording" }

    init() {
        if let saved = UserDefaults.standard.string(forKey: Self.linkKey),
           let endpoint = Endpoint(link: saved) {
            self.endpoint = endpoint
            self.link = saved
            startPolling()
        }
        Task { await self.autoConnect() }
    }

    func pair(_ raw: String) -> Bool {
        guard let endpoint = Endpoint(link: raw) else { return false }
        self.endpoint = endpoint
        link = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        UserDefaults.standard.set(link, forKey: Self.linkKey)
        connected = false
        mode = "idle"
        shots = 0
        transientUntil = nil
        message = "Connecting to your PC..."
        startPolling()
        return true
    }

    func clearLink() {
        pollTask?.cancel()
        pollTask = nil
        endpoint = nil
        link = ""
        UserDefaults.standard.removeObject(forKey: Self.linkKey)
        connected = false
        mode = "idle"
        shots = 0
        transientUntil = nil
        message = "Tap Search to find your PC."
    }

    func autoConnect() async {
        if isPaired {
            await refresh()
            if connected { return }
        }
        await search()
    }

    func search() async {
        guard !searching else { return }
        searching = true
        message = "Looking for your PC..."
        defer { searching = false }
        for _ in 0..<3 {
            if let url = await discoverOnce() {
                if pair(url) {
                    await refresh()
                    if connected { return }
                }
            }
            try? await Task.sleep(nanoseconds: 600_000_000)
        }
        if !connected {
            message = "Open VoicePaste on your PC. Allow Local Network, then tap Search again."
        }
    }

    private func discoverOnce() async -> String? {
        await withCheckedContinuation { continuation in
            Discovery.findPC { url in
                continuation.resume(returning: url)
            }
        }
    }

    func refresh() async {
        guard endpoint != nil else { return }
        do {
            guard let request = request("api/status") else { throw RemoteError.badResponse }
            let (data, response) = try await URLSession.shared.data(for: request)
            guard let http = response as? HTTPURLResponse else { throw RemoteError.badResponse }
            guard http.statusCode == 200 else { throw RemoteError.http(http.statusCode) }
            guard let status = decodeStatus(data) else { throw RemoteError.badResponse }
            mode = status.mode
            shots = status.shots
            connected = true
            switch status.mode {
            case "recording":
                setStatusMessage("Listening. Tap Stop when you finish.")
            case "working":
                setStatusMessage("Working on your PC...")
            default:
                setStatusMessage("Talk on the left. Pictures on the right.")
            }
        } catch {
            connected = false
            if !searching {
                setStatusMessage(message(for: error))
            }
        }
    }

    func toggleTalk() async {
        guard endpoint != nil, !busy else { return }
        busy = true
        defer { busy = false }
        let wasRecording = isRecording
        do {
            guard let request = request("api/talk", method: "POST") else { throw RemoteError.badResponse }
            let (_, response) = try await URLSession.shared.data(for: request)
            guard let http = response as? HTTPURLResponse else { throw RemoteError.badResponse }
            guard http.statusCode == 200 else { throw RemoteError.http(http.statusCode) }
            connected = true
            setTransient(wasRecording ? "Sending..." : "Starting...")
            try? await Task.sleep(nanoseconds: 250_000_000)
            await refresh()
            if connected {
                setTransient(wasRecording ? "Stopped. Your text is on the PC." : "Recording. Tap Stop talking when done.")
            }
        } catch {
            connected = false
            setTransient(message(for: error))
        }
    }

    func takeShot() async {
        guard endpoint != nil, isRecording, !busy else { return }
        busy = true
        defer { busy = false }
        do {
            guard let request = request("api/shot", method: "POST") else { throw RemoteError.badResponse }
            let (_, response) = try await URLSession.shared.data(for: request)
            guard let http = response as? HTTPURLResponse else { throw RemoteError.badResponse }
            guard http.statusCode == 200 else { throw RemoteError.http(http.statusCode) }
            connected = true
            setTransient("Saving picture...")
            try? await Task.sleep(nanoseconds: 250_000_000)
            await refresh()
            if connected { setTransient("Picture saved.") }
        } catch {
            if let remote = error as? RemoteError, case .http(409) = remote {
                setTransient("Start talking first.")
                return
            }
            connected = false
            setTransient(message(for: error))
        }
    }

    func startPhoneMic() {
        guard endpoint != nil, connected, !busy, !phoneMicActive,
              mode != "recording", mode != "working" else {
            setTransient("Wait for the PC, then try again.")
            return
        }
        phoneMicWanted = true
        phoneMic.requestPermission { [weak self] granted in
            Task { @MainActor in
                guard let self, self.phoneMicWanted, !self.phoneMicActive else { return }
                guard granted else {
                    self.phoneMicWanted = false
                    self.setTransient("Allow the microphone in iPhone Settings.")
                    return
                }
                if let error = self.phoneMic.start() {
                    self.phoneMicWanted = false
                    self.setTransient(error)
                } else {
                    self.phoneMicActive = true
                    self.setTransient("Recording on your phone. Release to send.")
                }
            }
        }
    }

    func stopPhoneMic() {
        phoneMicWanted = false
        guard phoneMicActive else { return }
        phoneMicActive = false
        guard let (url, duration) = phoneMic.stop() else { return }
        guard duration >= 0.3 else {
            try? FileManager.default.removeItem(at: url)
            setTransient("Too short. Hold and talk.")
            return
        }
        Task { await uploadPhoneAudio(url) }
    }

    private func uploadPhoneAudio(_ url: URL) async {
        guard endpoint != nil, !busy else {
            try? FileManager.default.removeItem(at: url)
            return
        }
        busy = true
        defer { busy = false }
        defer { try? FileManager.default.removeItem(at: url) }
        do {
            let data = try Data(contentsOf: url)
            guard var request = request(
                "api/phone_audio", method: "POST", contentType: "audio/wav"
            ) else { throw RemoteError.badResponse }
            request.timeoutInterval = 30
            let (_, response) = try await URLSession.shared.upload(for: request, from: data)
            guard let http = response as? HTTPURLResponse else { throw RemoteError.badResponse }
            guard http.statusCode == 200 else { throw RemoteError.http(http.statusCode) }
            connected = true
            setTransient("Phone audio sent. Text is on the PC.")
            try? await Task.sleep(nanoseconds: 400_000_000)
            await refresh()
        } catch {
            if let remote = error as? RemoteError, case .http(409) = remote {
                connected = true
                setTransient("The PC is busy. Try again.")
                return
            }
            connected = false
            setTransient(message(for: error))
        }
    }

    private func startPolling() {
        pollTask?.cancel()
        pollTask = Task { [weak self] in
            while !Task.isCancelled {
                await self?.refresh()
                try? await Task.sleep(nanoseconds: 900_000_000)
            }
        }
    }

    private func request(
        _ path: String,
        method: String = "GET",
        contentType: String? = nil
    ) -> URLRequest? {
        guard let endpoint, let url = endpoint.url(path) else { return nil }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 4)
        request.httpMethod = method
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let contentType {
            request.setValue(contentType, forHTTPHeaderField: "Content-Type")
        }
        return request
    }

    private func decodeStatus(_ data: Data) -> (mode: String, shots: Int)? {
        guard let object = try? JSONSerialization.jsonObject(with: data),
              let dict = object as? [String: Any],
              let mode = dict["mode"] as? String else { return nil }
        return (mode, dict["shots"] as? Int ?? 0)
    }

    private func message(for error: Error) -> String {
        if let remote = error as? RemoteError {
            switch remote {
            case .http(403):
                return "Wrong key. Pair again."
            case .http(409):
                return "Start talking first."
            case .http:
                return "The PC refused the request."
            case .badResponse:
                return "The PC sent an unexpected answer."
            }
        }
        if error is URLError {
            return "Cannot reach the PC. Check Wi-Fi and Local Network."
        }
        return "Cannot reach the PC. Check Wi-Fi and Local Network."
    }

    private func setStatusMessage(_ text: String) {
        if let until = transientUntil, until > Date() { return }
        message = text
    }

    private func setTransient(_ text: String) {
        message = text
        transientUntil = Date().addingTimeInterval(2.5)
    }
}

struct Endpoint {
    let base: URL
    let key: String

    init?(link: String) {
        var text = link.trimmingCharacters(in: .whitespacesAndNewlines)
        if !text.contains("://") { text = "http://" + text }
        guard let components = URLComponents(string: text),
              let scheme = components.scheme?.lowercased(),
              scheme == "http" || scheme == "https",
              let host = components.host, !host.isEmpty,
              let key = components.queryItems?.first(where: { $0.name == "key" })?.value,
              key.count >= 8 else { return nil }
        var base = URLComponents()
        base.scheme = scheme
        base.host = host
        base.port = components.port
        guard let url = base.url else { return nil }
        self.base = url
        self.key = key
    }

    func url(_ path: String) -> URL? {
        var components = URLComponents(url: base.appendingPathComponent(path), resolvingAgainstBaseURL: false)
        components?.queryItems = [URLQueryItem(name: "key", value: key)]
        return components?.url
    }
}

enum RemoteError: Error {
    case badResponse
    case http(Int)
}
