import SwiftUI
import SwiftData

struct LibraryAction: Identifiable {
    let command: MeetingCommand
    let title: String
    let role: ButtonRole?
    let run: () -> Void
    @MainActor
    static func join(_ item: Item, failure: @escaping (String) -> Void) -> LibraryAction? {
        guard !item.inTrash, item.url != nil else { return nil }
        return LibraryAction(.join) {
            Task { @MainActor in
                do { try await item.join() }
                catch { failure(error.localizedDescription) }
            }
        }
    }

    var id: MeetingCommand { command }
    init(_ command: MeetingCommand, title: String? = nil, role: ButtonRole? = nil, run: @escaping () -> Void) {
        self.command = command
        self.title = title ?? command.rawValue
        self.role = role
        self.run = run
    }
}

/// A short context menu: everyday actions first, Delete last, everything else under More Actions.
struct LibraryContextMenu: View {
    let actions: [LibraryAction]
    private static let everyday: [MeetingCommand] = [
        .join, .details, .edit, .rename, .move, .favorite, .copyLink,
        .renameFolder, .moveFolder,
    ]
    var body: some View {
        let main = Self.everyday.compactMap { command in actions.first { $0.command == command } }
        let removal = actions.filter { $0.role == .destructive }
        let rest = actions.filter { action in
            action.role != .destructive && !Self.everyday.contains(action.command)
        }
        LibraryButtons(actions: main)
        if !rest.isEmpty {
            Menu("More Actions") { LibraryButtons(actions: rest) }
        }
        if !removal.isEmpty {
            Divider()
            LibraryButtons(actions: removal)
        }
    }
}

struct LibraryButtons: View {
    let actions: [LibraryAction]
    var body: some View {
        ForEach(actions) { action in
            Button(action.title, role: action.role, action: action.run)
        }
    }
}

    struct SavedMeetingChoice: Identifiable {
        let id: PersistentIdentifier
        let item: Item
        var label: String
        let favorite: Bool
        let join: LibraryAction?

        @MainActor
        static func list(_ items: [Item], tree: FolderTree, query: String = "",
                         favorite: (Item) -> Bool, failure: @escaping (String) -> Void) -> [Self] {
            let term = query.searchKey
            var rows = items.compactMap { item -> Self? in
                guard !item.inTrash else { return nil }
                let label = "\(item.title) — \(tree.path(item.folderID))"
                guard term.isEmpty || "\(label) \(item.service)".searchKey.contains(term) else { return nil }
                return Self(id: item.persistentModelID, item: item, label: label, favorite: favorite(item),
                            join: LibraryAction.join(item, failure: failure))
            }
            rows.sort {
                if $0.favorite != $1.favorite { return $0.favorite }
                let order = $0.label.localizedStandardCompare($1.label)
                if order != .orderedSame { return order == .orderedAscending }
                return ($0.item.meetingID?.uuidString ?? "") < ($1.item.meetingID?.uuidString ?? "")
            }
            let counts = Dictionary(grouping: rows.indices, by: { rows[$0].label.searchKey })
            for indices in counts.values where indices.count > 1 {
                for (number, index) in indices.enumerated() {
                    rows[index].label += " — \(rows[index].item.service), \(number + 1)"
                }
            }
            return rows
        }
    }

    struct LibraryCommands: FocusedValueKey {
        typealias Value = LibraryCommands
        let actions: [LibraryAction]
        let saved: [SavedMeetingChoice]
        func action(_ command: MeetingCommand) -> LibraryAction? {
            actions.first { $0.command == command }
        }
    }

    extension FocusedValues {
        var libraryCommands: LibraryCommands? {
            get { self[LibraryCommands.self] }
            set { self[LibraryCommands.self] = newValue }
        }
    }

#if os(macOS)
    struct MeetingsMenu: Commands {
        @FocusedValue(\.libraryCommands) private var library
        @Environment(\.openWindow) private var openWindow
        @Environment(\.openSettings) private var openSettings
        @AppStorage("settingsPage") private var page = SettingsPage.meetings

        var body: some Commands {
            CommandGroup(replacing: .newItem) { buttons(.file) }
            CommandGroup(after: .pasteboard) { buttons(.edit) }
            CommandGroup(after: .sidebar) { buttons(.view) }
            CommandMenu("Meeting") {
                buttons(.meeting)
                Divider()
                Menu("Join Saved Meeting") {
                    ForEach(library?.saved ?? []) { choice in
                        if let join = choice.join {
                            Button(choice.label, action: join.run)
                        }
                    }
                }.disabled(library?.saved.isEmpty ?? true)
            }
            CommandMenu("Folder") { buttons(.folder) }
            CommandMenu("Calendar") { buttons(.calendar) }
            CommandMenu("Contacts") { buttons(.contacts) }
            CommandMenu("Tools") { buttons(.tools) }
            CommandGroup(replacing: .help) { buttons(.help) }
        }

        private func buttons(_ group: MeetingCommand.Group) -> some View {
            ForEach(MeetingCommand.allCases.filter { $0.binding.group == group }) { command in
                let action = library?.action(command)
                Button(action?.title ?? command.rawValue, role: action?.role) {
                    if command == .newWindow {
                        openWindow(id: "meetings")
                    } else if let target = command.page {
                        page = target
                        openSettings()
                    } else {
                        action?.run()
                    }
                }
                .keyboardShortcut(command.binding.key, modifiers: command.binding.modifiers)
                .disabled(action == nil && command != .newWindow && command.page == nil)
            }
        }
    }

#endif

    extension MeetingCommand {
        var unavailableReason: String {
            switch self {
            case .renameFolder, .moveFolder, .deleteFolder, .up: "Open a folder first."
            case .folders: "No subfolders are displayed."
            case .meetings: "No meetings are displayed."
            case .join, .copyLink, .schedule, .exportEvent: "Select a meeting with a valid link."
            case .newWindow, .contacts: "Not available on this device."
            default: "Select a meeting first."
            }
        }

        var opensSettings: Bool { page != nil }

        var page: SettingsPage? {
            switch self {
            case .settings: .meetings
            case .backup: .backup
            case .calendarSettings: .calendar
            case .reminders: .reminders
            case .guide: .help
            case .whatsNew: .whatsNew
            default: nil
            }
        }
    }

    struct CommandPalette: View {
        let commands: LibraryCommands
        let choose: (MeetingCommand) -> Void
        @State private var query = ""
        @FocusState private var searching: Bool
        @Environment(\.dismiss) private var dismiss
        private var matches: [MeetingCommand] {
            MeetingCommand.allCases.filter { command in
                let label = commands.action(command)?.title ?? command.rawValue
                return command != .palette
                    && (query.isEmpty
                        || "\(command.binding.group.rawValue) \(label) \(command.shortcut)".searchKey.contains(
                            query.searchKey))
            }
        }
        var body: some View {
            VStack(alignment: .leading) {
                Text("Command Palette").font(.headline).accessibilityAddTraits(.isHeader)
                TextField("Find a command or shortcut", text: $query).focused($searching)
                    .onSubmit {
                        if matches.count == 1, let first = matches.first, commands.action(first) != nil {
                            choose(first)
                        }
                    }
                Text("Press Return for a single match, or choose a command below.").font(.caption)
                if matches.isEmpty { Text("No matching commands.") }
                List(matches) { command in
                    let action = commands.action(command)
                    Button {
                        choose(command)
                    } label: {
                        HStack {
                            VStack(alignment: .leading) {
                                Text(action?.title ?? command.rawValue)
                                if action == nil { Text(command.unavailableReason).font(.callout) }
                            }
                            Spacer()
                            Text(command.shortcut).foregroundStyle(.secondary)
                        }.contentShape(Rectangle())
                    }.buttonStyle(.plain).disabled(action == nil)
                }
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction)
            }
            .padding()
            #if os(macOS)
            .frame(minWidth: 560, minHeight: 420)
            #endif
            .onAppear { searching = true }
        }
    }


private struct SupportPreview: View {
    let draft: SupportDraft
    @State private var status = ""
    @Environment(\.openURL) private var openURL

    var body: some View {
        Text(draft.preview).textSelection(.enabled)
        Group {
            Button("Open Email Draft") {
                #if os(macOS)
                guard let mail = NSSharingService(named: .composeEmail),
                      mail.canPerform(withItems: [draft.body]) else {
                    status = "Mail is unavailable. Choose Copy Message to use webmail."
                    return
                }
                mail.recipients = [SupportDraft.address]
                mail.subject = draft.subject
                mail.perform(withItems: [draft.body])
                status = "Review the draft in Mail. If it did not open, use Copy Message."
                #else
                guard let url = draft.mailURL else {
                    status = "Couldn’t create the draft. Choose Copy Message instead."
                    return
                }
                openURL(url) { opened in
                    status = opened ? "Review and send the draft in your email app."
                        : "No email app is set up. Choose Copy Message and paste it into your email service."
                }
                #endif
            }
            Button("Copy Message") {
                #if os(macOS)
                NSPasteboard.general.clearContents()
                status = NSPasteboard.general.setString(draft.preview, forType: .string)
                    ? "Message copied." : "Copy failed. Select the preview and copy it manually."
                #else
                UIPasteboard.general.string = draft.preview
                status = "Message copied. Paste it into an email to \(SupportDraft.address)."
                #endif
            }
        }
        if !status.isEmpty { Text(status) }
    }
}

struct SupportForm: View {
    @Environment(\.dismiss) private var dismiss
    @State private var draft = SupportDraft()
    @State private var discard = false

    var body: some View {
        #if os(macOS)
        VStack {
            Text("Get Help from Support").font(.title2).accessibilityAddTraits(.isHeader)
            form
            closeButton
        }
        .padding().frame(minWidth: 530, minHeight: 520)
        .interactiveDismissDisabled()
        .confirmationDialog("Discard this support form?", isPresented: $discard) { discardButtons }
        #else
        NavigationStack {
            form
                .navigationTitle("Get Help from Support")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar { ToolbarItem(placement: .cancellationAction) { closeButton } }
        }
        .interactiveDismissDisabled()
        .confirmationDialog("Discard this support form?", isPresented: $discard) { discardButtons }
        #endif
    }

    @ViewBuilder private var discardButtons: some View {
        Button("Discard", role: .destructive) { dismiss() }
        Button("Keep Editing", role: .cancel) {}
    }

    private var closeButton: some View {
        Button("Close") {
            if [draft.summary, draft.message, draft.expected, draft.steps, draft.reply, draft.reader]
                .allSatisfy(\.isEmpty) { dismiss() } else { discard = true }
        }.keyboardShortcut(.cancelAction)
    }

    private var form: some View {
            Form {
                Text("Review your message for private information. No logs or meeting data are attached. Only your email app can send the draft.")
                Picker("Message type", selection: $draft.category) {
                    ForEach(["Question", "Problem", "Accessibility", "Suggestion"], id: \.self) { Text($0) }
                }
                TextField("Subject", text: $draft.summary)
                TextField("What happened or how can we help?", text: $draft.message, axis: .vertical)
                Section("Optional details") {
                    TextField("What you expected", text: $draft.expected, axis: .vertical)
                    TextField("Steps to reproduce", text: $draft.steps, axis: .vertical)
                    TextField("Alternate reply address", text: $draft.reply)
                    TextField("Screen reader", text: $draft.reader)
                }
                Section("Review before sharing") {
                    if draft.ready { SupportPreview(draft: draft).id(draft.preview) }
                    else { Text("Enter a subject and message to preview the draft for \(SupportDraft.address).") }
                }
            }.formStyle(.grouped)
    }
}
