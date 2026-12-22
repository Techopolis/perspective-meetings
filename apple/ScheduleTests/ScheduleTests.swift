import Foundation
import Testing

@testable import ScheduleCore

@Test(arguments: [(3, 7, 23), (10, 31, 25)])
func daylightSaving(month: Int, day: Int, hours: Int) throws {
    var calendar = Calendar(identifier: .gregorian)
    calendar.timeZone = try #require(TimeZone(identifier: "America/Chicago"))
    let date = try #require(calendar.date(from: DateComponents(year: 2026, month: month, day: day, hour: 9)))
    let event = Schedule(
        title: "Test", start: date, end: date.addingTimeInterval(3600),
        zone: calendar.timeZone.identifier, frequency: .daily, count: 3, lead: 5)
    let dates = event.occurrences()
    #expect(dates.count == 3)
    #expect(dates[1].start.timeIntervalSince(date) == Double(hours * 3600))
    #expect(dates.allSatisfy { calendar.component(.hour, from: $0.start) == 9 })
    #expect(Schedule.reminders([event], now: date).count == 2)
    #expect(Set(dates.map(\.reminderID)).count == 3)
}

@Test func overnightAndTransfer() throws {
    let date = Date(timeIntervalSince1970: 86400 - 60)
    var event = Schedule(
        title: String(repeating: "Weekly, 🌞;", count: 18), link: "https://example.invalid/?p=1%20a",
        start: date, end: date.addingTimeInterval(3600), zone: "UTC")
    let data = CalendarFile.encode(event)
    let copy = try CalendarFile.decode(data)
    #expect(copy.matches(event))
    #expect(copy.title == event.title && copy.link == event.link && copy.end == event.end)
    #expect(throws: CalendarFile.Failure.self) { try CalendarFile.decode(data + data) }
    var calendar = Calendar(identifier: .gregorian)
    calendar.timeZone = .gmt
    #expect(event.overlaps(Period.day.range(event.end, in: calendar)))
    #expect(!event.overlaps(DateInterval(start: event.end, duration: 60)))
    event.frequency = .weekly
    #expect(event.occurrences().last?.start == date.addingTimeInterval(604800))
}

@Test func additiveRecovery() throws {
    let event = Schedule(title: "Synthetic", start: Date(), end: Date().addingTimeInterval(60), zone: "UTC")
    let backup = CalendarBackup(calendarVersion: 1, events: [event])
    let restored = try JSONDecoder().decode(CalendarBackup.self, from: JSONEncoder().encode(backup))
    #expect(try restored.additions(to: []) == [event])
    #expect(try restored.additions(to: [event]).isEmpty)
    var other = event
    other.id = UUID()
    #expect(try restored.additions(to: [other]).isEmpty)
    #expect(throws: CocoaError.self) { try CalendarBackup(calendarVersion: 2, events: [event]).additions(to: []) }
}

@Test func rangeBoundariesAndReminderEdits() throws {
    var calendar = Calendar(identifier: .gregorian)
    calendar.timeZone = try #require(TimeZone(identifier: "America/Chicago"))
    let day = try #require(calendar.date(from: DateComponents(year: 2026, month: 3, day: 8)))
    #expect(Period.day.range(day, in: calendar).duration == 23 * 3600)
    for (period, days) in [(Period.week, 7), (.agenda, 30), (.month, 31)] {
        let interval = period.range(day, in: calendar)
        #expect(calendar.dateComponents([.day], from: interval.start, to: interval.end).day == days)
    }
    var event = Schedule(title: "Demo", start: day, end: day.addingTimeInterval(600), zone: "UTC", lead: 5)
    let id = event.reminderID
    #expect(event.fire == day.addingTimeInterval(-300))
    event.lead = 10
    #expect(event.reminderID == id)
    #expect(Schedule.reminders([event], now: day.addingTimeInterval(-601)).count == 1)
    event.lead = -1
    #expect(Schedule.reminders([event], now: .distantPast).isEmpty)
    event.zone = "Invalid"
    #expect(!event.valid)
}

@Test func recoveryAvoidsDuplicateOccurrences() throws {
    let start = Date(timeIntervalSince1970: 1_800_000_000)
    let series = Schedule(
        title: "Synthetic", start: start, end: start.addingTimeInterval(1200),
        zone: "UTC", frequency: .daily, count: 5)
    var single = try #require(series.occurrences().last)
    single.frequency = .once
    single.id = UUID()
    let archive = CalendarBackup(calendarVersion: 1, events: [single])
    #expect(try archive.additions(to: [series]).isEmpty)
}

@Test func splitSeriesAndExceptions() throws {
    let date = Date(timeIntervalSince1970: 1_800_000_000)
    var series = Schedule(
        title: "Demo", start: date, end: date.addingTimeInterval(900), zone: "UTC",
        frequency: .weekly, count: 366, repeatInterval: 30)
    let all = series.occurrences()
    #expect(all.count == 366)
    #expect(all[1].start.timeIntervalSince(date) == 30 * 604800)
    let except = try #require(series.retainingOthers(than: all[4], scope: .single))
    #expect(except.occurrences().count == 365)
    let past = try #require(except.retainingOthers(than: all[2], scope: .following))
    #expect(past.occurrences().map(\.start) == all.prefix(2).map(\.start))
    let future = except.draft(for: all[2], scope: .following)
    #expect(future.occurrences().count == 363)
    #expect(!future.occurrences().contains { $0.start == all[4].start })
    #expect(series.draft(for: all[10], scope: .single).occurrences().count == 1)
    series.repeatInterval = 31
    #expect(!series.valid)
}

@Test func multipleLeadsSnoozeDismissAndExpiry() throws {
    let now = Date(timeIntervalSince1970: 1_800_000_000)
    let event = Schedule(
        title: "Demo", start: now.addingTimeInterval(600), end: now.addingTimeInterval(3600),
        zone: "UTC", lead: 15, additionalLeads: [15, 5, 0])
    let plan = ReminderPlan(events: [event, event], decisions: [:], now: now)
    #expect(plan.due.count == 1)
    #expect(Set(plan.upcoming.map(\.id)).count == 2)
    let wake = now.addingTimeInterval(300)
    let snooze = ReminderPlan.Decision(snoozeUntil: wake, expires: event.end)
    let state = [event.reminderID: snooze]
    let later = ReminderPlan(events: [event], decisions: state, now: now)
    #expect(later.due.isEmpty)
    #expect(later.upcoming.map(\.time) == [wake, event.start])
    #expect(ReminderPlan(events: [event], decisions: state, now: wake).due.count == 1)
    let dismissed = ReminderPlan(
        events: [event], decisions: [event.reminderID: .init(expires: event.end)], now: now)
    #expect(dismissed.due.isEmpty && dismissed.upcoming.isEmpty)
    #expect(ReminderPlan(events: [event], decisions: state, now: event.end).live.isEmpty)
}

@Test func backupIncludesEntireOverlappingSeries() throws {
    let start = Date(timeIntervalSince1970: 1_800_000_000)
    let series = Schedule(
        title: "Demo", start: start, end: start.addingTimeInterval(600),
        zone: "UTC", frequency: .daily, count: 10)
    let inside = DateInterval(start: start.addingTimeInterval(86430), duration: 90)
    #expect(CalendarBackup.snapshot([series], during: inside).events == [series])
    #expect(
        CalendarBackup.snapshot([series], during: DateInterval(start: series.end, duration: 60)).events.isEmpty)
}

@Test func importZonedRecurrence() throws {
    let fixture = """
        BEGIN:VCALENDAR
        VERSION:2.0
        BEGIN:VEVENT
        SUMMARY:Synthetic
        DTSTART;TZID=America/Chicago:20260307T090000
        DTEND;TZID=America/Chicago:20260307T093000
        RRULE:FREQ=DAILY;COUNT=4;INTERVAL=1
        END:VEVENT
        END:VCALENDAR
        """
    let event = try CalendarFile.decode(Data(fixture.utf8))
    #expect(event.occurrences().count == 4)
    #expect(event.occurrences()[1].start.timeIntervalSince(event.start) == 23 * 3600)
    for bad in ["COUNT=367", "UNTIL=20271201", "COUNT=2;BYDAY=MO"] {
        let data = Data(fixture.replacingOccurrences(of: "COUNT=4", with: bad).utf8)
        #expect(throws: CalendarFile.Failure.self) { try CalendarFile.decode(data) }
    }
}

@Test func publishedCalendarOnly() throws {
    let event = Schedule(title: "Review", start: Date(), end: Date().addingTimeInterval(3600), zone: "UTC")
    let text = String(decoding: CalendarFile.encode(event), as: UTF8.self)
    for method in ["REQUEST", "CANCEL", "REPLY", "PUBLISH\r\nMETHOD:PUBLISH"] {
        let file = text.replacingOccurrences(of: "BEGIN:VEVENT", with: "METHOD:\(method)\r\nBEGIN:VEVENT")
        #expect(throws: CalendarFile.Failure.self) { try CalendarFile.decode(Data(file.utf8)) }
    }
}

@Test func inclusiveEventSearchAndSeriesGrouping() throws {
    var calendar = Calendar(identifier: .gregorian)
    calendar.timeZone = try #require(TimeZone(identifier: "America/Chicago"))
    let first = try #require(calendar.date(from: DateComponents(year: 2026, month: 3, day: 7, hour: 18)))
    let last = try #require(calendar.date(byAdding: .day, value: 1, to: first))
    let range = try #require(EventListing.inclusiveRange(first: first, last: last, calendar: calendar))
    #expect(range.duration == 47 * 3600)
    #expect(EventListing.inclusiveRange(first: last, last: first, calendar: calendar) == nil)
    let tooLate = try #require(calendar.date(byAdding: .day, value: 366, to: first))
    #expect(EventListing.inclusiveRange(first: first, last: tooLate, calendar: calendar) == nil)
    let events = [1, 2, 3, 4, 5]
    let id: (Int) -> String? = { $0 == 1 ? nil : String($0 % 2) }
    #expect(EventListing.series.filter(events, seriesID: id) == [2, 3])
    #expect(EventListing.occurrences.filter(events, seriesID: id) == [2, 3, 4, 5])
    #expect(EventListing.search.filter(events, seriesID: id) == events)
}

@Test func recoverySkipsAccountDuplicatesAcrossMonths() throws {
    let start = try Date("2026-01-31T23:30:00Z", strategy: .iso8601)
    var calendar = Calendar(identifier: .gregorian)
    calendar.timeZone = try #require(TimeZone(identifier: "UTC"))
    let series = Schedule(title: "Review", link: "https://example.invalid/room", start: start,
                          end: start.addingTimeInterval(3600), zone: "UTC", frequency: .daily, count: 3)
    let unrelated = Schedule(title: "Other", start: start, end: series.end, zone: "UTC")
    var conflicts = RecoveryConflicts([series, unrelated], calendar: calendar)
    #expect(conflicts.months.count == 2)
    var account = series.occurrences()[1]
    account.title = "Different title"
    account.start.addTimeInterval(0.5)
    conflicts.check(account)
    #expect(conflicts.blocked == [series.id])
    account.link = ""
    account.start = start
    account.title = "OTHER"
    conflicts.check(account)
    #expect(conflicts.blocked == [series.id, unrelated.id])
}

@Test func fieldOrderSurvivesPartialAndRepeatedSettings() {
    let original = EventField.ordered("End,End,Unknown,Title")
    #expect(original.prefix(2) == [.end, .title])
    #expect(Set(original) == Set(EventField.allCases))
    #expect(original.count == EventField.allCases.count)
    let moved = EventField.move(.title, by: -1, in: "End,Title")
    #expect(EventField.ordered(moved).first == .title)
    #expect(EventField.move(.title, by: -1, in: moved) == moved)
}

@Test func emailInvitationIsAStandardRequest() throws {
    let start = Date(timeIntervalSince1970: 1_800_000_000)
    let event = Schedule(title: "Team; sync, weekly", link: "https://zoom.us/j/123?pwd=abc", start: start,
                         end: start.addingTimeInterval(3600), zone: "America/Chicago")
    let data = CalendarFile.invitation(event, organizer: "Host Person <host@example.com>",
                                       attendees: ["Ann Lee <ann@example.com>", "bob@example.com", "HOST@example.com"])
    let text = String(decoding: data, as: UTF8.self).replacingOccurrences(of: "\r\n ", with: "")
    let lines = text.components(separatedBy: "\r\n")
    #expect(lines.contains("METHOD:REQUEST"))
    #expect(lines.contains("ORGANIZER;CN=\"Host Person\":mailto:host@example.com"))
    #expect(lines.contains("ATTENDEE;CN=\"Ann Lee\";ROLE=REQ-PARTICIPANT;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:ann@example.com"))
    #expect(lines.contains("ATTENDEE;ROLE=REQ-PARTICIPANT;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:bob@example.com"))
    #expect(lines.filter { $0.hasPrefix("ATTENDEE") }.count == 2)
    #expect(lines.contains("SUMMARY:Team\\; sync\\, weekly"))
    #expect(lines.contains("DTSTART:20270115T080000Z"))
    #expect(lines.contains("URL:https://zoom.us/j/123?pwd=abc"))
    #expect(String(decoding: data, as: UTF8.self).components(separatedBy: "\r\n").allSatisfy { $0.utf8.count <= 75 })
}

@Test func invitationAddresses() {
    #expect(InvitationAddress("Ann Lee <ann@example.com>") == InvitationAddress("Ann Lee <ann@example.com>"))
    #expect(InvitationAddress("Ann Lee <ann@example.com>").email == "ann@example.com")
    #expect(InvitationAddress("Ann Lee <ann@example.com>").name == "Ann Lee")
    #expect(InvitationAddress(" bob@example.com ").email == "bob@example.com")
    #expect(InvitationAddress.valid("bob@example.com"))
    #expect(!InvitationAddress.valid("bob example.com"))
    #expect(!InvitationAddress.valid("bob@"))
}

@Test func rejectUnsafeInvitationRecipients() {
    let event = Schedule(title: "Test", start: Date(), end: Date().addingTimeInterval(600), zone: "UTC")
    for value in ["person@example.com\r\nATTENDEE:mailto:other", "name@example.com?bcc=extra",
                  "me%0d%0a@example.com", "me\u{0}@example.com", "a,b@example.com"] {
        #expect(!InvitationAddress.valid(value))
        #expect(CalendarFile.invitation(event, organizer: "user@example.com", attendees: [value]).isEmpty)
    }
    #expect(InvitationAddress.valid("demo+meeting@example.com"))
}
