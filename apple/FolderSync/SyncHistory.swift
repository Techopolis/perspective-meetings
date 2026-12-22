import Foundation

// Pure history validation. No SwiftData writes, provider access or implied
// receipt. A caller retains the last accepted bytes across failed scans.
struct SyncHistory {
    let collection: UUID
    private(set) var files: [UUID: Data] = [:]
    private(set) var operations: [UUID: SyncOperation] = [:]
    private var byteCount = 0

    init(collection: UUID) { self.collection = collection }

    mutating func receive(_ data: Data, named name: String) throws {
        let op = try SyncFile.operation(data, named: name, collection: collection)
        if let previous = files[op.id] {
            guard previous == data else { throw SyncError.invalidHistory }
            return
        }
        guard files.count < 100_000, byteCount + data.count <= 268_435_456 else {
            throw SyncError.limitExceeded
        }
        files[op.id] = data
        operations[op.id] = op
        byteCount += data.count
    }

    struct Graph {
        var heads: [RecordKey: Set<UUID>] = [:]
        var missingDependencies = Set<UUID>()
        var missingParents = Set<UUID>()
        var conflictGroups: [Set<RecordKey>] = []
    }

    // Validate dependencies for the complete batch, including disconnected
    // cycles and dependencies hidden behind another missing operation.
    func graph() throws -> Graph {
        var result = Graph()
        let keys = operations.mapValues { Set($0.changes.map(\.key)) }
        var children: [UUID: Set<UUID>] = [:]
        var indegree: [UUID: Int] = [:]
        var ready: [UUID] = []
        for (id, op) in operations {
            var parents = Set<UUID>()
            for change in op.changes {
                for parent in change.base {
                    if let records = keys[parent] {
                        guard records.contains(change.key) else { throw SyncError.invalidHistory }
                        parents.insert(parent)
                    } else {
                        result.missingDependencies.insert(id)
                    }
                }
            }
            for parent in parents { children[parent, default: []].insert(id) }
            indegree[id] = parents.count
            if parents.isEmpty { ready.append(id) }
        }
        var visited = 0
        var associated: [RecordKey: [RecordKey]] = [:]
        while let id = ready.popLast() {
            visited += 1
            let pending = result.missingDependencies.contains(id)
            for child in children[id] ?? [] {
                if pending { result.missingDependencies.insert(child) }
                indegree[child, default: 0] -= 1
                if indegree[child] == 0 { ready.append(child) }
            }
            guard !pending, let op = operations[id], let first = op.changes.first?.key else { continue }
            for change in op.changes {
                result.heads[change.key, default: []].subtract(change.base)
                result.heads[change.key, default: []].insert(id)
                if first != change.key {
                    associated[first, default: []].append(change.key)
                    associated[change.key, default: []].append(first)
                }
            }
        }
        guard visited == operations.count else { throw SyncError.invalidHistory }
        for (id, op) in operations where !result.missingDependencies.contains(id) {
            for change in op.changes {
                if let parent = change.value.parent,
                   result.heads[RecordKey(kind: .folder, id: parent)] == nil {
                    result.missingParents.insert(id)
                }
            }
        }
        var seen = Set<RecordKey>()
        for (key, heads) in result.heads where heads.count > 1 && !seen.contains(key) {
            var group = Set<RecordKey>()
            var queue = [key]
            while let record = queue.popLast() {
                guard seen.insert(record).inserted else { continue }
                group.insert(record)
                queue.append(contentsOf: associated[record] ?? [])
            }
            result.conflictGroups.append(group)
        }
        return result
    }
}
