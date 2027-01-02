import Foundation
import Security
import WebKit
import AppKit

@main @MainActor struct LinkTest {
    static func main() async throws {
        let args = CommandLine.arguments
        guard args.count == 4, let home = HomeIdentity(args[1]) else {
            fatalError("Expected card link and two DER fixtures")
        }
        func trust(_ path: String) throws -> SecTrust {
            let data = try Data(contentsOf: URL(fileURLWithPath: path))
            let leaf = SecCertificateCreateWithData(nil, data as CFData)!
            var value: SecTrust?
            let result = SecTrustCreateWithCertificates(leaf, SecPolicyCreateSSL(true, home.host as CFString), &value)
            precondition(result == errSecSuccess)
            return value!
        }
        precondition(home.link == args[1])
        precondition(home.accepts(home.root))
        for url in ["http://\(home.host):8443/", "https://\(home.host)/", "https://\(home.host):18622/",
                    "https://\(home.host).example.com:8443/", "https://user@\(home.host):8443/"] {
            precondition(!home.accepts(URL(string: url)))
        }
        for value in [args[1] + "?next=bad", home.link.uppercased(), "HOME1:...", "https://localhost:8443/",
                      home.link.replacingOccurrences(of: home.host, with: "192.168.2.1")] {
            precondition(HomeIdentity(value) == nil)
        }
        let trusted = try trust(args[2])
        let wrong = try trust(args[3])
        precondition(home.verifies(trusted), "paired leaf must work offline")
        precondition(!home.verifies(wrong))
        let other = home.instance.hasSuffix("11111111") ? "smart-home-22222222.local" : "smart-home-11111111.local"
        let renamed = HomeIdentity(home.link.replacingOccurrences(of: home.host, with: other))!
        precondition(!renamed.verifies(trusted))
        precondition(!home.verifies(trusted, now: .distantPast))
        precondition(!home.verifies(trusted, now: .distantFuture))
        let app = NSApplication.shared
        app.setActivationPolicy(.prohibited)
        let store = WKContentRuleListStore.default()!
        let key = "home-test-" + UUID().uuidString
        _ = try await store.compileContentRuleList(forIdentifier: key, encodedContentRuleList: home.contentRules)
        try await store.removeContentRuleList(forIdentifier: key)
        print("Apple pairing, URL scope, certificate identity, name, expiry and WebKit rules passed")
    }
}
