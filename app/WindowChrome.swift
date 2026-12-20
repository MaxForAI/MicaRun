import AppKit
import SwiftUI
import WebKit

// Use the same synchronous layout for the toolbar and keyboard shortcut.
// The default animation can remain pending when the window is occluded.
final class WorkspaceSplitViewController: NSSplitViewController {
    override func toggleSidebar(_ sender: Any?) {
        guard let bar=splitViewItems.first,bar.canCollapse else { return }
        bar.isCollapsed.toggle()
    }
}

/// Let AppKit position the traffic lights, split view, title and toolbar. The
/// web editor never has to give up its view when the sidebar or title changes.
@MainActor
final class WindowChrome: NSObject, NSToolbarDelegate {
    private typealias ID = NSToolbarItem.Identifier
    let sidebar = SidebarState()
    let split = WorkspaceSplitViewController()
    let toolbar = NSToolbar(identifier: "MicaRun.Main")
    private weak var window: NSWindow?
    var deliver: (Message) -> Void = { _ in }
    private var route = "chat"
    private var canManage = false
    private var memoryAction = "pause"
    private var memoryTitle = L("内存管理")
    private var playback = ""
    private var readingTitle = ""
    private let scene = ID("scenes"), create = ID("new"), memory = ID("memory"), stop = ID("stop")
    private var standard: [ID] { [.toggleSidebar, .sidebarTrackingSeparator, .flexibleSpace] }
    private var actions: [ID] {
        (playback.isEmpty ? [] : [stop]) + (route == "chat" ? [scene, create] : []) + [memory]
    }

    func attach(window: NSWindow, editor: WKWebView) {
        self.window = window
        window.title = L("本地对话")
        window.toolbarStyle = .unified
        window.titlebarSeparatorStyle = .automatic
        window.isReleasedWhenClosed = false
        let frame = NSRect(origin:.zero,size:window.contentLayoutRect.size)
        // Keep the web page entirely inside the content area, including
        // when the titlebar height changes in full-screen or compact modes.
        let content = NSViewController()
        content.view = NSView(frame:frame)
        editor.translatesAutoresizingMaskIntoConstraints = false
        content.view.addSubview(editor)
        NSLayoutConstraint.activate([
            editor.leadingAnchor.constraint(equalTo:content.view.leadingAnchor),
            editor.trailingAnchor.constraint(equalTo:content.view.trailingAnchor),
            editor.topAnchor.constraint(equalTo:content.view.safeAreaLayoutGuide.topAnchor),
            editor.bottomAnchor.constraint(equalTo:content.view.bottomAnchor)
        ])
        let host = NSHostingController(rootView: Sidebar(state:sidebar))
        host.sizingOptions = []
        let bar = NSSplitViewItem(sidebarWithViewController:host)
        bar.minimumThickness = 196
        bar.maximumThickness = 286
        bar.preferredThicknessFraction = 0.195
        bar.canCollapse = true
        bar.collapseBehavior = .preferResizingSiblingsWithFixedSplitView
        let main = NSSplitViewItem(viewController:content)
        main.minimumThickness = 628
        split.splitView.isVertical = true
        split.splitView.dividerStyle = .thin
        split.splitView.frame = frame
        split.addSplitViewItem(bar)
        split.addSplitViewItem(main)
        window.contentViewController = split
        toolbar.delegate = self
        toolbar.displayMode = .iconOnly
        toolbar.allowsUserCustomization = false
        window.toolbar = toolbar
        window.setContentSize(frame.size)
        window.contentMinSize = NSSize(width:900,height:600)
        window.center()
        window.contentView?.layoutSubtreeIfNeeded()
        split.splitView.setPosition(min(frame.width * 0.195,226),ofDividerAt:0)
        #if !UI_CHECKS
        _ = window.setFrameAutosaveName("MicaRun.Main")
        split.splitView.autosaveName = "MicaRun.Panes"
        #endif
        sidebar.choose = { [weak self] key in self?.deliver(["event":"navigate","key":key]) }
    }

    func update(_ message: Message) {
        if let threads=message["threads"] as? [[String:String]] {
            let rows=threads.compactMap { r -> SidebarState.Thread? in
                guard let id=r["id"], let title=r["title"] else { return nil }
                return .init(id:id,title:title)
            }
            if rows != sidebar.threads { sidebar.threads = rows }
            return
        }
        guard let page = message["page"] as? String,
              let title = message["title"] as? String else { return }
        let oldActions=actions
        route = page
        if window?.title != title { window?.title = title }
        let meter = SidebarState.Meter(
            chip:message["chip"] as? String ?? "Apple Silicon",
            total:message["total"] as? String ?? "",
            status:message["status"] as? String ?? "",
            used:message["used"] as? String ?? "",
            fill:min(1,max(0,message["fill"] as? Double ?? 0)),
            count:message["count"] as? Int ?? 0,
            live:message["live"] as? Bool ?? false)
        if sidebar.meter != meter { sidebar.meter = meter }
        let selected = message["selected"] as? String ?? page
        if sidebar.selection != selected { sidebar.selection = selected }
        let badge=message["badge"] as? String ?? ""
        if sidebar.badge != badge { sidebar.badge = badge }
        let locked=message["locked"] as? Bool ?? false
        if sidebar.locked != locked { sidebar.locked = locked }
        canManage = message["manage"] as? Bool ?? false
        memoryTitle = message["memoryTitle"] as? String ?? L("内存管理")
        memoryAction = message["memoryAction"] as? String ?? "pause"
        playback = message["playback"] as? String ?? ""
        readingTitle = message["readingTitle"] as? String ?? ""
        if actions != oldActions {
            for (index, item) in toolbar.items.enumerated().reversed()
                where oldActions.contains(item.itemIdentifier) && !actions.contains(item.itemIdentifier) {
                toolbar.removeItem(at:index)
            }
            for (i,id) in actions.enumerated() where !toolbar.items.contains(where: { $0.itemIdentifier == id }) {
                toolbar.insertItem(withItemIdentifier:id,at:min(standard.count+i,toolbar.items.count))
            }
        }
        for item in toolbar.items where actions.contains(item.itemIdentifier) { configure(item) }
    }

    func toolbarAllowedItemIdentifiers(_ toolbar:NSToolbar) -> [NSToolbarItem.Identifier] {
        standard + [stop,scene,create,memory]
    }
    func toolbarDefaultItemIdentifiers(_ toolbar:NSToolbar) -> [NSToolbarItem.Identifier] { standard + actions }
    func toolbar(_ toolbar:NSToolbar, itemForItemIdentifier id:NSToolbarItem.Identifier,
                 willBeInsertedIntoToolbar flag:Bool) -> NSToolbarItem? {
        guard actions.contains(id) else { return nil }
        let item=NSToolbarItem(itemIdentifier:id)
        item.target=self
        item.action = #selector(invoke(_:))
        item.autovalidates=false
        item.isBordered=true
        configure(item)
        return item
    }
    private func configure(_ item:NSToolbarItem) {
        let id=item.itemIdentifier
        let description: (String,String)
        switch id {
        case scene: description=(L("场景"),"square.grid.2x2")
        case create: description=(L("新对话"),"square.and.pencil")
        case stop: description=(readingTitle,"stop.circle")
        default: description=(memoryTitle,memoryAction == "resume" ? "play.circle" : "memorychip")
        }
        let (name,symbol)=description
        if item.label != name {
            item.label=name
            item.paletteLabel=name
            item.title=name
            item.image=NSImage(systemSymbolName:symbol,accessibilityDescription:name)
            item.toolTip = id == create ? L("新对话 (⌘N)") : id == scene ? L("按场景配置模型") : name
            if #available(macOS 26,*) { item.style = id == memory && memoryAction == "resume" ? .prominent : .plain }
        }
        item.isEnabled = !sidebar.locked && (id != memory || canManage)
    }

    @objc func invoke(_ item:NSToolbarItem) {
        guard item.isEnabled && !sidebar.locked else { return }
        let id=item.itemIdentifier
        let action = id == memory ? memoryAction : id == stop ? playback : id.rawValue
        deliver(["event":"command","action":action])
    }
}
