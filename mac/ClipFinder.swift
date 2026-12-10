// Jazz's Clip Finder: the Mac app around the engine (engine/app.py).
// It runs the engine in the background and shows its page in a native window. File choosers,
// Show in Finder and Move to Trash are the Mac's own.
import Cocoa
import WebKit
import UniformTypeIdentifiers

// CLIP_FINDER_PORT / CLIP_FINDER_APP_DATA let a test copy run next to the real one
let port = Int(ProcessInfo.processInfo.environment["CLIP_FINDER_PORT"] ?? "") ?? 8796
let baseURL = URL(string: "http://127.0.0.1:\(port)/")!
let appName = "Jazz's Clip Finder"
let background = NSColor(red: 12 / 255, green: 12 / 255, blue: 13 / 255, alpha: 1)

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate,
    WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {

    var window: NSWindow!
    var web: WKWebView!
    var server: Process?
    var quitting = false
    var restarts = 0
    var busy = false
    var activity: NSObjectProtocol?

    lazy var dataDir: URL = {
        if let custom = ProcessInfo.processInfo.environment["CLIP_FINDER_APP_DATA"] {
            let url = URL(fileURLWithPath: custom)
            try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
            return url
        }
        let dir = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent(appName)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }()

    // MARK: launch

    func applicationDidFinishLaunching(_ note: Notification) {
        buildMainMenu()
        startServer()
        buildWindow()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        waitForServer(tries: 0)
        Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { [weak self] _ in self?.pollBusy() }
    }

    func applicationShouldHandleReopen(_ app: NSApplication, hasVisibleWindows: Bool) -> Bool {
        window.makeKeyAndOrderFront(nil)
        return true
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ app: NSApplication) -> Bool { true }

    func applicationShouldTerminate(_ app: NSApplication) -> NSApplication.TerminateReply {
        if !busy || quitting { return .terminateNow }
        let alert = NSAlert()
        alert.messageText = "Clip Finder is still working"
        alert.informativeText = "Quitting stops the video it's on. Clips it already saved stay saved."
        alert.addButton(withTitle: "Keep Working")
        alert.addButton(withTitle: "Quit Anyway")
        if alert.runModal() == .alertSecondButtonReturn { quitting = true; return .terminateNow }
        return .terminateCancel
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        // closing the window quits; ask first if a video is being worked on
        if !busy { return true }
        NSApp.terminate(nil)
        return false
    }

    func applicationWillTerminate(_ note: Notification) {
        quitting = true
        server?.terminate()
    }

    // MARK: engine

    func startServer() {
        guard let res = Bundle.main.resourceURL else { return }
        let engine = res.appendingPathComponent("engine")
        let python = res.appendingPathComponent("python/bin/python3")
        let p = Process()
        p.executableURL = python
        // -s -E: ignore any Python settings on this Mac; -B: never write into the (signed) app bundle
        p.arguments = ["-s", "-E", "-B", engine.appendingPathComponent("app.py").path]
        p.currentDirectoryURL = engine
        var env = ProcessInfo.processInfo.environment
        env["CLIP_FINDER_DATA"] = dataDir.path
        env["CLIP_FINDER_PORT"] = String(port)
        let ffmpeg = res.appendingPathComponent("bin/ffmpeg")  // otherwise the engine uses imageio-ffmpeg's own
        if FileManager.default.isExecutableFile(atPath: ffmpeg.path) { env["CLIP_FINDER_FFMPEG"] = ffmpeg.path }
        p.environment = env
        let logURL = dataDir.appendingPathComponent("app.log")
        if let attrs = try? FileManager.default.attributesOfItem(atPath: logURL.path),
           (attrs[.size] as? Int ?? 0) > 5_000_000 {
            try? FileManager.default.removeItem(at: logURL)  // keep the log small
        }
        if !FileManager.default.fileExists(atPath: logURL.path) {
            FileManager.default.createFile(atPath: logURL.path, contents: nil)
        }
        if let log = try? FileHandle(forWritingTo: logURL) {
            log.seekToEndOfFile()
            p.standardOutput = log
            p.standardError = log
        }
        p.terminationHandler = { [weak self] _ in
            DispatchQueue.main.async {
                guard let self = self, !self.quitting else { return }
                self.restarts += 1
                DispatchQueue.main.asyncAfter(deadline: .now() + (self.restarts > 5 ? 30 : 2)) {
                    self.startServer()
                    self.waitForServer(tries: 0)
                }
            }
        }
        do {
            try p.run()
            server = p
        } catch {
            let alert = NSAlert()
            alert.messageText = "Couldn't start Clip Finder's engine"
            alert.informativeText = error.localizedDescription
            alert.runModal()
        }
    }

    func waitForServer(tries: Int) {
        request("api/status") { [weak self] data in
            guard let self = self else { return }
            if data != nil {
                self.restarts = 0
                self.web.load(URLRequest(url: baseURL))
            } else if tries < 150 {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) { self.waitForServer(tries: tries + 1) }
            }
        }
    }

    func request(_ path: String, done: @escaping (Data?) -> Void) {
        let req = URLRequest(url: baseURL.appendingPathComponent(path), timeoutInterval: 5)
        URLSession.shared.dataTask(with: req) { data, resp, _ in
            let ok = (resp as? HTTPURLResponse).map { $0.statusCode < 500 } ?? false
            DispatchQueue.main.async { done(ok ? data : nil) }
        }.resume()
    }

    /// Keeps track of whether a video is being worked on, so the Mac doesn't sleep mid-video
    /// and quitting asks first.
    func pollBusy() {
        request("api/status") { [weak self] data in
            guard let self = self, let data = data,
                  let s = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return }
            self.busy = s["busy"] as? Bool ?? false
            if self.busy, self.activity == nil {
                self.activity = ProcessInfo.processInfo.beginActivity(
                    options: [.userInitiated, .idleSystemSleepDisabled], reason: "Finding clips")
            } else if !self.busy, let a = self.activity {
                ProcessInfo.processInfo.endActivity(a)
                self.activity = nil
            }
            NSApp.dockTile.badgeLabel = self.busy ? "…" : nil
        }
    }

    // MARK: window

    func buildWindow() {
        let config = WKWebViewConfiguration()
        config.userContentController.add(self, name: "clipfinder")
        config.websiteDataStore = .nonPersistent()  // no disk cache of pages or videos
        config.mediaTypesRequiringUserActionForPlayback = []
        web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = self
        web.uiDelegate = self
        web.setValue(false, forKey: "drawsBackground")  // dark window shows through while loading

        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1120, height: 820),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = appName
        window.titlebarAppearsTransparent = true
        window.appearance = NSAppearance(named: .darkAqua)
        window.backgroundColor = background
        window.minSize = NSSize(width: 720, height: 520)
        window.isReleasedWhenClosed = false
        window.delegate = self
        window.contentView = web
        window.center()
        window.setFrameAutosaveName("ClipFinderMain")
    }

    func webView(_ wv: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if let url = action.request.url, let host = url.host, host != "127.0.0.1", host != "localhost" {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ wv: WKWebView, didFail nav: WKNavigation!, withError error: Error) { retryLoad() }
    func webView(_ wv: WKWebView, didFailProvisionalNavigation nav: WKNavigation!, withError error: Error) { retryLoad() }

    func retryLoad() {
        DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak self] in self?.waitForServer(tries: 0) }
    }

    // MARK: the page's requests (window.webkit.messageHandlers.clipfinder)

    func userContentController(_ c: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let body = message.body as? [String: Any], let action = body["action"] as? String else { return }
        switch action {
        case "pick":
            pick(kind: body["kind"] as? String ?? "videos")
        case "reveal":
            guard let path = body["path"] as? String else { return }
            var isDir: ObjCBool = false
            guard FileManager.default.fileExists(atPath: path, isDirectory: &isDir) else { return }
            if isDir.boolValue {
                NSWorkspace.shared.open(URL(fileURLWithPath: path))
            } else {
                NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)])
            }
        case "trash":
            guard let path = body["path"] as? String, path.hasSuffix(".mp4") else { return }
            NSWorkspace.shared.recycle([URL(fileURLWithPath: path)]) { [weak self] _, error in
                guard error == nil else { return }
                self?.callPage("clipFinderTrashed", [path])
            }
        default:
            break
        }
    }

    func pick(kind: String) {
        let panel = NSOpenPanel()
        panel.prompt = "Choose"
        panel.directoryURL = FileManager.default.urls(for: .desktopDirectory, in: .userDomainMask).first
        switch kind {
        case "videos":
            panel.canChooseFiles = true
            panel.canChooseDirectories = false
            panel.allowsMultipleSelection = true
            panel.allowedContentTypes = [.movie, .video, .mpeg4Movie, .quickTimeMovie]
            panel.message = "Choose videos to find clips in"
        case "folder":
            panel.canChooseFiles = false
            panel.canChooseDirectories = true
            panel.message = "Choose a folder: every video inside it (and in its folders) is scanned"
        default:  // output
            panel.canChooseFiles = false
            panel.canChooseDirectories = true
            panel.canCreateDirectories = true
            panel.message = "Where should the clips be saved?"
        }
        panel.beginSheetModal(for: window) { [weak self] r in
            guard r == .OK else { return }
            self?.callPage("clipFinderPicked", [kind, panel.urls.map { $0.path }])
        }
    }

    func callPage(_ fn: String, _ args: [Any]) {
        guard let data = try? JSONSerialization.data(withJSONObject: args),
              let list = String(data: data, encoding: .utf8) else { return }
        DispatchQueue.main.async { self.web.evaluateJavaScript("window.\(fn)(...\(list))") }
    }

    // MARK: menus

    @objc func reload() { web.reload() }
    @objc func openSupport() {
        NSWorkspace.shared.activateFileViewerSelecting([dataDir.appendingPathComponent("app.log")])
    }

    func buildMainMenu() {
        let main = NSMenu()
        let appItem = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "About \(appName)", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Hide \(appName)", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Quit \(appName)", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu
        main.addItem(appItem)

        let editItem = NSMenuItem()
        let edit = NSMenu(title: "Edit")
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = edit
        main.addItem(editItem)

        let viewItem = NSMenuItem()
        let view = NSMenu(title: "View")
        view.addItem(withTitle: "Reload", action: #selector(reload), keyEquivalent: "r").target = self
        viewItem.submenu = view
        main.addItem(viewItem)

        let winItem = NSMenuItem()
        let win = NSMenu(title: "Window")
        win.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        win.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        winItem.submenu = win
        main.addItem(winItem)
        NSApp.windowsMenu = win

        let helpItem = NSMenuItem()
        let help = NSMenu(title: "Help")
        help.addItem(withTitle: "Show Log File", action: #selector(openSupport), keyEquivalent: "").target = self
        helpItem.submenu = help
        main.addItem(helpItem)
        NSApp.mainMenu = main
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.run()
