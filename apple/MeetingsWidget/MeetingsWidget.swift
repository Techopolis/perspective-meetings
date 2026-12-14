import AppIntents
import SwiftUI
import WidgetKit

struct NextMeetingEntry: TimelineEntry {
    let date: Date
    let next: NextMeetingSnapshot?
}

struct NextMeetingProvider: TimelineProvider {
    func placeholder(in context: Context) -> NextMeetingEntry {
        NextMeetingEntry(date: Date(), next: NextMeetingSnapshot(title: "Team meeting", start: Date().addingTimeInterval(1800), end: Date().addingTimeInterval(5400)))
    }

    func getSnapshot(in context: Context, completion: @escaping (NextMeetingEntry) -> Void) {
        completion(context.isPreview ? placeholder(in: context) : entry(at: Date()))
    }

    func getTimeline(in context: Context, completion: @escaping (Timeline<NextMeetingEntry>) -> Void) {
        let now = Date()
        let current = entry(at: now)
        // Refresh when the meeting ends, or within an hour, so a finished meeting never lingers.
        let refresh = min(current.next?.end ?? .distantFuture, now.addingTimeInterval(3600))
        completion(Timeline(entries: [current], policy: .after(refresh)))
    }

    private func entry(at date: Date) -> NextMeetingEntry {
        let next = NextMeetingSnapshot.load().flatMap { $0.end > date ? $0 : nil }
        return NextMeetingEntry(date: date, next: next)
    }
}

struct NextMeetingView: View {
    @Environment(\.widgetFamily) private var family
    let entry: NextMeetingEntry

    private var time: String {
        guard let next = entry.next else { return "" }
        return next.start.formatted(date: Calendar.current.isDateInToday(next.start) ? .omitted : .abbreviated, time: .shortened)
    }

    var body: some View {
        switch family {
        case .accessoryInline:
            if entry.next != nil { Text("Next meeting \(time)") } else { Text("No linked meetings") }
        case .accessoryRectangular:
            VStack(alignment: .leading) {
                if let next = entry.next {
                    Text("Next meeting \(time)").font(.headline)
                    Text(next.title).privacySensitive()
                } else {
                    Text("No upcoming linked meetings")
                }
            }
            .accessibilityElement(children: .combine)
        default:
            VStack(alignment: .leading, spacing: 6) {
                Text("Next Meeting").font(.caption).foregroundStyle(.secondary)
                    .accessibilityAddTraits(.isHeader)
                if let next = entry.next {
                    Text(next.title).font(.headline).lineLimit(2).privacySensitive()
                    Text(time).font(.subheadline)
                    Spacer(minLength: 0)
                    Button(intent: OpenMeetingScreenIntent(.joinNext)) {
                        Label("Join", systemImage: "video.fill")
                    }
                    .accessibilityLabel("Join next meeting")
                } else {
                    Text("No upcoming meetings with a reminder and a link.").font(.subheadline)
                    Spacer(minLength: 0)
                    Button(intent: OpenMeetingScreenIntent(.due)) {
                        Label("Reminders", systemImage: "bell")
                    }
                    .accessibilityLabel("Open due reminders")
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}

struct NextMeetingWidget: Widget {
    var body: some WidgetConfiguration {
        StaticConfiguration(kind: "NextMeeting", provider: NextMeetingProvider()) { entry in
            NextMeetingView(entry: entry)
                .containerBackground(.fill.tertiary, for: .widget)
        }
        .configurationDisplayName("Next Meeting")
        .description("Your next meeting with a reminder and a link, with a Join button. Titles are hidden while your device is locked.")
        .supportedFamilies([.systemSmall, .systemMedium, .accessoryRectangular, .accessoryInline])
    }
}

@main
struct MeetingsWidgetBundle: WidgetBundle {
    var body: some Widget {
        NextMeetingWidget()
    }
}
