//
//  PerspectiveMeetingsWidget.swift
//  PerspectiveMeetingsWidget
//
//  Created by Michael Doise on 3/10/25.
//

import WidgetKit
import SwiftUI
import SwiftData

struct Provider: TimelineProvider {
    func placeholder(in context: Context) -> SimpleEntry {
        SimpleEntry(date: Date(), meetings: [
            MeetingWidgetItem(name: "Daily Standup", link: "https://zoom.us/j/123"),
            MeetingWidgetItem(name: "Team Meeting", link: "https://teams.microsoft.com/123")
        ])
    }

    func getSnapshot(in context: Context, completion: @escaping (SimpleEntry) -> ()) {
        Task { @MainActor in
            let meetings = try? await loadMeetings()
            let entry = SimpleEntry(date: Date(), meetings: meetings ?? [])
            completion(entry)
        }
    }

    func getTimeline(in context: Context, completion: @escaping (Timeline<Entry>) -> ()) {
        Task { @MainActor in
            let meetings = try? await loadMeetings()
            let entries = [SimpleEntry(date: Date(), meetings: meetings ?? [])]
            let timeline = Timeline(entries: entries, policy: .after(.now.addingTimeInterval(15 * 60))) // Refresh every 15 minutes
            completion(timeline)
        }
    }
    
    private func loadMeetings() async throws -> [MeetingWidgetItem] {
        let schema = Schema([Item.self, Folder.self])
        let modelConfiguration = ModelConfiguration(
            schema: schema,
            isStoredInMemoryOnly: false,
            allowsSave: true,
            groupContainer: .identifier("group.online.techopolis.PerspectiveMeetings"),
            cloudKitDatabase: .private("iCloud.Meetings")
        )
        
        let container = try ModelContainer(for: schema, configurations: [modelConfiguration])
        
        return try await MainActor.run {
            let predicate = #Predicate<Item> { item in
                !item.isDeleted && 
                (item.folder?.isSystemFolder != true || item.folder == nil)
            }
            var descriptor = FetchDescriptor<Item>(
                predicate: predicate,
                sortBy: [SortDescriptor(\Item.timestamp, order: .reverse)]
            )
            descriptor.fetchLimit = 10
            
            let items = try container.mainContext.fetch(descriptor)
            return items.map { MeetingWidgetItem(from: $0) }
        }
    }
}

struct SimpleEntry: TimelineEntry {
    let date: Date
    let meetings: [MeetingWidgetItem]
}

struct PerspectiveMeetingsWidgetEntryView : View {
    var entry: Provider.Entry

    var body: some View {
        MeetingsWidgetView(meetings: entry.meetings)
    }
}

struct PerspectiveMeetingsWidget: Widget {
    static let kind: String = "PerspectiveMeetingsWidget"
    private let supportedFamilies: [WidgetFamily] = [.systemMedium, .systemLarge]

    var body: some WidgetConfiguration {
        StaticConfiguration(kind: Self.kind, provider: Provider()) { entry in
            PerspectiveMeetingsWidgetEntryView(entry: entry)
                .containerBackground(for: .widget) {
                    Color(.systemBackground)
                }
        }
        .configurationDisplayName("Recent Meetings")
        .description("Quick access to your recent meetings.")
        .supportedFamilies(supportedFamilies)
    }
}

