import SwiftUI
import WidgetKit

struct MeetingsWidgetView: View {
    let meetings: [MeetingWidgetItem]
    @Environment(\.widgetFamily) var family
    
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Image(systemName: "calendar")
                    .font(.title2)
                Text("Recent Meetings")
                    .font(.headline)
            }
            .foregroundStyle(.secondary)
            
            if meetings.isEmpty {
                Text("No Recent Meetings")
                    .font(.callout)
                    .foregroundStyle(.secondary)
            } else {
                let displayCount = family == .systemMedium ? 3 : 10
                ForEach(meetings.prefix(displayCount)) { meeting in
                    Link(destination: URL(string: meeting.link)!) {
                        HStack {
                            Image(systemName: meeting.meetingType.iconName)
                                .font(.system(size: 16))
                                .foregroundStyle(.blue)
                            
                            VStack(alignment: .leading, spacing: 2) {
                                Text(meeting.name)
                                    .font(.callout)
                                    .lineLimit(1)
                                    .foregroundStyle(.primary)
                                
                                if family == .systemLarge {
                                    Text(meeting.meetingType.rawValue)
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                }
                            }
                            
                            Spacer()
                            
                            Text(meeting.timestamp, style: .relative)
                                .font(.caption2)
                                .foregroundStyle(.secondary)
                        }
                        .padding(.vertical, 4)
                    }
                    
                    if meeting.id != meetings.prefix(displayCount).last?.id {
                        Divider()
                    }
                }
            }
        }
        .padding()
    }
}


