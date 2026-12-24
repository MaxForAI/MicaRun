import SwiftUI

/// This list belongs to the running window. Conversation titles are never
/// put in scene storage, system recents, toolbar identifiers or user defaults.
@MainActor
final class SidebarState: ObservableObject {
    struct Page: Identifiable {
        let id: String
        let title: String
        let symbol: String
        init(_ id: String, _ title: String, _ symbol: String) {
            self.id = id; self.title = title; self.symbol = symbol
        }
    }
    static let pages = [
        Page("chat", "本地对话", "bubble.left"),
        Page("asr", "语音转写", "waveform.badge.mic"),
        Page("tts", "语音合成", "speaker.wave.2"),
        Page("video", "视频分析", "film"),
        Page("generate", "视频生成", "movieclapper"),
        Page("models", "模型库", "shippingbox"),
        Page("queue", "运行状态", "gauge.with.dots.needle.50percent"),
        Page("api", "本地 API", "chevron.left.forwardslash.chevron.right"),
        Page("notes", "会议与文档", "doc.text.magnifyingglass")
    ]
    struct Thread: Equatable, Identifiable {
        let id: String
        let title: String
    }
    struct Meter: Equatable {
        var chip = "Apple Silicon"
        var total = ""
        var status = L("连接中")
        var used = ""
        var fill = 0.0
        var count = 0
        var live = false
    }
    // SwiftUI can reuse static ForEach rows when only a global dictionary changes.
    // Rebuild just this List on an explicit language change, keeping its selection.
    @Published var interfaceLanguage = AppLanguage.active
    @Published var selection = "chat"
    @Published var threads = [Thread]()
    @Published var badge = ""
    @Published var meter = Meter()
    @Published var locked = false
    @Published var overMeter = false
    @Published var overSettings = false
    var choose: (String) -> Void = { _ in }
    func select(_ id: String) {
        guard !locked else { return }
        choose(id)
    }
}

struct Sidebar: View {
    @ObservedObject var state: SidebarState
    @Environment(\.controlActiveState) private var activity
    @Environment(\.accessibilityDifferentiateWithoutColor) private var differentiate

    private var meterButton: some View {
        let meter = state.meter
        return Button(action: { state.select("queue") }) {
            VStack(spacing: 7) {
                HStack(spacing: 5) {
                    Image(systemName: "cpu")
                    Text(meter.chip).lineLimit(1)
                    Spacer(minLength: 0)
                    Text(meter.total).foregroundStyle(.secondary)
                }
                .font(.system(size: 12, weight: .medium))
                ProgressView(value: meter.fill).controlSize(.small).accessibilityHidden(true)
                HStack(spacing: 5) {
                    if !differentiate {
                        Circle().fill(meter.live ? Color.green : Color.secondary).frame(width: 6, height: 6)
                    }
                    Text(meter.status)
                    Spacer(minLength: 0)
                    Text(meter.used).monospacedDigit()
                }
                .font(.system(size: 12)).foregroundStyle(.secondary)
            }
            .padding(.horizontal, 9).padding(.vertical, 8)
            .background(Color.primary.opacity(state.overMeter ? 0.06 : 0), in: RoundedRectangle(cornerRadius: 6, style: .continuous))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain).onHover { state.overMeter = $0 }
        .help(L("查看运行状态与模型内存占用"))
        .accessibilityLabel([L("运行状态"), meter.chip, meter.total, meter.status, meter.used].joined(separator: " · "))
    }

    var body: some View {
        VStack(spacing: 0) {
            List(selection: Binding<String?>(get: { state.selection }, set: { id in
                if let id, id != state.selection { state.select(id) }
            })) {
                Section(L("工作区")) {
                    ForEach(SidebarState.pages.filter { !["models","queue","api"].contains($0.id) }) { page in
                        Label(L(page.title), systemImage: page.symbol)
                            .tag(page.id)
                    }
                }
                Section(L("管理")) {
                    ForEach(SidebarState.pages.filter { ["models","queue","api"].contains($0.id) }) { page in
                        Label(L(page.title), systemImage: page.symbol)
                            .badge(page.id == "queue" ? state.meter.count : 0)
                            .tag(page.id)
                    }
                }
                if !state.threads.isEmpty {
                    Section(L("本次会话")) {
                        ForEach(state.threads) { chat in
                            Label(chat.title, systemImage: "text.bubble")
                                .lineLimit(1).truncationMode(.tail)
                                .help(chat.title).tag(chat.id)
                        }
                    }
                }
            }
            .id(state.interfaceLanguage)
            .listStyle(.sidebar)
            .environment(\.defaultMinListRowHeight, 30)
            .accessibilityLabel(L("侧栏"))
            VStack(spacing: 6) {
                Divider().padding(.horizontal, 8)
                meterButton
                Button(action: { state.select("settings") }) {
                    HStack(spacing: 8) {
                        Image(systemName: "gearshape").imageScale(.large)
                        Text(L("设置")).fixedSize(horizontal: true, vertical: false)
                        Spacer(minLength: 0)
                        if !state.badge.isEmpty {
                            ViewThatFits(in: .horizontal) {
                                Text(state.badge).monospacedDigit().fixedSize()
                                    .padding(.horizontal, 7).padding(.vertical, 2)
                                    .background(.quaternary, in: Capsule())
                                Image(systemName: "arrow.down.circle").accessibilityLabel(state.badge)
                            }
                            .font(.system(size: 12)).help(state.badge)
                        }
                    }
                    .padding(.horizontal, 10).frame(minHeight: 32)
                    .background(Color.primary.opacity(state.selection == "settings" ? 0.12 : state.overSettings ? 0.06 : 0),
                                in: RoundedRectangle(cornerRadius: 6, style: .continuous))
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain).onHover { state.overSettings = $0 }.help(L("设置 (⌘,)"))
                .accessibilityAddTraits(state.selection == "settings" ? .isSelected : [])
            }
            .padding(.horizontal, 10).padding(.bottom, 10)
            .opacity(activity == .inactive ? 0.78 : 1)
        }
        .disabled(state.locked)
    }
}
