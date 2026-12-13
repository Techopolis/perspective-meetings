import Foundation
import SwiftData

@Model
final class Folder {
    @Relationship(inverse: \Item.folder)
    var items: [Item]? = []
    var isSystemFolder: Bool = false
    var folderID: UUID?
    var name: String?
    var title: String { name ?? "Untitled" }
    var parentID: UUID?

    init(name: String, parentID: UUID? = nil) {
        folderID = UUID()
        self.name = name
        self.parentID = parentID
    }
}

struct FolderTree {
    private let byID: [UUID: Folder]

    init(_ folders: [Folder]) {
        byID = Dictionary(folders.compactMap { folder in folder.folderID.map { ($0, folder) } }, uniquingKeysWith: { first, _ in first })
    }

    // Orphans and cycles from concurrent sync must remain reachable at the root.
    func ancestors(_ id: UUID?) -> [Folder] {
        var result = [Folder]()
        var seen = Set<UUID>()
        var cursor = id
        while let key = cursor, let folder = byID[key] {
            guard seen.insert(key).inserted else { return [] }
            result.append(folder)
            cursor = folder.parentID
        }
        return result
    }

    func path(_ id: UUID?) -> String {
        let names = ancestors(id).reversed().map(\.title)
        return names.isEmpty ? "Meetings" : names.joined(separator: " / ")
    }

    func canMove(_ folder: Folder, into destination: UUID?) -> Bool {
        guard let destination else { return true }
        let chain = ancestors(destination)
        return !chain.isEmpty && !chain.contains { $0.folderID == folder.folderID }
    }
}
