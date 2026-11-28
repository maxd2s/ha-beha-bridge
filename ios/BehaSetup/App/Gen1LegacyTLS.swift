import Foundation
import Security
import CryptoKit
import Darwin

/// WRF01 requires RSA/AES-CBC-SHA256 suites not offered by Network.framework.
/// SecureTransport is deprecated but still available on supported iOS versions.
/// Its use is confined to read-only, private-IP requests with an exact leaf pin.
enum Gen1LegacyTLS {
    static func info(address: String, pin: String, interface: String, port: UInt16 = 443) async throws -> Gen1Info {
        let worker = Task.detached(priority: .userInitiated) {
            try request(address: address, pin: pin, interface: interface, port: port)
        }
        return try await withTaskCancellationHandler { try await worker.value } onCancel: { worker.cancel() }
    }
    private static func request(address: String, pin: String, interface: String, port: UInt16) throws -> Gen1Info {
        guard Gen1Protocol.privateIPv4(address) != nil, pin.count == 64,
              pin.allSatisfy({ "0123456789abcdefABCDEF".contains($0) }) else { throw SetupFailure("Invalid private heater address or certificate pin.") }
        let fd = socket(AF_INET, SOCK_STREAM, 0)
        guard fd >= 0 else { throw posix() }; defer { close(fd) }
        guard fcntl(fd, F_SETFL, O_NONBLOCK) == 0 else { throw posix() }
        var one: Int32 = 1
        guard setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &one, socklen_t(MemoryLayout.size(ofValue: one))) == 0 else { throw posix() }
        var index = if_nametoindex(interface)
        guard index != 0, setsockopt(fd, IPPROTO_IP, IP_BOUND_IF, &index, socklen_t(MemoryLayout.size(ofValue: index))) == 0 else { throw posix() }
        var peer = sockaddr_in(); peer.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        peer.sin_family = sa_family_t(AF_INET); peer.sin_port = port.bigEndian
        _ = address.withCString { inet_pton(AF_INET, $0, &peer.sin_addr) }
        let result = withUnsafePointer(to: &peer) { p in p.withMemoryRebound(to: sockaddr.self, capacity: 1) { connect(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) } }
        guard result == 0 || errno == EINPROGRESS else { throw posix() }
        let deadline = ProcessInfo.processInfo.systemUptime + 15
        func check() throws {
            try Task.checkCancellation()
            guard ProcessInfo.processInfo.systemUptime < deadline else { throw SetupFailure("The heater’s legacy HTTPS check timed out. No enrolment token or server override was written.") }
        }
        var pending = pollfd(fd: fd, events: Int16(POLLOUT), revents: 0)
        while poll(&pending, 1, 25) == 0 { try check() }
        var socketError: Int32 = 0, size = socklen_t(MemoryLayout<Int32>.size)
        guard getsockopt(fd, SOL_SOCKET, SO_ERROR, &socketError, &size) == 0 else { throw posix() }
        guard socketError == 0 else { throw NSError(domain: NSPOSIXErrorDomain, code: Int(socketError)) }
        guard let context = SSLCreateContext(nil, .clientSide, .streamType) else { throw SetupFailure("Legacy TLS is unavailable on this device.") }
        let io = LegacySocket(fd: fd)
        return try withExtendedLifetime(io) {
            defer { _ = SSLClose(context) }
            try status(SSLSetIOFuncs(context, legacyRead, legacyWrite))
            try status(SSLSetConnection(context, Unmanaged.passUnretained(io).toOpaque()))
            try status(SSLSetProtocolVersionMin(context, .tlsProtocol12))
            try status(SSLSetProtocolVersionMax(context, .tlsProtocol12))
            let suites: [SSLCipherSuite] = [0x003d, 0x003c, 0x0035, 0x002f]
            try status(SSLSetEnabledCiphers(context, suites, suites.count))
            // A unique session ID prevents cached sessions skipping pin validation.
            let sessionID = Array(UUID().uuidString.utf8)
            try status(SSLSetPeerID(context, sessionID, sessionID.count))
            try status(SSLSetSessionOption(context, .breakOnServerAuth, true))
            var verified = false
            while true {
                try check()
                let code = SSLHandshake(context)
                if code == errSSLPeerAuthCompleted {
                    var trust: SecTrust?
                    try status(SSLCopyPeerTrust(context, &trust))
                    guard let trust, let chain = SecTrustCopyCertificateChain(trust) as? [SecCertificate], let certificate = chain.first else {
                        throw SetupFailure("The heater did not supply its pinned certificate.")
                    }
                    let bytes = SecCertificateCopyData(certificate) as Data
                    guard SHA256.hash(data: bytes).map({ String(format: "%02x", $0) }).joined() == pin.lowercased() else {
                        throw SetupFailure("The heater certificate does not match the setup file. No request was sent.")
                    }
                    verified = true
                } else if code == errSSLWouldBlock { _ = usleep(5_000) }
                else { try status(code); break }
            }
            guard verified else { throw SetupFailure("TLS completed without a fresh certificate pin check. No request was sent.") }
            let request = Array("GET /client?command=info HTTP/1.1\r\nHost: \(address)\r\nConnection: close\r\n\r\n".utf8)
            var offset = 0
            while offset < request.count {
                try check(); var written = 0
                let code = request.withUnsafeBytes { SSLWrite(context, $0.baseAddress!.advanced(by: offset), request.count-offset, &written) }
                offset += written
                if code == errSSLWouldBlock { _ = usleep(5_000) } else { try status(code) }
            }
            var response = Data(), buffer = [UInt8](repeating: 0, count: 4096)
            while true {
                try check(); var received = 0
                let code = SSLRead(context, &buffer, buffer.count, &received)
                response.append(contentsOf: buffer.prefix(received))
                let ended = code == errSSLClosedGraceful || code == errSSLClosedNoNotify
                if let body = try Gen1HTTP.body(response, ended: ended) { return try Gen1Info.decode(body) }
                if code == errSSLWouldBlock { _ = usleep(5_000) }
                else if code != noErr { try status(code) }
            }
        }
    }
    private static func posix() -> NSError { NSError(domain: NSPOSIXErrorDomain, code: Int(errno)) }
    private static func status(_ code: OSStatus) throws {
        guard code == noErr else { throw NSError(domain: NSOSStatusErrorDomain, code: Int(code)) }
    }
}
private final class LegacySocket {
    let fd: Int32
    init(fd: Int32) { self.fd = fd }
}
private let legacyRead: SSLReadFunc = { connection, data, length in
    let io = Unmanaged<LegacySocket>.fromOpaque(connection).takeUnretainedValue()
    let count = Darwin.read(io.fd, data, length.pointee)
    if count > 0 { let requested = length.pointee; length.pointee = count; return count == requested ? noErr : errSSLWouldBlock }
    length.pointee = 0
    if count == 0 { return errSSLClosedGraceful }
    return errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR ? errSSLWouldBlock : errSSLClosedAbort
}
private let legacyWrite: SSLWriteFunc = { connection, data, length in
    let io = Unmanaged<LegacySocket>.fromOpaque(connection).takeUnretainedValue()
    let count = Darwin.write(io.fd, data, length.pointee)
    if count >= 0 { let requested = length.pointee; length.pointee = count; return count == requested ? noErr : errSSLWouldBlock }
    length.pointee = 0
    return errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR ? errSSLWouldBlock : errSSLClosedAbort
}
