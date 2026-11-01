import Foundation


struct MeetingWidgetItem: Identifiable, Hashable {
    let id: String
    let name: String
    let link: String
    let timestamp: Date
    let meetingType: MeetingType
    
    enum MeetingType: String {
        case zoom = "Zoom Meeting"
        case teams = "Teams Meeting"
        case meet = "Google Meet"
        case facetime = "FaceTime Call"
        case other = "Meeting Link"
        
        var iconName: String {
            switch self {
            case .zoom: return "video.bubble.left.fill"
            case .teams: return "person.2.circle.fill"
            case .meet: return "video.circle.fill"
            case .facetime: return "video.fill.badge.phone"
            case .other: return "link.circle.fill"
            }
        }
        
        static func from(link: String?) -> MeetingType {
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
    
    init(id: String = UUID().uuidString, name: String, link: String, timestamp: Date = Date()) {
        self.id = id
        self.name = name
        self.link = link
        self.timestamp = timestamp
        self.meetingType = MeetingType.from(link: link)
    }
    
    init(from item: Item) {
        self.id = item.activityId ?? UUID().uuidString
        self.name = item.name ?? "Untitled"
        self.link = item.link ?? "https://example.com"
        self.timestamp = item.timestamp
        self.meetingType = MeetingType.from(link: item.link)
    }
} 
