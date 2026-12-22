import SwiftUI
import SwiftData
import EventKit

@main
struct Perspective_MeetingsApp: App {
    #if os(iOS)
    @UIApplicationDelegateAdaptor(MeetingAppDelegate.self) private var appDelegate
    @Environment(\.scenePhase) private var phase
    #endif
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
            Group {
                #if os(iOS)
                LibraryRoot()
                #else
                ContentView()
                #endif
            }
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
        #if !os(iOS)
        .modelContainer(MeetingStore.container)
        #endif
#if os(iOS)
        .onChange(of: phase) { if phase == .background { BackgroundRefresh.schedule() } }
        .backgroundTask(.appRefresh(BackgroundRefresh.identifier)) {
            await BackgroundRefresh.run()
        }
#endif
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


#if os(iOS)
import BackgroundTasks

private struct LibraryRoot: View {
    @State private var offline = false

    var body: some View {
        ContentView(switchLibrary: { offline = true })
            .modelContainer(MeetingStore.container)
            .fullScreenCover(isPresented: $offline) {
                if let store = try? MeetingStore.localLibrary() {
                    ContentView(offline: true, switchLibrary: { offline = false })
                        .modelContainer(store)
                        .interactiveDismissDisabled()
                } else {
                    ContentUnavailableView {
                        Label("On-Device Library Unavailable", systemImage: "exclamationmark.triangle")
                    } description: {
                        Text("The library could not be opened. Its contents have not been replaced.")
                    } actions: {
                        Button("Return to Synced Library") { offline = false }
                    }
                }
            }
    }
}

/// Home Screen quick actions stand in for the Windows tray menu.
final class MeetingAppDelegate: NSObject, UIApplicationDelegate {
    func application(_ application: UIApplication, configurationForConnecting session: UISceneSession,
                     options: UIScene.ConnectionOptions) -> UISceneConfiguration {
        if let item = options.shortcutItem { QuickActions.handle(item) }
        let configuration = UISceneConfiguration(name: nil, sessionRole: session.role)
        configuration.delegateClass = MeetingSceneDelegate.self
        return configuration
    }
}

final class MeetingSceneDelegate: NSObject, UIWindowSceneDelegate {
    func windowScene(_ windowScene: UIWindowScene, performActionFor shortcutItem: UIApplicationShortcutItem,
                     completionHandler: @escaping (Bool) -> Void) {
        completionHandler(QuickActions.handle(shortcutItem))
    }
}

@MainActor enum QuickActions {
    @discardableResult static func handle(_ item: UIApplicationShortcutItem) -> Bool {
        guard let screen = MeetingScreen(rawValue: item.type) else { return false }
        MeetingNavigation.shared.requestedScreen = screen
        return true
    }

    /// Event titles stay out of the Home Screen, like notification text.
    static func update(next: Schedule?) {
        var items = [UIApplicationShortcutItem]()
        if let next {
            items.append(UIApplicationShortcutItem(
                type: MeetingScreen.joinNext.rawValue, localizedTitle: "Join Next Meeting",
                localizedSubtitle: "Starts " + next.start.formatted(date: .abbreviated, time: .shortened),
                icon: UIApplicationShortcutIcon(systemImageName: "video"), userInfo: nil))
        }
        items.append(UIApplicationShortcutItem(
            type: MeetingScreen.due.rawValue, localizedTitle: "Due Reminders", localizedSubtitle: nil,
            icon: UIApplicationShortcutIcon(systemImageName: "bell"), userInfo: nil))
        items.append(UIApplicationShortcutItem(
            type: MeetingScreen.calendar.rawValue, localizedTitle: "Calendar", localizedSubtitle: nil,
            icon: UIApplicationShortcutIcon(systemImageName: "calendar"), userInfo: nil))
        items.append(UIApplicationShortcutItem(
            type: MeetingScreen.newMeeting.rawValue, localizedTitle: "New Meeting", localizedSubtitle: nil,
            icon: UIApplicationShortcutIcon(systemImageName: "plus"), userInfo: nil))
        UIApplication.shared.shortcutItems = items
        NextMeetingSnapshot.publish(next.map { NextMeetingSnapshot(title: $0.title, start: $0.start, end: $0.end) })
    }
}

/// Background refresh stands in for starting at Windows sign-in: reminders stay current without opening the app.
enum BackgroundRefresh {
    static let identifier = "online.techopolis.Perspective-Meetings.refresh"
    static var enabled: Bool { UserDefaults.standard.bool(forKey: "backgroundRefresh") }

    @MainActor static func schedule() {
        guard enabled else {
            BGTaskScheduler.shared.cancel(taskRequestWithIdentifier: identifier)
            return
        }
        let request = BGAppRefreshTaskRequest(identifier: identifier)
        request.earliestBeginDate = Date(timeIntervalSinceNow: 15 * 60)
        do { try BGTaskScheduler.shared.submit(request) } catch { MacLog.record(.reminders, success: false) }
    }

    @MainActor static func run() async {
        guard enabled else { return }
        schedule()
        CalendarStore.shared.refresh()
        await Reminders.shared.refreshNow()
        MacLog.record(.reminders)
    }
}
#endif
