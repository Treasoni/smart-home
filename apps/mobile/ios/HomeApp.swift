import SwiftUI
import WebKit
import Vision
import UniformTypeIdentifiers
#if os(iOS)
import UIKit
#else
import AppKit
#endif

@main
struct HomeApp: App {
    @StateObject private var connection = HomeConnection()
    var body: some Scene {
        WindowGroup {
            HomeView(connection: connection)
                .tint(Color(red: 0.65, green: 0.29, blue: 0.14))
        }
    }
}

private enum Panel: Identifiable {
    case input, confirm(HomeIdentity), connection, forget, invalid
    var id: String {
        switch self {
        case .input: "input"
        case .confirm: "confirm"
        case .connection: "connection"
        case .forget: "forget"
        case .invalid: "invalid"
        }
    }
}

private struct HomeView: View {
    @ObservedObject var connection: HomeConnection
    @Environment(\.scenePhase) private var phase
    @State private var input = ""
    @State private var panel: Panel?
    @State private var pick = false
    @State private var scan = false
    @State private var reading = false

    private func submit(_ code: String?) {
        if let code, let home = HomeIdentity(code) { panel = .confirm(home) }
        else { panel = .invalid }
    }

    var body: some View {
        VStack(spacing: 0) {
            if let page = connection.page {
                HStack {
                    Text(connection.message).font(.subheadline.weight(.medium))
                    Spacer()
                    Button("中枢连接") { panel = .connection }.frame(minHeight: 44)
                }
                .padding(.horizontal)
                Browser(page: page).allowsHitTesting(connection.online)
            } else {
                ScrollView {
                    VStack(alignment: .leading, spacing: 18) {
                        Label("Home", systemImage: "house.fill").font(.title3.bold()).foregroundStyle(.tint)
                        if let home = connection.home {
                            Text(connection.message).font(.largeTitle.bold())
                            Text(connection.hint).foregroundStyle(.secondary)
                            Text(home.host).font(.callout.monospaced())
                            Button("重新寻找") { connection.retry() }.buttonStyle(.borderedProminent)
                            #if os(iOS)
                            Button("打开应用设置") {
                                if let url = URL(string: UIApplication.openSettingsURLString) {
                                    UIApplication.shared.open(url)
                                }
                            }
                            #endif
                            Button("忘记这台中枢", role: .destructive) { panel = .forget }
                        } else {
                            Text("连接我的家").font(.largeTitle.bold())
                            Text("请连接家庭 Wi-Fi，使用盒子附带的连接卡，或让管理员在“我的账号 → 手机连接”中出示连接卡。")
                                .foregroundStyle(.secondary)
                            #if os(iOS)
                            Button { scan = true } label: {
                                Label("扫描连接卡", systemImage: "qrcode.viewfinder").frame(maxWidth: .infinity)
                            }.buttonStyle(.borderedProminent)
                            #endif
                            Button { pick = true } label: {
                                Label(reading ? "正在读取…" : "从图片读取", systemImage: "photo").frame(maxWidth: .infinity)
                            }.buttonStyle(.bordered).disabled(reading)
                            Button("输入连接码") { input = ""; panel = .input }
                                .frame(maxWidth: .infinity)
                            Text("连接卡只标识中枢。无需安装证书，连接后仍要登录。")
                                .font(.footnote).foregroundStyle(.secondary)
                        }
                    }
                    .controlSize(.large).frame(maxWidth: 440, alignment: .leading)
                    .padding(28).padding(.top, 60)
                }
            }
        }
        .onAppear { connection.start() }
        .onChange(of: phase) { _, next in
            if next == .active { connection.start() }
            if next == .background { connection.stop() }
        }
        .fileImporter(isPresented: $pick, allowedContentTypes: [.image]) { result in
            guard let url = try? result.get() else { return }
            reading = true
            Task {
                let value = await Task.detached(priority: .userInitiated) { readCode(url) }.value
                reading = false
                submit(value)
            }
        }
        #if os(iOS)
        .fullScreenCover(isPresented: $scan) {
            CardScanner { code in
                scan = false
                if let code { submit(code) }
            }.ignoresSafeArea()
        }
        #endif
        .sheet(item: $panel) { item in
            VStack(alignment: .leading, spacing: 16) {
                switch item {
                case .input:
                    Text("输入连接码").font(.title2.bold())
                    TextField("粘贴家庭管理员提供的连接码", text: $input, axis: .vertical)
                        .lineLimit(3...7).textFieldStyle(.roundedBorder).autocorrectionDisabled()
                    Button("继续") { submit(input) }.buttonStyle(.borderedProminent)
                case .confirm(let home):
                    Text("连接这台中枢？").font(.title2.bold())
                    Text(home.host).font(.body.monospaced())
                    Text("请确认连接卡来自自己的盒子或家庭管理员。不要使用陌生人发送的二维码。")
                    Text("公钥指纹  \(home.pin.prefix(8)) … \(home.pin.suffix(8))").font(.footnote.monospaced())
                    Button("确认连接") {
                        panel = nil
                        connection.pair(home)
                    }.buttonStyle(.borderedProminent)
                case .connection:
                    Text(connection.message).font(.title2.bold())
                    Text(connection.home?.host ?? "").font(.body.monospaced())
                    Text(connection.hint)
                    Button("重新寻找") { panel = nil; connection.retry() }
                    Button("忘记这台中枢", role: .destructive) { panel = .forget }
                case .forget:
                    Text("忘记这台中枢？").font(.title2.bold())
                    Text("此手机会清除连接卡和登录信息。中枢里的账号、房间和设备会保留。")
                    Button("确认忘记", role: .destructive) { panel = nil; connection.forget() }
                case .invalid:
                    Text("未读到 Home 连接卡").font(.title2.bold())
                    Text("请使用清晰的完整二维码，或输入连接码。认领码请在创建账号时使用。")
                }
                Button("关闭", role: .cancel) { panel = nil }
            }
            .padding(24).frame(minWidth: 300, maxWidth: 460, minHeight: 280)
            .presentationDetents([.medium, .large])
        }
        .alert("确认操作", isPresented: Binding(get: { connection.question != nil }, set: { _ in })) {
            Button("取消", role: .cancel) { connection.respond(false) }
            Button("确认") { connection.respond(true) }
        } message: {
            Text(connection.question ?? "")
        }
    }
}

private func readCode(_ url: URL) -> String? {
    let access = url.startAccessingSecurityScopedResource()
    defer { if access { url.stopAccessingSecurityScopedResource() } }
    guard let size = try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize, size < 24 * 1024 * 1024 else { return nil }
    let request = VNDetectBarcodesRequest()
    request.symbologies = [.qr]
    try? VNImageRequestHandler(url: url).perform([request])
    return request.results?.first?.payloadStringValue
}

#if os(iOS)
private struct Browser: UIViewRepresentable {
    let page: WKWebView
    func makeUIView(context: Context) -> WKWebView { page }
    func updateUIView(_ view: WKWebView, context: Context) {}
}
#else
private struct Browser: NSViewRepresentable {
    let page: WKWebView
    func makeNSView(context: Context) -> WKWebView { page }
    func updateNSView(_ view: WKWebView, context: Context) {}
}
#endif
