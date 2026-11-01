import Foundation
import SwiftData

@Model
public final class Item {
    public var name: String?
    public var link: String?
    public var timestamp: Date = Date()
    public var folder: Folder?
    public var isDeleted: Bool = false
    public var activityId: String?
    
    public init(name: String = "", link: String = "") {
        self.name = name.isEmpty ? "New Meeting" : name
        self.link = link.isEmpty ? "https://example.com" : link
        self.timestamp = Date()
        self.isDeleted = false
    }
}

@Model
public final class Folder {
    public var name: String?
    public var items: [Item]? = []
    public var isSystemFolder: Bool = false
    
    public init(name: String = "Untitled", isSystemFolder: Bool = false) {
        self.name = name
        self.items = []
        self.isSystemFolder = isSystemFolder
    }
    
    public func addItem(_ item: Item) {
        if items == nil {
            items = []
        }
        items?.append(item)
        item.folder = self
    }
    
    public static func createTrashFolder(modelContext: ModelContext) -> Folder {
        let trashFolder = Folder(name: "Trash", isSystemFolder: true)
        modelContext.insert(trashFolder)
        return trashFolder
    }
}

public struct MeetingWidgetItem: Identifiable, Hashable {
    public let id: String
    public let name: String
    public let link: String
    public let timestamp: Date
    public let meetingType: MeetingType
    
    public enum MeetingType: String {
        case zoom = "Zoom Meeting"
        case teams = "Teams Meeting"
        case meet = "Google Meet"
        case facetime = "FaceTime Call"
        case other = "Meeting Link"
        
        public var iconName: String {
            switch self {
            case .zoom: return "video.bubble.left.fill"
            case .teams: return "person.2.circle.fill"
            case .meet: return "video.circle.fill"
            case .facetime: return "video.fill.badge.phone"
            case .other: return "link.circle.fill"
            }
        }
        
        public static func from(link: String?) -> MeetingType {
            guard let link = link?.lowercased() else { return .other }
            switch true {
            case link.contains("zoom"): return .zoom
            case link.contains("teams"): return .teams
            case link.contains("meet"): return .meet
            case link.contains("facetime"): return .facetime
            default: return .other
            }
        }
    }
    
    public init(id: String = UUID().uuidString, name: String, link: String, timestamp: Date = Date()) {
        self.id = id
        self.name = name
        self.link = link
        self.timestamp = timestamp
        self.meetingType = MeetingType.from(link: link)
    }
    
    public init(from item: Item) {
        self.id = item.activityId ?? UUID().uuidString
        self.name = item.name ?? "Untitled"
        self.link = item.link ?? "https://example.com"
        self.timestamp = item.timestamp
        self.meetingType = MeetingType.from(link: item.link)
    }
} 