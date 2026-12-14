//
//  Item.swift
//  Perspective Meetings
//
//  Created by Michael Doise on 4/6/24.
//

import Foundation
import SwiftData

@Model
final class Item {
    // Retain the 1.2 CloudKit fields and relationship during lightweight upgrades.
    var timestamp: Date?
    var folder: Folder?
    var isDeleted: Bool = false
    var activityId: String?
    var inTrash: Bool { isDeleted || folder?.isSystemFolder == true }
    var meetingID: UUID?
    var folderID: UUID?
    var name: String? = ""
    var link: String? = ""

    init(name: String?, link: String?) {
        timestamp = Date()
        meetingID = UUID()
        self.name = name
        self.link = link
    }
}

#if os(macOS)
import AppKit
#else
import UIKit
#endif

extension String {
    var trimmed: String { trimmingCharacters(in: .whitespacesAndNewlines) }
    var searchKey: String {
        split(whereSeparator: \.isWhitespace).joined(separator: " ")
            .folding(options: [.caseInsensitive, .diacriticInsensitive], locale: .current)
    }
}

extension Item {
    var title: String {
        guard let name, !name.trimmed.isEmpty else { return "New Meeting" }
        return name.trimmed
    }

    static func validatedURL(_ value: String?) -> URL? {
        guard let text = value?.trimmed, text.rangeOfCharacter(from: .controlCharacters) == nil,
              let url = URL(string: text),
              let scheme = url.scheme?.lowercased() else { return nil }
        switch scheme {
        case "https", "http", "zoommtg", "zoomus", "msteams", "webex", "wbx":
            guard let host = url.host, !host.isEmpty, (url.port ?? 0) <= 65535 else { return nil }
        case "facetime", "facetime-audio":
            guard !url.path.isEmpty || url.host != nil else { return nil }
        default: return nil
        }
        return url
    }

    var url: URL? { Self.validatedURL(link) }

    var service: String { Self.provider(url) }

    static func provider(_ url: URL?) -> String {
        guard let url, let scheme = url.scheme?.lowercased() else { return "Meeting" }
        if ["facetime", "facetime-audio"].contains(scheme) { return "FaceTime Call" }
        guard var host = url.host?.lowercased(), url.user == nil else { return "Meeting" }
        if host.hasSuffix(".") { host.removeLast() }
        let providers: [(String, [String], [String])] = [
            ("Zoom Meeting", ["zoom.us", "zoom.com"], ["zoomus", "zoommtg"]),
            ("Microsoft Teams", ["teams.microsoft.com", "teams.live.com", "teams.microsoft.us", "teams.cloud.microsoft"], ["msteams"]),
            ("Google Meet", ["meet.google.com"], []),
            ("Webex", ["webex.com"], ["webex", "wbx"]),
            ("FaceTime Call", ["facetime.apple.com"], []),
            ("GoTo Meeting", ["gotomeeting.com", "meet.goto.com"], []),
            ("Jitsi Meet", ["meet.jit.si"], []),
            ("BlueJeans", ["bluejeans.com"], [])
        ]
        for (name, domains, schemes) in providers where ["https", "http"].contains(scheme) || schemes.contains(scheme) {
            if domains.contains(where: { host == $0 || host.hasSuffix("." + $0) }) { return name }
        }
        return "Meeting"
    }

    @MainActor
    func join() async throws {
        guard !inTrash, modelContext != nil, let url else { throw MeetingError.invalid }
#if MEETING_TESTS
        TestSystem.opened.append(url)
#else
#if os(macOS)
        let opened = NSWorkspace.shared.open(url)
#else
        let opened = await UIApplication.shared.open(url)
#endif
        if !opened { throw MeetingError.unavailable }
#endif
    }
}

enum MeetingError: LocalizedError {
    case invalid, unavailable, missing, ambiguous
    var errorDescription: String? {
        switch self {
        case .invalid: "Check the saved meeting link in Perspective Meetings."
        case .unavailable: "No app could open this meeting link."
        case .missing: "This meeting is no longer available."
        case .ambiguous: "These meetings have the same name and folder. Rename one in Perspective Meetings."
        }
    }
}
