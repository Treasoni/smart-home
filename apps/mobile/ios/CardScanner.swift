#if os(iOS)
import UIKit
import SwiftUI
import AVFoundation

struct CardScanner: UIViewControllerRepresentable {
    let done: (String?) -> Void
    func makeUIViewController(context: Context) -> ScannerController {
        let scanner = ScannerController()
        scanner.done = done
        return scanner
    }
    func updateUIViewController(_ controller: ScannerController, context: Context) {}
}

final class ScannerController: UIViewController, AVCaptureMetadataOutputObjectsDelegate {
    var done: ((String?) -> Void)?
    private let camera = AVCaptureSession()
    private let queue = DispatchQueue(label: "home.card.camera")
    private lazy var layer = AVCaptureVideoPreviewLayer(session: camera)
    private let instruction = UILabel()

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .black
        layer.videoGravity = .resizeAspectFill
        view.layer.addSublayer(layer)
        instruction.text = "将 Home 连接卡对准画面中央"
        instruction.textColor = .white
        instruction.numberOfLines = 0
        instruction.textAlignment = .center
        instruction.backgroundColor = .black.withAlphaComponent(0.65)
        let close = UIButton(type: .system)
        close.setTitle("取消扫描", for: .normal)
        close.setTitleColor(.white, for: .normal)
        close.backgroundColor = .black.withAlphaComponent(0.65)
        close.addTarget(self, action: #selector(cancel), for: .touchUpInside)
        for item in [instruction, close] {
            item.translatesAutoresizingMaskIntoConstraints = false
            view.addSubview(item)
        }
        let area = view.safeAreaLayoutGuide
        NSLayoutConstraint.activate([
            instruction.topAnchor.constraint(equalTo: area.topAnchor, constant: 24),
            instruction.leadingAnchor.constraint(equalTo: area.leadingAnchor, constant: 16),
            instruction.trailingAnchor.constraint(equalTo: area.trailingAnchor, constant: -16),
            instruction.heightAnchor.constraint(greaterThanOrEqualToConstant: 66),
            close.bottomAnchor.constraint(equalTo: area.bottomAnchor, constant: -32),
            close.centerXAnchor.constraint(equalTo: area.centerXAnchor),
            close.heightAnchor.constraint(equalToConstant: 48), close.widthAnchor.constraint(equalToConstant: 140)
        ])
        Task { [weak self] in
            let allowed = await AVCaptureDevice.requestAccess(for: .video)
            guard let self, self.done != nil else { return }
            guard allowed, let device = AVCaptureDevice.default(for: .video),
                  let input = try? AVCaptureDeviceInput(device: device), self.camera.canAddInput(input) else {
                self.instruction.text = "相机不可用，请返回后从图片读取或输入连接码。"
                return
            }
            self.camera.addInput(input)
            let output = AVCaptureMetadataOutput()
            guard self.camera.canAddOutput(output) else { self.cancel(); return }
            self.camera.addOutput(output)
            output.setMetadataObjectsDelegate(self, queue: .main)
            output.metadataObjectTypes = [.qr]
            self.queue.async { [camera = self.camera] in camera.startRunning() }
        }
    }

    override func viewDidLayoutSubviews() {
        super.viewDidLayoutSubviews()
        layer.frame = view.bounds
    }

    override func viewDidDisappear(_ animated: Bool) {
        super.viewDidDisappear(animated)
        done = nil
        queue.async { [camera] in camera.stopRunning() }
    }

    @objc private func cancel() { finish(nil) }

    private func finish(_ code: String?) {
        let callback = done
        done = nil
        callback?(code)
    }

    func metadataOutput(_ output: AVCaptureMetadataOutput, didOutput metadataObjects: [AVMetadataObject],
                        from connection: AVCaptureConnection) {
        guard let code = (metadataObjects.first as? AVMetadataMachineReadableCodeObject)?.stringValue else { return }
        if HomeIdentity(code) != nil { finish(code) }
        else { instruction.text = "请使用 Home 连接卡。认领卡请在创建账号时使用。" }
    }
}
#endif
