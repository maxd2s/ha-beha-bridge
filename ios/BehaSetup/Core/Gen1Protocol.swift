import Foundation

/// Gen 1 Wi-Fi enrolment experiment. These settings do not imply MQTT migration.
struct Gen1Settings: Codable, Equatable {
    var bssid: String
    var packetDestination: String
    var certificateSHA256: String
    enum CodingKeys: String, CodingKey {
        case bssid
        case packetDestination = "packet_destination"
        case certificateSHA256 = "certificate_sha256"
    }
    func validated() throws -> Self {
        _ = try SetupProfile.deviceID(bssid)
        guard Gen1Protocol.privateIPv4(packetDestination) != nil else {
            throw SetupFailure("Gen 1 packet receiver must be a private IPv4 address on your Wi-Fi network.")
        }
        guard certificateSHA256.count == 64,
              certificateSHA256.allSatisfy({ "0123456789abcdefABCDEF".contains($0) }) else {
            throw SetupFailure("Import the verified Gen 1 certificate fingerprint before setup.")
        }
        return self
    }
}

struct Gen1Acknowledgement: Equatable {
    let deviceID: String
    let address: String
}

struct Gen1Info: Equatable {
    let hardware: String
    let firmware: String
    static func decode(_ data: Data) throws -> Self {
        guard data.count <= 16_384,
              let object = try JSONSerialization.jsonObject(with: data) as? [String: Any],
              let version = object["Version"] as? [String: Any],
              version["hardware"] as? String == "WRF01",
              let firmware = version["firmware"] as? String,
              !firmware.isEmpty, firmware.count <= 20,
              firmware.allSatisfy({ "0123456789.".contains($0) }) else {
            throw SetupFailure("The Wi-Fi reply is not a recognized WRF01 heater. No enrolment token or broker setting was written.")
        }
        return Self(hardware: "WRF01", firmware: firmware)
    }
}

/// ESPTouch v1 framing, checked against Espressif's original Java implementation.
/// Packet lengths encode credentials: never include them in diagnostics.
enum Gen1Protocol {
    static func crc8(_ bytes: [UInt8]) -> UInt8 {
        var crc: UInt8 = 0
        for byte in bytes {
            crc ^= byte
            for _ in 0..<8 { crc = (crc >> 1) ^ (crc & 1 == 1 ? 0x8c : 0) }
        }
        return crc
    }
    static func privateIPv4(_ value: String) -> [UInt8]? {
        let parts = value.split(separator: ".", omittingEmptySubsequences: false)
        guard parts.count == 4 else { return nil }
        let bytes = parts.compactMap { part -> UInt8? in
            guard !part.isEmpty, part.allSatisfy({ $0.isASCII && $0.isNumber }),
                  let byte = UInt8(part), String(byte) == part else { return nil }
            return byte
        }
        guard bytes.count == 4 else { return nil }
        guard bytes[0] == 10 || (bytes[0] == 172 && (16...31).contains(bytes[1])) ||
                (bytes[0] == 192 && bytes[1] == 168) else { return nil }
        return bytes
    }
    static func macBytes(_ value: String) throws -> [UInt8] {
        let id = Array(try SetupProfile.deviceID(value))
        return stride(from: 0, to: 12, by: 2).map { UInt8(String(id[$0..<$0+2]), radix: 16)! }
    }
    static func lengths(ssid: String, password: String, bssid: String, localIP: String) throws -> (data: [Int], total: UInt8) {
        let ssid = Array(ssid.utf8), password = Array(password.utf8)
        guard (1...32).contains(ssid.count), (8...63).contains(password.count),
              !ssid.contains(0), !password.contains(0), let ip = privateIPv4(localIP) else {
            throw SetupFailure("Check the Wi-Fi credentials and join a private 2.4 GHz Wi-Fi network.")
        }
        let bssid = try macBytes(bssid), total = UInt8(9 + ssid.count + password.count)
        var data: [UInt8] = [total, UInt8(password.count), crc8(ssid), crc8(bssid), 0] + ip + password + ssid
        data[4] = data.reduce(0, ^)
        var indexed = Array(data.enumerated()).map { ($0.offset, $0.element) }
        for (offset, byte) in bssid.enumerated() {
            indexed.insert((Int(total) + offset, byte), at: min(5 + 4 * offset, indexed.count))
        }
        return (indexed.flatMap { index, byte -> [Int] in
            let check = Int(crc8([byte, UInt8(index)])), value = Int(byte)
            return [40 + (check & 0xf0) + (value >> 4), 40 + 0x100 + index,
                    40 + ((check & 0x0f) << 4) + (value & 0x0f)]
        }, total)
    }
    static func acknowledgement(_ data: Data, total: UInt8, expectedID: String, sourceIP: String) -> Gen1Acknowledgement? {
        let bytes = Array(data)
        guard bytes.count == 11, bytes[0] == total,
              let expected = try? macBytes(expectedID), Array(bytes[1..<7]) == expected else { return nil }
        let address = bytes[7..<11].map(String.init).joined(separator: ".")
        guard privateIPv4(address) != nil, address == sourceIP else { return nil }
        return Gen1Acknowledgement(deviceID: expected.map { String(format: "%02x", $0) }.joined(), address: address)
    }
    static func sameSubnet(_ address: String, localIP: String, mask: String) -> Bool {
        guard let address = privateIPv4(address), let local = privateIPv4(localIP) else { return false }
        let bits = mask.split(separator: ".").compactMap { UInt8($0) }
        guard bits.count == 4, bits.contains(where: { $0 != 0 }) else { return false }
        // Exclude this subnet's network and broadcast addresses.
        let network = zip(local, bits).map { $0 & $1 }
        let broadcast = zip(network, bits).map { $0 | ~$1 }
        return zip(address, bits).map { $0 & $1 } == network && address != network && address != broadcast
    }
}

/// Small bounded parser for the heater's HTTP/1.x info response.
enum Gen1HTTP {
    static func body(_ response: Data, ended: Bool) throws -> Data? {
        guard response.count <= 20_480 else { throw SetupFailure("Gen 1 HTTPS response is too large.") }
        guard let split = response.range(of: Data("\r\n\r\n".utf8)) else {
            if ended { throw SetupFailure("Incomplete Gen 1 HTTPS headers.") }; return nil
        }
        let header = String(decoding: response[..<split.lowerBound], as: UTF8.self)
        let lines = header.components(separatedBy: "\r\n")
        let status = lines[0].split(separator: " ")
        guard status.count >= 2, ["HTTP/1.0", "HTTP/1.1"].contains(status[0]), status[1] == "200" else {
            throw SetupFailure("Heater rejected the read-only info request.")
        }
        var length: Int?
        for line in lines.dropFirst() {
            guard let separator = line.firstIndex(of: ":") else { throw SetupFailure("Invalid Gen 1 HTTPS header.") }
            let key = line[..<separator].lowercased()
            let value = line[line.index(after: separator)...].trimmingCharacters(in: .whitespaces)
            guard key != "transfer-encoding" else { throw SetupFailure("Unexpected Gen 1 HTTPS transfer encoding.") }
            if key == "content-length" {
                guard length == nil, let count = Int(value), (0...16_384).contains(count) else { throw SetupFailure("Invalid Gen 1 HTTPS response length.") }
                length = count
            }
        }
        let body = Data(response[split.upperBound...])
        if let length {
            guard body.count <= length else { throw SetupFailure("Unexpected data after Gen 1 HTTPS response.") }
            if body.count == length { return body }
            if ended { throw SetupFailure("Incomplete Gen 1 HTTPS body.") }
            return nil
        }
        if ended { return body }
        return nil
    }
}

/// A recent full-MAC acknowledgement can resume read-only inspection after an
/// app update. It is historical evidence, not a new discovery/identity claim.
enum Gen1Resume {
    static func acknowledgement(events: [DiagnosticEvent], deviceID: String, now: Date = Date()) -> Gen1Acknowledgement? {
        guard let id = try? SetupProfile.deviceID(deviceID) else { return nil }
        // A subsequent enrolment attempt invalidates an earlier acknowledgement.
        for event in events.reversed() {
            guard event.details["device_id"] == id else { continue }
            if event.event == "gen1_started" { return nil }
            if event.event == "gen1_wifi_acknowledged" {
                let age = now.timeIntervalSince(event.time)
                guard age >= 0, age <= 86_400,
                      let ip = event.details["heater_ip"], Gen1Protocol.privateIPv4(ip) != nil else { return nil }
                return Gen1Acknowledgement(deviceID: id, address: ip)
            }
        }
        return nil
    }
}

/// Only repeat a read when TCP explicitly refused the connection. TLS errors,
/// permission failures, timeouts, and state-changing enrolment are never retried.
enum Gen1HTTPSRetry {
    static func delay(afterAttempt attempt: Int, error: Error) -> UInt64? {
        let error = error as NSError
        guard error.domain == NSPOSIXErrorDomain, error.code == 61, (1...3).contains(attempt) else { return nil }
        return UInt64(attempt * 2) * 1_000_000_000
    }
    static func advice(_ error: Error) -> String? {
        let error = error as NSError
        guard error.domain == NSPOSIXErrorDomain, error.code == 61 else { return nil }
        return "The heater’s HTTPS service is not accepting connections (code 61). This does not mean its Wi-Fi settings failed. Leave it powered on and retry the firmware check once it is ready; do not reset it just because of this error."
    }
}
