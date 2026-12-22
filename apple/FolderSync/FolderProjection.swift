import Foundation

// Input is the set of conflict-free records selected for presentation.
// The caller supplies the last active parent of each deleted folder from
// history. An ambiguous ancestry must be resolved before projection.
struct FolderProjection {
    enum Reason { case deletedParent, cycle }
    struct Repair {
        let shared: RecordValue
        let shown: RecordValue
        let reason: Reason
    }
    private(set) var shown: [RecordKey: RecordValue]
    private(set) var repairs: [RecordKey: Repair] = [:]
    private(set) var groups: [Set<RecordKey>] = []

    static func comparisonKey(_ name: String) -> String {
        let folded = name.folding(options: .caseInsensitive, locale: Locale(identifier: "en_US_POSIX"))
        let scalars = folded.decomposedStringWithCanonicalMapping.unicodeScalars.filter {
            $0.properties.canonicalCombiningClass == .notReordered
        }
        return String(scalars).split(whereSeparator: \.isWhitespace).joined(separator: " ")
    }

    private struct Sibling: Hashable {
        let parent: UUID?
        let name: String
    }

    init(shared: [RecordKey: RecordValue], previousParents: [UUID: UUID]) throws {
        shown = shared
        var edges: [RecordKey: Set<RecordKey>] = [:]
        func folder(_ id: UUID) -> RecordKey { RecordKey(kind: .folder, id: id) }
        func connect(_ a: RecordKey, _ b: RecordKey) {
            edges[a, default: []].insert(b)
            edges[b, default: []].insert(a)
        }
        func relocated(_ value: RecordValue, _ parent: UUID?) -> RecordValue {
            switch value {
            case .folder(let name, _): .folder(name, parent: parent)
            case .meeting(let name, let link, _): .meeting(name, link: link, folder: parent)
            default: value
            }
        }
        var ancestors: [UUID: UUID?] = [:]
        for (key, value) in shared {
            guard let parent = value.parent else { continue }
            guard let original = shared[folder(parent)] else { throw SyncError.invalidHistory }
            guard original == .deleted else { continue }
            var next: UUID? = parent
            var path = Set<UUID>()
            while let id = next {
                if let known = ancestors[id] { next = known; break }
                guard path.insert(id).inserted else { next = nil; break }
                if case .folder = shared[folder(id)] { break }
                next = previousParents[id]
            }
            for id in path { ancestors[id] = .some(next) }
            let display = relocated(value, next)
            shown[key] = display
            repairs[key] = Repair(shared: value, shown: display, reason: .deletedParent)
            connect(key, folder(parent))
        }

        var visited = Set<RecordKey>()
        for key in shared.keys where key.kind == .folder && !visited.contains(key) {
            var path: [RecordKey] = []
            var index: [RecordKey: Int] = [:]
            var current = key
            while !visited.contains(current), let parent = shown[current]?.parent {
                if let start = index[current] {
                    for member in path[start...] {
                        guard let value = shared[member] else { throw SyncError.invalidHistory }
                        let display = relocated(value, nil)
                        shown[member] = display
                        repairs[member] = Repair(shared: value, shown: display, reason: .cycle)
                        connect(current, member)
                    }
                    break
                }
                index[current] = path.count
                path.append(current)
                current = folder(parent)
            }
            visited.formUnion(path)
        }

        var siblings: [Sibling: RecordKey] = [:]
        for (key, value) in shown {
            guard case .folder(let name, let parent) = value else { continue }
            let sibling = Sibling(parent: parent, name: Self.comparisonKey(name))
            if let other = siblings[sibling] { connect(key, other) }
            else { siblings[sibling] = key }
        }
        visited.removeAll()
        for key in edges.keys where !visited.contains(key) {
            var group = Set<RecordKey>()
            var stack = [key]
            while let record = stack.popLast() {
                guard visited.insert(record).inserted else { continue }
                group.insert(record)
                stack.append(contentsOf: edges[record] ?? [])
            }
            groups.append(group)
        }
    }
}
