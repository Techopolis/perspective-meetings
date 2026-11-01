//
//  Folder.swift
//  Perspective Meetings
//
//  Created by Michael Doise on 4/8/24.
//

import Foundation
import SwiftData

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
