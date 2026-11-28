import XCTest
import CryptoKit
@testable import BehaSetupCore

final class Gen1Tests: XCTestCase {
    func testEncodingMatchesIndependentEspressifJavaFixtures() throws {
        let cases = [
            ("TestWiFi", "testpass123", "010203040506", "192.168.1.25", "5517e2761546ce9ea16fa907aad08e1b0203863856924eb8e74342c1abb6fe50"),
            ("Café", "pässword42", "aabbccddeeff", "10.0.0.17", "e8348834234ae58b7f05f967420f357a546ea46d1e6a9e77862c9c804b8ca058"),
            (String(repeating: "a", count: 32), String(repeating: "b", count: 63), "112233445566", "172.16.0.250", "33531c33a319ada527787509fdaf2174c395b92df25aa51442ce2d293cab5b59")
        ]
        for (ssid, password, bssid, ip, digest) in cases {
            let frame = try Gen1Protocol.lengths(ssid: ssid, password: password, bssid: bssid, localIP: ip)
            let actual = SHA256.hash(data: Data(frame.data.map(String.init).joined(separator: ",").utf8)).map { String(format: "%02x", $0) }.joined()
            XCTAssertEqual(actual, digest)
            XCTAssertEqual(Int(frame.total), 9 + ssid.utf8.count + password.utf8.count)
        }
        XCTAssertEqual(Gen1Protocol.crc8(Array("123456789".utf8)), 0xa1)
    }
    func testAckRequiresFullSelectedMACSourceIPAndLength() {
        let data = Data([27, 1, 2, 3, 4, 5, 6, 192, 168, 1, 40])
        let ack = Gen1Protocol.acknowledgement(data, total: 27, expectedID: "010203040506", sourceIP: "192.168.1.40")
        XCTAssertEqual(ack, Gen1Acknowledgement(deviceID: "010203040506", address: "192.168.1.40"))
        XCTAssertNil(Gen1Protocol.acknowledgement(data, total: 28, expectedID: "010203040506", sourceIP: "192.168.1.40"))
        XCTAssertNil(Gen1Protocol.acknowledgement(data, total: 27, expectedID: "aabbccddeeff", sourceIP: "192.168.1.40"))
        XCTAssertNil(Gen1Protocol.acknowledgement(data, total: 27, expectedID: "010203040506", sourceIP: "192.168.1.41"))
        XCTAssertNil(Gen1Protocol.acknowledgement(data + Data([0]), total: 27, expectedID: "010203040506", sourceIP: "192.168.1.40"))
    }
    func testUnicastDestinationMustBePrivateHostOnWiFiSubnet() {
        for address in ["0.0.0.0", "127.0.0.1", "224.1.1.1", "255.255.255.255", "8.8.8.8", "169.254.1.2", "192.168.1.00", "10.1.2.3x"] {
            XCTAssertNil(Gen1Protocol.privateIPv4(address))
        }
        for address in ["192.168.1.0", "192.168.1.255", "192.168.2.40", "8.8.8.8"] {
            XCTAssertFalse(Gen1Protocol.sameSubnet(address, localIP: "192.168.1.25", mask: "255.255.255.0"))
        }
        XCTAssertTrue(Gen1Protocol.sameSubnet("192.168.1.40", localIP: "192.168.1.25", mask: "255.255.255.0"))
        XCTAssertFalse(Gen1Protocol.sameSubnet("10.0.1.40", localIP: "10.0.1.25", mask: "0.0.0.0"))
    }
    func testMalformedCredentialsAreRejectedBeforeSending() {
        for (ssid, password) in [("", "testpass123"), ("Test", "short"), ("Test\0", "testpass123"), (String(repeating: "é", count: 17), "testpass123")] {
            XCTAssertThrowsError(try Gen1Protocol.lengths(ssid: ssid, password: password, bssid: "010203040506", localIP: "192.168.1.25"))
        }
        XCTAssertThrowsError(try Gen1Protocol.lengths(ssid: "Test", password: "testpass123", bssid: "123", localIP: "192.168.1.25"))
    }
    func testLegacyProfilesStillImportAndGen1RequiresPin() throws {
        let data = Data(#"{"ssid":"TestWiFi","password":"testpass123","broker_uri":"mqtt://192.168.1.10:1883","heaters":[{"name":"Example","device_id":"010203040506"}]}"#.utf8)
        let old = try SetupProfile.decode(data)
        XCTAssertNil(old.gen1)
        var updated = old
        updated.gen1 = Gen1Settings(bssid: "010203040506", packetDestination: "192.168.1.11", certificateSHA256: String(repeating: "a", count: 64))
        XCTAssertEqual(try SetupProfile.decode(JSONEncoder().encode(updated)), updated)
        updated.gen1?.certificateSHA256 = "not a certificate"
        XCTAssertThrowsError(try updated.validated())
    }
    func testHTTPParsingRejectsFalseSuccessAndTruncation() throws {
        let body = Data(#"{"Version":{"hardware":"WRF01","firmware":"5.2"}}"#.utf8)
        let head = Data("HTTP/1.1 200 OK\r\nContent-Length: \(body.count)\r\n\r\n".utf8)
        XCTAssertNil(try Gen1HTTP.body(head, ended: false))
        XCTAssertEqual(try Gen1HTTP.body(head + body, ended: false), body)
        XCTAssertThrowsError(try Gen1HTTP.body(head + body.dropLast(), ended: true))
        XCTAssertThrowsError(try Gen1HTTP.body(head + body + Data([0]), ended: false))
        for headers in ["HTTP/1.1 403 Forbidden\r\n\r\n", "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n", "HTTP/1.1 200 OK\r\nContent-Length: 1\r\nContent-Length: 1\r\n\r\n"] {
            XCTAssertThrowsError(try Gen1HTTP.body(Data(headers.utf8), ended: true))
        }
        XCTAssertThrowsError(try Gen1HTTP.body(Data(repeating: 0, count: 20_481), ended: true))
        XCTAssertEqual(try Gen1Info.decode(body), Gen1Info(hardware: "WRF01", firmware: "5.2"))
        XCTAssertThrowsError(try Gen1Info.decode(Data(#"{"Version":{"hardware":"other","firmware":"5.2"}}"#.utf8)))
    }
    func testGen1DiagnosticsExcludeCredentialBearingLengthsTokensAndPayloads() throws {
        var report = DiagnosticReport(appVersion: "test", systemVersion: "test")
        let secret = "SECRET_MUST_NOT_APPEAR"
        report.record("gen1_stopped", details: ["token": secret, "ssid": secret, "packet_lengths": secret, "payload": secret, "url": secret, "password": secret, "gen1_firmware": secret], error: NSError(domain: NSURLErrorDomain, code: -1200, userInfo: [NSLocalizedDescriptionKey: secret]))
        XCTAssertFalse(String(decoding: try report.encoded(), as: UTF8.self).contains(secret))
        report.record("gen1_info_verified", details: ["gen1_firmware": "5.2", "heater_ip": "192.168.1.40"])
        XCTAssertEqual(report.events.last?.details["gen1_firmware"], "5.2")
    }
    func testResumeUsesRecentSelectedHeaterAcknowledgementAndRejectsNewAttempts() {
        let now = Date()
        let ack = DiagnosticEvent(time: now.addingTimeInterval(-60), event: "gen1_wifi_acknowledged", details: ["device_id": "010203040506", "heater_ip": "192.168.1.40"], error: nil)
        XCTAssertEqual(Gen1Resume.acknowledgement(events: [ack], deviceID: "01:02:03:04:05:06", now: now)?.address, "192.168.1.40")
        XCTAssertNil(Gen1Resume.acknowledgement(events: [ack], deviceID: "aabbccddeeff", now: now))
        XCTAssertNil(Gen1Resume.acknowledgement(events: [ack], deviceID: "010203040506", now: now.addingTimeInterval(86_400)))
        XCTAssertNil(Gen1Resume.acknowledgement(events: [ack], deviceID: "010203040506", now: now.addingTimeInterval(-120)))
        let restart = DiagnosticEvent(time: now, event: "gen1_started", details: ["device_id": "010203040506"], error: nil)
        XCTAssertNil(Gen1Resume.acknowledgement(events: [ack, restart], deviceID: "010203040506", now: now))
        let failedRead = DiagnosticEvent(time: now, event: "gen1_info_retry_failed", details: ["device_id": "010203040506"], error: nil)
        XCTAssertNotNil(Gen1Resume.acknowledgement(events: [ack, failedRead], deviceID: "010203040506", now: now))
    }

    func testRefusedReadRetriesAreBoundedAndNeverApplyToTLSOrPermissionErrors() {
        let refused = NSError(domain: NSPOSIXErrorDomain, code: 61)
        XCTAssertEqual(Gen1HTTPSRetry.delay(afterAttempt: 1, error: refused), 2_000_000_000)
        XCTAssertEqual(Gen1HTTPSRetry.delay(afterAttempt: 3, error: refused), 6_000_000_000)
        XCTAssertNil(Gen1HTTPSRetry.delay(afterAttempt: 4, error: refused))
        XCTAssertNil(Gen1HTTPSRetry.delay(afterAttempt: 0, error: refused))
        for error in [NSError(domain: NSOSStatusErrorDomain, code: -9800), NSError(domain: NSPOSIXErrorDomain, code: 13), NSError(domain: NSPOSIXErrorDomain, code: 60)] {
            XCTAssertNil(Gen1HTTPSRetry.delay(afterAttempt: 1, error: error))
        }
        XCTAssertNil(Gen1HTTPSRetry.delay(afterAttempt: 1, error: CancellationError()))
        XCTAssertTrue(Gen1HTTPSRetry.advice(refused)!.contains("does not mean its Wi-Fi settings failed"))
    }

}
