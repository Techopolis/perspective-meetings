//
//  Item.swift
//  Perspective Meetings
//
//  Created by Michael Doise on 4/6/24.
//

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
