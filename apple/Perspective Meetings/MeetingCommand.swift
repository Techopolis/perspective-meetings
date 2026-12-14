import SwiftUI

// Keep menu titles, shortcuts and palette search results in one place.
enum MeetingCommand: String, CaseIterable, Identifiable {
    enum Group: String {
        case file = "File", edit = "Edit", view = "View", meeting = "Meeting", folder = "Folder", calendar =
            "Calendar", contacts = "Contacts", tools = "Tools", help = "Help"
    }
    var id: Self { self }

    case newMeeting = "New Meeting…"
    case newFolder = "New Folder…"
    case newWindow = "New Window"
    case importJSON = "Import Meetings…"
    case exportJSON = "Export Meetings…"
    case backup = "Backup and Recovery…"
    case edit = "Edit Meeting…"
    case rename = "Rename Meeting…"
    case move = "Move Meeting…"
    case copyLink = "Copy Meeting Link"
    case delete = "Delete Meeting…"
    case root = "Top-Level Meetings"
    case all = "All Meetings"
    case favorites = "Favorites"
    case trash = "Trash"
    case search = "Focus Search"
    case folders = "Focus Subfolders"
    case meetings = "Focus Meetings"
    case up = "Go Up One Level"
    case status = "Read Status"
    case refresh = "Refresh"
    case join = "Join Meeting"
    case details = "Meeting Details"
    case favorite = "Toggle Favorite"
    case more = "Private Note and Sharing…"
    case exportEvent = "Export Calendar Event (.ics)…"
    case exportSelected = "Export Selected Meeting…"
    case renameFolder = "Rename Folder…"
    case moveFolder = "Move Folder…"
    case deleteFolder = "Delete Folder…"
    case due = "View Due Reminders"
    case manage = "Manage Local Reminders"
    case calendar = "Show Calendar"
    case findEvents = "Find Events…"
    case recurringEvents = "Recurring Events…"
    case agenda = "Events View"
    case schedule = "Schedule Meeting…"
    case calendarSettings = "Calendar Settings…"
    case reminders = "Reminder Settings…"
    case reviewContact = "Review or Edit Contact…"
    case exportContacts = "Export Selected Contacts…"
    case contacts = "Open Apple Contacts"
    case testNotification = "Test Notification"
    case palette = "Command Palette…"
    case settings = "Meeting List Settings…"
    case help = "Context Help"
    case guide = "User Guide and Keyboard Shortcuts"
    case releases = "Open Project Releases…"
    case whatsNew = "What’s New"
    case logs = "Open Log Folder"
    case updates = "Check for Updates…"
    case support = "Get Help from Support…"
    case report = "Report a Problem…"

    var binding: (group: Group, key: KeyEquivalent, modifiers: EventModifiers) {
        let cmd: EventModifiers = .command
        let shift: EventModifiers = [.command, .shift]
        let option: EventModifiers = [.command, .option]
        let both: EventModifiers = [.command, .option, .shift]
        switch self {
        case .newMeeting: return (.file, "n", cmd)
        case .newFolder: return (.file, "n", shift)
        case .newWindow: return (.file, "n", option)
        case .importJSON: return (.file, "i", option)
        case .exportJSON: return (.file, "e", option)
        case .backup: return (.file, "b", shift)
        case .edit: return (.edit, "m", shift)
        case .rename: return (.edit, "r", cmd)
        case .move: return (.edit, "m", both)
        case .copyLink: return (.edit, "l", option)
        case .delete: return (.edit, .delete, cmd)
        case .root: return (.view, "1", option)
        case .all: return (.view, "3", cmd)
        case .favorites: return (.view, "4", cmd)
        case .trash: return (.view, "5", cmd)
        case .search: return (.view, "e", cmd)
        case .folders: return (.view, "1", cmd)
        case .meetings: return (.view, "2", cmd)
        case .up: return (.view, .upArrow, cmd)
        case .status: return (.view, KeyEquivalent("\u{F709}"), [])
        case .refresh: return (.view, KeyEquivalent("\u{F708}"), [])
        case .details: return (.meeting, "d", cmd)
        case .join: return (.meeting, "j", cmd)
        case .favorite: return (.meeting, "d", shift)
        case .more: return (.meeting, "p", option)
        case .exportEvent: return (.meeting, "i", shift)
        case .exportSelected: return (.meeting, "e", both)
        case .renameFolder: return (.folder, "r", shift)
        case .moveFolder: return (.folder, "f", both)
        case .deleteFolder: return (.folder, .delete, shift)
        case .due: return (.calendar, "7", cmd)
        case .manage: return (.calendar, "8", cmd)
        case .calendar: return (.calendar, "k", cmd)
        case .findEvents: return (.calendar, "f", option)
        case .recurringEvents: return (.calendar, "k", shift)
        case .agenda: return (.calendar, "c", shift)
        case .schedule: return (.calendar, "l", shift)
        case .calendarSettings: return (.calendar, "k", option)
        case .reminders: return (.calendar, "r", option)
        case .reviewContact: return (.contacts, "c", option)
        case .exportContacts: return (.contacts, "c", both)
        case .contacts: return (.contacts, "3", option)
        case .testNotification: return (.tools, "t", both)
        case .palette: return (.tools, "p", shift)
        case .settings: return (.tools, ",", option)
        case .guide: return (.help, "/", cmd)
        case .releases: return (.help, "u", option)
        case .help: return (.help, KeyEquivalent("\u{F704}"), [])
        case .whatsNew: return (.help, "w", both)
        case .logs: return (.help, "d", both)
        case .updates: return (.help, "u", both)
        case .support: return (.help, KeyEquivalent("\u{F705}"), option)
        case .report: return (.help, "b", option)
        }
    }

    var shortcut: String {
        if self == .support { return "Command-Option-F2" }
        if self == .help { return "F1" }
        if self == .refresh { return "F5" }
        if self == .status { return "F6" }
        let (_, key, modifiers) = binding
        let name = key == .delete ? "Delete" : key == .upArrow ? "Up Arrow" : String(key.character).uppercased()
        return "Command-" + (modifiers.contains(.option) ? "Option-" : "")
            + (modifiers.contains(.shift) ? "Shift-" : "") + name
    }
}

enum SettingsPage: String, CaseIterable, Identifiable {
    case meetings, calendar, reminders, backup, whatsNew, help
    var id: String { rawValue }
    var title: LocalizedStringKey {
        switch self {
        case .meetings: "Meeting List"
        case .calendar: "Calendar"
        case .reminders: "Reminders"
        case .backup: "Backup and Recovery"
        case .whatsNew: "What’s New"
        case .help: "Help"
        }
    }
    var symbol: String {
        switch self {
        case .meetings: "list.bullet"
        case .calendar: "calendar"
        case .reminders: "bell"
        case .backup: "externaldrive"
        case .whatsNew: "sparkles"
        case .help: "questionmark.circle"
        }
    }
}

struct SupportDraft {
    static let address = "support@community-access.org"
    var category = "Question"
    var summary = ""
    var message = ""
    var expected = ""
    var steps = ""
    var reply = ""
    var reader = ""
    var ready: Bool { !summary.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        && !message.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
    private var product: String {
        let info = Bundle.main.infoDictionary
        let version = info?["CFBundleShortVersionString"] as? String ?? "unknown"
        let build = info?["CFBundleVersion"] as? String ?? "unknown"
        #if os(macOS)
        let platform = "Mac"
        #elseif os(visionOS)
        let platform = "Apple Vision Pro"
        #else
        let platform = UIDevice.current.userInterfaceIdiom == .pad ? "iPad" : "iPhone"
        #endif
        return "Perspective Meetings for \(platform) \(version) (\(build))"
    }
    var subject: String { "[\(product)] " + summary.split(whereSeparator: \.isWhitespace).joined(separator: " ") }
    var body: String {
        let fields = [("What happened", message), ("What I expected", expected),
                      ("Steps to reproduce", steps), ("Category", category), ("Product", product),
                      ("System", ProcessInfo.processInfo.operatingSystemVersionString),
                      ("Screen reader", reader), ("Reply to", reply)]
        return fields.compactMap { label, value -> String? in
            let clean = value.trimmingCharacters(in: .whitespacesAndNewlines)
            return clean.isEmpty ? nil : label + "\n" + value
        }.joined(separator: "\n\n")
    }
    var preview: String { "To: \(Self.address)\nSubject: \(subject)\n\n\(body)" }
    var mailURL: URL? {
        var parts = URLComponents()
        parts.scheme = "mailto"
        parts.path = Self.address
        parts.queryItems = [URLQueryItem(name: "subject", value: subject), URLQueryItem(name: "body", value: body)]
        return parts.url
    }
}

enum MeetingPasteMode: String, CaseIterable {
    case manual = "Manual paste only"
    case ask = "Ask before pasting"
    case automatic = "Automatically fill an empty link"

    enum Decision: Equatable { case ignore, ask, fill }

    func decision(candidate: String, previous: String?, current: String) -> Decision {
        guard self != .manual, !candidate.isEmpty, candidate != previous, candidate != current else { return .ignore }
        return self == .automatic && current.isEmpty ? .fill : .ask
    }
}

enum OptionalPrompt: String, CaseIterable {
    case importJSON = "Import meetings"
    case exportJSON = "Export meetings"
    case selected = "Export one meeting"
    case test = "Test notification"
    case releases = "Open releases"
    case issue = "Open public issue page"
    case calendarBackup = "Back up local calendar"
    case createCalendar = "Create account calendar"
    case createEvent = "Create account event without participants"
    case calendarFile = "Export a calendar file"
    case book = "Back up an address book"

    var skip: Bool {
        (UserDefaults.standard.stringArray(forKey: "skippedPrompts") ?? []).contains(rawValue)
    }
}
