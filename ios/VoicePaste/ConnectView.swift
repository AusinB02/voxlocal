import SwiftUI
import UIKit

struct ConnectView: View {
    @ObservedObject var model: RemoteModel
    @Environment(\.dismiss) private var dismiss
    @State private var link = ""
    @State private var error = ""

    var body: some View {
        NavigationView {
            Form {
                Section {
                    Button {
                        Task {
                            await model.search()
                            if model.connected { dismiss() }
                        }
                    } label: {
                        Label(model.searching ? "Searching..." : "Find my PC", systemImage: "wifi")
                    }
                    .disabled(model.searching)
                } footer: {
                    Text("VoicePaste finds your PC automatically when both use the same Wi-Fi.")
                }
                Section(header: Text("PC link (only if needed)")) {
                    TextField("http://192.168.1.50:8765/?key=...", text: $link)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                        .font(.system(.footnote, design: .monospaced))
                    Button {
                        if let text = UIPasteboard.general.string {
                            link = text
                        }
                    } label: {
                        Label("Paste from clipboard", systemImage: "doc.on.clipboard")
                    }
                }
                Section(header: Text("How to connect")) {
                    Text("1. On the PC, open VoicePaste.")
                    Text("2. Turn on Phone controls.")
                    Text("3. Keep both on the same Wi-Fi.")
                    Text("4. The app finds the PC by itself.")
                    Text("5. Allow Local Network and Microphone access when iPhone asks.")
                    Text("6. If you tapped Don't Allow, turn it on in Settings > Privacy & Security > Local Network.")
                }
                if !error.isEmpty {
                    Section {
                        Text(error).foregroundColor(.red)
                    }
                }
                if model.isPaired {
                    Section {
                        Button("Disconnect", role: .destructive) {
                            model.clearLink()
                            link = ""
                            error = ""
                        }
                    }
                }
            }
            .navigationTitle("Connect to your PC")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save") { save() }
                        .disabled(link.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
            }
            .onAppear {
                link = model.link
            }
        }
        .preferredColorScheme(.dark)
    }

    private func save() {
        let trimmed = link.trimmingCharacters(in: .whitespacesAndNewlines)
        if model.pair(trimmed) {
            dismiss()
        } else {
            error = "Paste the full link, including the key."
        }
    }
}
