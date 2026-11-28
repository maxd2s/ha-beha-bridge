import SwiftUI

struct Gen1SetupView: View {
    @ObservedObject var setup: SetupModel
    @StateObject private var model: Gen1SetupModel
    @Environment(\.scenePhase) private var scenePhase
    @State private var previousIdleTimerSetting = false
    init(setup: SetupModel) {
        self.setup = setup
        _model = StateObject(wrappedValue: Gen1SetupModel(diagnostics: setup.diagnostics))
    }
    var body: some View {
        Form {
            Section {
                Label("Gen 1 · Wi-Fi setup test", systemImage: "wifi")
                    .font(.headline)
                Text("This test sends setup packets from your iPhone near the heater. It stops for review after Wi-Fi and firmware checks.")
                Text("Wi-Fi delivery has been verified on WRF01 firmware 5.2. Final enrolment and local MQTT still require investigation.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Section("Selected heater") {
                LabeledContent("Room", value: setup.selectedName)
                LabeledContent("Full ID", value: setup.expectedID.uppercased())
                LabeledContent("Wi-Fi", value: setup.profile.ssid)
                if let settings = setup.profile.gen1 {
                    LabeledContent("Access point", value: settings.bssid.uppercased())
                    LabeledContent("Packet receiver", value: settings.packetDestination)
                }
            }
            if model.acknowledgement != nil {
                Section("Continue after Wi-Fi joined") {
                    Text("The selected heater already acknowledged Wi-Fi. Leave it powered on and use the read-only check below.")
                    Button("Retry firmware check", systemImage: "arrow.clockwise") {
                        model.retryInfo(profile: setup.profile, expectedID: setup.expectedID)
                    }.disabled(model.busy)
                }
            }
            Section("Before you start") {
                Text("Join the displayed Wi-Fi in iPhone Settings. It must be 2.4 GHz. Close the official BEHA app and stand near only the selected heater. Start with 22° and a pulsing Wi-Fi symbol on the heater.")
                Text("If it is already in setup mode, switch it off, have the app ready, then switch it on and start. No additional reset is needed for this test.")
                    .font(.caption).foregroundStyle(.secondary)
                Toggle("I joined this 2.4 GHz Wi-Fi", isOn: $model.confirmedNetwork)
                    .disabled(model.busy)
                Text("iOS does not expose the Wi-Fi name to this build; please verify it in Settings.")
                    .font(.caption).foregroundStyle(.secondary)
                Button("Test Gen 1 Wi-Fi enrolment", systemImage: "wifi.router") {
                    model.start(profile: setup.profile, expectedID: setup.expectedID)
                }.disabled(model.busy || !model.confirmedNetwork || setup.profile.gen1 == nil)
            }
            Section("Progress") {
                if model.busy { ProgressView() }
                Text(model.stage).font(.headline)
                Text(model.message)
                if let acknowledgement = model.acknowledgement {
                    LabeledContent("Acknowledged ID", value: acknowledgement.deviceID.uppercased())
                    LabeledContent("Heater address", value: acknowledgement.address)
                }
                if let info = model.info {
                    LabeledContent("Hardware", value: info.hardware)
                    LabeledContent("Firmware", value: info.firmware)
                }
                if model.busy { Button("Stop test", role: .destructive) { model.cancel() } }
            }
            Section("Diagnostics") {
                ShareLink("Share diagnostic report", item: setup.diagnostics.fileURL).disabled(model.busy)
                Text("Reports include stages, error codes, heater ID and local addresses. Wi-Fi passwords, tokens, packet lengths and raw responses are excluded.")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
        .navigationTitle("Gen 1 Wi-Fi")
        .navigationBarBackButtonHidden(model.busy)
        .onAppear {
            previousIdleTimerSetting = UIApplication.shared.isIdleTimerDisabled
            model.restoreJoin(expectedID: setup.expectedID)
        }
        .onChange(of: model.busy) { _, busy in
            UIApplication.shared.isIdleTimerDisabled = busy ? true : previousIdleTimerSetting
        }
        .onDisappear {
            model.cancel()
            UIApplication.shared.isIdleTimerDisabled = previousIdleTimerSetting
        }
        .onChange(of: scenePhase) { _, phase in if phase == .background { model.backgrounded() } }
    }
}
