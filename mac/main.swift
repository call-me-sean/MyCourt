import Cocoa
import UniformTypeIdentifiers
import WebKit

typealias Obj = [String: Any]
let fm = FileManager.default
let res = Bundle.main.resourceURL!
let project = Bundle.main.bundleURL.deletingLastPathComponent()
let library = project.appendingPathComponent("任务")
let logs = project.appendingPathComponent("剪辑日志")
let disabledLog = ".停用剪辑日志"
extension URL {
  func sub(_ s: String) -> URL { appendingPathComponent(s) }
  var exists: Bool { fm.fileExists(atPath: path) }
  var link: Bool { (try? resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink) == true }
  var obj: Obj? { (try? JSONSerialization.jsonObject(with: Data(contentsOf: self))) as? Obj }
  var files: [URL] {
    (try? fm.contentsOfDirectory(at: self, includingPropertiesForKeys: nil)) ?? []
  }
  var bytes: Int {
    if link { return 0 }
    let e = fm.enumerator(at: self, includingPropertiesForKeys: [.fileSizeKey, .isRegularFileKey])
    var n = 0
    while let f = e?.nextObject() as? URL {
      if let a = try? f.resourceValues(forKeys: [.fileSizeKey, .isRegularFileKey]),
        a.isRegularFile == true
      {
        n += a.fileSize ?? 0
      }
    }
    return n
  }
}
func json(_ o: Any) -> String {
  guard let data = try? JSONSerialization.data(withJSONObject: o, options: [.sortedKeys]) else {
    return "null"
  }
  return String(decoding: data, as: UTF8.self).replacingOccurrences(of: "<", with: "\\u003c")
}
func record(_ id: String, in root: URL) -> URL? {
  guard id.range(of: "^[a-f0-9]{32}$", options: .regularExpression) != nil, !root.link else {
    return nil
  }
  let p = root.sub(id)
  guard !p.link, !p.sub("task.json").link, p.sub("task.json").obj?["id"] as? String == id else {
    return nil
  }
  return p
}
func job(_ id: String) -> URL? { record(id, in: library) }
func recordingTitle(_ task: Obj) -> String {
  guard let date = task["date"] as? String, !date.isEmpty else { return "日期未知录像" }
  return date + "录像"
}
func logSummary(_ p: URL) -> Obj? {
  guard let d = p.sub("task.json").obj else { return nil }
  let id = p.lastPathComponent
  let rows = visible(d)
  return [
    "id": id, "date": d["date"] ?? "", "title": recordingTitle(d),
    "created": d["created"] ?? 0, "count": rows.count, "total": p.bytes,
    "groups": Set(rows.compactMap { $0["g"] as? String }).subtracting(["?", "-"]).count,
    "active": library.sub(id).exists,
  ]
}
func visible(_ d: Obj) -> [Obj] {
  (d["rows"] as? [Obj] ?? []).filter { $0["excluded"] as? Bool != true }
}
func saved(_ p: URL) -> [Int] { p.sub("勾选.json").obj?["ids"] as? [Int] ?? [] }
func prepare(_ p: URL, _ data: Obj) -> Obj {
  var d = data
  let rows = visible(d)
  let names = d["names"] as? [String: String] ?? [:]
  let manifest = p.sub("视觉复核/人物缩略图.json").obj
  let portraits =
    manifest?["task"] as? String == p.lastPathComponent
    ? manifest?["groups"] as? [String: Obj] : nil
  var labels = [String: String]()
  var icons = [String: String]()
  for r in rows {
    guard r["check"] as? Bool != true, let g = r["g"] as? String, let name = names[g],
      let k = r["id"] as? Int, labels[g] == nil
    else { continue }
    labels[g] = name
    guard g.range(of: "^[A-Z]{1,4}$", options: .regularExpression) != nil else { continue }
    let key = "人物-" + g
    if portraits?[g]?["name"] as? String == name && p.sub("封面/" + key + ".jpg").exists {
      icons[g] = key
    } else if d["custom"] as? Bool != true && p.sub("封面/" + g + ".jpg").exists {
      icons[g] = g
    } else {
      icons[g] = String(k)
    }
  }
  if data["personal"] as? Bool == true, labels["A"] == "我的进球",
    let references = p.sub("视觉复核/目标球员.json").obj?["references"] as? [Obj],
    let first = references.first?["file"] as? String,
    first.range(of: "^目标-[0-9]{2}\\.jpg$", options: .regularExpression) != nil,
    let image = try? Data(contentsOf: p.sub("视觉复核/" + first))
  {
    d["targetPortrait"] = image.base64EncodedString()
  }
  d["rows"] = rows
  d["names"] = labels
  d["icons"] = icons
  d["selected"] = saved(p)
  d["title"] = recordingTitle(d)
  d.removeValue(forKey: "src")
  return d
}
// A model holds this lock while publishing. An interrupted publish can be rebuilt.
func publishing(_ p: URL) -> Bool {
  guard let lock = try? FileHandle(forReadingFrom: p.sub("视觉复核/任务锁")) else { return false }
  defer { try? lock.close() }
  if flock(lock.fileDescriptor, LOCK_SH | LOCK_NB) != 0 { return errno == EWOULDBLOCK }
  flock(lock.fileDescriptor, LOCK_UN)
  return false
}
func summary(_ p: URL) -> Obj? {
  guard let raw = p.sub("task.json").obj else { return nil }
  let d = prepare(p, raw)
  let rows = visible(d)
  let cache = p.sub("缓存")
  let ready =
    !rows.isEmpty
    && rows.allSatisfy { r in
      guard let k = r["id"] as? Int else { return false }
      return cache.sub("\(k).mp4").exists
    }
  let image =
    (rows.first?["id"] as? Int).flatMap { try? Data(contentsOf: p.sub("封面/\($0).jpg")) }?
    .base64EncodedString() ?? ""
  let groups = d["names"] as? [String: String] ?? [:]
  var m: Obj = [
    "id": p.lastPathComponent, "title": recordingTitle(d), "date": d["date"] ?? "",
    "duration": d["duration"] ?? 0, "created": d["created"] ?? 0,
  ]
  m["count"] = rows.count
  m["groups"] = groups.count
  m["check"] = rows.filter { $0["check"] as? Bool == true }.count
  let work = p.sub("视觉复核")
  let pending = rows.isEmpty && (raw["rows"] as? [Obj] ?? []).isEmpty && raw["reviewed"] as? Bool != true
  let rendering = !ready && !rows.isEmpty && publishing(p)
  m["image"] = image
  m["sourceSize"] = d["size"] ?? 0
  m["canOpen"] = !rows.isEmpty && !rendering
  m["ready"] = ready
  m["state"] = ready ? "已完成" : rows.isEmpty ? "无可选进球" : "待重建"
  if pending {
    if raw["personal"] as? Bool == true {
      m["personal"] = true
      m["targetReady"] = work.sub("目标球员.json").obj?["ready"] as? Bool == true
      m["targetEditable"] = m["targetReady"] as? Bool != true && !work.sub("候选.json").exists
    }
    m["state"] = work.sub("候选.json").exists ? "进球复核中" : work.sub("概览.json").exists ? "识别中" : "等待识别"
    if m["targetEditable"] as? Bool == true { m["state"] = "等待选人" }
    if m["targetReady"] as? Bool == true && !work.sub("概览.json").exists { m["state"] = "等待 Codex 处理" }
    if let photo = try? Data(contentsOf: work.sub("场次-01.jpg")) {
      m["image"] = photo.base64EncodedString()
      m["overview"] = true
    }
  } else if rendering {
    m["state"] = "片段生成中"
  }
  if let start = raw["created"] as? Double, start > 0 {
    if let end = raw["completed"] as? Double, end >= start {
      m["elapsed"] = end - start
    } else if ready, raw["rebuilt"] as? Bool != true, work.sub("提交.json").exists {
      // Old tasks have no completion field. Edits and exports also update progress.json.
      let dates = cache.files.filter { $0.pathExtension == "mp4" }.compactMap {
        try? $0.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate
      }
      if let end = dates.max()?.timeIntervalSince1970, end >= start {
        m["elapsed"] = end - start
        m["estimated"] = true
      }
    }
  }
  m["total"] = p.bytes
  m["cache"] = cache.bytes
  m["tmp"] = rows.isEmpty ? 0 : work.sub("信号").bytes
  m["history"] = !p.sub("历史").files.isEmpty
  m["log"] = p.sub("导出.jsonl").exists
  m["archived"] = record(p.lastPathComponent, in: logs) != nil
  m["disabledLog"] = p.sub(disabledLog).exists
  return m
}
class Controller: NSObject, NSApplicationDelegate, WKScriptMessageHandler, WKUIDelegate,
  WKNavigationDelegate, NSWindowDelegate
{
  var window: NSWindow!
  var web: WKWebView!
  var current = ""
  var targetID = ""
  var targetTime: Double = 0
  var busy = false
  var timer: Timer?
  var allowed: URL?
  let progress = NSTextField(labelWithString: "")
  let veil = NSVisualEffectView()
  let spin = NSProgressIndicator()
  var smoke = CommandLine.arguments.contains("--smoke")
  func applicationDidFinishLaunching(_ n: Notification) {
    let mainMenu = NSMenu()
    for (name, items) in [
      ("MyCourt｜球场集锦剪辑", [("退出MyCourt｜球场集锦剪辑", "terminate:", "q")]),
      (
        "编辑",
        [
          ("全选", "selectAll:", "a"), ("复制", "copy:", "c"), ("粘贴", "paste:", "v"),
          ("剪切", "cut:", "x"),
        ]
      ), ("窗口", [("最小化", "miniaturize:", "m"), ("关闭窗口", "performClose:", "w")]),
    ] {
      let entry = NSMenuItem()
      let menu = NSMenu(title: name)
      mainMenu.addItem(entry)
      entry.submenu = menu
      for item in items {
        menu.addItem(withTitle: item.0, action: NSSelectorFromString(item.1), keyEquivalent: item.2)
      }
    }
    NSApp.mainMenu = mainMenu
    let cfg = WKWebViewConfiguration()
    cfg.userContentController.add(self, name: "court")
    cfg.websiteDataStore = .nonPersistent()
    cfg.mediaTypesRequiringUserActionForPlayback = []
    web = WKWebView(frame: .zero, configuration: cfg)
    web.uiDelegate = self
    web.navigationDelegate = self
    web.setValue(false, forKey: "drawsBackground")
    let screen = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1350, height: 860)
    window = NSWindow(
      contentRect: NSRect(
        x: 0, y: 0, width: min(screen.width - 32, 1300), height: min(screen.height - 64, 860)),
      styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false
    )
    window.delegate = self
    window.title = "MyCourt｜球场集锦剪辑"
    window.appearance = NSAppearance(named: .darkAqua)
    window.minSize = NSSize(width: 900, height: 610)
    window.titlebarAppearsTransparent = true
    window.titlebarSeparatorStyle = .none
    window.backgroundColor = NSColor(
      srgbRed: 17.0 / 255, green: 21.0 / 255, blue: 22.0 / 255, alpha: 1)
    window.contentView = web
    window.center()
    veil.material = .hudWindow
    veil.blendingMode = .withinWindow
    veil.state = .active
    veil.frame = web.bounds
    veil.autoresizingMask = [.width, .height]
    let stack = NSStackView(views: [spin, progress])
    stack.orientation = .vertical
    stack.spacing = 18
    spin.style = .spinning
    progress.font = NSFont.systemFont(ofSize: 18, weight: .medium)
    veil.addSubview(stack)
    stack.translatesAutoresizingMaskIntoConstraints = false
    NSLayoutConstraint.activate([
      stack.centerXAnchor.constraint(equalTo: veil.centerXAnchor),
      stack.centerYAnchor.constraint(equalTo: veil.centerYAnchor),
    ])
    web.addSubview(veil)
    veil.isHidden = true
    guard project.sub(".venv/bin/python").exists, project.sub("mac/court.py").exists else {
      notice("找不到 MyCourt 运行环境", "请把应用放回项目根目录，并按 README.md 执行 bash setup.sh。")
      NSApp.terminate(nil)
      return
    }
    try? fm.createDirectory(at: library, withIntermediateDirectories: true)
    home()
    window.makeKeyAndOrderFront(nil)
    NSApp.activate(ignoringOtherApps: true)
  }
  func windowShouldClose(_ sender: NSWindow) -> Bool {
    if busy {
      notice("任务还在处理中", "请等待任务完成后再关闭窗口。")
      return false
    }
    return true
  }
  func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
  func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
    if busy {
      notice("正在处理球局", "请在处理完成后退出，避免留下未完成的片段。")
      return .terminateCancel
    }
    return .terminateNow
  }
  func notice(_ title: String, _ text: String = "") {
    let alert = NSAlert()
    alert.messageText = title
    alert.informativeText = text
    alert.addButton(withTitle: "知道了")
    alert.runModal()
  }
  func confirm(_ title: String, _ detail: String, _ action: String) -> Bool {
    let a = NSAlert()
    a.messageText = title
    a.informativeText = detail
    a.alertStyle = .warning
    a.addButton(withTitle: "取消")
    a.addButton(withTitle: action)
    return a.runModal() == .alertSecondButtonReturn
  }
  func webView(
    _ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
    initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void
  ) { completionHandler(confirm(message, "", "清空")) }
  func webView(
    _ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
    decisionHandler: @escaping (WKNavigationActionPolicy) -> Void
  ) {
    let url = navigationAction.request.url
    decisionHandler(
      (url?.absoluteString == "about:blank"
        || url?.standardizedFileURL == allowed?.standardizedFileURL) ? .allow : .cancel)
  }
  func template(_ name: String, _ data: Any) -> String {
    let txt = (try? String(contentsOf: res.sub(name + ".html"), encoding: .utf8)) ?? ""
    return txt.replacingOccurrences(of: "__DATA__", with: json(data))
  }
  func home(_ showLogs: Bool = false) {
    current = ""
    targetID = ""
    allowed = nil
    let list = library.files.compactMap { job($0.lastPathComponent) }.compactMap(summary).sorted {
      ($0["created"] as? Double ?? 0) > ($1["created"] as? Double ?? 0)
    }
    let archives = logs.files.compactMap { record($0.lastPathComponent, in: logs) }.compactMap(
      logSummary
    ).sorted { ($0["created"] as? Double ?? 0) > ($1["created"] as? Double ?? 0) }
    let data: Obj = ["tasks": list, "logs": archives, "showLogs": showLogs]
    web.loadHTMLString(template("home", data), baseURL: nil)
  }
  func enter(_ p: URL) {
    guard let d = p.sub("task.json").obj else { return }
    let url = p.sub(smoke ? ".smoke-\(ProcessInfo.processInfo.processIdentifier).html" : ".选球.html")
    do {
      try template("select", prepare(p, d)).write(to: url, atomically: true, encoding: .utf8)
      current = p.lastPathComponent
      allowed = url
      web.loadFileURL(url, allowingReadAccessTo: p)
    } catch { notice("无法进入选球", error.localizedDescription) }
  }
  func choose(_ types: [UTType]) -> URL? {
    let panel = NSOpenPanel()
    panel.allowedContentTypes = types
    panel.canChooseDirectories = false
    return panel.runModal() == .OK ? panel.url : nil
  }
  func run(_ args: [String], _ p: URL?, script: String = "court.py", _ then: @escaping (String) -> Void) {
    busy = true
    progress.stringValue = "正在准备…"
    veil.isHidden = false
    spin.startAnimation(nil)
    if let p = p {
      timer = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] _ in
        if let msg = p.sub("progress.json").obj?["message"] as? String {
          self?.progress.stringValue = msg
        }
      }
    }
    DispatchQueue.global(qos: .userInitiated).async {
      let proc = Process()
      let pipe = Pipe()
      proc.executableURL = project.sub(".venv/bin/python")
      proc.arguments = ["-u", project.sub("mac/" + script).path] + args
      proc.currentDirectoryURL = project
      var env = ProcessInfo.processInfo.environment
      env["COURT_PROJECT"] = project.path
      env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
      env["PYTHONDONTWRITEBYTECODE"] = "1"
      proc.environment = env
      proc.standardOutput = pipe
      proc.standardError = pipe
      var output = ""
      var ok = false
      do {
        try proc.run()
        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        proc.waitUntilExit()
        output = String(decoding: data, as: UTF8.self).trimmingCharacters(
          in: .whitespacesAndNewlines)
        ok = proc.terminationStatus == 0
      } catch { output = error.localizedDescription }
      let result = output
      let success = ok
      DispatchQueue.main.async {
        self.busy = false
        self.timer?.invalidate()
        self.spin.stopAnimation(nil)
        self.veil.isHidden = true
        if success {
          then(result)
        } else {
          if self.current.isEmpty && self.targetID.isEmpty { self.home() }
          self.notice("操作未完成", String(result.suffix(480)))
        }
      }
    }
  }
  func copyPersonalPrompt(_ id: String) {
    let prompt = "请使用 $court-highlights 继续个人集锦任务「\(id)」，按已选目标球员的参考图片，仅保留我的比赛进球。"
    NSPasteboard.general.clearContents()
    NSPasteboard.general.setString(prompt, forType: .string)
    notice("已复制 Codex 指令", "在 Codex 中打开 MyCourt 项目，粘贴指令开始识别。\n\n" + prompt)
  }
  func personalFrame(_ p: URL, _ time: Double) {
    let id = p.lastPathComponent
    run(["target-frame", id, String(time)], nil, script: "vision.py") { output in
      guard let line = output.split(separator: "\n").last,
        let payload = (try? JSONSerialization.jsonObject(with: Data(line.utf8))) as? Obj
      else { self.notice("无法读取选人画面"); return }
      self.targetID = id
      self.targetTime = time
      self.current = ""
      self.allowed = nil
      var data = payload
      data["id"] = id
      self.web.loadHTMLString(self.template("target", data), baseURL: nil)
    }
  }
  func newPersonal() {
    guard let src = choose([.movie]) else { return }
    run(["start", "--personal", "--video", src.path], nil, script: "vision.py") { output in
      guard let line = output.split(separator: "\n").first(where: { $0.hasPrefix("TASK ") }),
        let id = line.split(separator: " ").dropFirst().first,
        let p = job(String(id))
      else { self.notice("找不到新任务"); return }
      let duration = p.sub("task.json").obj?["duration"] as? Double ?? 7
      self.personalFrame(p, min(2, duration / 3))
    }
  }
  func reveal(_ url: URL) { NSWorkspace.shared.activateFileViewerSelecting([url]) }
  func save(_ p: URL, _ ids: [Int], _ mode: String) {
    guard let data = p.sub("task.json").obj, let date = data["date"] as? String,
      ["players", "mix"].contains(mode)
    else { return }
    let sel = visible(data).filter { ids.contains($0["id"] as? Int ?? -1) }
    let groups = Set(sel.map { ($0["check"] as? Bool == true) ? "?" : ($0["g"] as? String ?? "?") })
    let who =
      (groups.count == 1 ? (data["names"] as? [String: String])?[groups.first!] : nil) ?? "进球集锦"
    let panel = NSSavePanel()
    panel.allowedContentTypes = mode == "mix" ? [.mpeg4Movie] : [.zip]
    panel.nameFieldStringValue =
      "\(date)-\(who.replacingOccurrences(of:"/",with:"-"))-\(ids.count)球."
      + (mode == "mix" ? "mp4" : "zip")
    panel.directoryURL = fm.homeDirectoryForCurrentUser.sub("Movies")
    guard panel.runModal() == .OK, let dest = panel.url else { return }
    if dest.exists {
      notice("已存在同名文件", "请换个文件名，保留现有成片。")
      return
    }
    run(["export", p.lastPathComponent, json(ids), mode, dest.path], p) { _ in self.reveal(dest) }
  }
  func tag(_ p: URL, _ ids: [Int]) {
    let a = NSAlert()
    a.messageText = "处理已选的 \(ids.count) 球"
    a.informativeText = "输入穿搭名称或选择现有组。把两套穿搭的球分到同组，可按同一人导出。"
    let box = NSComboBox(frame: NSRect(x: 0, y: 0, width: 300, height: 30))
    box.placeholderString = "例如  白背心黑短裤"
    box.addItems(
      withObjectValues: Array((p.sub("task.json").obj?["names"] as? [String: String] ?? [:]).values)
        .sorted())
    a.accessoryView = box
    a.window.initialFirstResponder = box
    for label in ["保存分组", "标为待确认", "排除这些球", "取消"] { a.addButton(withTitle: label) }
    let index = a.runModal().rawValue - 1000
    if index < 0 || index > 2 { return }
    let name =
      index == 0
      ? box.stringValue.trimmingCharacters(in: .whitespacesAndNewlines) : index == 1 ? "?" : "-"
    if index == 0 && ["", "?", "-"].contains(name) {
      notice("请填写穿搭名称")
      return
    }
    run(["tag", p.lastPathComponent, json(ids), name], p) { _ in self.enter(p) }
  }
  func trash(_ p: URL, _ action: String) {
    let target = ["clean": "缓存", "temp": "视觉复核/信号"][action].map { p.sub($0) } ?? p
    let data = p.sub("task.json").obj ?? [:]
    let title = recordingTitle(data)
    let name = action == "trash" ? "整个任务" : action == "temp" ? "扫描缓存" : target.lastPathComponent
    guard target.exists, !target.link, !p.sub("视觉复核").link else { return }
    guard !publishing(p) else {
      notice("任务正在处理中", "请等复核或渲染结束后再操作。")
      return
    }
    if action == "temp" && visible(data).isEmpty { return }
    if action == "clean", let path = p.sub("task.json").obj?["src"] as? String,
      !fm.fileExists(atPath: path)
    {
      notice("原片不在原位置", "找回原片后再清理，否则无法重建片段。")
      return
    }
    let bytes = ByteCountFormatter.string(fromByteCount: Int64(target.bytes), countStyle: .file)
    let off = p.sub(disabledLog).exists
    var detail =
      action == "trash"
      ? "任务内的片段、复核画面和手动放入的文件会一起移走，原片和另存成片保留。"
      : action == "clean" ? "重建高清片段需要同一份原片。" : "已生成的片段和任务分组保留。"
    if action == "trash" || action == "clean" {
      detail += off ? "你已单独删除本场剪辑日志，本次不会重新保存。" : "独立剪辑日志会保留。"
      if action == "trash" && off { detail += "继续移除会失去任务里的剪辑点和分组。" }
      if action == "trash" && visible(data).isEmpty { detail += "本场尚无可重建的片段。" }
      if action == "trash", let path = data["src"] as? String, !fm.fileExists(atPath: path) {
        detail += "\n原片不在原位置，日志无法单独还原视频。请先确认有原片备份。"
      }
    }
    guard confirm("将「\(title)」的\(name)移到废纸篓？", bytes + "。" + detail + "可从系统废纸篓放回。", "移到废纸篓") else {
      return
    }
    run(["save-log", p.lastPathComponent], nil) { _ in
      if !off {
        guard let log = record(p.lastPathComponent, in: logs),
          let raw = try? Data(contentsOf: p.sub("task.json")),
          raw == (try? Data(contentsOf: log.sub("task.json")))
        else {
          self.notice("未移除", "剪辑日志校验失败，请重新保存日志。")
          return
        }
      }
      do {
        try fm.trashItem(at: target, resultingItemURL: nil)
        self.home()
      } catch { self.notice("未移除", error.localizedDescription) }
    }
  }
  func logAction(_ id: String, _ action: String) {
    guard let log = record(id, in: logs), let d = log.sub("task.json").obj, !library.link else {
      return
    }
    let title = recordingTitle(d) + " · " + String(id.prefix(6))
    if action == "show-log" {
      NSWorkspace.shared.open(log)
      return
    }
    if action == "restore-log" {
      guard !library.sub(id).exists, !visible(d).isEmpty else { return }
      let file = URL(fileURLWithPath: d["src"] as? String ?? "").lastPathComponent
      let check =
        log.sub("原片指纹.txt").exists ? "将检查文件大小、时长、音轨和原片抽样指纹。" : "旧记录没有原片指纹，只能检查大小、时长和音轨，请确认是同一场录像。"
      guard confirm("从日志恢复「\(title)」？", "请选择原片「\(file)」。" + check + "将按日志重建片段并恢复分组。", "选择原片"),
        let src = choose([.movie])
      else { return }
      run(["restore-log", id, src.path], library.sub(id)) { _ in self.home() }
      return
    }
    guard action == "delete-log" else { return }
    let active = job(id)
    let hint =
      active == nil ? "本场任务已移除。删除后将无法通过这份日志重建片段。" : "当前任务、视频和分组保留。本场将停止自动存档，可从任务的「管理项目」菜单重新启用。"
    guard confirm("删除「\(title)」的剪辑日志？", "仅将本场独立日志文件夹移到废纸篓。" + hint, "删除剪辑日志") else { return }
    let marker = active?.sub(disabledLog)
    var created = false
    do {
      if let marker = marker, !marker.exists {
        try Data().write(to: marker, options: .withoutOverwriting)
        created = true
      }
      try fm.trashItem(at: log, resultingItemURL: nil)
      home(true)
    } catch {
      if created, let marker = marker { try? fm.removeItem(at: marker) }
      notice("日志未删除", error.localizedDescription)
    }
  }
  func userContentController(
    _ controller: WKUserContentController, didReceive message: WKScriptMessage
  ) {
    guard message.frameInfo.isMainFrame, !busy, let m = message.body as? Obj,
      let act = m["action"] as? String
    else { return }
    let id = m["id"] as? String ?? ""
    if act == "home" {
      home()
      return
    }
    if !targetID.isEmpty {
      guard id == targetID, let p = job(id) else { return }
      if act == "seek", let time = m["time"] as? Double { personalFrame(p, time); return }
      var args = [act, id]
      if act == "target-pick" {
        guard let box = m["box"] as? [Double], box.count == 4 else { return }
        args += [String(targetTime)] + box.map { String($0) }
      } else if act != "target-undo" && act != "target-confirm" { return }
      run(args, nil, script: "vision.py") { _ in
        if act == "target-confirm" { self.home(); self.copyPersonalPrompt(id) }
        else { self.personalFrame(p, self.targetTime) }
      }
      return
    }
    if !current.isEmpty {
      guard id == current, let p = job(id), let ids = m["ids"] as? [Int] else { return }
      if act == "remember" {
        if smoke { return }
        do {
          let data = Data(json(["ids": ids]).utf8)
          try data.write(to: p.sub("勾选.json"), options: .atomic)
          if !p.sub(disabledLog).exists, let log = record(id, in: logs) {
            try data.write(to: log.sub("勾选.json"), options: .atomic)
          }
        } catch { notice("勾选未完整保存", error.localizedDescription) }
        return
      }
      guard !ids.isEmpty else { return }
      if act == "export" { save(p, ids, m["format"] as? String ?? "") }
      if act == "tag" { tag(p, ids) }
      return
    }
    if act == "personal-new" { newPersonal(); return }
    if act == "root" {
      NSWorkspace.shared.open(library)
      return
    }
    if act == "refresh" || act == "refresh-logs" {
      run(["sync-logs"], nil) { _ in self.home(act == "refresh-logs") }
      return
    }
    if act == "logs-root" {
      guard !logs.link else { return }
      do {
        try fm.createDirectory(at: logs, withIntermediateDirectories: true)
        NSWorkspace.shared.open(logs)
      } catch { notice("无法打开剪辑日志", error.localizedDescription) }
      return
    }
    if ["show-log", "delete-log", "restore-log"].contains(act) {
      logAction(id, act)
      return
    }
    guard let p = job(id) else { return }
    switch act {
    case "personal-select": personalFrame(p, 2)
    case "personal-copy": copyPersonalPrompt(id)
    case "source":
      if let path = p.sub("task.json").obj?["src"] as? String { reveal(URL(fileURLWithPath: path)) }
    case "relink":
      guard let path = p.sub("task.json").obj?["src"] as? String else { return }
      let check =
        logs.sub(id).sub("原片指纹.txt").exists ? "会校验录像信息和抽样指纹。" : "旧日志没有原片指纹，只能核对大小、时长和音轨，请确认是同一份原片。"
      guard
        confirm(
          "重新关联原片？",
          "请选择「" + URL(fileURLWithPath: path).lastPathComponent + "」。" + check + "现有片段和分组保留。",
          "选择原片"), let src = choose([.movie])
      else { return }
      run(["relink", id, src.path], nil) { _ in self.home() }
    case "folder": NSWorkspace.shared.open(p)
    case "log": reveal(p.sub("导出.jsonl"))
    case "enable-log": run([act, id], nil) { _ in self.home(true) }
    case "open":
      guard let data = p.sub("task.json").obj, !visible(data).isEmpty else { return }
      let missing = visible(data).contains { r in
        guard let key = r["id"] as? Int else { return true }
        return !p.sub("缓存/\(key).mp4").exists
      }
      if missing {
        guard !publishing(p),
          confirm("从原片恢复进球片段？", "高清缓存不完整，将用同一份原片和已保存的剪辑点恢复。", "恢复并查看")
        else { return }
        run(["build", id], p) { _ in self.enter(p) }
      } else {
        enter(p)
      }
    case "trash", "clean", "temp": trash(p, act)
    case "undo":
      guard
        let backup = p.sub("历史").files.filter({ $0.pathExtension == "json" && !$0.link }).sorted(
          by: { $0.lastPathComponent < $1.lastPathComponent }).last,
        backup.obj?["id"] as? String == id, confirm("恢复上次分组？", "不会修改原片或已保存视频。", "恢复")
      else { return }
      guard var restored = backup.obj, let live = p.sub("task.json").obj else { return }
      for field in ["src", "mtime", "size", "duration", "audio", "stage", "completed", "rebuilt"] {
        restored[field] = live[field]
      }
      do {
        try JSONSerialization.data(withJSONObject: restored, options: [.prettyPrinted]).write(
          to: p.sub("task.json"), options: .atomic)
        try fm.moveItem(at: backup, to: backup.appendingPathExtension("used"))
        run(["save-log", id], nil) { _ in self.home() }
      } catch { notice("恢复失败", error.localizedDescription) }
    default: break
    }
  }
  func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
    if CommandLine.arguments.contains("--smoke-logs") {
      webView.evaluateJavaScript(
        """
        (()=>{const games=document.querySelectorAll('section').length;
        document.getElementById('archive').click();
        return JSON.stringify({games,logs:document.querySelectorAll('.entry').length,
          deleteButtons:document.querySelectorAll('[data-action="delete-log"]').length,
          restoreButtons:document.querySelectorAll('[data-action="restore-log"]').length,
          help:document.getElementById('logcount').textContent})})()
        """
      ) { v, e in
        print("log test", v ?? "nil", e as Any)
        self.web.takeSnapshot(with: nil) { image, err in
          if let data = image?.tiffRepresentation,
            let png = NSBitmapImageRep(data: data)?.representation(using: .png, properties: [:])
          {
            try? png.write(
              to: URL(fileURLWithPath: NSTemporaryDirectory()).sub(
                "court-log-\(ProcessInfo.processInfo.processIdentifier).png"))
          }
          print("snapshot", ProcessInfo.processInfo.processIdentifier, err as Any)
          NSApp.terminate(nil)
        }
      }
      return
    }
    if !smoke { return }
    let onHome = current.isEmpty
    DispatchQueue.main.asyncAfter(deadline: .now() + 1) {
      let js =
        onHome
        ? """
        JSON.stringify([...document.querySelectorAll('section')].map(r=>[r.innerText,
          [...r.querySelectorAll('button,select')].map(b=>[b.tagName,b.getBoundingClientRect().height]),
          r.querySelector('select').value]))
        """
        : """
        JSON.stringify({title:document.title,shots:document.querySelectorAll('article').length,
          portraits:[...document.querySelectorAll('#shirts img')].filter(i=>i.naturalWidth===224&&i.naturalHeight===320).length,
          groups:document.querySelectorAll('#shirts img').length,
          formats:[...document.querySelectorAll('#format option')].map(o=>o.text),
          controls:[...document.querySelectorAll('footer button,footer select')].map(b=>[b.id,b.offsetHeight]),
          back:document.querySelector('header button').innerText,
          background:getComputedStyle(document.body).backgroundColor})
        """
      self.web.evaluateJavaScript(js) { v, e in
        print(js, v ?? "nil", e as Any)
        self.web.takeSnapshot(with: nil) { image, err in
          if let data = image?.tiffRepresentation,
            let png = NSBitmapImageRep(data: data)?.representation(using: .png, properties: [:])
          {
            let path = URL(fileURLWithPath: NSTemporaryDirectory()).sub(
              "mycourt-\(ProcessInfo.processInfo.processIdentifier)-"
                + (onHome ? "home.png" : "select.png"))
            try? png.write(to: path)
            print("snapshot", path.path)
          }
          if onHome {
            let index = CommandLine.arguments.contains("--smoke-last") ? -1 : 0
            self.web.evaluateJavaScript(
              "(()=>{const b=[...document.querySelectorAll('section .badge:not(.wait)')].at(\(index))?.closest('section').querySelector('[data-action=open]');b?.click();return !!b})()"
            ) { clicked, _ in
              if clicked as? Bool != true { NSApp.terminate(nil) }
            }
          } else {
            self.web.evaluateJavaScript("window.scrollTo(0,880)")
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) {
              self.web.evaluateJavaScript(
                "JSON.stringify([scrollY,document.querySelector('nav').getBoundingClientRect().top,getComputedStyle(document.querySelector('nav')).backgroundColor])"
              ) { v, _ in print("sticky", v ?? "nil") }
              self.web.takeSnapshot(with: nil) { image, _ in
                if let data = image?.tiffRepresentation,
                  let png = NSBitmapImageRep(data: data)?.representation(
                    using: .png, properties: [:])
                {
                  let path = URL(fileURLWithPath: NSTemporaryDirectory()).sub(
                    "mycourt-\(ProcessInfo.processInfo.processIdentifier)-sticky.png")
                  try? png.write(to: path)
                }
                self.web.evaluateJavaScript("document.getElementById('play').click()")
              }
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 3) {
              self.web.evaluateJavaScript(
                "JSON.stringify([player.currentTime,player.readyState,player.error?.message])"
              ) { v, e in
                print("playback", v ?? "nil", e as Any)
                if let url = self.allowed,
                  url.lastPathComponent
                    == ".smoke-\(ProcessInfo.processInfo.processIdentifier).html"
                {
                  try? fm.removeItem(at: url)
                }
                self.run(["list"], nil) { result in
                  print("backend", result.count)
                  NSApp.terminate(nil)
                }
              }
            }
          }
        }
      }
    }
  }
}
let app = NSApplication.shared
let controller = Controller()
app.setActivationPolicy(.regular)
app.delegate = controller
app.run()
