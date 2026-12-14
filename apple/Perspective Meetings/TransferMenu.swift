import SwiftUI
import SwiftData
import UniformTypeIdentifiers

struct JSONDocument: FileDocument {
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

struct TransferRequest: Identifiable {
    enum Operation { case importFile, all, selected(Item) }
    let id = UUID()
    let operation: Operation
    init(_ operation: Operation) { self.operation = operation }
}

struct TransferMenu: View {
    @Binding private var request: TransferRequest?
    private let commandOnly: Bool
    @State private var requestedItem: Item?
    private let item: Item?
    private var selected: Item? { item ?? requestedItem }

    init(selected: Item? = nil, request: Binding<TransferRequest?>? = nil) {
        item = selected
        commandOnly = request != nil
        _request = request ?? .constant(nil)
    }
    @State private var pending: MeetingArchive?
    @State private var preview = ""
    @Environment(\.modelContext) private var context
    @State private var importing = false
    @State private var exporting = false
    @State private var confirmExport = false
    @State private var document: JSONDocument?
    @State private var message: String?

    var body: some View {
        Group {
            if commandOnly {
                Color.clear.frame(width: 0, height: 0).accessibilityHidden(true)
            } else if selected != nil {
                Button("Export Meeting as JSON…") { prepareExport() }
            } else {
                VStack(alignment: .leading, spacing: 10) {
                    Button("Import Meetings from JSON…") { importing = true }.buttonStyle(.borderless)
                    Button("Export Meetings to JSON…") { prepareExport() }.buttonStyle(.borderless)
                }
            }
        }
        .onChange(of: request?.id) {
            guard let operation = request?.operation else { return }
            request = nil
            requestedItem = nil
            switch operation {
            case .importFile: importing = true
            case .all: prepareExport()
            case .selected(let item): requestedItem = item; prepareExport()
            }
        }
        .alert("Import meetings?", isPresented: Binding(get: { pending != nil }, set: { _ in pending = nil }), presenting: pending) { archive in
            Button("Import") { applyImport(archive) }
            Button("Cancel", role: .cancel) {}
        } message: { _ in Text(preview) }
        .fileImporter(isPresented: $importing, allowedContentTypes: [.json], onCompletion: importFile)
        .fileExporter(isPresented: $exporting, document: document, contentType: .json,
                      defaultFilename: "Perspective Meetings") { result in
            document = nil
            if case .failure = result { message = "Could not save the meetings file." }
        }
        .alert(selected == nil ? "Export all meetings?" : "Export this meeting?", isPresented: $confirmExport) {
            Button("Export", action: exportFile)
            Button("Cancel", role: .cancel) {}
        } message: {
            Text(selected != nil ? "Includes the folder path and link, which may contain a passcode. Private notes are excluded." : "The JSON file includes all folders and active meeting links, which may contain passcodes. Save it somewhere private.")
        }
        .alert("Transfer Meetings", isPresented: Binding(
            get: { message != nil }, set: { _ in message = nil })) {
            Button("OK") {}
        } message: { Text(message ?? "") }
    }

    private func prepareExport() {
        let prompt: OptionalPrompt = selected == nil ? .exportJSON : .selected
        if prompt.skip { exportFile() } else { confirmExport = true }
    }

    private func applyImport(_ archive: MeetingArchive) {
        do {
            let added = try archive.merge(into: context)
            message = "Meetings added: \(added). Already saved or in Trash: \(archive.meetings.count - added)."
        } catch { message = error.localizedDescription }
    }

    private func exportFile() {
        do {
            document = try JSONDocument(data: MeetingArchive.export(from: context, only: selected))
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
                let known = Set(try context.fetch(FetchDescriptor<Item>()).compactMap(\.meetingID))
                let skip = archive.meetings.filter { known.contains($0.id) }.count
                preview = "File contains \(archive.folders.count) folders and \(archive.meetings.count) meetings. Add \(archive.meetings.count - skip) meetings and skip \(skip) already saved or in Trash. Matching folders will be reused."
                if OptionalPrompt.importJSON.skip { applyImport(archive) } else { pending = archive }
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
