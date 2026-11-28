import Foundation
import Network
import Darwin

struct Gen1WiFiNetwork: Sendable {
    let interface: String
    let address: String
    let mask: String

    static func current() async throws -> Self {
        let monitor = NWPathMonitor(requiredInterfaceType: .wifi)
        let paths = AsyncStream<NWPath> { continuation in
            monitor.pathUpdateHandler = { continuation.yield($0) }
            continuation.onTermination = { _ in monitor.cancel() }
            monitor.start(queue: DispatchQueue(label: "beha.gen1.wifi-path"))
        }
        defer { monitor.cancel() }
        return try await withThrowingTaskGroup(of: Self.self) { group in
            group.addTask {
                for await path in paths {
                    try Task.checkCancellation()
                    guard path.status == .satisfied,
                          let wifi = path.availableInterfaces.first(where: { $0.type == .wifi }) else {
                        throw SetupFailure("Join the heater’s 2.4 GHz Wi-Fi network in iPhone Settings, then retry.")
                    }
                    var first: UnsafeMutablePointer<ifaddrs>?
                    guard getifaddrs(&first) == 0, let first else { throw posixError() }
                    defer { freeifaddrs(first) }
                    var cursor: UnsafeMutablePointer<ifaddrs>? = first
                    while let entry = cursor {
                        defer { cursor = entry.pointee.ifa_next }
                        guard String(cString: entry.pointee.ifa_name) == wifi.name,
                              let addr = entry.pointee.ifa_addr, addr.pointee.sa_family == UInt8(AF_INET),
                              let mask = entry.pointee.ifa_netmask else { continue }
                        let address = numericIP(addr), netmask = numericIP(mask)
                        guard Gen1Protocol.privateIPv4(address) != nil else { continue }
                        return Self(interface: wifi.name, address: address, mask: netmask)
                    }
                    throw SetupFailure("Wi-Fi has no private IPv4 address. Wait for it to connect, then retry.")
                }
                throw CancellationError()
            }
            group.addTask {
                try await Task.sleep(nanoseconds: 5_000_000_000)
                throw SetupFailure("Checking iPhone Wi-Fi timed out.")
            }
            defer { group.cancelAll() }
            return try await group.next()!
        }
    }
}

/// Personal Team experiment: ordinary, on-subnet unicast only. No broadcast or
/// multicast entitlement is requested. WRF01 decoding of this variant is unproven.
enum Gen1WiFiTransport {
    static func enrol(profile: SetupProfile, expectedID: String, network: Gen1WiFiNetwork,
                      progress: @escaping @Sendable (Int) async -> Void) async throws -> Gen1Acknowledgement {
        let job = Task.detached(priority: .userInitiated) {
            try await run(profile: profile, expectedID: expectedID, network: network, progress: progress)
        }
        return try await withTaskCancellationHandler { try await job.value } onCancel: { job.cancel() }
    }
    private static func run(profile: SetupProfile, expectedID: String, network: Gen1WiFiNetwork,
                            progress: @Sendable (Int) async -> Void) async throws -> Gen1Acknowledgement {
        guard let settings = profile.gen1,
              Gen1Protocol.sameSubnet(settings.packetDestination, localIP: network.address, mask: network.mask),
              settings.packetDestination != network.address else {
            throw SetupFailure("The packet receiver must be a different device on the iPhone’s Wi-Fi subnet.")
        }
        let frame = try Gen1Protocol.lengths(ssid: profile.ssid, password: profile.password,
                                             bssid: settings.bssid, localIP: network.address)
        let sender = socket(AF_INET, SOCK_DGRAM, 0)
        guard sender >= 0 else { throw posixError() }
        defer { close(sender) }
        let receiver = socket(AF_INET, SOCK_DGRAM, 0)
        guard receiver >= 0 else { throw posixError() }
        defer { close(receiver) }
        var interface = if_nametoindex(network.interface)
        guard interface != 0 else { throw SetupFailure("Wi-Fi disconnected before setup started.") }
        for fd in [sender, receiver] {
            guard setsockopt(fd, IPPROTO_IP, IP_BOUND_IF, &interface, socklen_t(MemoryLayout.size(ofValue: interface))) == 0 else { throw posixError() }
            guard fcntl(fd, F_SETFL, O_NONBLOCK) == 0 else { throw posixError() }
        }
        var local = socketAddress(network.address, port: 0)
        guard withSocketAddress(&local, { Darwin.bind(sender, $0, $1) }) == 0 else { throw posixError() }
        var listening = socketAddress("0.0.0.0", port: 18266)
        guard withSocketAddress(&listening, { Darwin.bind(receiver, $0, $1) }) == 0 else { throw posixError() }
        var destination = socketAddress(settings.packetDestination, port: 7001)
        // Establish receiver reachability and Local Network permission before
        // sending any credential-bearing lengths. The receiver only discards data.
        let nonce = UUID().uuidString
        let hello = Data("BEHA-GEN1-HELLO:\(nonce)".utf8)
        let expectedReply = Data("BEHA-GEN1-READY:\(nonce)".utf8)
        let preflightEnd = ProcessInfo.processInfo.systemUptime + 15
        var nextHello = 0.0, receiverReady = false
        while ProcessInfo.processInfo.systemUptime < preflightEnd {
            try Task.checkCancellation()
            let now = ProcessInfo.processInfo.systemUptime
            if now >= nextHello {
                try send(hello, socket: sender, destination: &destination)
                nextHello = now + 1
            }
            if let (data, source, port) = try receive(sender), data == expectedReply,
               source == settings.packetDestination, port == 7001 { receiverReady = true; break }
            _ = usleep(20_000)
        }
        guard receiverReady else {
            throw SetupFailure("The local packet receiver did not reply. Start tools/gen1_packet_receiver.py on the configured computer and allow iPhone Local Network access. No Wi-Fi credentials were sent.")
        }
        await progress(0)
        let start = ProcessInfo.processInfo.systemUptime
        var sequence = 0, guide = 0, lastProgress = 0
        while true {
            try Task.checkCancellation()
            let elapsed = ProcessInfo.processInfo.systemUptime - start
            if elapsed >= 90 { break }
            if elapsed < 85 {
                let length: Int
                if elapsed.truncatingRemainder(dividingBy: 6) < 2 {
                    length = [515, 514, 513, 512][guide % 4]; guide += 1
                } else {
                    length = frame.data[sequence % frame.data.count]; sequence += 1
                }
                try send(Data(repeating: 1, count: length), socket: sender, destination: &destination)
            }
            // Bound the drain so unrelated LAN traffic cannot starve timeout/cancel.
            for _ in 0..<16 {
                guard let (data, source, _) = try receive(receiver) else { break }
                if let ack = Gen1Protocol.acknowledgement(data, total: frame.total, expectedID: expectedID, sourceIP: source),
                   Gen1Protocol.sameSubnet(ack.address, localIP: network.address, mask: network.mask) {
                    return ack
                }
            }
            let seconds = Int(elapsed)
            if seconds >= lastProgress + 5 { lastProgress = seconds; await progress(seconds) }
            _ = usleep(8_000)
        }
        throw SetupFailure("No acknowledgement from the selected heater within 90 seconds. Gen 1 may not accept unicast setup, or its setup window may have ended. Wi-Fi credentials were sent; check the heater before retrying. No enrolment token or server override was written.")
    }
    private static func send(_ data: Data, socket: Int32, destination: inout sockaddr_in) throws {
        let count = data.withUnsafeBytes { buffer in
            withSocketAddress(&destination) { sendto(socket, buffer.baseAddress, buffer.count, 0, $0, $1) }
        }
        guard count == data.count else { throw posixError() }
    }
    private static func receive(_ fd: Int32) throws -> (Data, String, UInt16)? {
        var buffer = [UInt8](repeating: 0, count: 1024), source = sockaddr_in()
        var size = socklen_t(MemoryLayout<sockaddr_in>.size)
        let count = withUnsafeMutablePointer(to: &source) { pointer in
            pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) { recvfrom(fd, &buffer, buffer.count, 0, $0, &size) }
        }
        if count < 0 {
            if errno == EAGAIN || errno == EWOULDBLOCK { return nil }
            throw posixError()
        }
        let ip = withUnsafePointer(to: &source) { pointer in
            pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) { numericIP($0) }
        }
        return (Data(buffer.prefix(count)), ip, UInt16(bigEndian: source.sin_port))
    }
}

private func posixError() -> NSError { NSError(domain: NSPOSIXErrorDomain, code: Int(errno)) }
private func numericIP(_ address: UnsafePointer<sockaddr>) -> String {
    var buffer = [CChar](repeating: 0, count: Int(NI_MAXHOST))
    guard getnameinfo(address, socklen_t(address.pointee.sa_len), &buffer, socklen_t(buffer.count), nil, 0, NI_NUMERICHOST) == 0 else { return "" }
    return String(cString: buffer)
}
private func socketAddress(_ ip: String, port: UInt16) -> sockaddr_in {
    var address = sockaddr_in()
    address.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
    address.sin_family = sa_family_t(AF_INET); address.sin_port = port.bigEndian
    _ = ip.withCString { inet_pton(AF_INET, $0, &address.sin_addr) }
    return address
}
private func withSocketAddress<T>(_ address: inout sockaddr_in, _ body: (UnsafePointer<sockaddr>, socklen_t) -> T) -> T {
    withUnsafePointer(to: &address) { pointer in
        pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) { body($0, socklen_t(MemoryLayout<sockaddr_in>.size)) }
    }
}
