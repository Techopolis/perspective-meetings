import AppIntents
#if os(macOS)
import AppKit
#endif
import CoreSpotlight
import SwiftData
import OSLog
import Observation

// Only these fields cross the boundary into Shortcuts and Spotlight.
struct MeetingEntity: AppEntity {
    static let typeDisplayRepresentation: TypeDisplayRepresentation = "Saved Meeting"
    static let defaultQuery = MeetingQuery()

    let id: UUID
    let name: String
    let folder: String

    var displayRepresentation: DisplayRepresentation {
        DisplayRepresentation(title: "\(name)", subtitle: "\(folder)")
    }

    static func matches(_ input: String, in all: [Self]) -> [Self] {
        let key = input.searchKey
        guard !key.isEmpty else { return all }
        let exact = all.filter { $0.name.searchKey == key }
        return exact.isEmpty ? all.filter {
            $0.name.searchKey.contains(key) || "\($0.folder) / \($0.name)".searchKey.contains(key)
        } : exact
    }
}

@MainActor
enum MeetingStore {
    static let container: ModelContainer = {
        do {
#if MEETING_TESTS
            return try ModelContainer(for: Item.self, Folder.self, configurations: TestSystem.configuration)
#elseif PORTABLE_MEETINGS && os(macOS)
            let config = ModelConfiguration(url: MeetingFiles.directory.appending(path: "Meetings.store"), cloudKitDatabase: .none)
            return try ModelContainer(for: Item.self, Folder.self, configurations: config)
#elseif LOCAL_MEETINGS
            let config = ModelConfiguration(groupContainer: .none, cloudKitDatabase: .none)
            return try ModelContainer(for: Item.self, Folder.self, configurations: config)
#else
            // A 1.2 install may already have a shared widget store. Keep standalone
            // stores from early releases in place when no shared store exists.
            var group: ModelConfiguration.GroupContainer = .none
#if !os(macOS)
            let identifier = "group.online.techopolis.PerspectiveMeetings"
            if let url = FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: identifier),
               FileManager.default.fileExists(atPath: url.appending(path: "Library/Application Support/default.store").path) {
                group = .identifier(identifier)
            }
#endif
            let config = ModelConfiguration(groupContainer: group, cloudKitDatabase: .private("iCloud.Meetings"))
            return try ModelContainer(for: Item.self, Folder.self, configurations: config)
#endif
        } catch {
            fatalError("Could not open the meetings store: \(error)")
        }
    }()

    static func entities() throws -> [MeetingEntity] {
        try entities(in: container.mainContext)
    }

    static func entities(in context: ModelContext) throws -> [MeetingEntity] {
        let records = try context.fetch(FetchDescriptor<Folder>())
        for folder in records where folder.folderID == nil { folder.folderID = UUID() }
        let folders = FolderTree(records)
        let items = try context.fetch(FetchDescriptor<Item>(sortBy: [SortDescriptor(\.name)]))
        // The original Item-only store has neither an ID nor a folder.
        let legacy = items.filter { $0.meetingID == nil }
        for item in legacy { item.meetingID = UUID() }
        for item in items where !item.inTrash {
            if let folder = item.folder {
                if item.folderID != folder.folderID { item.folderID = folder.folderID }
            } else if let id = item.folderID, let folder = folders.ancestors(id).first {
                item.folder = folder
            }
        }
        if context.hasChanges {
            do { try context.save() } catch {
                context.rollback()
                throw error
            }
        }
        return items.compactMap { item in
            guard !item.inTrash, let id = item.meetingID else { return nil }
            return MeetingEntity(id: id, name: item.title, folder: folders.path(item.folderID))
        }
    }

    static func item(for id: UUID, in context: ModelContext) throws -> Item {
        let matches = try context.fetch(FetchDescriptor<Item>(predicate: #Predicate { $0.meetingID == id }))
        guard matches.count == 1, let item = matches.first, !item.inTrash else { throw MeetingError.missing }
        return item
    }
}

struct MeetingQuery: EntityStringQuery {
    func entities(for identifiers: [UUID]) async throws -> [MeetingEntity] {
        let all = try await MeetingStore.entities()
        return identifiers.compactMap { id in all.first { $0.id == id } }
    }

    func entities(matching string: String) async throws -> [MeetingEntity] {
        try await MeetingEntity.matches(string, in: MeetingStore.entities())
    }

    func suggestedEntities() async throws -> [MeetingEntity] {
        try await MeetingStore.entities()
    }
}

// Keep a cold-launch request until an active window can consume it.
@MainActor @Observable
final class MeetingNavigation {
    static let shared = MeetingNavigation()
    var requestedID: UUID?
    /// A screen requested from a shortcut, quick action or the system, opened by the next active window.
    var requestedScreen: MeetingScreen?
}

/// Screens other parts of the system can open, the way the Windows tray menu does.
enum MeetingScreen: String, AppEnum {
    case due, calendar, newMeeting, joinNext
    static let typeDisplayRepresentation: TypeDisplayRepresentation = "Screen"
    static let caseDisplayRepresentations: [MeetingScreen: DisplayRepresentation] = [
        .due: "Due Reminders", .calendar: "Calendar", .newMeeting: "New Meeting", .joinNext: "Join Next Meeting",
    ]
}

struct OpenMeetingScreenIntent: AppIntent {
    static let title: LocalizedStringResource = "Open Perspective Meetings Screen"
    static let description = IntentDescription("Open due reminders, the calendar or a new meeting, or join the next linked event.")
    static let openAppWhenRun = true

    @Parameter(title: "Screen", default: .due)
    var screen: MeetingScreen

    init() {}
    init(_ screen: MeetingScreen) { self.screen = screen }

    static var parameterSummary: some ParameterSummary { Summary("Open \(\.$screen)") }

    @MainActor
    func perform() async throws -> some IntentResult {
        MeetingNavigation.shared.requestedScreen = screen
        return .result()
    }
}

struct OpenMeetingIntent: OpenIntent {
    static let title: LocalizedStringResource = "Show Saved Meeting"
    static let openAppWhenRun = true

    @Parameter(title: "Meeting")
    var target: MeetingEntity

    @MainActor
    func perform() async throws -> some IntentResult {
        _ = try MeetingStore.item(for: target.id, in: MeetingStore.container.mainContext)
        MeetingNavigation.shared.requestedID = target.id
        return .result()
    }
}

struct JoinMeetingIntent: AppIntent {
    static let title: LocalizedStringResource = "Join Meeting"
    static let description = IntentDescription("Open the current link for a saved meeting.")
    static let openAppWhenRun = true
    static let authenticationPolicy: IntentAuthenticationPolicy = .requiresAuthentication

    @Parameter(title: "Meeting", requestValueDialog: "Which saved meeting?")
    var meeting: MeetingEntity

    static var parameterSummary: some ParameterSummary {
        Summary("Join \(\.$meeting)")
    }

    @MainActor
    func perform() async throws -> some IntentResult {
        let all = try MeetingStore.entities()
        guard let current = all.first(where: { $0.id == meeting.id }) else { throw MeetingError.missing }
        let choices = all.filter { $0.name.searchKey == current.name.searchKey }
        var selected = current
        if choices.count > 1 {
            guard Set(choices.map { $0.folder.searchKey }).count == choices.count else {
                throw MeetingError.ambiguous
            }
#if MEETING_TESTS
            selected = try TestSystem.choose(choices)
#else
            selected = try await $meeting.requestDisambiguation(
                among: choices, dialog: "Which folder is the meeting in?")
#endif
        }
        let item = try MeetingStore.item(for: selected.id, in: MeetingStore.container.mainContext)
        try await item.join()
        return .result()
    }
}

struct MeetingShortcuts: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(intent: JoinMeetingIntent(), phrases: [
            "Join \(\.$meeting) in \(.applicationName)",
            "Join a meeting in \(.applicationName)"
        ], shortTitle: "Join Meeting", systemImageName: "video")
        AppShortcut(intent: OpenMeetingScreenIntent(.due), phrases: [
            "Show due reminders in \(.applicationName)",
            "Open \(\.$screen) in \(.applicationName)"
        ], shortTitle: "Due Reminders", systemImageName: "bell")
        AppShortcut(intent: OpenMeetingScreenIntent(.joinNext), phrases: [
            "Join my next meeting in \(.applicationName)"
        ], shortTitle: "Join Next Meeting", systemImageName: "video.badge.checkmark")
        AppShortcut(intent: OpenMeetingScreenIntent(.calendar), phrases: [
            "Open my calendar in \(.applicationName)"
        ], shortTitle: "Calendar", systemImageName: "calendar")
        AppShortcut(intent: OpenMeetingScreenIntent(.newMeeting), phrases: [
            "Add a meeting in \(.applicationName)"
        ], shortTitle: "New Meeting", systemImageName: "plus")
    }
}

@available(iOS 18, macOS 15, visionOS 2, *)
extension MeetingEntity: IndexedEntity {
    var attributeSet: CSSearchableItemAttributeSet {
        let attributes = CSSearchableItemAttributeSet(contentType: .content)
        attributes.title = name
        attributes.contentDescription = folder
        return attributes
    }
}

@available(iOS 27, macOS 27, visionOS 27, *)
extension MeetingQuery: IndexedEntityQuery {
    func reindexEntities(for identifiers: [UUID], indexDescription: CSSearchableIndexDescription) async throws {
        try await MeetingIndex.refresh(identifiers)
    }

    func reindexAllEntities(indexDescription: CSSearchableIndexDescription) async throws {
        try await MeetingIndex.refresh()
    }
}

@MainActor
enum MeetingIndex {
    private static var pending: Task<Void, Error>?

    static func update() {
        #if !PORTABLE_MEETINGS
        MeetingShortcuts.updateAppShortcutParameters()
        Task {
            do { try await refresh() }
            catch { Logger().error("Meeting search refresh failed: \(error, privacy: .private)") }
        }
        #endif
    }

    // Serialize writes across windows and reindex requests. Refetch after waiting
    // so a delayed edit can never restore a subsequently deleted meeting.
    static func refresh(_ requested: [UUID]? = nil) async throws {
        guard #available(iOS 18, macOS 15, visionOS 2, *) else { return }
        let previous = pending
        let work = Task {
            _ = await previous?.result
            let index = CSSearchableIndex.default()
            let all = try MeetingStore.entities()
            let ids = Set(all.map(\.id))
            let defaults = UserDefaults.standard
            let key = "indexedMeetingIDs"
            let known = Set((defaults.stringArray(forKey: key) ?? []).compactMap(UUID.init(uuidString:)))
            let removed = known.union(requested ?? []).subtracting(ids)
            if !removed.isEmpty {
                try await index.deleteAppEntities(identifiedBy: Array(removed), ofType: MeetingEntity.self)
            }
            // Remember IDs before writing so even a partial write can be cleaned up.
            defaults.set(ids.map(\.uuidString), forKey: key)
            let entries = all.filter { requested?.contains($0.id) ?? true }
            if !entries.isEmpty { try await index.indexAppEntities(entries) }
        }
        pending = work
        try await work.value
    }
}

// Early releases stored meetings outside the widget's shared container.
struct OlderMeeting: Identifiable {
    let id = UUID()
    let name: String?
    let link: String?
    let timestamp: Date?
    let meetingID: UUID?

    @MainActor static var source: URL? {
#if os(macOS) || MEETING_TESTS
        nil
#else
        let local = ModelConfiguration(groupContainer: .none, cloudKitDatabase: .none).url
        guard let active = MeetingStore.container.configurations.first?.url,
              active.resolvingSymlinksInPath() != local.resolvingSymlinksInPath(),
              FileManager.default.fileExists(atPath: local.path) else { return nil }
        return local
#endif
    }

    @MainActor static func read(from source: URL) throws -> [OlderMeeting] {
        // Let SwiftData upgrade only a scratch copy, including uncheckpointed writes.
        let files = FileManager.default
        let directory = files.temporaryDirectory.appending(path: UUID().uuidString)
        try files.createDirectory(at: directory, withIntermediateDirectories: true)
        defer { try? files.removeItem(at: directory) }
        let copy = directory.appending(path: "default.store")
        try files.copyItem(at: source, to: copy)
        let wal = URL(fileURLWithPath: source.path + "-wal")
        if files.fileExists(atPath: wal.path) {
            try files.copyItem(at: wal, to: URL(fileURLWithPath: copy.path + "-wal"))
        }
        let config = ModelConfiguration(url: copy, cloudKitDatabase: .none)
        let store = try ModelContainer(for: Item.self, Folder.self, configurations: config)
        return try store.mainContext.fetch(FetchDescriptor<Item>()).compactMap { item in
            guard !item.inTrash, !(item.name?.trimmed ?? "").isEmpty || !(item.link?.trimmed ?? "").isEmpty else { return nil }
            return OlderMeeting(name: item.name, link: item.link, timestamp: item.timestamp, meetingID: item.meetingID)
        }
    }

    func matches(_ item: Item) -> Bool {
        if let meetingID, meetingID == item.meetingID { return true }
        if let link, !link.trimmed.isEmpty { return link.trimmed == item.link?.trimmed }
        return item.link?.trimmed.isEmpty != false && item.name?.searchKey == name?.searchKey
    }

    @MainActor func restore(in context: ModelContext) throws {
        let existing = try context.fetch(FetchDescriptor<Item>())
        guard !existing.contains(where: matches) else { return }
        let item = Item(name: name, link: link)
        if let meetingID { item.meetingID = meetingID }
        item.timestamp = timestamp
        context.insert(item)
        do { try context.save() }
        catch { context.rollback(); throw error }
    }
}

@MainActor enum MeetingFiles {
    #if PORTABLE_MEETINGS && os(macOS)
    static let directory: URL = {
        let panel = NSOpenPanel()
        panel.title = "Choose Portable Meetings Location"
        panel.message = "Choose the parent folder of your Perspective Meetings Data folder. A new data folder will be created if needed. Use a private writable location and quit before moving it."
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.canCreateDirectories = true
        panel.allowsMultipleSelection = false
        while panel.runModal() == .OK, let selected = panel.url {
            let folder = selected.lastPathComponent == "Perspective Meetings Data" ? selected :
                selected.appending(path: "Perspective Meetings Data", directoryHint: .isDirectory)
            do {
                try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
                guard FileManager.default.isWritableFile(atPath: folder.path) else { throw CocoaError(.fileWriteNoPermission) }
                return folder
            } catch {
                let alert = NSAlert()
                alert.messageText = "Choose a writable folder for the portable library."
                alert.runModal()
            }
        }
        exit(0)
    }()
    #else
    static let directory = URL.applicationSupportDirectory
    #endif
}
