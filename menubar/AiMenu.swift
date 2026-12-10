// AiMenu: the ai command's companion in the Mac menu bar. It reads the same files `ai` writes
// (~/.config/claude-agent/runs, through `ai _menujson`) and shows your chats grouped as `ai`'s list shows them,
// live, with the month's credit meter.
// Build: swiftc -O AiMenu.swift -o AiMenu  (ai menubar does this for you)

import Cocoa
import UserNotifications

let home = FileManager.default.homeDirectoryForCurrentUser
let state = home.appendingPathComponent(".config/claude-agent")
let runs = state.appendingPathComponent("runs")
let launchAgent = home.appendingPathComponent("Library/LaunchAgents/com.rohitvarma.ai-menu.plist")
// ai drops a finished job's notification here and AiMenu posts it, so a click opens that chat. Posted by
// osascript instead, macOS counts the notification as Script Editor's and a click opened its Open dialog.
let notifyQueue = runs.appendingPathComponent("notify-queue")
// Written every few seconds: whether macOS lets AiMenu show notifications. ai queues one for AiMenu only while this
// is fresh and says yes; otherwise it posts it the old way, so a notification is never silently lost.
let notifyState = runs.appendingPathComponent("aimenu-notify.state")  // not .json: filesStamp would re-read the chats

func readJSON(_ url: URL) -> [String: Any]? {
    guard let data = try? Data(contentsOf: url) else { return nil }
    return (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
}

func short(_ text: String, _ n: Int) -> String {
    let one = text.split(whereSeparator: \.isNewline).joined(separator: " ")
    return one.count <= n ? one : String(one.prefix(n - 1)) + "…"
}

func aiPath() -> String {
    for p in ["\(home.path)/.local/bin/ai", "/usr/local/bin/ai", "/opt/homebrew/bin/ai"] where FileManager.default.isExecutableFile(atPath: p) { return p }
    return "ai"
}

/// Opens a new Ghostty window that runs a command through your login shell (so it has your usual PATH), then
/// leaves you in that shell. The command is run directly, not typed in: typed input raced the shell's own
/// start-up and left stray characters in ai's reply box.
func ghostty(_ command: String) {
    let shell = ProcessInfo.processInfo.environment["SHELL"] ?? "/bin/zsh"
    let line = "\(shell) -lic \(quoted(command + "; exec " + shell + " -l"))"
    let escaped = line.replacingOccurrences(of: "\\", with: "\\\\").replacingOccurrences(of: "\"", with: "\\\"")
    let source = """
    tell application "Ghostty"
      set cfg to new surface configuration
      set command of cfg to "\(escaped)"
      new window with configuration cfg
      activate
    end tell
    """
    var error: NSDictionary?
    NSAppleScript(source: source)?.executeAndReturnError(&error)
    if let error = error { NSLog("AiMenu: Ghostty script failed: %@", error) }
}

/// Single-quoted for the shell (a folder name with spaces or quotes stays one word).
func quoted(_ text: String) -> String { "'" + text.replacingOccurrences(of: "'", with: "'\\''") + "'" }

/// What `ai _menujson` prints: the chats by group (as `ai`'s list shows them), counts, meter and projects.
func readSnapshot() -> [String: Any]? {
    let p = Process(); p.executableURL = URL(fileURLWithPath: aiPath()); p.arguments = ["_menujson"]
    let out = Pipe(); p.standardOutput = out; p.standardError = FileHandle.nullDevice
    do { try p.run() } catch { return nil }
    let data = out.fileHandleForReading.readDataToEndOfFile()
    p.waitUntilExit()
    return (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
}

/// Newest change to ai's job and chat files: when it moves, the snapshot is read again.
func filesStamp() -> Double {
    var newest = 0.0
    for dir in [runs, runs.appendingPathComponent("chats")] {
        let files = (try? FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: [.contentModificationDateKey])) ?? []
        for f in files where f.pathExtension == "json" {
            let t = (try? f.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate)??.timeIntervalSince1970 ?? 0
            newest = max(newest, t)
        }
    }
    return newest
}

final class Menu: NSObject, NSApplicationDelegate, NSMenuDelegate, UNUserNotificationCenterDelegate {
    var item: NSStatusItem!
    var timer: Timer?
    var snap: [String: Any]?
    var refreshing = false
    var lastStamp = -1.0
    var lastRead = 0.0
    var openMenu: NSMenu?

    func applicationDidFinishLaunching(_ note: Notification) {
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        let image = NSImage(systemSymbolName: "terminal", accessibilityDescription: "ai")
        image?.isTemplate = true
        item.button?.image = image
        item.button?.imagePosition = .imageLeading
        let menu = NSMenu(); menu.delegate = self; item.menu = menu
        let centre = UNUserNotificationCenter.current()
        centre.delegate = self
        centre.requestAuthorization(options: [.alert, .sound]) { ok, error in
            if !ok { NSLog("AiMenu: notifications not allowed (%@)", String(describing: error)) }
        }
        tick()
        timer = Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { [weak self] _ in self?.tick() }
    }

    /// Every 2 s: read the chats again if ai's files changed, or a minute passed while something runs (five when idle).
    var lastState = 0.0
    func tick() {
        if Date().timeIntervalSince1970 - lastState > 10 { lastState = Date().timeIntervalSince1970; writeNotifyState() }
        postQueued()
        let stamp = filesStamp()
        let busy = (snap?["running"] as? Int ?? 0) > 0  // Claude app chats change elsewhere: look often while they run
        if stamp != lastStamp || Date().timeIntervalSince1970 - lastRead > (busy ? 60 : 300) {
            lastStamp = stamp
            refresh()
        }
    }

    func writeNotifyState() {
        UNUserNotificationCenter.current().getNotificationSettings { s in
            let ok = s.authorizationStatus == .authorized && s.alertSetting == .enabled
            let data = try? JSONSerialization.data(withJSONObject: ["allowed": ok, "at": Date().timeIntervalSince1970])
            try? data?.write(to: notifyState, options: .atomic)
        }
    }

    /// The old way, when macOS refused AiMenu's own notification: shown, though a click opens Script Editor.
    func fallback(_ n: [String: Any]) {
        let q = { (s: String) in "\"" + s.replacingOccurrences(of: "\\", with: "\\\\").replacingOccurrences(of: "\"", with: "\\\"") + "\"" }
        let script = "display notification \(q(n["body"] as? String ?? "")) with title \(q(n["title"] as? String ?? "ai")) subtitle \(q(n["subtitle"] as? String ?? "")) sound name \"Glass\""
        let p = Process(); p.executableURL = URL(fileURLWithPath: "/usr/bin/osascript"); p.arguments = ["-e", script]
        try? p.run()
    }

    /// Posts what ai queued: {"title", "subtitle", "body", "url", "app"}. Each file is posted once, then removed.
    func postQueued() {
        let files = ((try? FileManager.default.contentsOfDirectory(at: notifyQueue, includingPropertiesForKeys: nil)) ?? [])
            .filter { $0.pathExtension == "json" }.sorted { $0.lastPathComponent < $1.lastPathComponent }
        for f in files {
            let n = readJSON(f)
            try? FileManager.default.removeItem(at: f)
            guard let n = n else { continue }
            let c = UNMutableNotificationContent()
            c.title = n["title"] as? String ?? "ai"
            c.subtitle = n["subtitle"] as? String ?? ""
            c.body = n["body"] as? String ?? ""
            c.sound = .default
            var info: [String: String] = [:]
            if let u = n["url"] as? String { info["url"] = u }
            if let a = n["app"] as? String { info["app"] = a }
            c.userInfo = info
            UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: f.lastPathComponent, content: c, trigger: nil)) { error in
                if let error = error {
                    NSLog("AiMenu: notification not posted (%@): showing it the old way", String(describing: error))
                    DispatchQueue.main.async { self.fallback(n) }
                }
            }
        }
    }

    /// Shown as a banner even while AiMenu's menu is open.
    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler done: @escaping (UNNotificationPresentationOptions) -> Void) {
        done([.banner, .sound, .list])
    }

    /// A click opens the chat: in the AI web app when ai named it, else in the default browser.
    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler done: @escaping () -> Void) {
        let info = response.notification.request.content.userInfo
        if let s = info["url"] as? String, let url = URL(string: s) {
            if let a = info["app"] as? String, FileManager.default.fileExists(atPath: a) {
                NSWorkspace.shared.open([url], withApplicationAt: URL(fileURLWithPath: a), configuration: NSWorkspace.OpenConfiguration())
            } else {
                NSWorkspace.shared.open(url)
            }
        }
        done()
    }

    func refresh() {
        if refreshing { return }
        refreshing = true
        DispatchQueue.global(qos: .utility).async {
            let fresh = readSnapshot()
            DispatchQueue.main.async {
                self.refreshing = false
                self.lastRead = Date().timeIntervalSince1970
                if let fresh = fresh { self.snap = fresh }
                self.refreshTitle()
                if let m = self.openMenu { self.build(m) }  // open now: show the fresh list in place
            }
        }
    }

    func refreshTitle() {
        let busy = snap?["running"] as? Int ?? 0, need = snap?["need"] as? Int ?? 0
        let title = NSMutableAttributedString()
        if busy > 0 { title.append(NSAttributedString(string: " \(busy)")) }
        if need > 0 {
            title.append(NSAttributedString(string: " ●\(need)", attributes: [.foregroundColor: NSColor.systemPurple]))
        }
        item.button?.attributedTitle = title
        var tip = busy > 0 ? "ai: \(busy) running" : "ai: nothing running"
        if need > 0 { tip += " · \(need) need\(need == 1 ? "s" : "") you" }
        item.button?.toolTip = tip
    }

    func menuWillOpen(_ menu: NSMenu) { openMenu = menu; refresh() }
    func menuDidClose(_ menu: NSMenu) { openMenu = nil }
    func menuNeedsUpdate(_ menu: NSMenu) { build(menu) }

    func header(_ title: String) -> NSMenuItem {
        if #available(macOS 14.0, *) { return NSMenuItem.sectionHeader(title: title) }
        return disabled(title.uppercased())
    }

    // rebuilt each time it opens (and again when a fresher list arrives while it's open)
    func build(_ menu: NSMenu) {
        menu.removeAllItems()
        guard let snap = snap else {
            menu.addItem(disabled("Reading your chats…"))
            addFooter(menu, projects: [])
            return
        }
        if let m = snap["meter"] as? String { menu.addItem(disabled(m)) }
        let groups = snap["groups"] as? [[String: Any]] ?? []
        if groups.isEmpty { menu.addItem(disabled("No chats yet")) }
        for g in groups {
            let name = g["name"] as? String ?? ""
            menu.addItem(.separator())
            menu.addItem(header(name))
            for c in g["chats"] as? [[String: Any]] ?? [] { menu.addItem(chatItem(c, group: name)) }
            if let more = g["more"] as? Int, more > 0 { menu.addItem(disabled("     … and \(more) more (open ai for all)")) }
        }
        addFooter(menu, projects: snap["projects"] as? [[String: Any]] ?? [])
    }

    func chatItem(_ c: [String: Any], group: String) -> NSMenuItem {
        let state = c["state"] as? String ?? "", app = (c["kind"] as? String) == "app"
        let need = (c["need"] as? Bool) ?? (group == "Needs you")  // a pinned chat that finished still needs you
        let mark = state == "running" ? "▶" : (need ? "●" : (group == "Pinned" ? "★" : "  "))
        let when = (c["reason"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? (c["when"] as? String ?? "")
        let rest = [app ? "Claude app" : nil, c["project"] as? String, when.isEmpty ? nil : when].compactMap { $0 }
        let name = short(c["name"] as? String ?? "", 46)
        let title = NSMutableAttributedString(string: "\(mark)  \(name)    ")
        let tint: NSColor = app ? NSColor(red: 0.88, green: 0.48, blue: 0.32, alpha: 1) : NSColor.secondaryLabelColor
        title.append(NSAttributedString(string: rest.joined(separator: " · "),
                                        attributes: [.foregroundColor: tint, .font: NSFont.menuFont(ofSize: 12)]))
        let entry = NSMenuItem(title: title.string, action: nil, keyEquivalent: "")
        entry.attributedTitle = title
        let sub = NSMenu()
        if let t = c["task"] as? String, !t.isEmpty { sub.addItem(disabled(t)) }
        if let s = c["summary"] as? String, !s.isEmpty { sub.addItem(disabled(s)) }
        sub.addItem(.separator())
        let folder = c["folder"] as? String ?? "", id = c["id"] as? String ?? ""
        sub.addItem(action("Open", #selector(openChat(_:)), "\(aiPath()) _open \(quoted(folder)) \(quoted(id))"))
        if let r = c["report"] as? String, FileManager.default.fileExists(atPath: r) { sub.addItem(action("Open report", #selector(openReport(_:)), r)) }
        if c["stoppable"] as? Bool == true { sub.addItem(action("Stop", #selector(stopJob(_:)), c["slug"] as? String)) }
        entry.submenu = sub
        return entry
    }

    func addFooter(_ menu: NSMenu, projects: [[String: Any]]) {
        menu.addItem(.separator())
        menu.addItem(action("Open ai", #selector(openAi), nil))
        if !projects.isEmpty {
            let newChat = NSMenuItem(title: "New chat in", action: nil, keyEquivalent: "")
            let sub = NSMenu()
            for p in projects {
                sub.addItem(action(p["name"] as? String ?? "", #selector(openChat(_:)), "\(aiPath()) new \(p["slug"] as? String ?? "")"))
            }
            newChat.submenu = sub
            menu.addItem(newChat)
        }
        let latest = runs.appendingPathComponent("digests/latest.html")
        if FileManager.default.fileExists(atPath: latest.path) { menu.addItem(action("Latest digest", #selector(openReport(_:)), latest.path)) }
        let login = action("Start at login", #selector(toggleLogin), nil)
        login.state = FileManager.default.fileExists(atPath: launchAgent.path) ? .on : .off
        menu.addItem(login)
        menu.addItem(.separator())
        menu.addItem(NSMenuItem(title: "Quit AiMenu", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q"))
    }

    func disabled(_ title: String) -> NSMenuItem { let i = NSMenuItem(title: title, action: nil, keyEquivalent: ""); i.isEnabled = false; return i }
    func action(_ title: String, _ sel: Selector, _ value: String?) -> NSMenuItem {
        let i = NSMenuItem(title: title, action: sel, keyEquivalent: ""); i.target = self; i.representedObject = value; return i
    }

    @objc func openChat(_ sender: NSMenuItem) { if let command = sender.representedObject as? String { ghostty(command) } }
    @objc func openReport(_ sender: NSMenuItem) { if let r = sender.representedObject as? String { NSWorkspace.shared.open(URL(fileURLWithPath: r)) } }
    @objc func stopJob(_ sender: NSMenuItem) {
        guard let s = sender.representedObject as? String else { return }
        let p = Process(); p.executableURL = URL(fileURLWithPath: aiPath()); p.arguments = ["stop", s]
        try? p.run()
    }
    @objc func openAi() { ghostty(aiPath()) }

    /// A LaunchAgent that opens AiMenu when you log in (your click turns it on or off).
    @objc func toggleLogin() {
        let fm = FileManager.default
        if fm.fileExists(atPath: launchAgent.path) {
            try? fm.removeItem(at: launchAgent)
            return
        }
        let exe = Bundle.main.executablePath ?? CommandLine.arguments[0]
        let plist: [String: Any] = ["Label": "com.rohitvarma.ai-menu", "ProgramArguments": [exe], "RunAtLoad": true,
                                    "ProcessType": "Interactive"]
        try? fm.createDirectory(at: launchAgent.deletingLastPathComponent(), withIntermediateDirectories: true)
        (plist as NSDictionary).write(to: launchAgent, atomically: true)
    }
}

if CommandLine.arguments.contains("--dump") {  // print the menu it would show, for checking (same code path)
    let probe = Menu(); probe.snap = readSnapshot(); let m = NSMenu(); probe.menuNeedsUpdate(m)
    func show(_ menu: NSMenu, _ depth: Int) {
        for i in menu.items {
            print(String(repeating: "    ", count: depth) + (i.isSeparatorItem ? "────" : i.title + ((i.representedObject as? String).map { "   [\($0)]" } ?? "") + (i.state == .on ? "  ✓" : "") + (i.isEnabled || i.action != nil ? "" : "  (label)")))
            if let s = i.submenu { show(s, depth + 1) }
        }
    }
    show(m, 0); exit(0)
}

let app = NSApplication.shared
let delegate = Menu()
app.delegate = delegate
app.setActivationPolicy(.accessory)  // menu bar only, no Dock icon
app.run()
