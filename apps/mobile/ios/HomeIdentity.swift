import Foundation
import CryptoKit
import Security

/// The card is the trust source. A successful mDNS lookup conveys no authority.
struct HomeIdentity: Hashable, Sendable {
    static let service = "_homehub._tcp"
    let host: String
    let pin: String
    var instance: String { String(host.dropLast(".local".count)) }
    var link: String { "smarthome-lan://pair/v1/\(host)/\(pin)" }
    var root: URL { URL(string: "https://\(host):8443/")! }

    init?(_ raw: String) {
        let text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        let parts = text.components(separatedBy: "/")
        guard parts.count == 6, parts[0] == "smarthome-lan:", parts[1].isEmpty,
              parts[2] == "pair", parts[3] == "v1",
              parts[4].range(of: #"\Asmart-home-[0-9a-f]{8}\.local\z"#, options: .regularExpression) != nil,
              parts[5].range(of: #"\A[0-9a-f]{64}\z"#, options: .regularExpression) != nil else { return nil }
        host = parts[4]
        pin = parts[5]
    }

    var contentRules: String {
        // Block every other HTTP/WebSocket origin, including subresources.
        let escaped = host.replacingOccurrences(of: ".", with: "\\.")
        let rules: [[String: Any]] = [
            ["trigger": ["url-filter": "^https?://"], "action": ["type": "block"]],
            ["trigger": ["url-filter": "^wss?://"], "action": ["type": "block"]],
            ["trigger": ["url-filter": "^https://\(escaped):8443/"], "action": ["type": "ignore-previous-rules"]]
        ]
        let json = try! JSONSerialization.data(withJSONObject: rules)
        return String(decoding: json, as: UTF8.self)
    }

    func accepts(_ url: URL?) -> Bool {
        guard let url else { return false }
        return url.scheme == "https" && url.host == host && url.port == 8443
            && url.user == nil && url.password == nil
    }

    func verifies(_ trust: SecTrust, now: Date = Date()) -> Bool {
        guard SecTrustSetNetworkFetchAllowed(trust, false) == errSecSuccess,
              let certs = SecTrustCopyCertificateChain(trust) as? [SecCertificate], let leaf = certs.first,
              let key = SecCertificateCopyKey(leaf),
              let raw = SecKeyCopyExternalRepresentation(key, nil) as Data?,
              let publicKey = try? P256.Signing.PublicKey(x963Representation: raw),
              SHA256.hash(data: publicKey.derRepresentation).map({ String(format: "%02x", $0) }).joined() == pin
        else { return false }
        if #available(iOS 18, macOS 15, *) {
            guard let start = SecCertificateCopyNotValidBeforeDate(leaf) as Date?,
                  let end = SecCertificateCopyNotValidAfterDate(leaf) as Date?,
                  start <= now, now < end else { return false }
        }
        // Re-evaluate the exact paired leaf for the stable server name. No
        // network fetch or OS-wide CA, even on a disconnected home network.
        guard SecTrustSetPolicies(trust, SecPolicyCreateSSL(true, host as CFString)) == errSecSuccess,
              SecTrustSetVerifyDate(trust, now as CFDate) == errSecSuccess,
              SecTrustSetAnchorCertificates(trust, [leaf] as CFArray) == errSecSuccess,
              SecTrustSetAnchorCertificatesOnly(trust, true) == errSecSuccess else { return false }
        return SecTrustEvaluateWithError(trust, nil)
    }

    func credential(_ challenge: URLAuthenticationChallenge) -> URLCredential? {
        let space = challenge.protectionSpace
        guard challenge.previousFailureCount == 0,
              space.authenticationMethod == NSURLAuthenticationMethodServerTrust,
              space.host == host, space.port == 8443,
              let trust = space.serverTrust, verifies(trust) else { return nil }
        return URLCredential(trust: trust)
    }
}

/// Only anonymous health requests. A connection change never sends a POST.
final class ProbeDelegate: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
    let home: HomeIdentity
    init(_ home: HomeIdentity) { self.home = home }

    func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
                    completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        let credential = home.credential(challenge)
        completionHandler(credential == nil ? .cancelAuthenticationChallenge : .useCredential, credential)
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }

    func check() async throws -> Bool {
        let config = URLSessionConfiguration.ephemeral
        config.httpShouldSetCookies = false
        config.httpCookieStorage = nil
        config.urlCredentialStorage = nil
        config.urlCache = nil
        config.allowsCellularAccess = false
        config.timeoutIntervalForResource = 5
        let session = URLSession(configuration: config, delegate: self, delegateQueue: nil)
        defer { session.invalidateAndCancel() }
        let (data, response) = try await session.data(from: home.root.appendingPathComponent("api/health"))
        guard (response as? HTTPURLResponse)?.statusCode == 200, data.count <= 128 else { return false }
        let result = try JSONDecoder().decode([String: String].self, from: data)
        return result["status"] == "ok"
    }
}
