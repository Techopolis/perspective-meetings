//
//  AppIntent.swift
//  PerspectiveMeetingsWidget
//
//  Created by Michael Doise on 3/10/25.
//

#if os(iOS) || os(macOS) || targetEnvironment(macCatalyst)
import WidgetKit
#endif
import AppIntents

struct ConfigurationAppIntent: WidgetConfigurationIntent {
    static var title: LocalizedStringResource { "Configuration" }
    static var description: IntentDescription { "This is an example widget." }

    // An example configurable parameter.
    @Parameter(title: "Favorite Emoji", default: "😃")
    var favoriteEmoji: String
}

struct OpenMeetingIntent: AppIntent {
    static var title: LocalizedStringResource = "Open Meeting"
    static var description = IntentDescription("Opens the meeting detail view")
    
    @Parameter(title: "Meeting ID")
    var meetingId: String
    
    init() {
        meetingId = ""
    }
    
    init(meetingId: String) {
        self.meetingId = meetingId
    }
    
    func perform() async throws -> some IntentResult {
        // This intent will be handled by the app via the selectedMeetingId binding
        return .result()
    }
    
    static var openAppWhenRun: Bool = true
}
