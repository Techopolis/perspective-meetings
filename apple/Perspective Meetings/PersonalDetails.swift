import SwiftData
import SwiftUI

@Observable @MainActor
final class PersonalDetails {
    struct Record: Codable {
        var favorite = false
        var note = ""
    }
    static let shared = PersonalDetails()
    static let offline = PersonalDetails(filename: "OfflinePersonalDetails.json")
    private let file: URL
    private var records: [UUID: Record]?
    private init(filename: String = "PersonalDetails.json") {
        file = MeetingFiles.directory.appending(path: filename)
        if FileManager.default.fileExists(atPath: file.path) {
            records = try? JSONDecoder().decode([UUID: Record].self, from: Data(contentsOf: file))
        } else {
            records = [:]
        }
    }
    func record(_ item: Item) -> Record {
        item.meetingID.flatMap { records?[$0] } ?? Record()
    }
    func update(_ item: Item, change: (inout Record) -> Void) throws {
        guard var copy = records, let id = item.meetingID else { throw MeetingError.unavailable }
        change(&copy[id, default: Record()])
        try FileManager.default.createDirectory(
            at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
        try JSONEncoder().encode(copy).write(to: file, options: .atomic)
        records = copy
    }
}

struct PersonalControls: View {
    let item: Item
    @State private var editing = false
    @State private var text = ""
    @State private var failed = false
    @Environment(\.modelContext) private var context
    private var details: PersonalDetails {
        #if os(iOS)
        if MeetingStore.isOffline(context.container) { return .offline }
        #endif
        return .shared
    }
    var body: some View {
        let record = details.record(item)
        Button(
            record.favorite ? "Remove from Favorites" : "Add to Favorites",
            systemImage: record.favorite ? "star.fill" : "star"
        ) {
            do { try details.update(item) { $0.favorite.toggle() } } catch { failed = true }
        }
        Button(record.note.isEmpty ? "Add Private Note" : "View or Edit Private Note") {
            text = record.note
            editing = true
        }
        .sheet(isPresented: $editing) {
            NavigationStack {
                Form {
                    Text(
                        "Stored on this device. Excluded from meeting shares, calendar events and JSON transfers.")
                    TextField("Private note", text: $text, axis: .vertical).lineLimit(4...)
                }
                .formStyle(.grouped)
                .navigationTitle("Private Note")
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) { Button("Cancel") { editing = false } }
                    ToolbarItem(placement: .confirmationAction) {
                        Button("Save") {
                            do {
                                try details.update(item) { $0.note = text }
                                editing = false
                            } catch { failed = true }
                        }
                    }
                }
                .alert("Couldn’t save your note.", isPresented: $failed) { Button("OK") {} }
            }
        }
        .alert("Couldn’t change favorites.", isPresented: $failed) { Button("OK") {} }
    }
}
