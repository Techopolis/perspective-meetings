import Foundation

enum Period: String, CaseIterable {
    case day = "Day"
    case week = "Week"
    case month = "Month"
    case agenda = "Agenda"

    var component: Calendar.Component {
        switch self {
        case .day, .agenda: .day
        case .week: .weekOfYear
        case .month: .month
        }
    }

    func range(_ date: Date, in calendar: Calendar) -> DateInterval {
        let interval = calendar.dateInterval(of: component, for: date)!
        guard self == .agenda else { return interval }
        return DateInterval(
            start: interval.start, end: calendar.date(byAdding: .day, value: 30, to: interval.start)!)
    }
}

struct Schedule: Identifiable, Codable, Equatable {
    enum Frequency: String, Codable, CaseIterable {
        case once = "Never"
        case daily = "Daily"
        case weekly = "Weekly"
    }
    var id = UUID()
    var title = ""
    var link = ""
    var start: Date
    var end: Date
    var zone: String
    var frequency = Frequency.once
    var count = 2
    var lead = -1
    // Optional additions keep existing on-device files and backups decodable.
    var repeatInterval: Int?
    var excluded: Set<Int>?
    var additionalLeads: [Int]?

    enum Scope: String, CaseIterable {
        case single = "This occurrence"
        case following = "This and following occurrences"
        case series = "Entire series"
    }

    var leads: [Int] { Array(Set((additionalLeads ?? []) + (lead < 0 ? [] : [lead]))).sorted(by: >) }

    func draft(for occurrence: Schedule, scope: Scope) -> Schedule {
        guard scope != .series, frequency != .once else { return self }
        var next = occurrence
        next.excluded = nil
        if scope == .following, let index = index(of: occurrence), count - index > 1 {
            next.count = count - index
            next.excluded = Set((excluded ?? []).filter { $0 >= index }.map { $0 - index })
        } else {
            next.frequency = .once
            next.count = 2
        }
        return next
    }

    private func index(of occurrence: Schedule) -> Int? {
        guard occurrence.id == id else { return nil }
        var complete = self
        complete.excluded = nil
        return complete.occurrences().firstIndex { $0.start == occurrence.start }
    }

    func retainingOthers(than occurrence: Schedule, scope: Scope) -> Schedule? {
        guard frequency != .once, scope != .series, let index = index(of: occurrence) else { return nil }
        var rest = self
        var removed = excluded ?? []
        if scope == .single { removed.insert(index) } else { removed.formUnion(index..<count) }
        rest.excluded = removed
        return rest.occurrences().isEmpty ? nil : rest
    }

    var valid: Bool {
        !title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && start >= Date.distantPast
            && end <= Date.distantFuture && end > start && end.timeIntervalSince(start) <= 366 * 86400
            && TimeZone(identifier: zone) != nil && (2...366).contains(count)
            && (1...30).contains(repeatInterval ?? 1)
            && (additionalLeads ?? []).count <= 16
            && (additionalLeads ?? []).allSatisfy { (0...10080).contains($0) }
            && (excluded ?? []).allSatisfy { (0..<366).contains($0) } && (-1...10080).contains(lead)
    }

    func occurrences() -> [Schedule] {
        guard valid else { return [] }
        guard frequency != .once else { return [self] }
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: zone)!
        return (0..<count).compactMap { index in
            guard excluded?.contains(index) != true else { return nil }
            let days = index * (repeatInterval ?? 1) * (frequency == .daily ? 1 : 7)
            guard let date = calendar.date(byAdding: .day, value: days, to: start) else { return nil }
            var copy = self
            copy.start = date
            copy.end = date.addingTimeInterval(end.timeIntervalSince(start))
            return copy
        }
    }

    func overlaps(_ interval: DateInterval) -> Bool { start < interval.end && end > interval.start }

    func matches(_ other: Schedule) -> Bool {
        abs(start.timeIntervalSince(other.start)) < 1
            && (title.localizedCaseInsensitiveCompare(other.title) == .orderedSame
                || (!link.isEmpty && link == other.link))
    }

    var reminderID: String { "pm.\(id.uuidString).\(Int(start.timeIntervalSince1970))" }

    static func reminders(_ events: [Schedule], now: Date) -> [Schedule] {
        ReminderPlan(events: events, decisions: [:], now: now).upcoming.map(\.event)
    }

    var fire: Date { start.addingTimeInterval(-60 * Double(lead)) }
}

struct CalendarBackup: Codable {
    let calendarVersion: Int
    let events: [Schedule]

    static func snapshot(_ events: [Schedule], during range: DateInterval?) -> Self {
        guard let range else { return Self(calendarVersion: 1, events: events) }
        return Self(
            calendarVersion: 1,
            events: events.filter {
                $0.occurrences().contains { $0.overlaps(range) }
            })
    }

    func additions(to existing: [Schedule]) throws -> [Schedule] {
        guard calendarVersion == 1, events.count <= 5000, events.allSatisfy(\.valid),
            events.reduce(0, { $0 + ($1.frequency == .once ? 1 : $1.count) }) <= 100_000,
            Set(events.map(\.id)).count == events.count
        else { throw CocoaError(.fileReadCorruptFile) }
        let ids = Set(existing.map(\.id))
        // A recovered series may overlap an individually restored occurrence.
        var seen = [Int: [Schedule]]()
        func remember(_ schedule: Schedule) {
            for event in schedule.occurrences() {
                seen[Int(event.start.timeIntervalSince1970), default: []].append(event)
            }
        }
        existing.forEach(remember)
        var result = [Schedule]()
        for event in events where !ids.contains(event.id) {
            let duplicate = event.occurrences().contains { occurrence in
                let second = Int(occurrence.start.timeIntervalSince1970)
                return (second - 1...second + 1).contains { key in
                    seen[key]?.contains(where: { $0.matches(occurrence) }) == true
                }
            }
            if duplicate { continue }
            remember(event)
            result.append(event)
        }
        return result
    }
}

struct ReminderPlan {
    struct Alert: Identifiable {
        let event: Schedule
        let time: Date
        var id: String { event.reminderID + "." + String(Int(time.timeIntervalSince1970)) }
    }

    struct Decision: Codable, Equatable {
        var snoozeUntil: Date?
        var expires: Date
    }

    private(set) var upcoming = [Alert]()
    private(set) var due = [Schedule]()
    private(set) var live = [String: Schedule]()
    private(set) var decisions = [String: Decision]()

    init(events: [Schedule], decisions: [String: Decision], now: Date) {
        for series in events where !series.leads.isEmpty {
            for event in series.occurrences() where event.end > now {
                let key = event.reminderID
                guard live[key] == nil else { continue }
                live[key] = event
                var times = event.leads.map { event.start.addingTimeInterval(-60 * Double($0)) }
                if let decision = decisions[key], decision.expires > now {
                    self.decisions[key] = decision
                    guard let wake = decision.snoozeUntil, wake < event.end else { continue }
                    times = [wake] + times.filter { $0 > wake }
                }
                if times.contains(where: { $0 <= now }) { due.append(event) }
                upcoming += times.filter { $0 > now }.map { Alert(event: event, time: $0) }
                if upcoming.count > 500 {
                    upcoming = Array(upcoming.sorted { $0.time < $1.time }.prefix(61))
                }
            }
        }
        upcoming.sort { $0.time < $1.time }
        due.sort { $0.start < $1.start }
    }
}

enum EventListing: String, CaseIterable, Identifiable {
    case calendar = "Calendar"
    case search = "Find Events"
    case occurrences = "Recurring Occurrences"
    case series = "Recurring Series"

    var id: Self { self }

    static func inclusiveRange(first: Date, last: Date, calendar: Calendar) -> DateInterval? {
        let start = calendar.startOfDay(for: first)
        guard let end = calendar.date(byAdding: .day, value: 1, to: calendar.startOfDay(for: last)),
              start < end, let days = calendar.dateComponents([.day], from: start, to: end).day,
              days <= 366 else { return nil }
        return DateInterval(start: start, end: end)
    }

    // Entries are ordered by start. For series, show the first matching occurrence.
    func filter<Row>(_ rows: [Row], seriesID: (Row) -> String?) -> [Row] {
        guard self == .series || self == .occurrences else { return rows }
        var seen = Set<String>()
        return rows.filter { row in
            guard let id = seriesID(row) else { return false }
            return self == .occurrences || seen.insert(id).inserted
        }
    }
}

// Index only the candidate occurrences. Never retain account notes or attendees.
struct RecoveryConflicts {
    private var starts = [Int: [Schedule]]()
    private(set) var months = Set<DateInterval>()
    private(set) var blocked = Set<UUID>()

    init(_ candidates: [Schedule], calendar: Calendar) {
        for candidate in candidates {
            for occurrence in candidate.occurrences() {
                starts[Int(occurrence.start.timeIntervalSince1970), default: []].append(occurrence)
                if let month = calendar.dateInterval(of: .month, for: occurrence.start) {
                    months.insert(month)
                }
            }
        }
    }

    mutating func check(_ existing: Schedule) {
        let second = Int(existing.start.timeIntervalSince1970)
        for key in (second - 1)...(second + 1) {
            for candidate in starts[key] ?? [] where candidate.matches(existing) {
                blocked.insert(candidate.id)
            }
        }
    }
}

enum EventField: String, CaseIterable, Identifiable {
    case title = "Title", start = "Start", end = "End", source = "Calendar", recurrence = "Recurrence"
    case provider = "Meeting provider"
    var id: Self { self }

    static func ordered(_ stored: String) -> [Self] {
        var seen = Set<Self>()
        let saved = stored.split(separator: ",").compactMap { Self(rawValue: String($0)) }
        return (saved + allCases).filter { seen.insert($0).inserted }
    }

    static func move(_ field: Self, by offset: Int, in stored: String) -> String {
        var fields = ordered(stored)
        if let index = fields.firstIndex(of: field), fields.indices.contains(index + offset) {
            fields.swapAt(index, index + offset)
        }
        return fields.map(\.rawValue).joined(separator: ",")
    }
}

enum MeetingDateFormat: String, CaseIterable {
    case regional = "System region"
    case iso = "YYYY-MM-DD"
    case monthFirst = "MM/DD/YYYY"
    case dayFirst = "DD/MM/YYYY"

    func day(_ date: Date, in zone: TimeZone, weekday: Bool = false) -> String {
        var style = Date.FormatStyle(date: .numeric, time: .omitted)
        style.timeZone = zone
        let day: String
        if self == .regional {
            day = date.formatted(style)
        } else {
            var calendar = Calendar(identifier: .gregorian)
            calendar.timeZone = zone
            let y = calendar.component(.year, from: date)
            let m = calendar.component(.month, from: date)
            let d = calendar.component(.day, from: date)
            switch self {
            case .dayFirst: day = String(format: "%02d/%02d/%04d", d, m, y)
            case .monthFirst: day = String(format: "%02d/%02d/%04d", m, d, y)
            default: day = String(format: "%04d-%02d-%02d", y, m, d)
            }
        }
        guard weekday else { return day }
        var name = Date.FormatStyle().weekday(.wide)
        name.timeZone = zone
        return date.formatted(name) + ", " + day
    }

    func timestamp(_ date: Date, in zone: TimeZone, detailed: Bool = false) -> String {
        var time = Date.FormatStyle().hour().minute()
        time.timeZone = zone
        return day(date, in: zone, weekday: detailed) + " " + date.formatted(detailed ? time.timeZone() : time)
    }

    // Preserve the event's wall clock and reject invalid dates and DST gaps.
    func replacingDay(_ input: String, of date: Date, in zone: TimeZone, preservingTime: Bool = true) -> Date? {
        let text = input.trimmingCharacters(in: .whitespacesAndNewlines)
        let format: Self = text.contains("-") ? .iso : self
        guard format != .regional, text.utf8.count == 10 else { return nil }
        let parts = text.split(separator: format == .iso ? "-" : "/").compactMap { Int($0) }
        guard parts.count == 3 else { return nil }
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = zone
        var components = calendar.dateComponents([.hour, .minute, .second, .nanosecond], from: date)
        if !preservingTime { components = DateComponents(hour: 12, minute: 0) }
        components.year = format == .iso ? parts[0] : parts[2]
        components.month = format == .monthFirst ? parts[0] : parts[1]
        components.day = format == .iso ? parts[2] : (format == .dayFirst ? parts[0] : parts[1])
        guard let year = components.year, (1...9999).contains(year),
              let result = calendar.date(from: components),
              format.day(result, in: zone) == text,
              calendar.component(.hour, from: result) == components.hour,
              calendar.component(.minute, from: result) == components.minute else { return nil }
        return format.day(date, in: zone) == text ? date : result
    }
}

extension ReminderPlan {
    static func applyingDefaults(to events: [Schedule], minutes: [Int]) -> [Schedule] {
        let defaults = Set(minutes.filter { (0...10080).contains($0) })
        return events.map { event in
            var result = event
            result.additionalLeads = Array(Set(event.additionalLeads ?? []).union(defaults)).sorted()
            return result
        }
    }
}
