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
    var name: String? = ""
    var link: String? = ""

    init(name: String?, link: String?) {
        self.name = name
        self.link = link
    }
}
