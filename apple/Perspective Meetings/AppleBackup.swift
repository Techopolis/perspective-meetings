import SwiftData
import SwiftUI
import UniformTypeIdentifiers

struct AppleBackup: Codable, Identifiable {
    var id: UUID
    let backupVersion: Int
    let library: MeetingArchive?
    let trashed: Set<UUID>
    let calendar: CalendarBackup?
    var cards: Data?
    var accountData: Data?
    private enum CodingKeys: String, CodingKey { case id, backupVersion, library, trashed, calendar }

    @MainActor static func snapshot(
        context: ModelContext, library: Bool, events: [Schedule]?,
        range: DateInterval?
    ) throws -> Self {
        var archive: MeetingArchive?
        var deleted = Set<UUID>()
        if library {
            let active = try MeetingArchive.decode(MeetingArchive.export(from: context))
            let trash = try context.fetch(FetchDescriptor<Item>()).filter(\.inTrash).map { item in
                guard let id = item.meetingID else { throw MeetingArchive.Failure.invalid }
                deleted.insert(id)
                return MeetingArchive.Meeting(id: id, name: item.title, link: item.link ?? "", folderID: nil)
            }
            archive = MeetingArchive(version: 1, folders: active.folders, meetings: active.meetings + trash)
        }
        return Self(
            id: UUID(), backupVersion: 1, library: archive, trashed: deleted,
            calendar: events.map { CalendarBackup.snapshot($0, during: range) })
    }

    enum ReplacementFailure: LocalizedError {
        case rollback
        var errorDescription: String? {
            "The library was not replaced. The calendar could not be rolled back. Recover the previous calendar from Pre-Recovery Copies."
        }
    }

    // The caller writes and verifies the undo copy first. Keep both commits synchronous so
    // no reminder refresh can observe an intermediate calendar if the library save fails.
    @MainActor func replace(previous: AppleBackup, writeCalendar: ([Schedule]) throws -> Void,
                            writeLibrary: (MeetingArchive, Set<UUID>) throws -> Void) throws {
        guard previous.library != nil || previous.calendar != nil,
              previous.library == nil || library != nil,
              previous.calendar == nil || calendar != nil else { throw MeetingArchive.Failure.invalid }
        if previous.calendar != nil, let calendar {
            _ = try calendar.additions(to: [])
            try writeCalendar(calendar.events)
        }
        do {
            if previous.library != nil, let library { try writeLibrary(library, trashed) }
        } catch {
            if let old = previous.calendar {
                do { try writeCalendar(old.events) }
                catch { throw ReplacementFailure.rollback }
            }
            throw error
        }
    }

    static func readMacBackup(_ data: Data) throws -> Self {
        if data.count <= MeetingArchive.limit {
            if let archive = try? decode(data) { return archive }
            if let calendar = try? JSONDecoder().decode(CalendarBackup.self, from: data) {
                let archive = Self(id: UUID(), backupVersion: 1, library: nil, trashed: [], calendar: calendar)
                return try decode(JSONEncoder().encode(archive))
            }
        }
        return try CombinedExport.unpack(data)
    }

    static func decode(_ data: Data) throws -> Self {
        guard data.count <= MeetingArchive.limit else { throw MeetingArchive.Failure.size }
        let backup = try JSONDecoder().decode(Self.self, from: data)
        guard backup.backupVersion == 1, backup.library != nil || backup.calendar != nil,
            backup.trashed.isSubset(of: Set(backup.library?.meetings.map(\.id) ?? []))
        else {
            throw MeetingArchive.Failure.invalid
        }
        if let library = backup.library {
            _ = try MeetingArchive.decode(JSONEncoder().encode(library))
        }
        if let calendar = backup.calendar {
            _ = try calendar.additions(to: [])
            guard calendar.events.allSatisfy({ $0.link.isEmpty || Item.validatedURL($0.link) != nil }) else {
                throw MeetingArchive.Failure.link
            }
        }
        return backup
    }
}

#if !MEETING_TESTS
    import EventKit

    struct BackupOptions: View {
        @Environment(\.modelContext) private var context
        @State private var includeAccounts = false
        @State private var includeBook = false
        @State private var book = ""
        @State private var includeLibrary = true
        @State private var includeCalendar = true
        @State private var limitDates = false
        @State private var start = Date()
        @State private var end = Date()
        @State private var confirming = false
        @State private var exporting = false
        @State private var importing = false
        @State private var windows = false
        @State private var windowsZone = ""
        @State private var reading = false
        @State private var contacts = false
        @State private var reviewedZone: String?
        @State private var document: JSONDocument?
        @State private var preview: AppleBackup?
        @State private var message: String?
        private let store = CalendarStore.shared

        var body: some View {
            Section("Selective Apple backup") {
                #if os(iOS)
                Text(allowsLibraryReplacement ? "Using the on-device meeting library. Replacement affects only this library." : "Using the synced library. For a separate full restore, open More → Open On-Device Library first.")
                #endif
                Toggle("Meetings, folders and Trash", isOn: $includeLibrary)
                Toggle("On-device events and reminders", isOn: $includeCalendar)
                Toggle("Account calendar occurrences", isOn: $includeAccounts)
                if includeAccounts {
                    Text("All readable device calendars, including notes, links, locations and participants. Select up to 366 days. Repeating events are saved as individual occurrences.")
                    if store.status != .fullAccess {
                        Button("Allow Calendar Access…") { Task { await store.connect() } }
                    }
                }
                Toggle("Address book including photos", isOn: $includeBook)
                if includeBook {
                    AddressBookPicker(book: $book, allowAll: true)
                    BookExportButton(book: book).disabled(book.isEmpty)
                    Text("Includes all accessible cards in the selected book. Apple vCard export may omit protected or unsupported fields.")
                }
                if includeCalendar || includeAccounts {
                    if !includeAccounts { Toggle("Limit event dates", isOn: $limitDates) }
                    if limitDates || includeAccounts {
                        CalendarDateInput(label: "First day", selection: $start)
                        CalendarDateInput(label: "Last day", selection: $end)
                        Text(
                            "On-device backups include entire matching series. Account backups include only matching occurrences. Dates use the device time zone."
                        )
                    }
                }
                Button("Back Up Selected Data…") { confirming = true }
                    .disabled(
                        reading || (!includeLibrary && !includeCalendar && !includeBook && !includeAccounts)
                            || (includeBook && book.isEmpty)
                            || (includeAccounts && (store.status != .fullAccess || EventListing.inclusiveRange(first: start, last: end, calendar: .current) == nil))
                            || (includeCalendar && limitDates
                                && Calendar.current.startOfDay(for: end) < Calendar.current.startOfDay(for: start))
                    )
                Button("Recover Apple Backup…") {
                    windows = false
                    importing = true
                }
                .disabled(reading)
                DisclosureGroup("Recover from Windows") {
                    Text(
                        "Select the time zone used on the Windows PC before choosing its combined ZIP or SQLite backup. Local data only, up to 32 MB."
                    )
                    ZonePicker(zone: $windowsZone)
                    Button("Choose Windows Backup…") {
                        windows = true
                        importing = true
                    }
                    .disabled(reading)
                }
                AccountCalendarExport()
                Button("Export Selected Contacts…") { contacts = true }
                    .sheet(isPresented: $contacts) { ContactExport() }
                #if os(macOS)
                Button("Show Pre-Recovery Copies") {
                    let folder = MeetingFiles.directory.appending(path: "Pre-Recovery")
                    if !NSWorkspace.shared.open(folder) { message = "No recovery copies available." }
                }
                #else
                NavigationLink("Pre-Recovery Copies") { RecoveryCopies() }
                #endif
                if reading { ProgressView("Checking backup…") }
                Text(
                    "Apple backups exclude favorites, private notes and account credentials. Combined backups can include account events and an address book, which you can extract to files but not restore into your accounts."
                )
            }
            .alert("Save unencrypted data including private links?", isPresented: $confirming) {
                Button("Export") { Task { await export() } }
                Button("Cancel", role: .cancel) {}
            }
            .fileExporter(
                isPresented: $exporting, document: document, contentType: .json,
                defaultFilename: "Perspective Meetings Backup"
            ) {
                if case .failure = $0 { message = "Couldn’t save the backup." }
                if case .success = $0 { MacLog.record(.backup) } else { MacLog.record(.backup, success: false) }
                document = nil
            }
            .fileImporter(isPresented: $importing, allowedContentTypes: windows ? [.data] : [.json]) { result in
                guard case .success(let url) = result else { return }
                let zone = windows ? (TimeZone(identifier: windowsZone) ?? .current) : nil
                reading = true
                Task {
                    defer { reading = false }
                    do {
                        let archive = try await Task.detached(priority: .userInitiated) {
                            let scoped = url.startAccessingSecurityScopedResource()
                            defer { if scoped { url.stopAccessingSecurityScopedResource() } }
                            let file = try FileHandle(forReadingFrom: url)
                            defer { try? file.close() }
                            let limit = zone == nil ? CombinedExport.limit : WindowsBackup.limit
                            let data = try file.read(upToCount: limit + 1) ?? Data()
                            if let zone { return try WindowsBackup.decode(data, zone: zone) }
                            return try AppleBackup.readMacBackup(data)
                        }.value
                        reviewedZone = zone?.identifier
                        preview = archive
                    } catch let failure as WindowsBackup.Failure { message = failure.localizedDescription } catch {
                        message =
                            zone == nil
                            ? "Check the Apple backup format, size and component checksums."
                            : "Couldn’t read this Windows backup. Check its data, links and size."
                    }
                }
            }
            .sheet(item: $preview) { archive in
                BackupReview(archive: archive, windowsZone: reviewedZone, localLibrary: allowsLibraryReplacement) { library, events, replace in
                    preview = nil
                    if replace {
                        replaceLocal(archive, library: library, events: events)
                        return
                    }
                    Task { await recover(archive, library: library, events: events) }
                }
            }
            .alert(
                "Backup and Recovery", isPresented: Binding(get: { message != nil }, set: { _ in message = nil })
            ) {
                Button("OK") {}
            } message: {
                Text(message ?? "")
            }
        }

        private func export() async {
            guard !reading else { return }
            reading = true
            defer { reading = false }
            do {
                let calendar = Calendar.current
                var range: DateInterval?
                if (includeCalendar && limitDates) || includeAccounts {
                    guard let after = calendar.date(byAdding: .day, value: 1, to: calendar.startOfDay(for: end)),
                        after > calendar.startOfDay(for: start)
                    else { throw MeetingArchive.Failure.invalid }
                    range = DateInterval(start: calendar.startOfDay(for: start), end: after)
                }
                var data: Data?
                if includeLibrary || includeCalendar {
                    let archive = try AppleBackup.snapshot(context: context, library: includeLibrary,
                        events: includeCalendar ? store.local : nil, range: range)
                    let bytes = try JSONEncoder().encode(archive)
                    _ = try AppleBackup.decode(bytes)
                    data = bytes
                }
                if includeAccounts || includeBook {
                    var accounts: Data?
                    if includeAccounts {
                        store.refresh()
                        guard store.status == .fullAccess, let range else { throw CalendarStore.Failure.unavailable }
                        let predicate = store.kit.predicateForEvents(withStart: range.start, end: range.end, calendars: nil)
                        let records = try store.kit.events(matching: predicate).map { event -> CombinedExport.Occurrence in
                            guard let start = event.startDate, let end = event.endDate else { throw MeetingArchive.Failure.invalid }
                            return .init(calendar: event.calendar?.title ?? "", title: event.title ?? "", start: start,
                                end: end, zone: (event.timeZone ?? .current).identifier, allDay: event.isAllDay,
                                link: event.url?.absoluteString, location: event.location, notes: event.notes,
                                participants: event.attendees?.map { $0.url.absoluteString } ?? [])
                        }
                        let encoder = JSONEncoder()
                        encoder.dateEncodingStrategy = .iso8601
                        accounts = try encoder.encode(records)
                    }
                    let chosen = book
                    var cards: Data?
                    if includeBook { cards = try await Task.detached { try MacDirectory.backup(chosen) }.value }
                    data = try CombinedExport(combinedVersion: 1, local: data.map(CombinedExport.Part.init),
                        contacts: cards.map(CombinedExport.Part.init), account: accounts.map(CombinedExport.Part.init)).encoded()
                }
                guard let data else { throw MeetingArchive.Failure.invalid }
                document = JSONDocument(data: data)
                exporting = true
            } catch { message = error.localizedDescription }
        }

        private var allowsLibraryReplacement: Bool {
            #if LOCAL_MEETINGS
            true
            #elseif os(iOS)
            MeetingStore.isOffline(context.container)
            #else
            false
            #endif
        }

        private func replaceLocal(_ archive: AppleBackup, library: Bool, events: Bool) {
            do {
                guard library || events, !library || allowsLibraryReplacement, !context.hasChanges else {
                    throw MeetingArchive.Failure.conflict
                }
                let before = try AppleBackup.snapshot(context: context, library: library,
                    events: events ? store.local : nil, range: nil)
                let bytes = try JSONEncoder().encode(before)
                _ = try AppleBackup.decode(bytes)
                let folder = MeetingFiles.directory.appending(path: "Pre-Recovery")
                try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
                let file = folder.appending(path: "Before-\(before.id.uuidString).json")
                #if os(iOS)
                try bytes.write(to: file, options: [.atomic, .completeFileProtection])
                #else
                try bytes.write(to: file, options: .atomic)
                #endif
                guard try Data(contentsOf: file) == bytes else { throw CocoaError(.fileWriteUnknown) }
                try archive.replace(previous: before, writeCalendar: store.persist) { records, trash in
                    #if LOCAL_MEETINGS || os(iOS)
                    try records.replaceLocal(in: context.container, trashed: trash)
                    #else
                    throw MeetingArchive.Failure.invalid
                    #endif
                }
                if events, store.local.contains(where: { !$0.leads.isEmpty }) { Reminders.shared.authorize() }
                MacLog.record(.recovery)
                message = "Replacement complete. Your previous data is in Pre-Recovery Copies as " + file.lastPathComponent
            } catch {
                MacLog.record(.recovery, success: false)
                message = "Replacement stopped. Close unsaved edits and check the file and available disk space. " + error.localizedDescription
            }
        }

        private func recover(_ archive: AppleBackup, library: Bool, events: Bool) async {
            var result = ""
            do {
                if library, let records = archive.library {
                    let count = try records.merge(into: context, trashed: archive.trashed)
                    result = "Added \(count) meeting records. "
                }
                if events, let calendar = archive.calendar {
                    let added = try await store.recover(calendar)
                    result +=
                        "Added \(added) events or series. Skipped \(calendar.events.count - added) existing or conflicting records."
                }
                message = result
            } catch { message = result + "Recovery stopped. " + error.localizedDescription }
        }
    }

    private struct BackupReview: View {
        let archive: AppleBackup
        let windowsZone: String?
        let localLibrary: Bool
        let restore: (Bool, Bool, Bool) -> Void
        @State private var replacing = false
        @Environment(\.dismiss) private var dismiss
        @State private var meetings = false
        @State private var events = false
        private var replacementTitle: String {
            if meetings && events { return "Replace the on-device library, Trash and calendar?" }
            return events ? "Replace the entire on-device calendar?" : "Replace all on-device meetings, folders and Trash?"
        }
        var body: some View {
            NavigationStack {
                Form {
                    ExportedParts(archive: archive)
                    if let windowsZone {
                        Text("Windows local backup").font(.headline).accessibilityAddTraits(.isHeader)
                        Text("Account calendars and contacts are excluded. Original files remain unchanged.")
                        if archive.calendar != nil {
                            Text(
                                "Times use \(windowsZone). Changed series may become separate events. Only pending, unsnoozed reminders transfer."
                            )
                        }
                    }
                    if let library = archive.library {
                        Toggle(
                            "Library with \(library.folders.count) folders and \(library.meetings.count) meeting records, including \(archive.trashed.count) in Trash",
                            isOn: $meetings)
                    }
                    if let calendar = archive.calendar {
                        Toggle(
                            "\(calendar.events.count) local events or series and their reminders", isOn: $events)
                    }
                    if events != meetings {
                        if events {
                            Button("Replace On-Device Calendar…", role: .destructive) { replacing = true }
                        } else if localLibrary {
                            Button("Replace On-Device Library…", role: .destructive) { replacing = true }
                        } else {
                            #if os(iOS)
                            Text("For full replacement, switch to the on-device library in More before opening this backup.")
                            #else
                            Text("Your library syncs with iCloud. Replacement is only available in the local edition.")
                            #endif
                        }
                    } else if events && localLibrary {
                        Button("Replace On-Device Library and Calendar…", role: .destructive) { replacing = true }
                    } else if events {
                        Text("Deselect the synced library to replace only the on-device calendar.")
                    }
                    Text(
                        "Recover adds missing records from a trusted backup. Existing items stay unchanged. Event conflicts in local and readable account calendars skip the incoming series." + (localLibrary ? " Meetings stay in the on-device library." : " Recovered meetings may sync to your devices.")
                    )
                }.formStyle(.grouped)
                    .navigationTitle("Review Recovery")
                    .alert(replacementTitle, isPresented: $replacing) {
                        Button("Replace", role: .destructive) { restore(meetings, events, true) }
                        Button("Cancel", role: .cancel) {}
                    } message: {
                        Text("Records absent from the backup will be removed, including those outside a date filter. Windows backups may omit reminders. An unencrypted recovery copy will remain in Application Support. Account data is unchanged.")
                    }
                    .toolbar {
                        ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                        ToolbarItem(placement: .confirmationAction) {
                            Button("Recover") { restore(meetings, events, false) }.disabled(!meetings && !events)
                        }
                    }
            }
            #if os(macOS)
                .frame(minWidth: 470, minHeight: 360)
            #endif
        }
    }

#endif

#if !MEETING_TESTS
    private struct AccountCalendarExport: View {
        private let store = CalendarStore.shared
        @State private var selected = ""
        @State private var first = Date()
        @State private var last = Date()
        @State private var preview: AccountSnapshot?
        @State private var document: JSONDocument?
        @State private var exporting = false
        @State private var error: String?

        private var calendars: [EKCalendar] {
            store.status == .fullAccess ? store.kit.calendars(for: .event) : []
        }

        var body: some View {
            DisclosureGroup("Export Account Events") {
                Text(
                    "Save timed occurrences from one calendar as a separate, unencrypted file. Recovery adds missing copies to On This Device. Account data stays unchanged."
                )
                if calendars.isEmpty {
                    Text("Include device calendars in Calendar to see available accounts.")
                } else {
                    Picker("Calendar to export", selection: $selected) {
                        Text("Choose a calendar").tag("")
                        ForEach(calendars, id: \.calendarIdentifier) { calendar in
                            Text("\(calendar.title), \(calendar.source.title)").tag(calendar.calendarIdentifier)
                        }
                    }
                    CalendarDateInput(label: "First day", selection: $first)
                    CalendarDateInput(label: "Last day, inclusive", selection: $last)
                    Text(
                        "Choose up to 366 days in the device time zone. Only titles, dates, time zones and supported links are included. All-day events, invitees, notes, locations and alerts are excluded."
                    )
                    Button("Review Account Export…") { review() }
                        .disabled(selected.isEmpty)
                }
            }
            .alert(
                "Export account events?",
                isPresented: Binding(
                    get: { preview != nil },
                    set: { if !$0 { preview = nil } }), presenting: preview
            ) { value in
                Button("Save Unencrypted File") {
                    do {
                        let data = try JSONEncoder().encode(value.backup)
                        _ = try AppleBackup.decode(data)
                        document = JSONDocument(data: data)
                        exporting = true
                    } catch { self.error = "Try a shorter date range. The file must fit within 10 MB." }
                }
                Button("Cancel", role: .cancel) {}
            } message: { value in
                Text(
                    "\(value.name) · \(value.count) timed occurrences. \(value.skipped) events skipped. Links may include passcodes. Each repeat becomes a separate occurrence."
                )
            }
            .fileExporter(
                isPresented: $exporting, document: document, contentType: .json,
                defaultFilename: "Calendar Occurrences"
            ) { result in
                document = nil
                if case .failure = result { error = "Couldn’t export calendar occurrences." }
            }
            .alert("Account Export", isPresented: Binding(get: { error != nil }, set: { _ in error = nil })) {
                Button("OK") {}
            } message: {
                Text(error ?? "")
            }
        }

        private func review() {
            store.refresh()
            guard let calendar = calendars.first(where: { $0.calendarIdentifier == selected }),
                let range = EventListing.inclusiveRange(first: first, last: last, calendar: .current)
            else {
                error = "Choose an available calendar and up to 366 days in order."
                return
            }
            let predicate = store.kit.predicateForEvents(
                withStart: range.start, end: range.end, calendars: [calendar])
            let events = store.kit.events(matching: predicate)
            let copies = events.compactMap { event -> Schedule? in
                guard !event.isAllDay, event.status != .canceled, let start = event.startDate,
                    let end = event.endDate,
                    let title = event.title
                else { return nil }
                return AccountSnapshot.copy(
                    title: title, link: event.url?.absoluteString,
                    start: start, end: end, zone: event.timeZone ?? .current)
            }
            guard !copies.isEmpty, copies.count <= 5000 else {
                error =
                    copies.isEmpty
                    ? "No supported timed events in these dates." : "Choose fewer than 5,001 occurrences."
                return
            }
            preview = AccountSnapshot(name: calendar.title, events: copies, skipped: events.count - copies.count)
        }
    }
#endif

struct AccountSnapshot {
    let name: String
    let events: [Schedule]
    let skipped: Int
    var count: Int { events.count }
    var backup: AppleBackup {
        AppleBackup(
            id: UUID(), backupVersion: 1, library: nil, trashed: [],
            calendar: CalendarBackup(calendarVersion: 1, events: events))
    }

    static func copy(title: String, link: String?, start: Date, end: Date, zone: TimeZone) -> Schedule? {
        let value = Schedule(
            title: title, link: Item.validatedURL(link)?.absoluteString ?? "",
            start: start, end: end, zone: zone.identifier)
        return value.valid ? value : nil
    }
}

import CryptoKit

// Keep cloud exports separate from any records that can be restored into a live store.
struct CombinedExport: Codable {
    struct Part: Codable {
        let bytes: Data
        let digest: Data
        init(_ data: Data) {
            bytes = data
            digest = Data(SHA256.hash(data: data))
        }
        func checked() throws -> Data {
            guard !bytes.isEmpty, digest == Data(SHA256.hash(data: bytes)) else {
                throw MeetingArchive.Failure.invalid
            }
            return bytes
        }
    }
    struct Occurrence: Codable {
        let calendar: String
        let title: String
        let start: Date
        let end: Date
        let zone: String
        let allDay: Bool
        let link: String?
        let location: String?
        let notes: String?
        let participants: [String]
    }
    static let limit = 128 * 1024 * 1024
    let combinedVersion: Int
    let local: Part?
    let contacts: Part?
    let account: Part?

    func encoded() throws -> Data {
        guard combinedVersion == 1, contacts != nil || account != nil else {
            throw MeetingArchive.Failure.invalid
        }
        let data = try JSONEncoder().encode(self)
        guard data.count <= Self.limit else { throw MeetingArchive.Failure.size }
        return data
    }

    static func unpack(_ data: Data) throws -> AppleBackup {
        guard data.count <= limit else { throw MeetingArchive.Failure.size }
        let archive = try JSONDecoder().decode(Self.self, from: data)
        guard archive.combinedVersion == 1, archive.contacts != nil || archive.account != nil else {
            throw MeetingArchive.Failure.invalid
        }
        var result = try archive.local.map { try AppleBackup.decode($0.checked()) }
            ?? AppleBackup(id: UUID(), backupVersion: 1, library: nil, trashed: [], calendar: nil)
        result.cards = try archive.contacts?.checked()
        result.accountData = try archive.account?.checked()
        if let bytes = result.accountData {
            let decoder = JSONDecoder()
            decoder.dateDecodingStrategy = .iso8601
            _ = try decoder.decode([Occurrence].self, from: bytes)
        }
        return result
    }
}

#if !MEETING_TESTS
private struct BookExportButton: View {
    let book: String
    @State private var confirm = false
    @State private var busy = false
    @State private var document: CardDocument?
    @State private var exporting = false
    @State private var failure = false
    var body: some View {
        Button("Back Up Contacts as vCard…") {
            if OptionalPrompt.book.skip { export() } else { confirm = true }
        }.disabled(busy)
        .alert("Export private contact details and photos to an unencrypted file?", isPresented: $confirm) {
            Button("Export") { export() }
            Button("Cancel", role: .cancel) {}
        }
        .fileExporter(isPresented: $exporting, document: document, contentType: .vCard, defaultFilename: "Contacts") {
            if case .failure = $0 { failure = true }
            document = nil
        }
        .alert("Couldn’t export all accessible cards. Check access, photos and available space.", isPresented: $failure) {
            Button("OK") {}
        }
    }
    private func export() {
        let selected = book
        busy = true
        Task {
            defer { busy = false }
            do {
                let data = try await Task.detached { try MacDirectory.backup(selected) }.value
                document = CardDocument(data: data)
                exporting = true
            } catch { failure = true }
        }
    }
}

private struct ExportedParts: View {
    let archive: AppleBackup
    @State private var contacts = false
    @State private var events = false
    @State private var failed = false
    var body: some View {
        if archive.cards != nil || archive.accountData != nil {
            Text("Extract these private copies to files. This does not modify Contacts or Calendar.")
            if let data = archive.cards {
                Button("Save Address Book as vCard…") { contacts = true }
                    .fileExporter(isPresented: $contacts, document: CardDocument(data: data), contentType: .vCard,
                                  defaultFilename: "Contacts") { if case .failure = $0 { failed = true } }
            }
            if let data = archive.accountData {
                Button("Save Account Occurrences as JSON…") { events = true }
                    .fileExporter(isPresented: $events, document: JSONDocument(data: data), contentType: .json,
                                  defaultFilename: "Account Events") { if case .failure = $0 { failed = true } }
            }
            if failed { Text("Couldn’t save the selected file.") }
        }
    }
}

#if !os(macOS)
/// Undo copies saved before a replacement, shared one file at a time.
private struct RecoveryCopies: View {
    private var files: [URL] {
        let folder = MeetingFiles.directory.appending(path: "Pre-Recovery")
        let found = (try? FileManager.default.contentsOfDirectory(
            at: folder, includingPropertiesForKeys: [.contentModificationDateKey])) ?? []
        return found.sorted { a, b in
            let first = (try? a.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? .distantPast
            let second = (try? b.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? .distantPast
            return first > second
        }
    }
    var body: some View {
        Form {
            Text("Each copy holds the data that a replacement removed. It is unencrypted and can contain private links. Recover it with Recover Apple Backup.")
            let copies = files
            if copies.isEmpty { Text("No recovery copies available.") }
            ForEach(copies, id: \.self) { file in
                let date = (try? file.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate) ?? Date()
                ShareLink("Share copy from \(date.formatted(date: .abbreviated, time: .shortened))", item: file)
            }
        }
        .navigationTitle("Pre-Recovery Copies")
    }
}
#endif
#endif
