import SwiftUI
import SwiftData
import UniformTypeIdentifiers

private struct JSONDocument: FileDocument {
    static let readableContentTypes: [UTType] = [.json]
    let data: Data

    init(data: Data) { self.data = data }

    init(configuration: ReadConfiguration) throws {
        guard let data = configuration.file.regularFileContents else { throw MeetingArchive.Failure.invalid }
        self.data = data
    }

    func fileWrapper(configuration: WriteConfiguration) throws -> FileWrapper {
        FileWrapper(regularFileWithContents: data)
    }
}

struct TransferMenu: View {
    @Environment(\.modelContext) private var context
    @State private var importing = false
    @State private var exporting = false
    @State private var confirmExport = false
    @State private var document: JSONDocument?
    @State private var message: String?

    var body: some View {
        Menu("Transfer Meetings", systemImage: "arrow.left.arrow.right") {
            Button("Import Meetings from JSON…") { importing = true }
            Button("Export Meetings to JSON…") { confirmExport = true }
        }
        .fileImporter(isPresented: $importing, allowedContentTypes: [.json], onCompletion: importFile)
        .fileExporter(isPresented: $exporting, document: document, contentType: .json,
                      defaultFilename: "Perspective Meetings") { result in
            document = nil
            if case .failure = result { message = "Could not save the meetings file." }
        }
        .alert("Export all meetings?", isPresented: $confirmExport) {
            Button("Export", action: exportFile)
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("The JSON file includes all folders and active meeting links, which may contain passcodes. Save it somewhere private.")
        }
        .alert("Transfer Meetings", isPresented: Binding(
            get: { message != nil }, set: { _ in message = nil })) {
            Button("OK") {}
        } message: { Text(message ?? "") }
    }

    private func exportFile() {
        do {
            document = try JSONDocument(data: MeetingArchive.export(from: context))
            exporting = true
        } catch {
            message = (error as? MeetingArchive.Failure)?.errorDescription ?? "Could not export meetings."
        }
    }

    private func importFile(_ result: Result<URL, Error>) {
        Task {
            do {
                let url = try result.get()
                let archive = try await Self.read(url)
                let added = try archive.merge(into: context)
                message = "Meetings added: \(added). Already saved or in Trash: \(archive.meetings.count - added)."
            } catch {
                message = (error as? MeetingArchive.Failure)?.errorDescription
                    ?? "Could not import meetings. Choose a valid Perspective Meetings JSON export."
            }
        }
    }

    nonisolated private static func read(_ url: URL) async throws -> MeetingArchive {
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        let file = try FileHandle(forReadingFrom: url)
        defer { try? file.close() }
        return try MeetingArchive.decode(file.read(upToCount: MeetingArchive.limit + 1) ?? Data())
    }
}
