import SwiftUI

struct DetailView: View {
    let item: Item
    let folder: String
    let join: () -> Void
    let edit: () -> Void
    let delete: () -> Void

    var body: some View {
        ScrollView {
            VStack(spacing: 18) {
                Image(systemName: "video").font(.largeTitle).accessibilityHidden(true)
                Text(item.service)
                Label(folder, systemImage: "folder").foregroundStyle(.secondary)
                Button("Join Meeting", action: join)
                    .buttonStyle(.borderedProminent)
                    .keyboardShortcut("j")
                    .disabled(item.url == nil)
                Button("Edit Meeting", action: edit).keyboardShortcut("e")
                if let url = item.url {
                    ShareLink(item: url, subject: Text("Meeting shared from Perspective Meetings"),
                              message: Text("Meeting named: \(item.title)")) {
                        Label("Share Meeting", systemImage: "square.and.arrow.up")
                    }
                } else {
                    Text("Edit this meeting to fix its link.")
                }
                Button("Delete Meeting", role: .destructive, action: delete)
            }
            .multilineTextAlignment(.center)
            .padding()
            .frame(maxWidth: .infinity)
        }
        .navigationTitle(item.title)
    }
}

enum Entry: Identifiable {
    case meeting(Item?)
    case folder(Folder?)

    var id: String { title }
    var title: String {
        switch self {
        case .meeting(let item): item == nil ? "New Meeting" : "Edit Meeting"
        case .folder(let folder): folder == nil ? "New Folder" : "Edit Folder"
        }
    }
    var name: String {
        switch self {
        case .meeting(let item): item?.title ?? ""
        case .folder(let folder): folder?.name ?? ""
        }
    }
}

struct EntryEditor: View {
    @Environment(\.dismiss) private var dismiss
    let entry: Entry
    let folders: [Folder]
    let save: (String, String, UUID?) -> String?
    @State private var name: String
    @State private var link = ""
    @State private var destination: UUID?
    @State private var error: String?

    init(entry: Entry, folders: [Folder], parent: UUID?,
         save: @escaping (String, String, UUID?) -> String?) {
        self.entry = entry
        self.folders = folders
        self.save = save
        _name = State(initialValue: entry.name)
        _destination = State(initialValue: parent)
        if case .meeting(let item) = entry {
            _link = State(initialValue: item?.link ?? "")
        }
    }

    var body: some View {
        let tree = FolderTree(folders)
        NavigationStack {
            Form {
                TextField("Name", text: $name)
                if case .meeting = entry {
                    TextField("Meeting link", text: $link)
#if os(iOS)
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
#endif
                        .autocorrectionDisabled()
                }
                Picker("Folder", selection: $destination) {
                    Text("Meetings (Top Level)").tag(nil as UUID?)
                    ForEach(folders) { folder in
                        if case .folder(let edited?) = entry, !tree.canMove(edited, into: folder.folderID) {
                            EmptyView()
                        } else {
                            Text(tree.path(folder.folderID)).tag(folder.folderID)
                        }
                    }
                }
            }
            .formStyle(.grouped)
#if os(iOS) || os(visionOS)
            .navigationBarTitleDisplayMode(.inline)
#else
            .navigationTitle(entry.title)
#endif
            .toolbar {
#if os(iOS) || os(visionOS)
                ToolbarItem(placement: .topBarLeading) { cancelButton }
                ToolbarItem(placement: .principal) {
                    Text(entry.title).font(.headline).accessibilityAddTraits(.isHeader)
                }
                ToolbarItem(placement: .topBarTrailing) { saveButton }
#else
                ToolbarItem(placement: .cancellationAction) { cancelButton }
                ToolbarItem(placement: .confirmationAction) { saveButton }
#endif
            }
            .alert("Couldn’t Save", isPresented: Binding(get: { error != nil }, set: { _ in error = nil })) {
                Button("OK") {}
            } message: { Text(error ?? "") }
        }
#if os(macOS)
        .frame(minWidth: 440, minHeight: 280)
#endif
    }

    private var cancelButton: some View {
        Button("Cancel") { dismiss() }
            .keyboardShortcut(.cancelAction)
    }

    private var saveButton: some View {
        Button("Save") {
            error = save(name.trimmed, link.trimmed, destination)
            if error == nil { dismiss() }
        }
        .keyboardShortcut(.defaultAction)
        .disabled(name.trimmed.isEmpty)
    }
}
