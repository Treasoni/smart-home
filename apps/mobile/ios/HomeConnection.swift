import Foundation
import Network
import Combine
import WebKit

/// Bonjour wakes the connection check. The canonical .local name is resolved
/// afresh by the OS for HTTPS. A PTR/SRV response never selects a new origin.
@MainActor
final class HomeConnection: NSObject, ObservableObject, WKNavigationDelegate, WKUIDelegate {
    @Published private(set) var home: HomeIdentity?
    @Published private(set) var page: WKWebView?
    @Published private(set) var message = "正在寻找中枢"
    @Published private(set) var online = false
    @Published private(set) var hint = "请连接家庭 Wi-Fi，并允许 Home 访问本地网络。"
    private let defaults = UserDefaults.standard
    private var identifier: UUID?
    private var active = false
    private var browser: NWBrowser?
    private var monitors = [NWPathMonitor]()
    private var links = Set<NWInterface.InterfaceType>()
    private var timer: Task<Void, Never>?
    private var probe: Task<Void, Never>?
    private var epoch = 0
    private var local: Bool { !links.isEmpty }
    private var preparing = false
    private var needsLoad = true
    private var rejectedIdentity = false

    @Published var question: String?
    private var answer: ((Bool) -> Void)?

    func respond(_ accepted: Bool) {
        let reply = answer
        question = nil
        answer = nil
        reply?(accepted)
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        guard page === webView, frame.isMainFrame, home?.accepts(frame.request.url) == true, answer == nil else {
            completionHandler(false)
            return
        }
        answer = completionHandler
        question = message
    }

    override init() {
        super.init()
        if let text = defaults.string(forKey: "pairedHome"),
           let uuid = UUID(uuidString: defaults.string(forKey: "storeID") ?? ""),
           let card = HomeIdentity(text) {
            home = card
            identifier = uuid
        }
    }

    func pair(_ card: HomeIdentity) {
        guard home == nil else { return }
        let uuid = UUID()
        defaults.set(uuid.uuidString, forKey: "storeID")
        defaults.set(card.link, forKey: "pairedHome")
        identifier = uuid
        home = card
        start()
    }

    func forget() {
        stop()
        respond(false)
        page?.stopLoading()
        page?.navigationDelegate = nil
        page?.uiDelegate = nil
        if let store = page?.configuration.websiteDataStore {
            store.removeData(ofTypes: WKWebsiteDataStore.allWebsiteDataTypes(), modifiedSince: .distantPast) {}
        }
        page = nil
        // Every pairing gets a different data store even if removal is delayed.
        if let id = identifier {
            Task { @MainActor in
                await Task.yield()
                try? await WKWebsiteDataStore.remove(forIdentifier: id)
            }
        }
        identifier = nil
        home = nil
        defaults.removeObject(forKey: "pairedHome")
        defaults.removeObject(forKey: "storeID")
        needsLoad = true
        preparing = false
    }

    func start() {
        guard let home, !active else { return }
        active = true
        message = "正在寻找中枢"
        hint = "请连接家庭 Wi-Fi，并允许 Home 访问本地网络。"
        let run = epoch
        // A phone may prefer a cellular default route on Wi-Fi with no WAN.
        // Observe the local interfaces separately so that Wi-Fi still works.
        for kind in [NWInterface.InterfaceType.wifi, .wiredEthernet] {
            let path = NWPathMonitor(requiredInterfaceType: kind)
            path.pathUpdateHandler = { [weak self] path in
                let available = path.usesInterfaceType(kind)
                Task { @MainActor in
                    guard let self, self.epoch == run else { return }
                    if available { self.links.insert(kind) } else { self.links.remove(kind) }
                    if self.local { self.check() }
                    else { self.offline("请连接家庭 Wi-Fi", "请确认手机和中枢在同一个家庭网络。") }
                }
            }
            path.start(queue: .main)
            monitors.append(path)
        }
        let services = NWBrowser(for: .bonjour(type: HomeIdentity.service, domain: "local."), using: .tcp)
        services.browseResultsChangedHandler = { [weak self] results, _ in
            guard results.contains(where: {
                if case .service(let name, _, _, _) = $0.endpoint { return name == home.instance }
                return false
            }) else { return }
            Task { @MainActor in
                guard let self, self.epoch == run else { return }
                self.check()
            }
        }
        services.stateUpdateHandler = { [weak self] state in
            if case .waiting(.dns(let error)) = state, error == -65570 {
                Task { @MainActor in
                    guard let self, self.epoch == run else { return }
                    self.offline("请允许本地网络访问", "在系统设置中为 Home 打开“本地网络”，再点重新寻找。")
                }
            }
        }
        services.start(queue: .main)
        browser = services
        timer = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(self?.online == true ? 15 : 5))
                if !Task.isCancelled { self?.check() }
            }
        }
    }

    func stop() {
        active = false
        links.removeAll()
        epoch += 1
        timer?.cancel()
        timer = nil
        probe?.cancel()
        probe = nil
        browser?.cancel()
        browser = nil
        monitors.forEach { $0.cancel() }
        monitors.removeAll()
        if page == nil { preparing = false }
        offline("正在重新连接", "网络恢复后请检查设备状态，之前的操作不会重发。")
    }

    func retry() {
        stop()
        start()
    }

    private func signalOnline() {
        page?.evaluateJavaScript("window.dispatchEvent(new Event('online'))")
    }

    private func offline(_ title: String, _ detail: String) {
        if online { page?.evaluateJavaScript("window.dispatchEvent(new Event('offline'))") }
        online = false
        message = title
        hint = detail
    }

    private func check() {
        guard active, local, let home, probe == nil else { return }
        let run = epoch
        probe = Task { [weak self] in
            let success = try? await ProbeDelegate(home).check()
            guard let self, !Task.isCancelled, self.epoch == run else { return }
            self.probe = nil
            guard self.local else { return }
            guard success == true else {
                self.offline("尚未连上已验证的中枢", "请检查局域网发现、系统时间和连接卡。身份核对失败时不会登录。")
                return
            }
            if !self.online {
                self.signalOnline()
            }
            self.online = true
            self.message = "已连接家庭中枢"
            self.hint = "已通过连接卡核对身份，无需安装系统证书。"
            if self.page == nil { self.prepare(home, generation: run) }
            else { self.loadIfNeeded() }
        }
    }

    private func prepare(_ home: HomeIdentity, generation: Int) {
        guard !preparing, let identifier else { return }
        preparing = true
        WKContentRuleListStore.default().compileContentRuleList(
            forIdentifier: "local-\(home.host)", encodedContentRuleList: home.contentRules
        ) { [weak self] list, _ in
            guard let self, self.epoch == generation else { return }
            self.preparing = false
            guard let list else {
                self.offline("无法限制页面访问范围", "请重试。未能安全打开家庭首页。")
                return
            }
            let config = WKWebViewConfiguration()
            config.websiteDataStore = WKWebsiteDataStore(forIdentifier: identifier)
            config.applicationNameForUserAgent = "SmartHomeLink/1 iOS"
            config.userContentController.add(list)
            let web = WKWebView(frame: .zero, configuration: config)
            web.navigationDelegate = self
            web.uiDelegate = self
            web.allowsBackForwardNavigationGestures = false
            self.page = web
            self.loadIfNeeded()
        }
    }

    private func loadIfNeeded() {
        guard needsLoad, online, let page, let home else { return }
        needsLoad = false
        rejectedIdentity = false
        page.load(URLRequest(url: home.root, cachePolicy: .reloadIgnoringLocalCacheData))
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let url = action.request.url
        let allowed = page === webView && action.targetFrame?.isMainFrame == true && home?.accepts(url) == true
            && url?.path == "/" && action.request.httpMethod == "GET"
        decisionHandler(allowed ? .allow : .cancel)
    }

    func webView(_ webView: WKWebView, didReceive challenge: URLAuthenticationChallenge,
                 completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        guard page === webView, let credential = home?.credential(challenge) else {
            completionHandler(.cancelAuthenticationChallenge, nil)
            if page === webView {
                rejectedIdentity = true
                offline("无法核对中枢身份", "已拒绝连接。请核对连接卡和系统时间。")
            }
            return
        }
        completionHandler(.useCredential, credential)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        guard page === webView else { return }
        needsLoad = true
        if !rejectedIdentity { offline("正在重新连接", "找到并验证中枢后会重新打开首页。") }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        self.webView(webView, didFailProvisionalNavigation: navigation, withError: error)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        guard page === webView else { return }
        needsLoad = true
        check()
    }
}
