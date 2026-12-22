import SwiftData
import Contacts
import EventKit
import Foundation
import CoreSpotlight
import AppIntents

@main struct Checks {
    @MainActor static func main() async throws {
        if CommandLine.arguments.count == 4 {
            let directory = URL(fileURLWithPath: CommandLine.arguments[3])
            let store = try ModelContainer(for: Item.self, Folder.self, configurations:
                ModelConfiguration(isStoredInMemoryOnly: true, cloudKitDatabase: .none))
            let context = store.mainContext
            let zone = TimeZone(identifier: "America/Chicago")!
            let zip = try Data(contentsOf: directory.appending(path: "combined.zip"))
            let backup = try WindowsBackup.decode(zip, zone: zone)
            let singleLibrary = try WindowsBackup.decode(Data(contentsOf: directory.appending(path: "library.sqlite3")), zone: zone)
            let singleCalendar = try WindowsBackup.decode(Data(contentsOf: directory.appending(path: "calendar.sqlite3")), zone: zone)
            precondition(backup.trashed.count == 1 && backup.library?.meetings.count == 3)
            precondition(singleLibrary.trashed == backup.trashed && singleCalendar.calendar?.events == backup.calendar?.events)
            let restored = try ModelContainer(for: Item.self, Folder.self, configurations:
                ModelConfiguration(isStoredInMemoryOnly: true, cloudKitDatabase: .none))
            let imported = try backup.library!.merge(into: restored.mainContext, trashed: backup.trashed)
            let repeated = try backup.library!.merge(into: restored.mainContext, trashed: backup.trashed)
            let restoredItems = try ModelContext(restored).fetch(FetchDescriptor<Item>())
            precondition(imported == 3 && repeated == 0 && restoredItems.filter(\.inTrash).count == 1)
            let series = backup.calendar!.events.first!
            precondition(series.frequency == .daily && series.occurrences().count == 3 && series.leads == [15])
            precondition(series.end.timeIntervalSince(series.start) == 4500)
            var damaged = zip
            damaged[zip.count / 2] ^= 1
            precondition((try? WindowsBackup.decode(damaged, zone: zone)) == nil)
            precondition((try? WindowsBackup.decode(Data(zip.prefix(18)), zone: zone)) == nil)
            print("Tagged Windows combined ZIP, standalone SQLite, Trash, recurrence, overnight and corruption passed")
            let event = try CalendarFile.decode(Data(contentsOf: directory.appending(path: "windows.ics")))
            precondition(event.title == "Example, review" && event.link == "https://example.invalid/room")
            precondition(event.end.timeIntervalSince(event.start) == 3600 && event.zone == "UTC")
            print("Tagged Windows overnight ICS → Apple passed")
            let archive = try MeetingArchive.decode(Data(contentsOf: directory.appending(path: "windows.json")))
            let added = try archive.merge(into: context)
            precondition(added == 2)
            try MeetingArchive.export(from: context).write(to: directory.appending(path: "apple.json"))
            let selected = try context.fetch(FetchDescriptor<Item>()).first { $0.folderID != nil }!
            try MeetingArchive.export(from: context, only: selected).write(to: directory.appending(path: "single.json"))
            return
        }
        let daily = EKRecurrenceRule(recurrenceWith: .daily, interval: 1, end: EKRecurrenceEnd(occurrenceCount: 2))
        let weekly = EKRecurrenceRule(recurrenceWith: .weekly, interval: 2, end: EKRecurrenceEnd(occurrenceCount: 10))
        let monthly = EKRecurrenceRule(recurrenceWith: .monthly, interval: 1, end: EKRecurrenceEnd(occurrenceCount: 3))
        let forever = EKRecurrenceRule(recurrenceWith: .weekly, interval: 1, end: nil)
        precondition(CalendarEntry.supportsOccurrenceChange([daily]))
        precondition(CalendarEntry.supportsOccurrenceChange([weekly]))
        precondition(!CalendarEntry.supportsOccurrenceChange([monthly]))
        precondition(!CalendarEntry.supportsOccurrenceChange([forever]))
        precondition(!CalendarEntry.supportsOccurrenceChange([daily, weekly]))
        print("Synthetic EventKit rules distinguish supported finite series and unsupported patterns")
        let person = CNMutableContact()
        person.givenName = "Synthetic"
        person.organizationName = "Excluded organization"
        person.phoneNumbers = [CNLabeledValue(label: nil, value: CNPhoneNumber(stringValue: "5550100"))]
        person.emailAddresses = [CNLabeledValue(label: nil, value: "test@example.invalid" as NSString)]
        let card = SelectedCard(person)
        let other = CNMutableContact()
        other.givenName = "Zoe"
        let cards = [card, SelectedCard(other)]
        precondition(SelectedCard.sorted(cards, query: "EXAMPLE.invalid", by: .name).count == 1)
        precondition(SelectedCard.sorted(cards, query: "", by: .count).first?.displayName == "Zoe")
        let vcard = try SelectedCard.encode([card], fields: .init())
        let parsed = try CNContactVCardSerialization.contacts(with: vcard)
        precondition(parsed.count == 1 && parsed[0].givenName == "Synthetic" && parsed[0].emailAddresses.count == 1)
        precondition(parsed[0].organizationName.isEmpty && parsed[0].phoneNumbers.isEmpty)
        print("Synthetic vCard round trip and exclusion of unselected fields passed")
        let start = Date(timeIntervalSince1970: 1800000000)
        let copy = AccountSnapshot.copy(title: "Synthetic", link: "file:///private", start: start,
                                        end: start.addingTimeInterval(3600), zone: .current)!
        precondition(copy.link.isEmpty && copy.leads.isEmpty && copy.frequency == .once)
        let snapshot = AccountSnapshot(name: "Sample", events: [copy], skipped: 0)
        let decoded = try AppleBackup.decode(JSONEncoder().encode(snapshot.backup))
        precondition(decoded.library == nil && decoded.calendar?.events == [copy])
        print("Account snapshot excludes unsupported links, reminders and library data")
        try checkTransfer()
        let original = URL(fileURLWithPath: CommandLine.arguments[1])
        let before = try Data(contentsOf: original)
        let candidates = try OlderMeeting.read(from: original)
        let after = try Data(contentsOf: original)
        precondition(before == after && candidates.count == 1)
        let previous = try OlderMeeting.read(from: URL(fileURLWithPath: CommandLine.arguments[2]))
        precondition(previous.count == 2 && !previous.contains { $0.name == "Removed" })
        let scratch = try ModelContainer(for: Item.self, Folder.self, configurations:
            ModelConfiguration(isStoredInMemoryOnly: true, cloudKitDatabase: .none))
        let recovery = scratch.mainContext
        try candidates[0].restore(in: recovery)
        try candidates[0].restore(in: recovery)
        let recovered = try recovery.fetch(FetchDescriptor<Item>())
        precondition(recovered.count == 1 && recovered[0].link == "https://example.com/room?pwd=secret")
        recovered[0].isDeleted = true
        try recovery.save()
        try candidates[0].restore(in: recovery)
        let count = try recovery.fetchCount(FetchDescriptor<Item>())
        precondition(count == 1 && recovered[0].inTrash)
        print("Recovery, original store preservation, duplicate and Trash checks passed")
        let oldStore = try ModelContainer(for: Item.self, Folder.self, configurations: ModelConfiguration(url: URL(fileURLWithPath: CommandLine.arguments[2]), cloudKitDatabase: .none))
        let upgraded = try MeetingStore.entities(in: oldStore.mainContext)
        precondition(upgraded.count == 2 && upgraded.contains { $0.name == "Weekly" && $0.folder == "Research" })
        let reopened = ModelContext(oldStore)
        let all = try reopened.fetch(FetchDescriptor<Item>())
        precondition(all.count == 3 && all.contains { $0.inTrash && $0.name == "Removed" })
        let folders = try reopened.fetch(FetchDescriptor<Folder>())
        precondition(Set(folders.compactMap(\.folderID)).count == 3)
        precondition(all.contains { $0.activityId == "original" && $0.link == "https://example.invalid/weekly" && $0.timestamp != nil })
        print("1.2 relationships, distinct folders, Trash exclusion, timestamp, activity and link passed")
        let store = MeetingStore.container
        let context = store.mainContext
        let migrated = try MeetingStore.entities(in: context)
        precondition(migrated.count == 2)
        let id = migrated.first { $0.name == "Team Standup" }!.id
        let item = try MeetingStore.item(for: id, in: context)
        precondition(item.link == "https://example.com/room?pwd=secret" && item.folderID == nil)
        let work = Folder(name: "Work")
        let team = Folder(name: "Team", parentID: work.folderID)
        let tree = FolderTree([work, team])
        precondition(!tree.canMove(work, into: team.folderID))
        precondition(!tree.canMove(team, into: team.folderID))
        context.insert(work)
        context.insert(team)
        item.folderID = team.folderID
        let duplicate = Item(name: "Team Standup", link: "https://example.org")
        context.insert(duplicate)
        try context.save()
        let entries = try MeetingStore.entities(in: ModelContext(store))
        let matches = MeetingEntity.matches(" team  STÁNDUP ", in: entries)
        precondition(matches.count == 2 && Set(matches.map(\.folder)) == ["Meetings", "Work / Team"])
        if #available(macOS 15, *) {
            let attributes = matches.first { $0.id == id }!.attributeSet
            precondition(attributes.title == item.name && attributes.contentDescription == "Work / Team")
            precondition(attributes.contentURL == nil && attributes.url == nil)
        }
        precondition(Item.validatedURL(nil) == nil && Item.validatedURL("javascript:alert()") == nil)
        precondition(Item.validatedURL("https://") == nil && item.url != nil)
        let home = Folder(name: "Home")
        context.insert(home)
        duplicate.folderID = home.folderID
        try context.save()
        try await TestSystem.exerciseIntents()
        MeetingNavigation.shared.requestedID = nil
        duplicate.folder = team
        duplicate.folderID = team.folderID
        try context.save()
        let ambiguous = JoinMeetingIntent()
        ambiguous.meeting = matches.first { $0.id == id }!
        do {
            _ = try await ambiguous.perform()
            fatalError("Indistinguishable choices must never join")
        } catch MeetingError.ambiguous {}
        precondition(TestSystem.opened.isEmpty)

        // Simulate another writer importing an old row and updating a folder.
        let writer = ModelContext(store)
        let remoteFolder = try writer.fetch(FetchDescriptor<Folder>()).first { $0.folderID == home.folderID }!
        remoteFolder.name = "Remote"
        let imported = Item(name: "Imported", link: "https://example.invalid/import")
        imported.meetingID = nil
        imported.folderID = home.folderID
        writer.insert(imported)
        try writer.save()
        let readback = try MeetingStore.entities(in: ModelContext(store))
        let remote = readback.first { $0.name == "Imported" }!
        precondition(remote.folder == "Remote")
        let reread = try MeetingStore.entities(in: ModelContext(store))
        precondition(reread.contains { $0.id == remote.id && $0.folder == "Remote" })
        print("Separate-context import, folder rename and ID backfill passed")
        work.name = "Office"
        item.name = "Renamed"
        try context.save()
        let updated = try MeetingStore.entities(in: context)
        precondition(updated.contains { $0.id == id && $0.name == "Renamed" && $0.folder == "Office / Team" })
        context.delete(item)
        try context.save()
        do {
            _ = try MeetingStore.item(for: id, in: context)
            fatalError("Resolved deleted meeting")
        } catch MeetingError.missing {}
        let stale = OpenMeetingIntent()
        stale.target = ambiguous.meeting
        do {
            _ = try await stale.perform()
            fatalError("Deleted Spotlight result opened")
        } catch MeetingError.missing {}
        do {
            _ = try await ambiguous.perform()
            fatalError("Deleted Siri result opened")
        } catch MeetingError.missing {}
        precondition(TestSystem.opened.isEmpty && MeetingNavigation.shared.requestedID == nil)
        print("Migration, persistence, matching, folders, metadata, URL validation and deletion passed")
    }
}

extension Checks {
    @MainActor static func checkTransfer() throws {
        let store = try ModelContainer(for: Item.self, Folder.self, configurations:
            ModelConfiguration(isStoredInMemoryOnly: true, cloudKitDatabase: .none))
        let context = store.mainContext
        let local = Folder(name: "work")
        context.insert(local)
        try context.save()
        precondition(Item.validatedURL("https://example.org:65536/demo") == nil)
        precondition(Item.validatedURL("https://example.org/a\nb") == nil)
        for (host, service) in [("zoom.us.example.org", "Meeting"), ("us02.zoom.us", "Zoom Meeting"),
                                ("teams.live.com", "Microsoft Teams"), ("demo.webex.com", "Webex")] {
            precondition(Item(name: "Example", link: "https://" + host).service == service)
        }
        let example = try String(contentsOfFile: "../docs/meetings-v1.json", encoding: .utf8)
        for (original, replacement) in [
            ("\"version\": 1", "\"version\": 2"),
            ("https:", "file:"),
            ("10000000-0000-4000-8000-000000000001", "20000000-0000-4000-8000-000000000002"),
            ("30000000-0000-4000-8000-000000000003", "40000000-0000-4000-8000-000000000004"),
            ("\"folderID\": null", "\"folderID\": \"\(UUID())\"")
        ] {
            let bad = example.replacingOccurrences(of: original, with: replacement)
            do {
                _ = try MeetingArchive.decode(Data(bad.utf8)).merge(into: context)
                preconditionFailure("Expected invalid archive for \(original)")
            } catch is MeetingArchive.Failure {}
        }
        let archive = try MeetingArchive.decode(Data(example.utf8))
        let added = try archive.merge(into: context)
        let items = try context.fetch(FetchDescriptor<Item>())
        let folders = try context.fetch(FetchDescriptor<Folder>())
        precondition(added == 2 && items.count == 2 && folders.count == 2)
        precondition(items.first { $0.folder != nil }?.folder?.parentID == local.folderID)
        let root = items.first { $0.folderID == nil }!
        root.isDeleted = true
        try context.save()
        let repeated = try archive.merge(into: context)
        precondition(repeated == 0 && root.inTrash)
        let output = try MeetingArchive.decode(MeetingArchive.export(from: context))
        precondition(output.meetings.count == 1 && output.folders.count == 2)
        precondition(output.meetings.first?.link == archive.meetings.first?.link)
        precondition(output.meetings.first?.id == archive.meetings.first?.id)
        precondition(TestSystem.opened.isEmpty)
        let snapshot = try AppleBackup.snapshot(context: context, library: true, events: [], range: nil)
        let copy = try AppleBackup.decode(JSONEncoder().encode(snapshot))
        let target = try ModelContainer(for: Item.self, Folder.self, configurations:
            ModelConfiguration(isStoredInMemoryOnly: true, cloudKitDatabase: .none))
        let restoredCount = try copy.library!.merge(into: target.mainContext, trashed: copy.trashed)
        let restored = try target.mainContext.fetch(FetchDescriptor<Item>())
        precondition(restoredCount == 2 && restored.filter(\.inTrash).count == 1)
        let second = try copy.library!.merge(into: target.mainContext, trashed: copy.trashed)
        precondition(second == 0 && copy.trashed == [root.meetingID!])
        let cardBytes = Data("BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Example\r\nEND:VCARD\r\n".utf8)
        let payload = try CombinedExport(combinedVersion: 1,
            local: .init(JSONEncoder().encode(copy)), contacts: .init(cardBytes), account: .init(Data("[]".utf8))).encoded()
        let unpacked = try AppleBackup.readMacBackup(payload)
        let single = try AppleBackup.readMacBackup(JSONEncoder().encode(copy.calendar!))
        precondition(single.calendar?.events == [] && single.library == nil)
        precondition(unpacked.cards == cardBytes && unpacked.trashed == copy.trashed && unpacked.accountData == Data("[]".utf8))
        var damaged = try JSONSerialization.jsonObject(with: payload) as! [String: Any]
        var part = damaged["contacts"] as! [String: Any]
        part["bytes"] = Data("changed".utf8).base64EncodedString()
        damaged["contacts"] = part
        let bad = try JSONSerialization.data(withJSONObject: damaged)
        precondition((try? CombinedExport.unpack(bad)) == nil)
        let previous = AppleBackup(id: UUID(), backupVersion: 1, library: copy.library,
            trashed: copy.trashed, calendar: CalendarBackup(calendarVersion: 1, events: [
                Schedule(title: "Previous", start: Date(), end: Date().addingTimeInterval(600), zone: "UTC")
            ]))
        var writes = [[Schedule]]()
        do {
            try copy.replace(previous: previous, writeCalendar: { writes.append($0) },
                writeLibrary: { _, _ in throw MeetingArchive.Failure.conflict })
            preconditionFailure("Expected a failed library commit")
        } catch MeetingArchive.Failure.conflict {}
        precondition(writes == [[], previous.calendar!.events])
        do {
            try copy.replace(previous: previous, writeCalendar: { _ in throw MeetingArchive.Failure.invalid },
                writeLibrary: { _, _ in preconditionFailure("Calendar failure must leave the library alone") })
        } catch MeetingArchive.Failure.invalid {}
        print("Combined replacement rolls back the calendar on a failed library write")
        let stale = Item(name: "Replace me", link: "https://example.invalid/old")
        target.mainContext.insert(stale)
        do {
            try copy.library!.replaceLocal(in: target, trashed: copy.trashed)
            preconditionFailure("Replacement must not overwrite unsaved edits")
        } catch MeetingArchive.Failure.conflict {}
        try target.mainContext.save()
        do {
            try copy.library!.replaceLocal(in: target, trashed: [UUID()])
            preconditionFailure("Invalid Trash references must abort replacement")
        } catch MeetingArchive.Failure.invalid {}
        let intact = try ModelContext(target).fetch(FetchDescriptor<Item>())
        precondition(intact.contains { $0.title == "Replace me" })
        try copy.library!.replaceLocal(in: target, trashed: copy.trashed)
        let after = try ModelContext(target).fetch(FetchDescriptor<Item>())
        precondition(after.count == 2 && after.filter(\.inTrash).count == 1 && !after.contains { $0.title == "Replace me" })
        print("Combined account and local data, checksum failure and local replacement passed")
        try checkContactEditing()
        print("Selective backup preserves Trash and skips existing IDs")
        print("JSON validation, folder merge, repeat import, Trash and link round trip passed")
    }

    static func checkContactEditing() throws {
        let card = CNMutableContact()
        card.givenName = "Ann"
        card.familyName = "Lee"
        card.imageData = Data([0xFF, 0xD8, 0xFF, 0x01])
        card.emailAddresses = [CNLabeledValue(label: CNLabelWork, value: "ann@work.example" as NSString),
                               CNLabeledValue(label: "Club", value: "ann@club.example" as NSString)]
        card.phoneNumbers = [CNLabeledValue(label: CNLabelPhoneNumberMobile, value: CNPhoneNumber(stringValue: "555-0100"))]
        let keptEmail = card.emailAddresses[0].identifier
        let original = ContactDraft(card)
        precondition(original.emails.map(\.label) == [ContactDraft.display(CNLabelWork), "Club"])
        var draft = original
        precondition(draft.changes(from: original).isEmpty && draft.sameContent(as: ContactDraft(card)))
        draft.familyName = "Lee-Park"
        draft.emails.remove(at: 1)
        draft.phones[0].label = ContactDraft.display(CNLabelHome)
        draft.urls.append(ContactEntry(label: "Portfolio", value: "https://ann.example"))
        draft.addresses.append(AddressEntry(label: ContactDraft.display(CNLabelHome), street: "1 Main St", city: "Springfield"))
        draft.birthday = "1990-04-21"
        precondition(draft.changes(from: original) == ["Last name", "Birthday", "Email addresses", "Phone numbers", "Addresses", "URLs"])
        try draft.apply(to: card)
        precondition(card.familyName == "Lee-Park" && card.imageData == Data([0xFF, 0xD8, 0xFF, 0x01]))
        precondition(card.emailAddresses.count == 1 && card.emailAddresses[0].identifier == keptEmail)
        precondition(card.emailAddresses[0].label == CNLabelWork)
        precondition(card.phoneNumbers[0].label == CNLabelHome && card.phoneNumbers[0].value.stringValue == "555-0100")
        precondition(card.urlAddresses[0].label == "Portfolio" && card.postalAddresses[0].value.city == "Springfield")
        precondition(card.birthday?.year == 1990 && card.birthday?.month == 4 && card.birthday?.day == 21)
        precondition(ContactDraft(card).birthday == "1990-04-21")
        for bad in ["1990-02-30", "04/21/1990", "1990-13-01"] {
            draft.birthday = bad
            precondition((try? draft.birthdayComponents()) == nil)
        }
        draft.birthday = "--04-21"
        let partial = try draft.birthdayComponents()
        precondition(partial?.year == nil && partial?.month == 4)
        precondition(!ContactDraft(card).sameContent(as: original))
        let postal = CNMutablePostalAddress()
        postal.city = "London"
        postal.subLocality = "Westminster"
        postal.isoCountryCode = "GB"
        card.postalAddresses = [CNLabeledValue(label: "Temporary", value: postal)]
        var cityEdit = ContactDraft(card)
        cityEdit.addresses[0].city = "Manchester"
        try cityEdit.apply(to: card)
        precondition(card.postalAddresses[0].value.subLocality == "Westminster")
        precondition(card.postalAddresses[0].value.isoCountryCode == "GB")
        precondition(card.postalAddresses[0].value.city == "Manchester")
        print("Contact editing keeps photos and unchanged entries, maps labels and rejects bad birthdays")
    }
}
