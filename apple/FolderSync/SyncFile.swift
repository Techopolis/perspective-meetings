import Foundation

enum SyncError: Error {
    case invalidFile, invalidHistory, unsupportedVersion, wrongCollection, limitExceeded
}

struct RecordKey: Hashable {
    enum Kind: String { case folder, meeting }
    let kind: Kind
    let id: UUID
}

enum RecordValue: Equatable {
    case folder(String, parent: UUID?)
    case meeting(String, link: String, folder: UUID?)
    case trashed(String, link: String)
    case purged, deleted

    var parent: UUID? {
        switch self {
        case .folder(_, let id), .meeting(_, _, let id): id
        default: nil
        }
    }
}

struct Change {
    let key: RecordKey
    let base: Set<UUID>
    let value: RecordValue
}

struct SyncOperation {
    let collection: UUID
    let id: UUID
    let device: UUID
    let changes: [Change]
}

enum SyncFile {
    static let format = "perspective-meetings-sync"
    static let sizeLimit = 10_000_000
    typealias Object = [String: Any]

    static func skipped(_ name: String) -> Bool {
        let folded = name.folding(options: .caseInsensitive, locale: Locale(identifier: "en_US_POSIX"))
        return (name.hasPrefix(".pending-") && name.hasSuffix(".tmp")) || name.hasPrefix("._")
            || [".ds_store", ".localized", "icon\r", "icon\u{f00d}", "desktop.ini",
                "thumbs.db", ".dropbox", ".dropbox.attr"].contains(folded)
    }

    static func filename(_ id: UUID) -> String { id.uuidString.lowercased() + ".json" }

    private static func uuid(_ value: Any?) throws -> UUID {
        guard let text = value as? String, text.utf8.count == 36, text.utf8.allSatisfy({ $0 < 128 }),
              let id = UUID(uuidString: text), id.uuidString == text.uppercased() else {
            throw SyncError.invalidFile
        }
        return id
    }

    private static func exact(_ object: Object, _ fields: Set<String>) throws {
        guard fields == Set(object.keys) else { throw SyncError.invalidFile }
    }

    // Foundation collapses repeated keys, accepts trailing commas and converts
    // 1.0 to a number. Check the original tokens before trusting its output.
    private static func read(_ data: Data) throws -> Object {
        guard data.count <= sizeLimit else { throw SyncError.limitExceeded }
        guard !data.starts(with: [239,187,191]), String(data: data, encoding: .utf8) != nil else {
            throw SyncError.invalidFile
        }
        var quoted = false, escaped = false
        var previous: UInt8 = 0, pairs = 0, depth = 0
        for byte in data {
            if quoted {
                if escaped { escaped = false }
                else if byte == 92 { escaped = true }
                else if byte == 34 { quoted = false }
                continue
            }
            switch byte {
            case 9, 10, 13, 32: continue
            case 34: quoted = true
            case 58: pairs += 1
            case 91, 123:
                depth += 1
                guard depth <= 5 else { throw SyncError.invalidFile }
            case 93, 125:
                depth -= 1
                guard previous != 44, depth >= 0 else { throw SyncError.invalidFile }
            case 49:
                guard previous == 58 else { throw SyncError.unsupportedVersion }
            case 44, 110, 117, 108: break // comma or null
            default: throw SyncError.invalidFile
            }
            previous = byte
        }
        guard let object = (try? JSONSerialization.jsonObject(with: data)) as? Object else {
            throw SyncError.invalidFile
        }
        func count(_ item: Any) -> Int {
            if let map = item as? Object { return map.values.reduce(map.count) { $0 + count($1) } }
            if let array = item as? [Any] { return array.reduce(0) { $0 + count($1) } }
            return 0
        }
        guard count(object) == pairs, object["format"] as? String == format else { throw SyncError.invalidFile }
        guard object["protocolVersion"] as? Int == 1 else { throw SyncError.unsupportedVersion }
        return object
    }

    static func marker(_ data: Data, named name: String) throws -> UUID {
        let object = try read(data)
        try exact(object, ["format", "protocolVersion", "collectionID"])
        let id = try uuid(object["collectionID"])
        guard filename(id) == name else { throw SyncError.invalidFile }
        return id
    }

    static func operation(_ data: Data, named name: String, collection: UUID) throws -> SyncOperation {
        let object = try read(data)
        try exact(object, ["format", "protocolVersion", "collectionID", "deviceID", "operationID", "changes"])
        guard try uuid(object["collectionID"]) == collection else { throw SyncError.wrongCollection }
        let id = try uuid(object["operationID"])
        guard filename(id) == name, let rows = object["changes"] as? [Object],
              (1...10_000).contains(rows.count) else { throw SyncError.invalidFile }
        var seen = Set<RecordKey>()
        let changes = try rows.map { row -> Change in
            try exact(row, ["kind", "id", "base", "value"])
            guard let raw = row["kind"] as? String, let kind = RecordKey.Kind(rawValue: raw),
                  let values = row["base"] as? [String], values.count <= 10_000,
                  let fields = row["value"] as? Object else { throw SyncError.invalidFile }
            let key = RecordKey(kind: kind, id: try uuid(row["id"]))
            let base = Set(try values.map(uuid))
            guard seen.insert(key).inserted, base.count == values.count, !base.contains(id),
                  try uuid(fields["id"]) == key.id else { throw SyncError.invalidFile }
            return Change(key: key, base: base, value: try value(fields, kind))
        }
        return SyncOperation(collection: collection, id: id, device: try uuid(object["deviceID"]), changes: changes)
    }

    private static func value(_ fields: Object, _ kind: RecordKey.Kind) throws -> RecordValue {
        let state = fields["state"] as? String
        if kind == .meeting && state == "purged" || kind == .folder && state == "deleted" {
            try exact(fields, ["id", "state"])
            return kind == .meeting ? .purged : .deleted
        }
        guard let name = fields["name"] as? String, name.contains(where: { !$0.isWhitespace }) else {
            throw SyncError.invalidFile
        }
        func location(_ key: String) throws -> UUID? {
            fields[key] is NSNull ? nil : try uuid(fields[key])
        }
        switch kind {
        case .folder:
            try exact(fields, ["id", "state", "name", "parentID"])
            guard state == "active" else { throw SyncError.invalidFile }
            return .folder(name, parent: try location("parentID"))
        case .meeting:
            try exact(fields, ["id", "state", "name", "link", "folderID"])
            guard let link = fields["link"] as? String else { throw SyncError.invalidFile }
            let folder = try location("folderID")
            if state == "trashed", folder == nil { return .trashed(name, link: link) }
            guard state == "active" else { throw SyncError.invalidFile }
            return .meeting(name, link: link, folder: folder)
        }
    }

    static func encodeMarker(_ collection: UUID) throws -> Data {
        try JSONSerialization.data(withJSONObject: ["format": format, "protocolVersion": 1,
            "collectionID": collection.uuidString.lowercased()], options: .sortedKeys)
    }

    static func encode(_ op: SyncOperation) throws -> Data {
        func string(_ id: UUID) -> String { id.uuidString.lowercased() }
        func location(_ id: UUID?) -> Any { if let id { return string(id) }; return NSNull() }
        let rows = op.changes.map { change -> Object in
            var fields: Object = ["id": string(change.key.id)]
            switch change.value {
            case .deleted: fields["state"] = "deleted"
            case .purged: fields["state"] = "purged"
            case .folder(let name, let parent):
                fields["state"] = "active"
                fields["name"] = name
                fields["parentID"] = location(parent)
            case .meeting(let name, let link, let folder):
                fields["state"] = "active"
                fields["name"] = name
                fields["link"] = link
                fields["folderID"] = location(folder)
            case .trashed(let name, let link):
                fields["state"] = "trashed"
                fields["name"] = name
                fields["link"] = link
                fields["folderID"] = NSNull()
            }
            return ["kind": change.key.kind.rawValue, "id": string(change.key.id),
                    "base": change.base.map(string).sorted(), "value": fields]
        }
        let body: Object = ["format": format, "protocolVersion": 1, "collectionID": string(op.collection),
                            "operationID": string(op.id), "deviceID": string(op.device), "changes": rows]
        let data = try JSONSerialization.data(withJSONObject: body, options: .sortedKeys)
        _ = try operation(data, named: filename(op.id), collection: op.collection)
        return data
    }
}
