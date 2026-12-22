import Foundation
import Testing
@testable import FolderSync

private let collection = UUID(uuidString: "11111111-1111-4111-8111-111111111111")!
private let example = "22222222-2222-4222-8222-222222222222.json"
private let device = UUID()
private let meeting = RecordKey(kind: .meeting, id: UUID())
private let folder = RecordKey(kind: .folder, id: UUID())

private func fixture(_ file: String) throws -> Data {
    let url = try #require(Bundle.module.url(forResource: file, withExtension: nil, subdirectory: "Fixtures"))
    return try Data(contentsOf: url)
}

private func edit(_ key: RecordKey, _ value: RecordValue, _ base: Set<UUID> = []) -> Change {
    Change(key: key, base: base, value: value)
}

private func operation(_ changes: [Change], id: UUID = UUID()) -> SyncOperation {
    SyncOperation(collection: collection, id: id, device: device, changes: changes)
}

private extension SyncHistory {
    mutating func add(_ op: SyncOperation) throws {
        try receive(SyncFile.encode(op), named: SyncFile.filename(op.id))
    }
}

@Test func contractExamples() throws {
    let name = SyncFile.filename(collection)
    let marker = try fixture(name)
    #expect(try SyncFile.marker(marker, named: name) == collection)
    #expect(try SyncFile.marker(SyncFile.encodeMarker(collection), named: name) == collection)
    let data = try fixture(example)
    let op = try SyncFile.operation(data, named: example, collection: collection)
    #expect(op.changes.first?.value == .meeting("Standup", link: "https://example.org/standup", folder: nil))
    #expect(throws: SyncError.self) { try SyncFile.operation(data, named: name, collection: collection) }
    #expect(throws: SyncError.self) { try SyncFile.operation(data, named: example, collection: UUID()) }
}

@Test func rejectMalformedFiles() throws {
    let data = try fixture(example)
    let text = String(decoding: data, as: UTF8.self)
    var cases = [Data([239,187,191]) + data, data + Data([255]), Data(repeating: 32, count: 10_000_001)]
    for v in ["1.0", "true", "\"1\"", "2", "1e0", "NaN", "Infinity", "11"] {
        cases.append(Data(text.replacingOccurrences(of: "Version\": 1", with: "Version\": " + v).utf8))
    }
    for (source, replacement) in [
        ("meetings-sync", "meetings-other"), ("\"name\":", "\"extra\":0, \"name\":"),
        ("\"name\":", "\"name\":\"x\", \"name\":"),
        ("\"name\":", "\"n\\u0061me\":\"x\", \"name\":"),
        ("\"name\":", "\"other\":"), ("\"Standup\"", "\"  \""),
        ("\"active\"", "\"deleted\""), ("\"folderID\": null", "\"folderID\": null,"),
        ("22222222-", "{22222222-"), ("33333333-", "bad-")
    ] {
        cases.append(Data(text.replacingOccurrences(of: source, with: replacement).utf8))
    }
    for bad in cases {
        #expect(throws: SyncError.self) { try SyncFile.operation(bad, named: example, collection: collection) }
    }
}

@Test func lifecycle() throws {
    for (key, value): (RecordKey, RecordValue) in [
        (folder, .folder("École", parent: UUID())), (folder, .deleted),
        (meeting, .meeting("名前", link: "https://example.org/?a=1&b=2#x", folder: folder.id)),
        (meeting, .trashed("Team", link: "legacy: broken")), (meeting, .purged)
    ] {
        let op = operation([edit(key, value)])
        let bytes = try SyncFile.encode(op)
        let name = SyncFile.filename(op.id)
        let uppercase = String(decoding: bytes, as: UTF8.self)
            .replacingOccurrences(of: op.id.uuidString.lowercased(), with: op.id.uuidString)
        let decoded = try SyncFile.operation(Data(uppercase.utf8), named: name, collection: collection)
        #expect(decoded.changes.first?.value == value)
        #expect(throws: SyncError.self) { try SyncFile.operation(bytes, named: name.uppercased(), collection: collection) }
    }
    let row = edit(meeting, .purged)
    let id = UUID()
    for bad in [operation([]), operation([row, row]), operation([edit(folder, .purged)]),
                operation([edit(meeting, .purged, [id])], id: id)] {
        #expect(throws: SyncError.self) { try SyncFile.encode(bad) }
    }
}

@Test func immutableAndOutOfOrder() throws {
    var history = SyncHistory(collection: collection)
    let start = operation([edit(folder, .folder("Work", parent: nil)),
                           edit(meeting, .meeting("A", link: "legacy", folder: folder.id))])
    let deletion = operation([edit(folder, .deleted, [start.id]),
                              edit(meeting, .meeting("A", link: "legacy", folder: nil), [start.id])])
    try history.add(deletion)
    #expect(try history.graph().missingDependencies == [deletion.id])
    #expect(try history.graph().heads.isEmpty)
    try history.add(start)
    try history.add(start)
    #expect(history.files.count == 2)
    #expect(throws: SyncError.self) { try history.add(operation([edit(meeting, .purged)], id: start.id)) }
    let concurrent = operation([edit(meeting, .trashed("A", link: "legacy"), [start.id])])
    try history.add(concurrent)
    let graph = try history.graph()
    #expect(graph.heads[meeting] == [deletion.id, concurrent.id])
    #expect(graph.conflictGroups == [[meeting, folder]])
    let resolution = operation([edit(meeting, .purged, [deletion.id, concurrent.id])])
    try history.add(resolution)
    #expect(try history.graph().heads[meeting] == [resolution.id])
    try history.add(operation([edit(meeting, .purged, [start.id])]))
    #expect(try history.graph().conflictGroups.count == 1)
}

@Test func badReferencesAndCycles() throws {
    var history = SyncHistory(collection: collection)
    let a = UUID(), b = UUID()
    try history.add(operation([edit(folder, .deleted, [b])], id: a))
    try history.add(operation([edit(folder, .deleted, [a])], id: b))
    #expect(throws: SyncError.self) { try history.graph() }
    history = SyncHistory(collection: collection)
    try history.add(operation([edit(folder, .deleted)], id: a))
    try history.add(operation([edit(meeting, .purged, [a])]))
    #expect(throws: SyncError.self) { try history.graph() }
}

@Test func childBeforeParent() throws {
    var history = SyncHistory(collection: collection)
    let child = operation([edit(meeting, .meeting("A", link: "", folder: folder.id))])
    try history.add(child)
    #expect(try history.graph().missingParents == [child.id])
    try history.add(operation([edit(folder, .folder("Home", parent: nil))]))
    #expect(try history.graph().missingParents.isEmpty)
}

@Test func metadata() {
    for name in [".DS_Store", ".localized", "Icon\r", "Icon\u{f00d}", "desktop.INI",
                 "thumbs.DB", ".dropbox", ".dropbox.attr", "._xyz", ".pending-test.tmp"] {
        #expect(SyncFile.skipped(name))
    }
    for name in [".pending-file", "file (1).json", ".file.json.icloud", ".~lock.a#", "test.tmp"] {
        #expect(!SyncFile.skipped(name))
    }
}


@Test func promotionAndDeletionChain() throws {
    let middle = RecordKey(kind: .folder, id: UUID())
    let root = RecordKey(kind: .folder, id: UUID())
    let shared: [RecordKey: RecordValue] = [
        root: .folder("Home", parent: nil), middle: .deleted, folder: .deleted,
        meeting: .meeting("A", link: "legacy", folder: folder.id)
    ]
    let projection = try FolderProjection(shared: shared, previousParents: [folder.id: middle.id, middle.id: root.id])
    #expect(projection.shown[meeting] == .meeting("A", link: "legacy", folder: root.id))
    #expect(projection.repairs[meeting]?.shared == shared[meeting])
    #expect(projection.groups == [[meeting, folder]])
    let top = try FolderProjection(shared: shared, previousParents: [:])
    #expect(top.shown[meeting]?.parent == nil)
    #expect(top.repairs.count == 1)
}

@Test func cyclesAndOverlappingNames() throws {
    for count in [2, 3] {
        let keys = (0..<count).map { _ in RecordKey(kind: .folder, id: UUID()) }
        var values: [RecordKey: RecordValue] = [folder: .folder("  École\t HOME ", parent: nil)]
        for (i, key) in keys.enumerated() {
            values[key] = .folder(i == 0 ? "ecole home" : "Folder \(i)", parent: keys[(i + 1) % count].id)
        }
        let projection = try FolderProjection(shared: values, previousParents: [:])
        #expect(projection.groups == [Set(values.keys)])
        #expect(projection.shown.values.allSatisfy { $0.parent == nil })
        #expect(projection.repairs.count == count)
        #expect(projection.shown[folder] == values[folder])
    }
}

@Test func syntheticLargeLibrary() throws {
    var history = SyncHistory(collection: collection)
    let folders = (0..<40).map { _ in RecordKey(kind: .folder, id: UUID()) }
    for (index, key) in folders.enumerated() {
        let parent = index == 0 ? nil : folders[index - 1].id
        try history.add(operation([edit(key, .folder("Folder \(index)", parent: parent))]))
    }
    for index in 0..<600 {
        let key = RecordKey(kind: .meeting, id: UUID())
        try history.add(operation([edit(key, .meeting("Sample \(index)", link: "legacy",
                                                     folder: folders[index % folders.count].id))]))
    }
    let graph = try history.graph()
    #expect(graph.heads.count == 640)
    #expect(graph.missingDependencies.isEmpty && graph.missingParents.isEmpty && graph.conflictGroups.isEmpty)
}
