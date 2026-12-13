import SwiftData
import Foundation

@main struct Seed {
    @MainActor static func main() throws {
        let config = ModelConfiguration(url: URL(fileURLWithPath: CommandLine.arguments[1]), cloudKitDatabase: .none)
        let store = try ModelContainer(for: Item.self, configurations: config)
        store.mainContext.insert(Item(name: "Team Standup", link: "https://example.com/room?pwd=secret"))
        store.mainContext.insert(Item(name: nil, link: nil))
        try store.mainContext.save()
    }
}
