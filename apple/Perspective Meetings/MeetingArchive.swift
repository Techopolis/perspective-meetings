import Foundation
import SwiftData

struct MeetingArchive: Codable, Sendable {
    struct Group: Codable, Sendable {
        let id: UUID
        let name: String
        let parentID: UUID?
    }

    struct Meeting: Codable, Sendable {
        let id: UUID
        let name: String
        let link: String
        let folderID: UUID?
    }

    enum Failure: LocalizedError {
        case version, invalid, size, link, conflict

        var errorDescription: String? {
            switch self {
            case .version: "This file uses an unsupported meeting format. Choose a version 1 JSON export."
            case .invalid: "Check the meeting names, IDs and folder structure in the JSON file."
            case .size: "Meeting files must be 10 MB or smaller."
            case .link: "A meeting link is invalid. Correct it before transferring meetings."
            case .conflict: "A folder ID conflicts with a system folder. No meetings were imported."
            }
        }
    }

    static let limit = 10_000_000
    let version: Int
    let folders: [Group]
    let meetings: [Meeting]

    static func decode(_ data: Data) throws -> Self {
        guard data.count <= limit else { throw Failure.size }
        let archive = try JSONDecoder().decode(Self.self, from: data)
        return try archive.validated()
    }

    // Process parents first, even when another client writes children first.
    private func validated() throws -> Self {
        guard version == 1 else { throw Failure.version }
        let ids = Set(folders.map(\.id))
        guard ids.count == folders.count, Set(meetings.map(\.id)).count == meetings.count,
              folders.allSatisfy({ !$0.name.trimmed.isEmpty }) else { throw Failure.invalid }
        let children = Dictionary(grouping: folders, by: \.parentID)
        var ordered = children[nil] ?? []
        var index = 0
        while index < ordered.count {
            ordered += children[ordered[index].id] ?? []
            index += 1
        }
        guard ordered.count == folders.count else { throw Failure.invalid }
        for meeting in meetings {
            guard !meeting.name.trimmed.isEmpty, meeting.folderID.map(ids.contains) ?? true else {
                throw Failure.invalid
            }
            guard Item.validatedURL(meeting.link) != nil else { throw Failure.link }
        }
        return Self(version: version, folders: ordered, meetings: meetings)
    }

    @MainActor static func export(from context: ModelContext) throws -> Data {
        _ = try MeetingStore.entities(in: context) // Assign stable IDs to pre-upgrade records.
        let folders = try context.fetch(FetchDescriptor<Folder>()).filter { !$0.isSystemFolder }
        let tree = FolderTree(folders)
        let groups = try folders.map { folder in
            guard let id = folder.folderID else { throw Failure.invalid }
            return Group(id: id, name: folder.title, parentID: tree.ancestors(id).dropFirst().first?.folderID)
        }
        let meetings = try context.fetch(FetchDescriptor<Item>()).filter { !$0.inTrash }.map { item in
            guard let id = item.meetingID else { throw Failure.invalid }
            return Meeting(id: id, name: item.title, link: item.link ?? "",
                           folderID: tree.ancestors(item.folderID).first?.folderID)
        }
        let archive = try Self(version: 1, folders: groups, meetings: meetings).validated()
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
        let data = try encoder.encode(archive)
        guard data.count <= limit else { throw Failure.size }
        return data
    }

    private struct FolderKey: Hashable {
        let parent: UUID?
        let name: String
    }

    @MainActor func merge(into context: ModelContext) throws -> Int {
        let archive = try validated()
        let existing = try context.fetch(FetchDescriptor<Folder>())
        let known = Set(try context.fetch(FetchDescriptor<Item>()).compactMap(\.meetingID))
        var byID = [UUID: Folder]()
        var siblings = [FolderKey: Folder]()
        for folder in existing {
            guard let id = folder.folderID else { continue }
            byID[id] = folder
            if !folder.isSystemFolder {
                siblings[FolderKey(parent: folder.parentID, name: folder.title.searchKey)] = folder
            }
        }
        guard !folders.contains(where: { byID[$0.id]?.isSystemFolder == true }) else { throw Failure.conflict }
        var resolved = [UUID: Folder]()
        for group in archive.folders {
            let parent = group.parentID.flatMap { resolved[$0]?.folderID }
            let key = FolderKey(parent: parent, name: group.name.searchKey)
            if let local = byID[group.id] ?? siblings[key] {
                resolved[group.id] = local
            } else {
                let folder = Folder(name: group.name.trimmed, parentID: parent)
                folder.folderID = group.id
                context.insert(folder)
                siblings[key] = folder
                resolved[group.id] = folder
            }
        }
        var added = 0
        for meeting in meetings where !known.contains(meeting.id) {
            let item = Item(name: meeting.name.trimmed, link: meeting.link)
            item.meetingID = meeting.id
            context.insert(item)
            item.folder = meeting.folderID.flatMap { resolved[$0] }
            item.folderID = item.folder?.folderID
            added += 1
        }
        do { try context.save() }
        catch { context.rollback(); throw error }
        return added
    }
}
