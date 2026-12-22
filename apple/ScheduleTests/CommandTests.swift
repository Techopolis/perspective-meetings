import SwiftUI
import Testing

@testable import ScheduleCore

@Test func uniqueShortcuts() {
    let commands = MeetingCommand.allCases
    let keys = commands.map { "\($0.binding.modifiers.rawValue):\($0.binding.key.character)" }
    #expect(Set(keys).count == commands.count)
    #expect(Set(commands.map(\.shortcut)).count == commands.count)
    #expect(commands.allSatisfy { !$0.rawValue.isEmpty })
}

@Test func windowsEquivalentShortcuts() {
    #expect(MeetingCommand.search.shortcut == "Command-E")
    #expect(MeetingCommand.edit.shortcut == "Command-Shift-M")
    #expect(MeetingCommand.join.shortcut == "Command-J")
    #expect(MeetingCommand.schedule.shortcut == "Command-Shift-L")
    #expect(MeetingCommand.findEvents.shortcut == "Command-Option-F")
    #expect(MeetingCommand.recurringEvents.shortcut == "Command-Shift-K")
    #expect(MeetingCommand.exportEvent.shortcut == "Command-Shift-I")
    #expect(MeetingCommand.agenda.shortcut == "Command-Shift-C")
    #expect(MeetingCommand.palette.shortcut == "Command-Shift-P")
    #expect(MeetingCommand.help.binding.key.character == Character("\u{F704}"))
    #expect(MeetingCommand.refresh.binding.key.character == Character("\u{F708}"))
    #expect(MeetingCommand.status.binding.key.character == Character("\u{F709}"))
}

@Test func supportDraftIsReviewable() {
    var draft = SupportDraft()
    #expect(!draft.ready)
    draft.summary = "Help\r\nwith calendars"
    draft.message = "   "
    #expect(!draft.ready)
    draft.message = String(repeating: "Long text & + ? ", count: 300)
    #expect(draft.ready)
    #expect(draft.subject.hasSuffix("Help with calendars"))
    #expect(!draft.subject.contains("\n"))
    #expect(draft.preview.contains(draft.message))
    #expect(!draft.preview.contains("Reply to"))
    draft.reader = "VoiceOver"
    #expect(draft.preview.contains("VoiceOver"))
    #expect(MeetingCommand.support.shortcut == "Command-Option-F2")
}

@Test func clipboardDecisions() {
    let link = "https://example.org/meeting"
    #expect(MeetingPasteMode.manual.decision(candidate: link, previous: nil, current: "") == .ignore)
    #expect(MeetingPasteMode.ask.decision(candidate: link, previous: nil, current: "") == .ask)
    #expect(MeetingPasteMode.automatic.decision(candidate: link, previous: nil, current: "") == .fill)
    #expect(MeetingPasteMode.automatic.decision(candidate: link, previous: nil, current: " ") == .ask)
    #expect(MeetingPasteMode.automatic.decision(candidate: link, previous: link, current: "") == .ignore)
    #expect(MeetingPasteMode.ask.decision(candidate: link, previous: nil, current: link) == .ignore)
}

@Test func calendarDateFormats() throws {
    let chicago = try #require(TimeZone(identifier: "America/Chicago"))
    let utc = try #require(TimeZone(secondsFromGMT: 0))
    let iso = ISO8601DateFormatter()
    let date = try #require(iso.date(from: "2024-03-01T02:30:00Z"))
    #expect(MeetingDateFormat.iso.day(date, in: chicago) == "2024-02-29")
    #expect(MeetingDateFormat.iso.day(date, in: utc) == "2024-03-01")
    #expect(MeetingDateFormat.monthFirst.day(date, in: chicago) == "02/29/2024")
    #expect(MeetingDateFormat.dayFirst.day(date, in: chicago) == "29/02/2024")
    for format in MeetingDateFormat.allCases {
        #expect(format.replacingDay("2024-02-29", of: date, in: chicago) == date)
        #expect(format.replacingDay("2025-02-29", of: date, in: chicago) == nil)
        #expect(format.replacingDay("2024-13-01", of: date, in: chicago) == nil)
    }
    let next = iso.date(from: "2024-04-02T01:30:00Z")
    #expect(MeetingDateFormat.dayFirst.replacingDay("01/04/2024", of: date, in: chicago) == next)
    #expect(MeetingDateFormat.monthFirst.replacingDay("04/01/2024", of: date, in: chicago) == next)
    let early = try #require(iso.date(from: "2024-03-09T08:30:00Z"))
    let day = try #require(MeetingDateFormat.iso.replacingDay("2024-03-10", of: early, in: chicago, preservingTime: false))
    #expect(MeetingDateFormat.iso.day(day, in: chicago) == "2024-03-10")
    #expect(MeetingDateFormat.iso.replacingDay("2024-03-10", of: early, in: chicago) == nil)
}

@Test func automaticRemindersPreserveExplicitLeads() {
    let now = Date()
    let event = Schedule(title: "Test", start: now.addingTimeInterval(600), end: now.addingTimeInterval(3600), zone: "UTC", lead: 5)
    #expect(event.leads == [5])
    let plan = ReminderPlan(events: [event], decisions: [:], now: now, defaults: [15, 5, 15, -1, 10081])
    #expect(plan.due.count == 1)
    #expect(plan.upcoming.count == 1)
}

@Test func automaticAndExplicitRemindersDoNotInvalidateSeries() {
    let now = Date()
    let event = Schedule(title: "Standup", start: now.addingTimeInterval(7200),
                         end: now.addingTimeInterval(10800), zone: "UTC", lead: 0,
                         additionalLeads: Array(1...16))
    let plan = ReminderPlan(events: [event], decisions: [:], now: now, defaults: Array(16...32))
    #expect(plan.live[event.reminderID] == event)
    #expect(plan.upcoming.count == 33)
    #expect(Set(plan.upcoming.map(\.id)).count == 33)
}
