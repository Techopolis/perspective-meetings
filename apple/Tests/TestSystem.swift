import SwiftData
import AppIntents
import Foundation

// Only compiled by test harnesses. No CloudKit account or external URL opener.
@MainActor enum TestSystem {
    static var configuration: ModelConfiguration {
#if os(macOS)
        ModelConfiguration(url: URL(fileURLWithPath: CommandLine.arguments[1]), cloudKitDatabase: .none)
#else
        ModelConfiguration(cloudKitDatabase: .none)
#endif
    }

    static var opened: [URL] = []
    static var selection: String?
    static var prompts = 0

    static func choose(_ choices: [MeetingEntity]) throws -> MeetingEntity {
        precondition(choices.count == 2 && Set(choices.map(\.folder)) == ["Home", "Work / Team"])
        prompts += 1
        guard let match = choices.first(where: { $0.folder == selection }) else { throw CancellationError() }
        return match
    }

    static func exerciseIntents() async throws {
        let query = MeetingQuery()
        let matches = try await query.entities(matching: " team STÁNDUP ")
        precondition(matches.count == 2)
        let home = matches.first { $0.folder == "Home" }!
        let work = matches.first { $0.folder == "Work / Team" }!
        let resolved = try await query.entities(for: [work.id, home.id])
        precondition(resolved.map(\.id) == [work.id, home.id])
        let join = JoinMeetingIntent()
        join.meeting = work
        selection = "Home"
        _ = try await join.perform()
        join.meeting = home
        selection = "Work / Team"
        _ = try await join.perform()
        selection = nil
        do {
            _ = try await join.perform()
            fatalError("Cancellation was ignored")
        } catch is CancellationError {}
        precondition(prompts == 3)
        precondition(opened.map(\.absoluteString) == ["https://example.org", "https://example.com/room?pwd=secret"])
        opened.removeAll()
        print("Both duplicate selections and cancellation passed")
        let show = OpenMeetingIntent()
        for entity in [home, work] {
            show.target = entity
            _ = try await show.perform()
            precondition(MeetingNavigation.shared.requestedID == entity.id && opened.isEmpty)
        }
        print("Both OpenIntent routes passed without opening URLs")
    }
}
