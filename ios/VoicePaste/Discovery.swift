import Foundation

/// Finds the VoicePaste PC on the same Wi-Fi. No link or key to type.
///
/// iOS 16 and later block UDP broadcast unless the app has Apple's
/// multicast entitlement. A sideloaded app cannot get that entitlement,
/// so when broadcast finds nothing this also asks each address on the
/// Wi-Fi subnet directly. The PC answers both kinds of probe the same way.
enum Discovery {
    static let port: UInt16 = 8766
    private static let magic = "VOICEPASTE2?"

    static func findPC(completion: @escaping (String?) -> Void) {
        DispatchQueue.global(qos: .utility).async {
            let url = discover()
            DispatchQueue.main.async { completion(url) }
        }
    }

    private static func discover() -> String? {
        let fd = socket(AF_INET, SOCK_DGRAM, 0)
        guard fd >= 0 else { return nil }
        defer { close(fd) }

        var yes: Int32 = 1
        setsockopt(fd, SOL_SOCKET, SO_BROADCAST, &yes, socklen_t(MemoryLayout<Int32>.size))

        var tv = timeval(tv_sec: 0, tv_usec: 600_000)
        setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, socklen_t(MemoryLayout<timeval>.size))
        sendProbes(fd, to: broadcastAddresses())
        if let url = receive(fd) { return url }

        sendProbes(fd, to: subnetAddresses())
        tv = timeval(tv_sec: 1, tv_usec: 0)
        setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, socklen_t(MemoryLayout<timeval>.size))
        return receive(fd)
    }

    private static func sendProbes(_ fd: Int32, to hosts: [String]) {
        let message = Array(magic.utf8)
        for host in hosts {
            var addr = sockaddr_in()
            addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
            addr.sin_family = sa_family_t(AF_INET)
            addr.sin_port = port.bigEndian
            addr.sin_addr.s_addr = host.withCString { inet_addr($0) }
            guard addr.sin_addr.s_addr != 0xFFFF_FFFF else { continue }
            _ = message.withUnsafeBytes { raw in
                withUnsafePointer(to: &addr) { pointer in
                    pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) { sockaddrPointer in
                        sendto(
                            fd,
                            raw.baseAddress,
                            message.count,
                            0,
                            sockaddrPointer,
                            socklen_t(MemoryLayout<sockaddr_in>.size)
                        )
                    }
                }
            }
        }
    }

    private static func receive(_ fd: Int32) -> String? {
        var buffer = [UInt8](repeating: 0, count: 2048)
        let received = recv(fd, &buffer, buffer.count, 0)
        guard received > 0 else { return nil }
        let data = Data(buffer[0..<received])
        guard let raw = try? JSONSerialization.jsonObject(with: data),
              let object = raw as? [String: Any],
              let url = object["url"] as? String,
              url.hasPrefix("http") else { return nil }
        return url
    }

    /// Every broadcast address this phone can use, including the Wi-Fi subnet.
    private static func broadcastAddresses() -> [String] {
        var results = ["255.255.255.255"]
        var ifaddr: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&ifaddr) == 0, let first = ifaddr else { return results }
        defer { freeifaddrs(ifaddr) }
        var pointer: UnsafeMutablePointer<ifaddrs>? = first
        while let current = pointer {
            let flags = Int32(current.pointee.ifa_flags)
            if (flags & IFF_UP) != 0,
               (flags & IFF_BROADCAST) != 0,
               let address = current.pointee.ifa_addr,
               address.pointee.sa_family == UInt8(AF_INET),
               let mask = current.pointee.ifa_netmask {
                let ip = address.withMemoryRebound(to: sockaddr_in.self, capacity: 1) {
                    $0.pointee.sin_addr.s_addr
                }
                let netmask = mask.withMemoryRebound(to: sockaddr_in.self, capacity: 1) {
                    $0.pointee.sin_addr.s_addr
                }
                var broadcast = in_addr(s_addr: ip | ~netmask)
                var text = [CChar](repeating: 0, count: Int(INET_ADDRSTRLEN))
                if inet_ntop(AF_INET, &broadcast, &text, socklen_t(INET_ADDRSTRLEN)) != nil {
                    let value = String(cString: text)
                    if !results.contains(value) { results.append(value) }
                }
            }
            pointer = current.pointee.ifa_next
        }
        return results
    }

    /// The addresses of the phone's own Wi-Fi subnet, so the PC can be
    /// found without broadcast. Only `en*` interfaces are used, so the
    /// cellular network never gets a sweep.
    private static func subnetAddresses() -> [String] {
        var results: [String] = []
        var ifaddr: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&ifaddr) == 0, let first = ifaddr else { return results }
        defer { freeifaddrs(ifaddr) }
        var pointer: UnsafeMutablePointer<ifaddrs>? = first
        while let current = pointer {
            let flags = Int32(current.pointee.ifa_flags)
            if (flags & IFF_UP) != 0,
               (flags & IFF_LOOPBACK) == 0,
               let name = current.pointee.ifa_name,
               String(cString: name).hasPrefix("en"),
               let address = current.pointee.ifa_addr,
               address.pointee.sa_family == UInt8(AF_INET),
               let mask = current.pointee.ifa_netmask {
                let ip = address.withMemoryRebound(to: sockaddr_in.self, capacity: 1) {
                    UInt32(bigEndian: $0.pointee.sin_addr.s_addr)
                }
                let netmask = mask.withMemoryRebound(to: sockaddr_in.self, capacity: 1) {
                    UInt32(bigEndian: $0.pointee.sin_addr.s_addr)
                }
                if ip != 0, (ip >> 24) != 127, (ip & 0xFFFF_0000) != 0xA9FE_0000 {
                    results.append(contentsOf: hosts(in: ip, mask: netmask))
                }
            }
            pointer = current.pointee.ifa_next
        }
        return Array(results.prefix(512))
    }

    private static func hosts(in address: UInt32, mask: UInt32) -> [String] {
        guard mask != 0 else { return [] }
        let network = address & mask
        let broadcast = network | ~mask
        var first = network + 1
        var last = broadcast &- 1
        guard last > first else { return [] }
        // A big network has too many hosts. Use the /24 that holds this
        // phone, where a home or office PC normally sits.
        if last - first > 253 {
            let subnet = address & 0xFFFF_FF00
            first = subnet + 1
            last = subnet | 0xFF
        }
        var results: [String] = []
        var host = first
        while host <= last {
            if host != address { results.append(ipText(host)) }
            host += 1
        }
        return results
    }

    private static func ipText(_ value: UInt32) -> String {
        var address = in_addr(s_addr: value.bigEndian)
        var text = [CChar](repeating: 0, count: Int(INET_ADDRSTRLEN))
        guard inet_ntop(AF_INET, &address, &text, socklen_t(INET_ADDRSTRLEN)) != nil else {
            return ""
        }
        return String(cString: text)
    }
}
