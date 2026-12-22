import EventKit
import SwiftUI

struct CalendarEntry: Identifiable {
    var value: Schedule
    var event: EKEvent?
    var isNew = false
    var modified: Date?
    var accountCalendarID: String?

    var simpleSeries: Bool {
        guard let event, !event.isDetached else { return false }
        return Self.supportsOccurrenceChange(event.recurrenceRules ?? [])
    }

    static func supportsOccurrenceChange(_ rules: [EKRecurrenceRule]) -> Bool {
        guard rules.count == 1,
            let rule = rules.first, let count = rule.recurrenceEnd?.occurrenceCount,
            (2...366).contains(count), (1...30).contains(rule.interval),
            rule.frequency == .daily || rule.frequency == .weekly
        else { return false }
        return (rule.daysOfTheWeek ?? []).isEmpty && (rule.daysOfTheMonth ?? []).isEmpty
            && (rule.monthsOfTheYear ?? []).isEmpty && (rule.weeksOfTheYear ?? []).isEmpty
            && (rule.daysOfTheYear ?? []).isEmpty && (rule.setPositions ?? []).isEmpty
    }

    func refreshForChange(_ event: EKEvent) -> Bool {
        event.refresh() && editable && event.startDate == value.start && event.endDate == value.end
            && event.title == value.title && event.lastModifiedDate == modified
            && event.calendar?.calendarIdentifier == accountCalendarID
            && (event.url?.absoluteString ?? "") == value.link
    }

    var id: String {
        (event?.calendarItemIdentifier ?? value.id.uuidString) + String(value.start.timeIntervalSince1970)
    }
    var source: String { event?.calendar?.title ?? "On This Device" }
    var seriesID: String? {
        if let event {
            guard event.hasRecurrenceRules || event.isDetached else { return nil }
            return "account:\(event.calendar.calendarIdentifier):\(event.calendarItemIdentifier)"
        }
        return value.frequency == .once ? nil : "local:\(value.id)"
    }

    func field(_ field: EventField) -> String {
        switch field {
        case .title: return value.title
        case .source: return source
        case .provider: return Item.validatedURL(value.link).map { Item.provider($0) } ?? ""
        case .recurrence:
            guard seriesID != nil else { return "Once" }
            if let event {
                switch event.recurrenceRules?.first?.frequency {
                case .daily: return "Daily"
                case .weekly: return "Weekly"
                case .monthly: return "Monthly"
                case .yearly: return "Yearly"
                default: return "Recurring event"
                }
            }
            let interval = value.repeatInterval ?? 1
            if interval == 1 { return value.frequency.rawValue }
            return value.frequency == .daily ? "Every \(interval) days" : "Every \(interval) weeks"
        case .start, .end: return ""
        }
    }

    func matches(_ term: String) -> Bool {
        if term.isEmpty { return true }
        if [value.title, source, value.link, event?.notes ?? "", event?.location ?? ""]
            .contains(where: { $0.searchKey.contains(term) })
        {
            return true
        }
        return (event?.attendees ?? []).contains {
            ($0.name ?? "").searchKey.contains(term) || $0.url.absoluteString.searchKey.contains(term)
        }
    }

    var editable: Bool {
        guard let event else { return true }
        return event.calendar?.allowsContentModifications == true && !event.hasAttendees && !event.isAllDay
            && (!event.hasRecurrenceRules || simpleSeries) && !event.isDetached && event.status != .canceled
            && (event.alarms ?? []).count <= 1
            && (event.alarms ?? []).allSatisfy {
                $0.absoluteDate == nil && $0.structuredLocation == nil && $0.relativeOffset <= 0
                    && $0.relativeOffset >= -604800 && $0.relativeOffset.truncatingRemainder(dividingBy: 60) == 0
            } && (event.url == nil || Item.validatedURL(event.url?.absoluteString) != nil)
    }
}

@MainActor @Observable
final class CalendarStore {
    static let shared = CalendarStore()
    let kit = EKEventStore()
    private(set) var local = [Schedule]()
    private(set) var status = EKEventStore.authorizationStatus(for: .event)
    var notice: String?
    private var failed = false
    private let file = MeetingFiles.directory.appending(path: "LocalCalendar.json")

    private init() {
        guard FileManager.default.fileExists(atPath: file.path) else { return }
        do {
            let decoded = try JSONDecoder().decode([Schedule].self, from: Data(contentsOf: file))
            guard decoded.allSatisfy(\.valid), Set(decoded.map(\.id)).count == decoded.count else {
                throw Failure.invalid
            }
            local = decoded
        } catch {
            failed = true
            notice = "Couldn’t read the local calendar. Its file will be left unchanged."
        }
    }

    enum Failure: LocalizedError {
        case duplicate, unavailable, invalid
        var errorDescription: String? {
            switch self {
            case .duplicate: "An event with that name or link already starts at this time."
            case .unavailable: "This calendar or event is unavailable or has changed. Reopen it and try again."
            case .invalid: "Check the title, link, time zone and dates. End must follow start within 366 days."
            }
        }
    }

    func refresh() {
        let next = EKEventStore.authorizationStatus(for: .event)
        if next != status {
            kit.reset()
            status = next
        }
    }

    func connect() async {
        do { _ = try await kit.requestFullAccessToEvents() } catch {
            notice = "Calendar access is unavailable. You can still use On This Device."
        }
        refresh()
    }

    var writable: [EKCalendar] {
        status == .fullAccess ? kit.calendars(for: .event).filter(\.allowsContentModifications) : []
    }

    func entries(_ range: DateInterval) -> [CalendarEntry] {
        var entries = local.flatMap { $0.occurrences() }.filter { $0.overlaps(range) }.map {
            CalendarEntry(value: $0)
        }
        if status == .fullAccess {
            let predicate = kit.predicateForEvents(withStart: range.start, end: range.end, calendars: nil)
            for event in kit.events(matching: predicate) where event.status != .canceled {
                guard let start = event.startDate, let end = event.endDate, end >= start else { continue }
                let lead = event.alarms?.first.map { Int(-$0.relativeOffset / 60) } ?? -1
                let value = Schedule(
                    title: event.title ?? "Untitled", link: event.url?.absoluteString ?? "",
                    start: start, end: end,
                    zone: (event.timeZone ?? .current).identifier, lead: lead)
                entries.append(
                    CalendarEntry(
                        value: value, event: event, modified: event.lastModifiedDate,
                        accountCalendarID: event.calendar?.calendarIdentifier))
            }
        }
        return entries.sorted { $0.value.start < $1.value.start }
    }

    func recover(_ backup: CalendarBackup) async throws -> Int {
        refresh()
        let baseline = local
        var additions = try backup.additions(to: baseline)
        if status == .fullAccess {
            var conflicts = RecoveryConflicts(additions, calendar: .current)
            let months = conflicts.months
            for month in months {
                await Task.yield()
                try Task.checkCancellation()
                refresh()
                guard status == .fullAccess, local == baseline else { throw Failure.unavailable }
                let predicate = kit.predicateForEvents(
                    withStart: month.start.addingTimeInterval(-1), end: month.end.addingTimeInterval(1),
                    calendars: nil)
                for event in kit.events(matching: predicate) where event.status != .canceled {
                    guard let start = event.startDate else { continue }
                    conflicts.check(
                        Schedule(
                            title: event.title ?? "", link: event.url?.absoluteString ?? "",
                            start: start, end: start, zone: "UTC"))
                }
            }
            additions.removeAll { conflicts.blocked.contains($0.id) }
        }
        guard !additions.isEmpty else { return 0 }
        try persist(baseline + additions)
        if additions.contains(where: { !$0.leads.isEmpty }) { Reminders.shared.authorize() }
        return additions.count
    }

    func persist(_ values: [Schedule]) throws {
        guard !failed else { throw Failure.unavailable }
        try FileManager.default.createDirectory(
            at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
        try JSONEncoder().encode(values).write(to: file, options: .atomic)
        local = values
        Reminders.shared.update()
    }

    func remove(_ entry: CalendarEntry, scope: Schedule.Scope = .series) throws {
        refresh()
        guard entry.editable else { throw Failure.unavailable }
        if let event = entry.event {
            guard status == .fullAccess, entry.refreshForChange(event),
                !entry.simpleSeries || scope == .single
            else { throw Failure.unavailable }
            try kit.remove(event, span: .thisEvent)
        } else {
            try persist(remaining(after: entry.value, scope: scope))
        }
    }

    private func remaining(after occurrence: Schedule, scope: Schedule.Scope) throws -> [Schedule] {
        guard let series = local.first(where: { $0.id == occurrence.id }),
            series.occurrences().contains(occurrence)
        else { throw Failure.unavailable }
        var result = local.filter { $0.id != occurrence.id }
        if let rest = series.retainingOthers(than: occurrence, scope: scope) { result.append(rest) }
        return result
    }

    @discardableResult func save(
        _ value: Schedule, original: CalendarEntry?, destination: String,
        scope: Schedule.Scope = .series, recipientNotes: [String] = [],
        prepareForCalendar: Bool = false
    ) throws -> EKEvent? {
        if prepareForCalendar && (destination.isEmpty || original != nil || !recipientNotes.isEmpty) {
            throw Failure.invalid
        }
        guard value.valid, value.link.isEmpty || Item.validatedURL(value.link) != nil else {
            throw Failure.invalid
        }
        refresh()
        var remaining = local
        var replacement = value
        if let original, original.event == nil {
            remaining = try self.remaining(after: original.value, scope: scope)
            if remaining.contains(where: { $0.id == replacement.id }) { replacement.id = UUID() }
        }
        let occurrences = replacement.occurrences()
        guard !occurrences.isEmpty else { throw Failure.invalid }
        let starts = Dictionary(grouping: occurrences, by: { Int($0.start.timeIntervalSince1970) })
        func conflicts(_ other: Schedule) -> Bool {
            let second = Int(other.start.timeIntervalSince1970)
            return (second - 1...second + 1).contains { key in
                starts[key]?.contains(where: { $0.matches(other) }) == true
            }
        }
        let timingUnchanged =
            original.map {
                $0.value.title == value.title && $0.value.link == value.link && $0.value.start == value.start
                    && $0.value.end == value.end && $0.value.zone == value.zone && value.frequency == .once
            } ?? false
        if !timingUnchanged && remaining.contains(where: { $0.occurrences().contains(where: conflicts) }) {
            throw Failure.duplicate
        }
        if !timingUnchanged && status == .fullAccess {
            // Query only months containing occurrences. EventKit truncates multi-year predicates.
            let months = Set(occurrences.compactMap { Calendar.current.dateInterval(of: .month, for: $0.start) })
            for month in months {
                let predicate = kit.predicateForEvents(withStart: month.start, end: month.end, calendars: nil)
                for event in kit.events(matching: predicate) where event.status != .canceled {
                    if let existing = original?.event,
                        existing.calendarItemIdentifier == event.calendarItemIdentifier,
                        existing.startDate == event.startDate
                    {
                        continue
                    }
                    guard let start = event.startDate else { continue }
                    if conflicts(
                        Schedule(
                            title: event.title ?? "", link: event.url?.absoluteString ?? "",
                            start: start, end: start, zone: "UTC"))
                    {
                        throw Failure.duplicate
                    }
                }
            }
        }
        if destination.isEmpty {
            try persist(remaining + [replacement])
            if !value.leads.isEmpty { Reminders.shared.authorize() }
            return nil
        }
        guard let calendar = writable.first(where: { $0.calendarIdentifier == destination }) else {
            throw Failure.unavailable
        }
        let event = original?.event ?? EKEvent(eventStore: kit)
        if let original {
            guard original.refreshForChange(event), original.accountCalendarID == destination,
                !original.simpleSeries || (scope == .single && value.frequency == .once)
            else { throw Failure.unavailable }
        } else {
            event.calendar = calendar
        }
        if original == nil, !recipientNotes.isEmpty {
            event.notes = "Participants\n" + recipientNotes.joined(separator: "\n")
        }
        event.title = value.title
        event.startDate = value.start
        event.endDate = value.end
        event.timeZone = TimeZone(identifier: value.zone)
        event.url = Item.validatedURL(value.link)
        if original == nil || value.lead != original?.value.lead {
            event.alarms = value.lead < 0 ? [] : [EKAlarm(relativeOffset: -Double(value.lead * 60))]
        }
        if value.frequency != .once {
            event.addRecurrenceRule(
                EKRecurrenceRule(
                    recurrenceWith: value.frequency == .daily ? .daily : .weekly,
                    interval: value.repeatInterval ?? 1, end: EKRecurrenceEnd(occurrenceCount: value.count)))
        }
        // For a provider invitation the system editor owns the only save, including cancellation.
        if prepareForCalendar { return event }
        do { try kit.save(event, span: .thisEvent) } catch {
            event.rollback()
            throw error
        }
        return nil
    }
}
