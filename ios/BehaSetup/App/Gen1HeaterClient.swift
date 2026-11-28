import Foundation

/// Bounded read-only legacy HTTPS inspection. No init/config endpoint is exposed.
@MainActor final class Gen1HeaterClient {
    var diagnostic: ((String, [String: String], Error?) -> Void)?
    private var worker: Task<Gen1Info, Error>?
    private var generation = UUID()

    func info(address: String, certificateSHA256: String) async throws -> Gen1Info {
        stop()
        let token = generation
        diagnostic?("gen1_https_started", ["heater_ip": address, "transport": "securetransport_tls12"], nil)
        let job = Task {
            let network = try await Gen1WiFiNetwork.current()
            guard Gen1Protocol.sameSubnet(address, localIP: network.address, mask: network.mask) else {
                throw SetupFailure("Join the same Wi-Fi network as the heater, then retry its firmware check.")
            }
            var attempt = 1
            while true {
                try Task.checkCancellation()
                do {
                    return try await Gen1LegacyTLS.info(address: address, pin: certificateSHA256, interface: network.interface)
                } catch {
                    guard let delay = Gen1HTTPSRetry.delay(afterAttempt: attempt, error: error) else { throw error }
                    diagnostic?("gen1_https_not_ready", ["attempt": String(attempt)], error)
                    try await Task.sleep(nanoseconds: delay)
                    attempt += 1
                }
            }
        }
        worker = job
        return try await withTaskCancellationHandler {
            do {
                let result = try await job.value
                guard generation == token else { throw CancellationError() }
                worker = nil
                diagnostic?("gen1_https_verified", ["gen1_firmware": result.firmware], nil)
                return result
            } catch {
                if generation == token { worker = nil; diagnostic?("gen1_https_failed", [:], error) }
                throw error
            }
        } onCancel: { job.cancel() }
    }
    func stop() { generation = UUID(); worker?.cancel(); worker = nil }
}
