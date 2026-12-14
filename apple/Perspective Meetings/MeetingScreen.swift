import AppIntents
import Foundation
#if canImport(WidgetKit) && os(iOS)
import WidgetKit
#endif

/// Screens other parts of the system can open, the way the Windows tray menu does.
/// Shared by the app and the widget extension.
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
        #if !WIDGET_EXTENSION
        MeetingNavigation.shared.requestedScreen = screen
        #endif
        return .result()
    }
}

/// The next joinable event, written by the app for the widget. It holds no link or passcode.
struct NextMeetingSnapshot: Codable, Equatable {
    let title: String
    let start: Date
    let end: Date

    static let group = "group.online.techopolis.PerspectiveMeetings"
    private static var file: URL? {
        FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: group)?
            .appending(path: "NextMeeting.json")
    }

    static func load() -> NextMeetingSnapshot? {
        guard let file, let data = try? Data(contentsOf: file) else { return nil }
        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .iso8601
        return try? decoder.decode(Self.self, from: data)
    }

    /// Saves the snapshot and refreshes widgets only when it changes.
    static func publish(_ value: NextMeetingSnapshot?) {
        guard let file, value != load() || (value == nil && FileManager.default.fileExists(atPath: file.path)) else { return }
        if let value {
            let encoder = JSONEncoder()
            encoder.dateEncodingStrategy = .iso8601
            guard let data = try? encoder.encode(value) else { return }
            try? data.write(to: file, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
        } else {
            try? FileManager.default.removeItem(at: file)
        }
        #if canImport(WidgetKit) && os(iOS)
        WidgetCenter.shared.reloadAllTimelines()
        #endif
    }
}
