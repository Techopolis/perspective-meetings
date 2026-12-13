import Foundation
import SwiftData
@main struct Seed12 {
    @MainActor static func main() throws {
        let store = try ModelContainer(for: Item.self, Folder.self, configurations: ModelConfiguration(url: URL(fileURLWithPath: CommandLine.arguments[1]), cloudKitDatabase: .none))
        let context = store.mainContext
        let folder = Folder(name: "Research")
        let other = Folder(name: "Planning")
        let trash = Folder.createTrashFolder(modelContext: context)
        context.insert(folder)
        context.insert(other)
        let saved = Item(name: "Weekly", link: "https://example.invalid/weekly")
        context.insert(saved)
        saved.activityId = "original"
        folder.addItem(saved)
        let removed = Item(name: "Removed")
        context.insert(removed)
        trash.addItem(removed)
        removed.isDeleted = true
        context.insert(Item(name: "Ungrouped"))
        try context.save()
    }
}
