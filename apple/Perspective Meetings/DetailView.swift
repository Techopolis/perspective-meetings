import SwiftUI

struct DetailView: View {
    let item: Item
    let folder: String
    let join: () -> Void
    let edit: () -> Void
    let delete: () -> Void
    @State private var calendar = false
    @State private var exportingEvent = false

    var body: some View {
        ScrollView {
            VStack(spacing: 18) {
                Image(systemName: "video").font(.largeTitle).accessibilityHidden(true)
                Text(item.title).font(.title2).accessibilityAddTraits(.isHeader)
                Text(item.service)
                if let host = item.url?.host { Text(host).textSelection(.enabled) }
                PersonalControls(item: item)
                TransferMenu(selected: item)
                Group {
                    Text("Meeting Help").font(.headline).accessibilityAddTraits(.isHeader)
                    Text("Join opens the saved link. Schedule copies the title and link to a new event. Sharing may include a passcode.")
                }
                Label(folder, systemImage: "folder").foregroundStyle(.secondary)
                Button("Join Meeting", action: join)
                    .buttonStyle(.borderedProminent)
#if !os(macOS)
                    .keyboardShortcut("j")
#endif
                    .disabled(item.url == nil)
                Button("Export Calendar Event (.ics)…") { exportingEvent = true }
                    .sheet(isPresented: $exportingEvent) { MeetingEventExport(item: item) }
                Button("Schedule Meeting") { calendar = true }
                    .disabled(item.url == nil)
                    .sheet(isPresented: $calendar) { CalendarView(meeting: item) }
                Button("Edit Meeting", action: edit)
#if !os(macOS)
                    .keyboardShortcut("e")
#endif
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

#if os(macOS)
private struct EditorWindowAnchor: NSViewRepresentable {
    let anchor: NSView
    func makeNSView(context: Context) -> NSView { anchor }
    func updateNSView(_ view: NSView, context: Context) {}
}
#endif

struct EntryEditor: View {
    @Environment(\.dismiss) private var dismiss
    let entry: Entry
    let folders: [Folder]
    let save: (String, String, UUID?) -> String?
    @State private var name: String
    @State private var link = ""
    @AppStorage("meetingPasteMode") private var pasteMode = MeetingPasteMode.manual
#if os(macOS)
    @State private var windowAnchor = NSView()
#else
    @Environment(\.scenePhase) private var phase
#endif
    @State private var lastCandidate: String?
    @State private var suggestion: String?
    @State private var pasteStatus = "No clipboard suggestion."
    @State private var showPasteStatus = false

    private func checkPasteboard() {
#if os(macOS)
        guard windowAnchor.window?.isKeyWindow == true else { return }
#endif
        guard case .meeting(nil) = entry,
              pasteMode != .manual, suggestion == nil,
              !showPasteStatus, error == nil else { return }
#if os(macOS)
        let copied = NSPasteboard.general.string(forType: .string)
#else
        // Check for text first so iOS asks for paste permission only when something was copied.
        guard UIPasteboard.general.hasStrings || UIPasteboard.general.hasURLs else {
            pasteStatus = "No supported link available."
            return
        }
        let copied = UIPasteboard.general.hasURLs ? UIPasteboard.general.url?.absoluteString : UIPasteboard.general.string
#endif
        guard let candidate = copied?.trimmed,
              Item.validatedURL(candidate) != nil else {
            pasteStatus = "No supported link available."
            return
        }
        let decision = pasteMode.decision(candidate: candidate, previous: lastCandidate, current: link)
        lastCandidate = candidate
        switch decision {
        case .ignore: pasteStatus = "No new link to suggest."
        case .ask: suggestion = candidate
        case .fill:
            link = candidate
            pasteStatus = "Filled the empty meeting link from the clipboard."
        }
    }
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
                    if link.isEmpty {
                        PasteButton(payloadType: String.self) { strings in
                            if let first = strings.first, Item.validatedURL(first) != nil { link = first.trimmed }
                            else { error = "The pasted text isn’t a supported meeting link." }
                        }.accessibilityLabel("Paste meeting link")
                    }
                    if case .meeting(nil) = entry, pasteMode != .manual {
                        Text(pasteStatus).font(.caption)
                        Button("Read Clipboard Status") { showPasteStatus = true }
                            .keyboardShortcut(KeyEquivalent("\u{F709}"), modifiers: [])
                    }
                    Text("Paste a complete link, including https:// or a meeting app scheme. Saving won't open it.").font(.caption)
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
        .frame(minWidth: 440, minHeight: 320)
        .background(EditorWindowAnchor(anchor: windowAnchor).frame(width: 0, height: 0))
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            checkPasteboard()
        }
#else
        .onAppear { checkPasteboard() }
        .onChange(of: phase) { if phase == .active { checkPasteboard() } }
#endif
        .alert(link.isEmpty ? "Paste the copied link?" : "Replace the current link?",
               isPresented: Binding(get: { suggestion != nil }, set: { _ in suggestion = nil }),
               presenting: suggestion) { candidate in
            Button(link.isEmpty ? "Paste" : "Replace") {
                link = candidate
                pasteStatus = "Pasted the copied meeting link."
            }
            Button("Cancel", role: .cancel) { pasteStatus = "Kept the link field unchanged." }
        } message: { _ in Text("The clipboard contains a supported link. Review it before saving.") }
        .alert("Clipboard Status", isPresented: $showPasteStatus) {
            Button("OK") {}
        } message: { Text(pasteStatus) }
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
