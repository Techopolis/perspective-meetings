import SwiftUI
import SwiftData
import EventKit

@main
struct Perspective_MeetingsApp: App {
    init() {
        #if PORTABLE_MEETINGS
        _ = NSApplication.shared
        _ = MeetingFiles.directory
        #endif
        Reminders.shared.install()
        MacLog.record(.launch)
    }
#if os(macOS)
    @AppStorage("showMenuBar") private var showMenuBar = true
#endif
    var body: some Scene {
        WindowGroup(id: "meetings") {
            ContentView()
                .onAppear { Reminders.shared.update() }
                .onReceive(NotificationCenter.default.publisher(for: .EKEventStoreChanged)) { _ in
                    Reminders.shared.update()
                }
                #if os(macOS)
                .onReceive(NSWorkspace.shared.notificationCenter.publisher(for: NSWorkspace.didWakeNotification)) { _ in
                    Reminders.shared.update()
                }
                #endif
        }
        .modelContainer(MeetingStore.container)
#if os(macOS)
        .defaultSize(width: 880, height: 560)
        .commands {
            SidebarCommands()
            MeetingsMenu()
        }
#endif
#if os(macOS)
        Settings {
            Preferences().modelContainer(MeetingStore.container)
        }
        MenuBarExtra("Perspective Meetings", systemImage: "video.fill", isInserted: $showMenuBar) {
            QuickMeetings().modelContainer(MeetingStore.container)
        }
        .menuBarExtraStyle(.window)
#endif
    }
}

#if os(macOS)
struct LibraryWindowAnchor: NSViewRepresentable {
    static let windows = NSHashTable<NSWindow>.weakObjects()
    final class Anchor: NSView {
        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            if let window { LibraryWindowAnchor.windows.add(window) }
        }
        override func viewWillMove(toWindow newWindow: NSWindow?) {
            if let window { LibraryWindowAnchor.windows.remove(window) }
            super.viewWillMove(toWindow: newWindow)
        }
    }
    func makeNSView(context: Context) -> Anchor { Anchor() }
    func updateNSView(_ view: Anchor, context: Context) {}
}

private struct QuickMeetings: View {
    @Environment(\.openWindow) private var openWindow
    @Query private var folders: [Folder]
    @Query(sort: \Item.name) private var items: [Item]
    @State private var failure: String?
    @State private var query = ""
    var body: some View {
        VStack(alignment: .leading) {
            Text("Perspective Meetings").font(.headline).accessibilityAddTraits(.isHeader)
            TextField("Search meetings", text: $query)
            let matches = SavedMeetingChoice.list(items, tree: FolderTree(folders.filter { !$0.isSystemFolder }),
                query: query, favorite: { PersonalDetails.shared.record($0).favorite }, failure: { failure = $0 })
            if matches.isEmpty { Text(query.isEmpty ? "No saved meetings." : "No matches.") }
            List(matches) { choice in
                let details = LibraryAction(.details) {
                    guard !choice.item.inTrash, let id = choice.item.meetingID else { return }
                    MeetingNavigation.shared.requestedID = id
                    openMain()
                }
                let actions = [choice.join, details].compactMap { $0 }
                VStack(alignment: .leading) {
                    Text(choice.label)
                        .accessibilityValue(choice.favorite ? "Favorite" : "")
                        .accessibilityActions { LibraryButtons(actions: actions) }
                    HStack {
                        if let join = choice.join {
                            Button("Join", action: join.run).accessibilityLabel("Join \(choice.label)")
                        }
                        Button("Details", action: details.run).accessibilityLabel("Details for \(choice.label)")
                    }.buttonStyle(.borderless)
                }
                .contextMenu { LibraryButtons(actions: actions) }
            }
            HStack {
                Button("Open Meetings") { openMain() }
                SettingsLink { Text("Settings…") }
                Button("Quit") { NSApp.terminate(nil) }
            }
        }
        .padding().frame(width: 345, height: 375)
        .alert("Meeting", isPresented: Binding(get: { failure != nil }, set: { _ in failure = nil })) {
            Button("OK") {}
        } message: { Text(failure ?? "") }
    }

    private func openMain() {
        NSApp.activate()
        if let window = LibraryWindowAnchor.windows.allObjects.sorted(by: { !$0.isVisible && $1.isVisible }).first {
            if window.isMiniaturized { window.deminiaturize(nil) }
            window.makeKeyAndOrderFront(nil)
        } else { openWindow(id: "meetings") }
    }
}
#endif

@MainActor enum MacLog {
    enum Operation: String { case launch, backup, recovery, updates, contacts, reminders, calendar, diagnostics }
    static var directory: URL { MeetingFiles.directory.appending(path: "Diagnostics") }
    static func record(_ operation: Operation, success: Bool = true) {
        let manager = FileManager.default
        let file = directory.appending(path: "Meetings.log")
        let previous = directory.appending(path: "Previous.log")
        do {
            try manager.createDirectory(at: directory, withIntermediateDirectories: true)
            if (try? file.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0 >= 128 * 1024 {
                if manager.fileExists(atPath: previous.path) { try manager.removeItem(at: previous) }
                try manager.moveItem(at: file, to: previous)
            }
            let data = Data("\(Date().ISO8601Format()) \(operation.rawValue) \(success ? "ok" : "failed")\n".utf8)
            if manager.fileExists(atPath: file.path) {
                let handle = try FileHandle(forWritingTo: file)
                defer { try? handle.close() }
                try handle.seekToEnd()
                try handle.write(contentsOf: data)
            } else { try data.write(to: file, options: .atomic) }
        } catch { return }
    }
}

struct UpdateReview: View {
    @Environment(\.dismiss) private var dismiss
    @State private var status = "Checking the App Store…"
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("Check for Updates").font(.headline).accessibilityAddTraits(.isHeader)
            Text(status)
            Text("For beta builds, check TestFlight separately.")
            Link("Open App Store Listing", destination: URL(string: "https://apps.apple.com/app/id6482987795")!)
            Button("Close") { dismiss() }.keyboardShortcut(.cancelAction)
        }.padding()
        #if os(macOS)
        .frame(width: 420)
        #endif
        .task {
            #if PORTABLE_MEETINGS
            status = "This local portable build is updated by rebuilding it from source."
            #else
            struct Listing: Decodable {
                struct App: Decodable { let version: String; let bundleId: String }
                let results: [App]
            }
            do {
                #if os(macOS)
                let url = URL(string: "https://itunes.apple.com/lookup?id=6482987795&entity=macSoftware")!
                #else
                let url = URL(string: "https://itunes.apple.com/lookup?id=6482987795")!
                #endif
                let (data, response) = try await URLSession.shared.data(from: url)
                guard (response as? HTTPURLResponse)?.statusCode == 200,
                      let app = try JSONDecoder().decode(Listing.self, from: data).results.first(where: {
                          $0.bundleId == Bundle.main.bundleIdentifier
                      }), let current = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String
                else { throw URLError(.badServerResponse) }
                status = current.compare(app.version, options: .numeric) == .orderedAscending
                    ? "Version \(app.version) is available. Installed version: \(current)."
                    : "No newer public version found. Installed version: \(current)."
                MacLog.record(.updates)
            } catch {
                status = "Couldn’t verify a public version. Check your connection or open the store."
                MacLog.record(.updates, success: false)
            }
            #endif
        }
    }
}

