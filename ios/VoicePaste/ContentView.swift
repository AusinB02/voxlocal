import SwiftUI
import UIKit
import Foundation

struct ContentView: View {
    @StateObject private var model = RemoteModel()
    @State private var showConnect = false
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        GeometryReader { geo in
            ZStack {
                background
                VStack(spacing: 0) {
                    header
                    message
                    HStack(spacing: 12) {
                        talkButton
                        shotButton
                    }
                    .frame(height: buttonHeight(geo))
                    phoneMicButton
                    footer
                }
                .padding(.horizontal, 16)
                .padding(.top, 8)
                .padding(.bottom, 8)
            }
        }
        .preferredColorScheme(.dark)
        .sheet(isPresented: $showConnect) {
            ConnectView(model: model)
        }
        .onAppear {
            UIApplication.shared.isIdleTimerDisabled = true
            Task { await model.autoConnect() }
        }
        .onDisappear {
            UIApplication.shared.isIdleTimerDisabled = false
        }
        .onOpenURL { url in
            guard url.scheme == "voicepaste",
                  let components = URLComponents(url: url, resolvingAgainstBaseURL: false),
                  let link = components.queryItems?.first(where: { $0.name == "link" })?.value,
                  model.pair(link) else { return }
            showConnect = false
        }
        .onChange(of: scenePhase) { phase in
            if phase == .active {
                Task { await model.refresh() }
            }
        }
    }

    private var background: some View {
        LinearGradient(
            colors: [
                Color(red: 0.035, green: 0.04, blue: 0.07),
                Color(red: 0.06, green: 0.05, blue: 0.10)
            ],
            startPoint: .top,
            endPoint: .bottom
        )
        .ignoresSafeArea()
    }

    private var header: some View {
        HStack(spacing: 10) {
            ZStack {
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .fill(
                        LinearGradient(
                            colors: [
                                Color(red: 0.62, green: 0.52, blue: 1.0),
                                Color(red: 0.49, green: 0.36, blue: 1.0)
                            ],
                            startPoint: .topLeading,
                            endPoint: .bottomTrailing
                        )
                    )
                    .frame(width: 38, height: 38)
                Image(systemName: "mic.fill")
                    .font(.system(size: 17, weight: .semibold))
                    .foregroundColor(.white)
            }
            VStack(alignment: .leading, spacing: 1) {
                Text("VoicePaste")
                    .font(.system(size: 20, weight: .bold, design: .rounded))
                    .foregroundColor(.white)
                Text("iPhone remote")
                    .font(.system(size: 11, weight: .medium))
                    .foregroundColor(Color(white: 0.55))
            }
            Spacer(minLength: 6)
            statusPill
            Button {
                showConnect = true
            } label: {
                Image(systemName: "gearshape.fill")
                    .font(.system(size: 16, weight: .semibold))
                    .foregroundColor(Color(white: 0.72))
                    .frame(width: 38, height: 38)
                    .background(Circle().fill(Color.white.opacity(0.06)))
                    .overlay(Circle().stroke(Color.white.opacity(0.08), lineWidth: 1))
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Connection settings")
        }
        .padding(.top, 4)
    }

    private var statusPill: some View {
        Text(statusText)
            .font(.system(size: 11, weight: .bold))
            .foregroundColor(statusColor)
            .padding(.horizontal, 10)
            .padding(.vertical, 6)
            .background(Capsule().fill(statusColor.opacity(0.12)))
            .overlay(Capsule().stroke(statusColor.opacity(0.25), lineWidth: 1))
    }

    private var statusText: String {
        if model.searching { return "Searching" }
        if !model.connected { return "Offline" }
        switch model.mode {
        case "recording": return "Listening"
        case "working": return "Working"
        default: return "Ready"
        }
    }

    private var statusColor: Color {
        if model.searching { return Color(red: 1.0, green: 0.69, blue: 0.22) }
        if !model.connected { return Color(red: 1.0, green: 0.36, blue: 0.45) }
        switch model.mode {
        case "recording": return Color(red: 1.0, green: 0.36, blue: 0.45)
        case "working": return Color(red: 1.0, green: 0.69, blue: 0.22)
        default: return Color(red: 0.24, green: 0.86, blue: 0.59)
        }
    }

    private var message: some View {
        VStack(spacing: 5) {
            Text(model.message)
                .font(.system(size: 13, weight: .medium))
                .foregroundColor(Color(white: 0.62))
                .multilineTextAlignment(.center)
                .lineLimit(2)
            if !model.connected && !model.searching {
                Button("Search again") {
                    Task { await model.search() }
                }
                .font(.system(size: 12, weight: .semibold))
                .foregroundColor(Color(red: 0.62, green: 0.52, blue: 1.0))
            }
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 9)
    }

    private var talkButton: some View {
        RemoteButton(
            icon: model.isRecording ? "stop.fill" : "mic.fill",
            title: model.isRecording ? "Stop\ntalking" : "Start\ntalking",
            subtitle: model.isRecording ? "Tap to send" : "Tap to record",
            tint: model.isRecording
                ? Color(red: 1.0, green: 0.32, blue: 0.42)
                : Color(red: 0.55, green: 0.42, blue: 1.0),
            active: model.isRecording,
            enabled: model.connected && !model.busy,
            action: {
                Haptics.tap()
                Task { await model.toggleTalk() }
            }
        )
    }

    private var shotButton: some View {
        RemoteButton(
            icon: "camera.fill",
            title: "Take\npicture",
            subtitle: model.isRecording ? "Tap to save" : "Only while talking",
            tint: Color(red: 0.30, green: 0.82, blue: 0.62),
            active: false,
            enabled: model.connected && model.isRecording && !model.busy,
            action: {
                Haptics.tap()
                Task { await model.takeShot() }
            }
        )
    }

    private var phoneMicButton: some View {
        PhoneMicButton(
            recording: model.phoneMicActive,
            enabled: model.connected && !model.busy && !model.isRecording && model.mode != "working",
            onStart: { model.startPhoneMic() },
            onStop: { model.stopPhoneMic() }
        )
        .frame(height: 60)
        .padding(.top, 12)
    }

    private var footer: some View {
        HStack {
            Text(model.shots == 0 ? "No pictures yet" : "\(model.shots) picture\(model.shots == 1 ? "" : "s") ready")
            Spacer()
            Text("Same Wi-Fi as the PC")
        }
        .font(.system(size: 11, weight: .medium))
        .foregroundColor(Color(white: 0.48))
        .padding(.top, 10)
        .padding(.horizontal, 3)
    }

    private func buttonHeight(_ geo: GeometryProxy) -> CGFloat {
        max(250, min(430, geo.size.height * 0.52))
    }
}

private struct RemoteButton: View {
    let icon: String
    let title: String
    let subtitle: String
    let tint: Color
    let active: Bool
    let enabled: Bool
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            VStack(spacing: 14) {
                ZStack {
                    RoundedRectangle(cornerRadius: 18, style: .continuous)
                        .fill(tint.opacity(0.16))
                        .frame(width: 58, height: 58)
                        .overlay(
                            RoundedRectangle(cornerRadius: 18, style: .continuous)
                                .stroke(tint.opacity(0.28), lineWidth: 1)
                        )
                    Image(systemName: icon)
                        .font(.system(size: 24, weight: .semibold))
                        .foregroundColor(tint)
                }
                Text(title)
                    .font(.system(size: 24, weight: .bold, design: .rounded))
                    .foregroundColor(.white)
                    .multilineTextAlignment(.center)
                    .lineSpacing(1)
                Text(subtitle)
                    .font(.system(size: 12, weight: .medium))
                    .foregroundColor(Color(white: 0.62))
                    .multilineTextAlignment(.center)
            }
            .padding(16)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(
                RoundedRectangle(cornerRadius: 28, style: .continuous)
                    .fill(
                        LinearGradient(
                            colors: active
                                ? [tint.opacity(0.38), tint.opacity(0.14)]
                                : [Color.white.opacity(0.075), Color.white.opacity(0.035)],
                            startPoint: .topLeading,
                            endPoint: .bottomTrailing
                        )
                    )
            )
            .overlay(
                RoundedRectangle(cornerRadius: 28, style: .continuous)
                    .stroke(active ? tint.opacity(0.70) : Color.white.opacity(0.10), lineWidth: active ? 1.5 : 1)
            )
            .clipShape(RoundedRectangle(cornerRadius: 28, style: .continuous))
            .opacity(enabled ? 1 : 0.38)
            .contentShape(RoundedRectangle(cornerRadius: 28, style: .continuous))
        }
        .buttonStyle(PressableStyle())
        .disabled(!enabled)
        .accessibilityLabel(title.replacingOccurrences(of: "\n", with: " "))
        .accessibilityHint(subtitle)
    }
}

private struct PhoneMicButton: View {
    let recording: Bool
    let enabled: Bool
    let onStart: () -> Void
    let onStop: () -> Void
    @State private var pressed = false

    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: recording ? "waveform" : "mic.fill")
                .font(.system(size: 18, weight: .semibold))
            Text(recording ? "Release to send" : "Hold to talk on your phone")
                .font(.system(size: 15, weight: .semibold, design: .rounded))
            Spacer(minLength: 6)
            if recording {
                Text("REC")
                    .font(.system(size: 10, weight: .bold))
                    .foregroundColor(.white)
                    .padding(.horizontal, 8)
                    .padding(.vertical, 3)
                    .background(Capsule().fill(Color(red: 1.0, green: 0.32, blue: 0.42)))
            }
        }
        .foregroundColor(enabled ? .white : Color(white: 0.45))
        .padding(.horizontal, 16)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(
            RoundedRectangle(cornerRadius: 20, style: .continuous)
                .fill(
                    recording
                        ? Color(red: 1.0, green: 0.32, blue: 0.42).opacity(0.28)
                        : Color.white.opacity(0.07)
                )
        )
        .overlay(
            RoundedRectangle(cornerRadius: 20, style: .continuous)
                .stroke(
                    recording
                        ? Color(red: 1.0, green: 0.32, blue: 0.42).opacity(0.70)
                        : Color.white.opacity(0.10),
                    lineWidth: 1
                )
        )
        .opacity(enabled ? 1 : 0.38)
        .contentShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
        .gesture(
            DragGesture(minimumDistance: 0)
                .onChanged { _ in
                    guard enabled, !pressed else { return }
                    pressed = true
                    Haptics.tap()
                    onStart()
                }
                .onEnded { _ in
                    guard pressed else { return }
                    pressed = false
                    onStop()
                }
        )
        .accessibilityLabel("Phone microphone")
        .accessibilityHint("Hold to record on your phone, release to send.")
    }
}

private struct PressableStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .scaleEffect(configuration.isPressed ? 0.97 : 1)
            .opacity(configuration.isPressed ? 0.9 : 1)
            .animation(.easeOut(duration: 0.12), value: configuration.isPressed)
    }
}

private enum Haptics {
    static func tap() {
        UIImpactFeedbackGenerator(style: .medium).impactOccurred()
    }
}
