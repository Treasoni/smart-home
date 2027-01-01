import AppKit
import Foundation

// The card itself is part of the dashboard. This small, user-controlled Mac
// process owns the Wi-Fi listener, which a Docker guest cannot bind after DHCP.
struct Installation: Decodable {
    let directory: String
    let python: String
    let image: String
    let tools: String
}

final class MobileAccess: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
    private let summary = NSMenuItem(title: "正在检查连接…", action: nil, keyEquivalent: "")
    private var service: Process?
    private var installation: Installation?

    func applicationDidFinishLaunching(_ notification: Notification) {
        item.button?.image = NSImage(systemSymbolName: "qrcode.viewfinder", accessibilityDescription: "家庭中控连接")
        item.button?.toolTip = "家庭中控连接"
        let menu = NSMenu()
        menu.delegate = self
        menu.addItem(summary)
        menu.addItem(.separator())
        menu.addItem(withTitle: "查看手机和平板连接码", action: #selector(showCard), keyEquivalent: "").target = self
        menu.addItem(withTitle: "打开家庭中控", action: #selector(showHome), keyEquivalent: "").target = self
        menu.addItem(.separator())
        menu.addItem(withTitle: "开启手机入口", action: #selector(start), keyEquivalent: "").target = self
        menu.addItem(withTitle: "退出并关闭手机入口", action: #selector(quit), keyEquivalent: "q").target = self
        item.menu = menu
        if let file = Bundle.main.url(forResource: "installation", withExtension: "json"),
           let data = try? Data(contentsOf: file) {
            installation = try? JSONDecoder().decode(Installation.self, from: data)
        }
        start()
    }

    @objc func start() {
        guard service?.isRunning != true, let config = installation,
              let script = Bundle.main.url(forResource: "mac_lan", withExtension: "py") else { return }
        let child = Process()
        child.executableURL = URL(fileURLWithPath: config.python)
        child.arguments = ["-E", "-s", "-B", script.path, "serve", config.directory, "--api-image", config.image]
        child.environment = ["PATH": config.tools + ":/usr/bin:/bin:/usr/sbin:/sbin",
                             "HOME": FileManager.default.homeDirectoryForCurrentUser.path, "DOCKER_CONTEXT": "colima"]
        child.standardInput = FileHandle.nullDevice
        child.standardOutput = FileHandle.nullDevice
        child.standardError = FileHandle.nullDevice
        do {
            try child.run()
            service = child
        } catch {
            summary.title = "手机入口启动失败"
        }
    }

    func application(_ application: NSApplication, open urls: [URL]) {
        // The sole browser action can start this installation, never configure it.
        if urls.contains(where: { $0.absoluteString == "smart-home-mobile://start" ||
                                   $0.absoluteString == "smart-home-mobile://start/" }) { start() }
    }

    func menuWillOpen(_ menu: NSMenu) {
        let running = service?.isRunning == true
        menu.items.first(where: { $0.action == #selector(start) })?.isHidden = running
        summary.title = running ? "正在检查连接…" : "手机入口未运行"
        guard running, let config = installation else { return }
        let file = URL(fileURLWithPath: config.directory + "/mobile/status.json")
        guard let values = try? file.resourceValues(forKeys: [.contentModificationDateKey]),
              let modified = values.contentModificationDate, (-4..<15).contains(Date().timeIntervalSince(modified)),
              let data = try? Data(contentsOf: file),
              let state = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let name = state["state"] as? String else { return }
        summary.title = ["ready": "手机入口已连接", "confirm": "请在中控确认家庭网络",
                         "offline": "未连接家庭 Wi-Fi", "error": "连接暂不可用"][name] ?? "正在检查连接…"
    }

    @objc func showCard() {
        start()
        NSWorkspace.shared.open(URL(string: "http://127.0.0.1:8080/#mobile-access")!)
    }
    @objc func showHome() { NSWorkspace.shared.open(URL(string: "http://127.0.0.1:8080/")!) }
    @objc func quit() { NSApplication.shared.terminate(nil) }

    func applicationWillTerminate(_ notification: Notification) {
        if service?.isRunning == true { service?.terminate() }
    }
}

let app = NSApplication.shared
let controller = MobileAccess()
app.delegate = controller
app.run()
