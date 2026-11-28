import Foundation
import Combine

@MainActor final class Gen1SetupModel: ObservableObject {
    @Published var busy = false
    @Published var confirmedNetwork = false
    @Published var message = "Gen 1 Wi-Fi enrolment test. Local MQTT migration is not yet verified for this generation."
    @Published var stage = "Ready"
    @Published var acknowledgement: Gen1Acknowledgement?
    @Published var info: Gen1Info?
    @Published var settingsMayHaveChanged = false
    private let diagnostics: DiagnosticStore
    private let client = Gen1HeaterClient()
    private var task: Task<Void, Never>?
    private var generation = UUID()

    init(diagnostics: DiagnosticStore) {
        self.diagnostics = diagnostics
        client.diagnostic = { [weak diagnostics] event, details, error in
            diagnostics?.record(event, details, error: error)
        }
    }
    func restoreJoin(expectedID: String) {
        guard !busy, acknowledgement == nil else { return }
        acknowledgement = diagnostics.recentGen1Join(deviceID: expectedID)
        if acknowledgement != nil {
            stage = "Wi-Fi previously acknowledged"
            message = "A recent Wi-Fi acknowledgement was saved for this heater. Retry its firmware check without resetting or sending Wi-Fi settings again."
        }
    }
    func retryInfo(profile: SetupProfile, expectedID: String) {
        guard !busy, let ack = acknowledgement,
              ack.deviceID == (try? SetupProfile.deviceID(expectedID)), let settings = profile.gen1 else { return }
        busy = true; stage = "Reading heater information"
        message = "Rechecking the previously acknowledged heater over HTTPS. No setup settings will be sent."
        diagnostics.record("gen1_info_retry", ["device_id": ack.deviceID, "heater_ip": ack.address])
        task = Task {
            defer { busy = false; task = nil }
            do {
                let network = try await Gen1WiFiNetwork.current()
                guard Gen1Protocol.sameSubnet(ack.address, localIP: network.address, mask: network.mask) else {
                    throw SetupFailure("Join the same Wi-Fi network as the heater, then retry the firmware check.")
                }
                info = try await client.info(address: ack.address, certificateSHA256: settings.certificateSHA256)
                diagnostics.record("gen1_info_verified", ["device_id": ack.deviceID, "heater_ip": ack.address, "gen1_firmware": info!.firmware])
                stage = "Wi-Fi verified · review"
                message = "Firmware read successfully at the previously acknowledged address. No enrolment token or server override was written. Keep the heater powered on for the next local-MQTT check."
            } catch {
                diagnostics.record("gen1_info_retry_failed", ["operation": "https_info", "device_id": ack.deviceID], error: error)
                stage = "Firmware check incomplete"
                if error is CancellationError { message = "Firmware check stopped." }
                else if let advice = Gen1HTTPSRetry.advice(error) { message = advice }
                else if let error = error as? SetupFailure { message = error.message }
                else { let code = DiagnosticError(error); message = "HTTPS check failed (\(code.domain), code \(code.code)). Leave the heater powered on; no reset is needed. The diagnostic report records the connection stage." }
            }
        }
    }
    func start(profile: SetupProfile, expectedID: String) {
        guard !busy, confirmedNetwork else { return }
        do {
            let profile = try profile.validated(), id = try SetupProfile.deviceID(expectedID)
            guard let settings = profile.gen1 else { throw SetupFailure("Import a Gen 1 setup file first.") }
            let generation = UUID(); self.generation = generation
            acknowledgement = nil; info = nil; settingsMayHaveChanged = false
            busy = true; stage = "Checking Wi-Fi"; message = "Checking the iPhone’s Wi-Fi and the local packet receiver…"
            diagnostics.record("gen1_started", ["device_id": id, "transport": "experimental_unicast"])
            task = Task {
                defer { busy = false; task = nil }
                do {
                    let network = try await Gen1WiFiNetwork.current()
                    diagnostics.record("gen1_wifi_ready", ["interface": network.interface, "local_ip": network.address])
                    let ack = try await Gen1WiFiTransport.enrol(profile: profile, expectedID: id, network: network) { [self] seconds in
                        await reportProgress(seconds, generation: generation)
                    }
                    try Task.checkCancellation()
                    acknowledgement = ack
                    diagnostics.record("gen1_wifi_acknowledged", ["device_id": ack.deviceID, "heater_ip": ack.address])
                    stage = "Reading heater information"
                    message = "The selected heater acknowledged Wi-Fi. Checking its pinned HTTPS certificate and firmware…"
                    info = try await client.info(address: ack.address, certificateSHA256: settings.certificateSHA256)
                    try Task.checkCancellation()
                    diagnostics.record("gen1_info_verified", ["device_id": ack.deviceID, "heater_ip": ack.address, "gen1_firmware": info!.firmware])
                    stage = "Wi-Fi verified · review"
                    message = "Wi-Fi acknowledgement and WRF01 firmware verified. Stopped before final enrolment: no BEHA token or server override was written. Keep the heater powered on so we can check the local-MQTT setup step."
                } catch {
                    diagnostics.record("gen1_stopped", ["operation": stage, "settings_may_have_changed": String(settingsMayHaveChanged)], error: error)
                    stage = "Check needed"
                    if error is CancellationError { message = "Setup stopped." }
                    else if let advice = Gen1HTTPSRetry.advice(error) { message = advice }
                else if let error = error as? SetupFailure { message = error.message }
                    else {
                        let code = DiagnosticError(error)
                        message = "Gen 1 setup failed (\(code.domain), code \(code.code)). The diagnostic report records the stage. Check Local Network access and keep the iPhone on the selected Wi-Fi."
                    }
                    if settingsMayHaveChanged { message += " Wi-Fi may have changed; check before resetting or retrying." }
                }
            }
        } catch { message = (error as? SetupFailure)?.message ?? "Invalid Gen 1 setup settings." }
    }
    private func reportProgress(_ seconds: Int, generation: UUID) {
        guard busy, self.generation == generation else { return }
        settingsMayHaveChanged = true
        stage = "Sending Wi-Fi settings · \(seconds)s / 90s"
        message = "Keep the iPhone near the heater and this app open. Waiting for the selected heater’s acknowledgement…"
        diagnostics.record("gen1_sending", ["elapsed_seconds": String(seconds)])
    }
    func cancel() { generation = UUID(); task?.cancel(); client.stop() }
    func backgrounded() { if busy { cancel() } }
}
