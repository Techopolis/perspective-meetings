import SwiftData
import Foundation
import CoreSpotlight
import AppIntents

@main struct Checks {
    @MainActor static func main() async throws {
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
        print("JSON validation, folder merge, repeat import, Trash and link round trip passed")
    }
}
