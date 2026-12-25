import AppKit
import Foundation

final class AppDelegate: NSObject, NSApplicationDelegate {
    private let dashboardURL = URL(string: "http://127.0.0.1:47821/")!
    private let healthURL = URL(string: "http://127.0.0.1:47821/health")!
    private var statusItem: NSStatusItem?
    private var serverProcess: Process?

    func applicationDidFinishLaunching(_ notification: Notification) {
        configureStatusItem()
        startServer()
        waitForServer(attempt: 0)
    }

    func applicationShouldHandleReopen(
        _ sender: NSApplication,
        hasVisibleWindows flag: Bool
    ) -> Bool {
        // Closing the browser tab leaves this small menu-bar process alive.
        // Opening the app again asks us to reopen its real interface.
        openDashboard()
        return false
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        false
    }

    func applicationWillTerminate(_ notification: Notification) {
        if serverProcess?.isRunning == true {
            serverProcess?.terminate()
        }
    }

    private func configureStatusItem() {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        if let image = NSImage(
            systemSymbolName: "switch.2",
            accessibilityDescription: "启动项管家"
        ) {
            image.isTemplate = true
            item.button?.image = image
        } else {
            item.button?.title = "启"
        }
        item.button?.toolTip = "启动项管家"

        let menu = NSMenu()
        let openItem = NSMenuItem(
            title: "打开控制面板",
            action: #selector(openDashboardFromMenu),
            keyEquivalent: ""
        )
        openItem.target = self
        menu.addItem(openItem)
        menu.addItem(.separator())
        let quitItem = NSMenuItem(
            title: "退出启动项管家",
            action: #selector(quitFromMenu),
            keyEquivalent: "q"
        )
        quitItem.target = self
        menu.addItem(quitItem)
        item.menu = menu
        statusItem = item
    }

    private func startServer() {
        guard let resources = Bundle.main.resourceURL else {
            showFailure("应用资源缺失，请重新生成应用。")
            return
        }
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        process.arguments = [
            resources.appendingPathComponent("control.py").path,
            "--no-open",
        ]
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        do {
            try process.run()
            serverProcess = process
        } catch {
            showFailure("无法启动本机控制服务：\(error.localizedDescription)")
        }
    }

    private func waitForServer(attempt: Int) {
        var request = URLRequest(url: healthURL)
        request.timeoutInterval = 0.6
        request.cachePolicy = .reloadIgnoringLocalAndRemoteCacheData
        URLSession.shared.dataTask(with: request) { [weak self] data, response, _ in
            let status = (response as? HTTPURLResponse)?.statusCode
            let healthy = status == 200 && data != nil
            DispatchQueue.main.async {
                guard let self else { return }
                if healthy {
                    self.openDashboard()
                } else if attempt < 80 {
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.15) {
                        self.waitForServer(attempt: attempt + 1)
                    }
                } else {
                    self.showFailure("控制服务没有在预期时间内响应。请检查端口 47821 是否被其他程序占用。")
                }
            }
        }.resume()
    }

    @objc private func openDashboardFromMenu() {
        openDashboard()
    }

    @objc private func quitFromMenu() {
        NSApp.terminate(nil)
    }

    private func openDashboard() {
        NSWorkspace.shared.open(dashboardURL)
    }

    private func showFailure(_ message: String) {
        let alert = NSAlert()
        alert.alertStyle = .warning
        alert.messageText = "启动项管家无法启动"
        alert.informativeText = message
        alert.addButton(withTitle: "好")
        alert.runModal()
    }
}

let application = NSApplication.shared
let delegate = AppDelegate()
application.delegate = delegate
application.setActivationPolicy(.accessory)
application.run()
