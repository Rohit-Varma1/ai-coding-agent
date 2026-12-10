// AI Window: the ai chat window as a Mac app of its own, instead of a Safari web app. Safari draws its own grey bar
// over the page ("Not Secure — ai", as the page is served over http inside Tailscale) and lets a page change none of
// it. Here the page fills the window edge to edge and its glass header runs up under the window's buttons.
// It loads ai's server on this Mac (127.0.0.1:47615), whatever address a link names, so the window keeps one origin:
// its theme and other per-device choices live there.
// Build: macwindow/build.sh (makes ~/Applications/AI Window.app)

import Cocoa
import WebKit

let home = FileManager.default.homeDirectoryForCurrentUser
// AI_WINDOW_SERVER: a test copy of the server (open --env AI_WINDOW_SERVER=http://127.0.0.1:47682 ...)
let server = ProcessInfo.processInfo.environment["AI_WINDOW_SERVER"] ?? "http://127.0.0.1:47615"
let serverPort = URLComponents(string: server)?.port ?? 47615
let strip: CGFloat = 28  // the band the window's buttons sit in; the page keeps its controls below it

func token() -> String {
    let file = home.appendingPathComponent(".config/claude-agent/remote-token")
    return ((try? String(contentsOf: file, encoding: .utf8)) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
}

/// A link to ai from elsewhere (a notification names the Tailscale address) as the same page on this Mac's server.
func local(_ url: URL) -> URL? {
    guard var c = URLComponents(url: url, resolvingAgainstBaseURL: false) else { return nil }
    let ours = c.port == 47615 || c.port == serverPort || (c.host ?? "").hasSuffix(".ts.net") || c.host == "127.0.0.1"
    guard ours else { return nil }
    c.scheme = "http"; c.host = "127.0.0.1"; c.port = serverPort
    var query = (c.queryItems ?? []).filter { $0.name != "t" }
    query.append(URLQueryItem(name: "t", value: token()))
    c.queryItems = query
    return c.url
}

func isOurs(_ url: URL?) -> Bool { url?.host == "127.0.0.1" && url?.port == serverPort }

/// The band at the top of the window: drags it, and a double-click does what System Settings says a double-click on
/// a title bar does. It lies over the page, which keeps nothing clickable there in this window. A click on it also
/// closes the page's open pop-up (the theme panel, a menu), as a click anywhere else in the page does: the page never
/// sees this click (Rohit, 2026-11-23: "clicking on top area like above AI chats doesnt closes it").
final class DragStrip: NSView {
    weak var web: WKWebView?
    override func mouseDown(with event: NSEvent) {
        web?.evaluateJavaScript("window.aiStripTap && window.aiStripTap()", completionHandler: nil)
        if event.clickCount == 2 {
            switch UserDefaults.standard.string(forKey: "AppleActionOnDoubleClick") ?? "Maximize" {
            case "Minimize": window?.performMiniaturize(nil)
            case "None": break
            default: window?.performZoom(nil)
            }
            return
        }
        window?.performDrag(with: event)
    }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
}

final class App: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate {
    var window: NSWindow!
    var web: WKWebView!
    var pending: URL?
    var retry: Timer?

    func applicationDidFinishLaunching(_ note: Notification) {
        buildMenu()
        let config = WKWebViewConfiguration()
        config.applicationNameForUserAgent = "AiWindow/1"  // the page sees it and lays itself out for this window
        config.websiteDataStore = .default()
        config.preferences.setValue(true, forKey: "developerExtrasEnabled")  // Inspect Element, for checking
        web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = self
        web.uiDelegate = self
        web.setValue(false, forKey: "drawsBackground")  // no white flash before the page paints
        web.allowsMagnification = true

        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1280, height: 840),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                          backing: .buffered, defer: false)
        window.title = "ai"
        window.titlebarAppearsTransparent = true
        window.titleVisibility = .hidden
        window.backgroundColor = NSColor(red: 0.08, green: 0.07, blue: 0.12, alpha: 1)
        window.minSize = NSSize(width: 380, height: 480)
        window.isReleasedWhenClosed = false
        window.delegate = self
        let content = NSView()
        window.contentView = content
        let drag = DragStrip()
        drag.web = web
        for v in [web!, drag] as [NSView] { v.translatesAutoresizingMaskIntoConstraints = false; content.addSubview(v) }
        NSLayoutConstraint.activate([
            web.topAnchor.constraint(equalTo: content.topAnchor), web.bottomAnchor.constraint(equalTo: content.bottomAnchor),
            web.leadingAnchor.constraint(equalTo: content.leadingAnchor), web.trailingAnchor.constraint(equalTo: content.trailingAnchor),
            drag.topAnchor.constraint(equalTo: content.topAnchor), drag.heightAnchor.constraint(equalToConstant: strip),
            drag.leadingAnchor.constraint(equalTo: content.leadingAnchor), drag.trailingAnchor.constraint(equalTo: content.trailingAnchor),
        ])
        window.setFrameAutosaveName("ai window")
        if !window.setFrameUsingName("ai window") { window.center() }
        load(pending ?? URL(string: "\(server)/?t=\(token())")!)
        pending = nil
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func load(_ url: URL) { retry?.invalidate(); web.load(URLRequest(url: url)) }

    /// A chat opened from a notification (AiMenu opens its link with this app) or `open -a`.
    func application(_ app: NSApplication, open urls: [URL]) {
        guard let url = urls.first.flatMap(local) else { return }
        if web == nil { pending = url; return }
        load(url)
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func applicationShouldHandleReopen(_ app: NSApplication, hasVisibleWindows: Bool) -> Bool {
        window.makeKeyAndOrderFront(nil)
        return true
    }

    // ---------- links ----------

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url else { return decisionHandler(.cancel) }
        // the page beside the chat is an iframe: other sites load there; ai itself stays in the window
        if action.targetFrame?.isMainFrame == false || isOurs(url) || url.scheme == "about" || url.scheme == "data" || url.scheme == "blob" {
            return decisionHandler(.allow)
        }
        NSWorkspace.shared.open(url)  // anything else opens in your browser
        decisionHandler(.cancel)
    }

    func webView(_ webView: WKWebView, createWebViewWith config: WKWebViewConfiguration, for action: WKNavigationAction,
                 windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = action.request.url {
            if isOurs(url) { web.load(action.request) } else { NSWorkspace.shared.open(url) }
        }
        return nil
    }

    // ---------- the server not answering (ai restarting, or not started yet) ----------

    func webView(_ webView: WKWebView, didFailProvisionalNavigation nav: WKNavigation!, withError error: Error) {
        if (error as NSError).code == NSURLErrorCancelled { return }
        let html = """
        <html><body style="margin:0;height:100vh;display:grid;place-items:center;background:#15121f;color:#cfc8e6;font:15px -apple-system">
        <div style="text-align:center;max-width:340px"><b style="font-size:17px;color:#fff">ai isn't answering</b><p>Its server on this Mac (127.0.0.1:47615) didn't reply. Trying again every few seconds.</p></div></body></html>
        """
        webView.loadHTMLString(html, baseURL: nil)
        let failed = (error as NSError).userInfo[NSURLErrorFailingURLErrorKey] as? URL
        let again = isOurs(failed) ? failed! : URL(string: "\(server)/?t=\(token())")!
        retry?.invalidate()
        retry = Timer.scheduledTimer(withTimeInterval: 4, repeats: false) { [weak self] _ in self?.load(again) }
    }

    // ---------- what a page may ask of its browser ----------

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = false
        panel.beginSheetModal(for: window) { r in completionHandler(r == .OK ? panel.urls : nil) }
    }

    @available(macOS 12.0, *)
    func webView(_ webView: WKWebView, requestMediaCapturePermissionFor origin: WKSecurityOrigin, initiatedByFrame frame: WKFrameInfo,
                 type: WKMediaCaptureType, decisionHandler: @escaping (WKPermissionDecision) -> Void) {
        decisionHandler(origin.host == "127.0.0.1" ? .grant : .deny)  // the voice button, on ai's own page only
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping () -> Void) {
        let a = NSAlert(); a.messageText = message; a.beginSheetModal(for: window) { _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping (Bool) -> Void) {
        let a = NSAlert(); a.messageText = message; a.addButton(withTitle: "OK"); a.addButton(withTitle: "Cancel")
        a.beginSheetModal(for: window) { r in completionHandler(r == .alertFirstButtonReturn) }
    }

    // ---------- menus (Copy and Paste need an Edit menu to work at all) ----------

    func buildMenu() {
        let bar = NSMenu()
        func menu(_ title: String, _ items: [NSMenuItem]) {
            let top = NSMenuItem(); let m = NSMenu(title: title); items.forEach(m.addItem); top.submenu = m; bar.addItem(top)
        }
        func item(_ t: String, _ a: Selector?, _ k: String, _ mods: NSEvent.ModifierFlags = .command) -> NSMenuItem {
            let i = NSMenuItem(title: t, action: a, keyEquivalent: k); i.keyEquivalentModifierMask = mods; return i
        }
        menu("ai", [item("Hide ai", #selector(NSApplication.hide(_:)), "h"),
                    item("Hide Others", #selector(NSApplication.hideOtherApplications(_:)), "h", [.command, .option]),
                    .separator(), item("Quit ai", #selector(NSApplication.terminate(_:)), "q")])
        menu("Edit", [item("Undo", Selector(("undo:")), "z"), item("Redo", Selector(("redo:")), "z", [.command, .shift]), .separator(),
                      item("Cut", #selector(NSText.cut(_:)), "x"), item("Copy", #selector(NSText.copy(_:)), "c"),
                      item("Paste", #selector(NSText.paste(_:)), "v"), item("Select All", #selector(NSText.selectAll(_:)), "a")])
        let reload = item("Reload", #selector(reloadPage), "r"); reload.target = self
        let bigger = item("Zoom In", #selector(zoomIn), "+"); bigger.target = self
        let smaller = item("Zoom Out", #selector(zoomOut), "-"); smaller.target = self
        let actual = item("Actual Size", #selector(zoomReset), "0"); actual.target = self
        menu("View", [reload, .separator(), actual, bigger, smaller])
        menu("Window", [item("Minimize", #selector(NSWindow.performMiniaturize(_:)), "m"),
                        item("Zoom", #selector(NSWindow.performZoom(_:)), ""),
                        item("Close", #selector(NSWindow.performClose(_:)), "w")])
        NSApp.mainMenu = bar
    }
    @objc func reloadPage() { web.reload() }
    @objc func zoomIn() { web.pageZoom = min(2.0, web.pageZoom + 0.1) }
    @objc func zoomOut() { web.pageZoom = max(0.6, web.pageZoom - 0.1) }
    @objc func zoomReset() { web.pageZoom = 1 }
}

let app = NSApplication.shared
let delegate = App()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
