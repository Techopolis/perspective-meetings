import SwiftUI
import SwiftData

struct ContentView: View {
    var offline = false
    var switchLibrary: (() -> Void)?

    @Environment(\.modelContext) private var context
    @Environment(\.scenePhase) private var phase
    @Query private var items: [Item]
    @Query(sort: \Folder.name) private var allFolders: [Folder]
    private var folders: [Folder] { allFolders.filter { !$0.isSystemFolder && $0.folderID != nil } }
    private var active: [Item] { items.filter { !$0.inTrash } }
    @State private var settings = false
    @State private var requestedSettings: SettingsPage?
    @State private var exportContacts = false
    @State private var reviewContact = false
    @State private var reminderPage: ReminderPage?
    @State private var calendar: EventListing?
    @State private var transferRequest: TransferRequest?
    @State private var exportingEvent: Item?
    @State private var scheduled: Item?
    @State private var tools: Item?
    @State private var rename: Entry?
    @State private var newName = ""
    @State private var showPalette = false
    @State private var contextHelp: String?
    @State private var notificationPrompt = false
    @State private var showUpdates = false
    @State private var copyURL: URL?
    @AppStorage("skipCopyPrompt") private var skipCopy = false
    @State private var showSupport = false
    @State private var website: MeetingCommand?
    @State private var pendingCommand: MeetingCommand?
#if os(macOS)
    @Environment(\.openWindow) private var openWindow
    @FocusState private var searchFocused: Bool
    @FocusState private var keyboardRow: UUID?
    @AppStorage("showMenuBar") private var menuVisible = true
    @AppStorage("minimizeToMenu") private var minimizeToMenu = false
    @Environment(\.openSettings) private var openSettings
    @AppStorage("settingsPage") private var settingsPage = SettingsPage.meetings
#else
    @State private var showLog = false
#endif
    @Environment(\.openURL) private var openURL
    @State private var showRecovery = false
    @State private var olderMeetings: [OlderMeeting] = []
    @State private var showTrash = false
    @SceneStorage("all") private var syncedAll = false
    @State private var localAll = false
    private var showAll: Bool {
        get { offline ? localAll : syncedAll }
        nonmutating set { if offline { localAll = newValue } else { syncedAll = newValue } }
    }
    @SceneStorage("favorites") private var syncedFavorites = false
    @State private var localFavorites = false
    private var favorites: Bool {
        get { offline ? localFavorites : syncedFavorites }
        nonmutating set { if offline { localFavorites = newValue } else { syncedFavorites = newValue } }
    }
    @SceneStorage("folder") private var storedFolder = ""
    @SceneStorage("meeting") private var storedMeeting = ""
    @State private var query = ""
    @AccessibilityFocusState private var focus: UUID?
    @AppStorage("showProvider") private var showProvider = true
    @AppStorage("counts") private var counts = true
    @AppStorage("alphabetical") private var alphabetical = false
    private var searching: Bool { !query.searchKey.isEmpty }
    private var details: PersonalDetails { offline ? .offline : .shared }
    @State private var preferredColumn: NavigationSplitViewColumn = .sidebar
    @State private var currentID: UUID?
    @State private var selection: Item?
    @State private var editor: Entry?
    @State private var deletion: Entry?
    @State private var error: String?

    private var tree: FolderTree { FolderTree(folders) }
    private var current: Folder? { tree.ancestors(currentID).first }
    private var visibleItems: [Item] {
        let tree = tree
        let parent = current?.folderID
        let key = query.searchKey
        let matches = active.reversed().filter { item in
            if !key.isEmpty {
                let path = tree.path(item.folderID)
                return "\(path) / \(item.title)".searchKey.contains(key) || item.service.searchKey.contains(key)
            }
            if favorites { return details.record(item).favorite }
            return showAll || tree.ancestors(item.folderID).first?.folderID == parent
        }
        return alphabetical ? matches.sorted { $0.title.localizedStandardCompare($1.title) == .orderedAscending } : matches
    }

    private var folderCounts: [UUID:Int] {
        var result = [UUID:Int]()
        let tree = tree
        for item in active {
            for folder in tree.ancestors(item.folderID) {
                if let id = folder.folderID { result[id, default: 0] += 1 }
            }
        }
        return result
    }

    private var children: [Folder] {
        let tree = tree
        let parent = current?.folderID
        if searching { return folders.filter { tree.path($0.folderID).searchKey.contains(query.searchKey) } }
        if showAll || favorites { return [] }
        return folders.filter { tree.ancestors($0.folderID).dropFirst().first?.folderID == parent }
    }

    // Observe imported CloudKit changes as well as local edits in any window.
    private var searchSnapshot: [[String]] {
        items.map { [$0.meetingID?.uuidString ?? "", $0.title, $0.folderID?.uuidString ?? "", $0.folder?.title ?? "", String($0.inTrash)] } +
        allFolders.map { [$0.folderID?.uuidString ?? "", $0.title, $0.parentID?.uuidString ?? ""] }
    }

    var body: some View {
        NavigationSplitView(preferredCompactColumn: $preferredColumn) {
            sidebar
                .safeAreaInset(edge: .bottom) { DueReminderButton { reminderPage = .due } }
#if os(macOS)
                .safeAreaInset(edge: .top) {
                    TextField("Search meetings, providers and folders", text: $query)
                        .focused($searchFocused)
                        .onExitCommand { query = ""; searchFocused = false }
                        .padding(8)
                }
#else
                .searchable(text: $query, prompt: "Meetings, providers and folders")
#endif
                .navigationTitle(favorites ? "Favorites" : showAll ? "All Meetings" : (current?.title ?? "Meetings"))
#if os(macOS)
                .navigationSplitViewColumnWidth(min: 230, ideal: 300)
#endif
                .toolbar {
                    ToolbarItem {
                        Button("Calendar", systemImage: "calendar") { calendar = .calendar }
#if !os(macOS)
                            .keyboardShortcut("k")
#endif
                    }
#if os(macOS)
                    ToolbarItem { SettingsLink { Label("Settings", systemImage: "gear") } }
#else
                    ToolbarItem {
                        Button("Review or Edit Contact", systemImage: "person.crop.circle") { reviewContact = true }
                            .keyboardShortcut("c", modifiers: [.command, .option])
                    }
                    ToolbarItem { Button("Settings", systemImage: "gear") { settings = true }.keyboardShortcut(",") }
                    ToolbarItem { moreMenu }
#endif
                    ToolbarItem {
                        Button { editor = .folder(nil) } label: {
                            Label("New Folder", systemImage: "folder.badge.plus")
                        }
#if !os(macOS)
                        .keyboardShortcut("n", modifiers: [.command, .shift])
#endif
                    }
                    ToolbarItem {
                        Button { editor = .meeting(nil) } label: {
                            Label("Add Meeting", systemImage: "plus")
                        }
#if !os(macOS)
                        .keyboardShortcut("n")
#endif
                    }
                }
        } detail: {
            if let selection, active.contains(selection) {
                DetailView(item: selection, folder: tree.path(selection.folderID),
                           join: { join(selection) }, edit: { editor = .meeting(selection) },
                           delete: { deletion = .meeting(selection) })
            } else {
                ContentUnavailableView("Select a Meeting", systemImage: "video",
                    description: Text("Choose a saved meeting or use Add Meeting to save a link."))
            }
        }
#if os(macOS)
        .background(LibraryWindowAnchor().frame(width: 0, height: 0))
        .focusedSceneValue(\.libraryCommands, commands)
        .onReceive(NotificationCenter.default.publisher(for: NSWindow.didMiniaturizeNotification)) { notice in
            guard menuVisible, minimizeToMenu, let window = notice.object as? NSWindow,
                  LibraryWindowAnchor.windows.contains(window), window.isMiniaturized else { return }
            window.deminiaturize(nil)
            window.orderOut(nil)
        }
        .onChange(of: menuVisible && minimizeToMenu) {
            if !menuVisible || !minimizeToMenu {
                for window in LibraryWindowAnchor.windows.allObjects where !window.isVisible && !window.isMiniaturized {
                    window.orderFront(nil)
                }
            }
        }
#else
        .sheet(isPresented: $settings) { Preferences() }
        .sheet(item: $requestedSettings) { page in Preferences(initialPage: page) }
        .sheet(isPresented: $showLog) { DiagnosticsReview(file: diagnosticsLog) }
        .onChange(of: Reminders.shared.presentDue, initial: true) {
            if Reminders.shared.presentDue {
                Reminders.shared.presentDue = false
                if reminderPage == nil { reminderPage = .due }
            }
        }
#endif
        .alert("Context Help", isPresented: Binding(get: { contextHelp != nil }, set: { _ in contextHelp = nil })) {
#if os(macOS)
            Button("Keyboard Shortcuts") { settingsPage = .help; openSettings() }
#else
            Button("Keyboard Shortcuts") { requestedSettings = .help }
#endif
            Button("Close", role: .cancel) {}
        } message: { Text(contextHelp ?? "") }
        .alert("Request a test notification?", isPresented: $notificationPrompt) {
            Button("Test") { deliverTest() }
            Button("Cancel", role: .cancel) {}
        }
        .sheet(isPresented: $showUpdates) { UpdateReview() }
        .alert("Copy meeting link?", isPresented: Binding(get: { copyURL != nil }, set: { _ in copyURL = nil }),
               presenting: copyURL) { url in
            Button("Copy") { copyMeetingURL(url) }
            Button("Copy and Don’t Ask Again") { skipCopy = true; copyMeetingURL(url) }
            Button("Cancel", role: .cancel) {}
        } message: { _ in Text("Links can contain passcodes. Other apps may read the clipboard.") }
        .sheet(isPresented: $showSupport) { SupportForm() }
        .alert("Open GitHub?", isPresented: Binding(get: { website != nil }, set: { _ in website = nil }),
               presenting: website) { command in
            Button("Open in Browser") { openProject(command) }
            Button("Cancel", role: .cancel) {}
        } message: { command in
            Text(command == .report ? "GitHub issues are public. Remove private links, notes and contact details before you submit." : "View project releases in your browser. Use TestFlight or the App Store to update this app.")
        }
        .sheet(isPresented: $showPalette, onDismiss: {
            if let pendingCommand {
                self.pendingCommand = nil
                commands.action(pendingCommand)?.run()
            }
        }) {
            CommandPalette(commands: commands) { command in
                pendingCommand = command
                showPalette = false
            }
        }
        .background { TransferMenu(request: $transferRequest) }
        .sheet(isPresented: $reviewContact) { ContactReview() }
        .sheet(isPresented: $exportContacts) { ContactExport() }
        .sheet(item: $reminderPage) { ReminderList(page: $0) }
        .sheet(item: $exportingEvent) { MeetingEventExport(item: $0) }
        .sheet(item: $scheduled) { CalendarView(meeting: $0) }
        .sheet(item: $tools) { item in
            NavigationStack {
                Form {
                    PersonalControls(item: item)
                    TransferMenu(selected: item)
                    if let url = item.url {
                        ShareLink(item: url, subject: Text("Meeting shared from Perspective Meetings"),
                            message: Text("Meeting named: \(item.title)")) { Text("Share Meeting") }
                    }
                }.formStyle(.grouped)
                .navigationTitle(item.title)
                .toolbar { Button("Done") { tools = nil } }
            }
#if os(macOS)
            .frame(minWidth: 440, minHeight: 290)
#endif
        }
        .alert("Rename “\(rename?.name ?? "")”", isPresented: Binding(get: { rename != nil }, set: { _ in rename = nil }), presenting: rename) { entry in
            TextField("New name", text: $newName)
            Button("Rename") { renameEntry(entry) }.disabled(newName.trimmed.isEmpty)
            Button("Cancel", role: .cancel) {}
        }
        .sheet(item: $calendar) { CalendarView(initialListing: $0) }
        .sheet(isPresented: $showRecovery) {
            NavigationStack {
                List {
                    Text("Choose a meeting to add at the top level. Meetings already saved or in Trash are excluded.")
                    let available = olderMeetings.filter { !items.contains(where: $0.matches) }
                    if available.isEmpty {
                        Text("No additional meetings found on this device.")
                    }
                    ForEach(available) { meeting in
                        Button {
                            do { try meeting.restore(in: context) }
                            catch {
                                showRecovery = false
                                self.error = error.localizedDescription
                            }
                        } label: {
                            VStack(alignment: .leading) {
                                Text("Recover “\(meeting.name ?? "Untitled")”")
                                Text(meeting.link ?? "No link").font(.caption)
                            }
                        }
                    }
                }
                .navigationTitle("Recover Older Meetings")
                .toolbar { Button("Done") { showRecovery = false } }
            }
        }
        .sheet(isPresented: $showTrash) {
            NavigationStack {
                List(items.filter { $0.inTrash }) { item in
                    HStack {
                        Text(item.title)
                        Spacer()
                        Button("Restore") {
                            item.folder = nil
                            item.folderID = nil
                            item.isDeleted = false
                            do { try context.save() }
                            catch { context.rollback(); self.error = error.localizedDescription }
                            showTrash = false
                        }
                    }
                }
                .navigationTitle("Trash")
                .toolbar { Button("Done") { showTrash = false } }
            }
#if os(macOS)
            .frame(minWidth: 400, minHeight: 300)
#endif
        }
        .sheet(item: $editor) { entry in
            EntryEditor(entry: entry, folders: folders, parent: parent(for: entry)) { name, link, parent in
                save(entry, name: name, link: link, parent: parent)
            }
        }
        .alert("Delete “\(deletion?.name ?? "")”?", isPresented: Binding(
            get: { deletion != nil }, set: { _ in deletion = nil }), presenting: deletion) { entry in
            Button("Delete", role: .destructive) { remove(entry) }
            Button("Cancel", role: .cancel) {}
        } message: { entry in
            if case .folder = entry {
                Text("Meetings and subfolders will move up one level.")
            } else {
                Text("You can restore this meeting from Trash.")
            }
        }
        .alert("Perspective Meetings", isPresented: Binding(
            get: { error != nil }, set: { _ in error = nil })) {
                Button("OK") {}
            } message: { Text(error ?? "") }
        .onAppear {
            guard !offline else { return }
            if let id = UUID(uuidString: storedFolder), !tree.ancestors(id).isEmpty { currentID = id }
            if let id = UUID(uuidString: storedMeeting), let item = active.first(where: { $0.meetingID == id }) {
                selection = item
            }
        }
        .onChange(of: currentID) { if !offline { storedFolder = currentID?.uuidString ?? "" } }
        .onChange(of: selection) { old, new in
            if !offline { storedMeeting = new?.meetingID?.uuidString ?? "" }
            if new == nil { focus = old?.meetingID }
        }
        .onChange(of: searchSnapshot, initial: true) {
            if !offline { MeetingIndex.update() }
            if let selection, !items.contains(selection) { self.selection = nil }
        }
        .onChange(of: MeetingNavigation.shared.requestedID, initial: true) { openRequestedMeeting() }
        .onChange(of: MeetingNavigation.shared.requestedScreen, initial: true) { openRequestedScreen() }
        .onChange(of: phase) {
            if phase == .active {
                MeetingIndex.update()
                Reminders.shared.update()
                openRequestedMeeting()
                openRequestedScreen()
            }
        }
    }

    private func openRequestedScreen() {
        guard phase == .active, let screen = MeetingNavigation.shared.requestedScreen else { return }
        MeetingNavigation.shared.requestedScreen = nil
        switch screen {
        case .due: reminderPage = .due
        case .calendar: calendar = .calendar
        case .newMeeting: editor = .meeting(nil)
        case .joinNext:
            guard let next = Reminders.shared.nextJoinable(), let url = Item.validatedURL(next.link) else {
                error = "No upcoming event with a reminder and a meeting link."
                return
            }
            openURL(url) { opened in
                if !opened { error = "Couldn’t open the meeting link." }
            }
        }
    }

    private func openRequestedMeeting() {
        guard phase == .active, let id = MeetingNavigation.shared.requestedID else { return }
        if offline {
            error = "This result belongs to the synced library. Return to that library to view the meeting."
            return
        }
        MeetingNavigation.shared.requestedID = nil
        do {
            let item = try MeetingStore.item(for: id, in: context)
            showAll = false
            favorites = false
            query = ""
            currentID = item.folderID
            selection = item
            preferredColumn = .detail
        } catch {
            self.error = error.localizedDescription
        }
    }

    private var sidebar: some View {
        List(selection: $selection) {
            let totals = counts ? folderCounts : [:]
            if offline {
                Section("On-Device Library") {
                    Button("Return to Synced Library") { switchLibrary?() }
                    Text("Meetings stay on this device. Both libraries use the same calendar and reminders. Siri and Spotlight use the synced library.")
                        .font(.footnote)
                }
            }
            if !searching && (showAll || favorites) {
                Button("Back to Meetings") { showAll = false; favorites = false; selection = nil }
            } else if !searching && current == nil {
#if os(macOS)
                Button("Transfer Meetings", systemImage: "arrow.left.arrow.right") {
                    settingsPage = .backup
                    openSettings()
                }
#else
                TransferMenu()
#endif
                Button("Favorites", systemImage: "star") { favorites = true; selection = nil }
                Button { showAll = true; selection = nil } label: {
                    Label("All Meetings", systemImage: "video")
                }
            }
            if !searching, let current {
                Button {
                    selection = nil
                    currentID = current.parentID
                    focus = current.folderID
                } label: {
                    Label("Back to \(tree.path(current.parentID))", systemImage: "chevron.backward")
                }
#if !os(macOS)
                .keyboardShortcut(.upArrow, modifiers: .command)
#endif
            }
            ForEach(children) { folder in
                Button {
                    selection = nil
                    query = ""
                    favorites = false
                    showAll = false
                    currentID = folder.folderID
                } label: {
                    VStack(alignment: .leading) {
                        Label(searching ? tree.path(folder.folderID) : folder.title, systemImage: "folder")
                        if counts {
                            let count = folder.folderID.flatMap { totals[$0] } ?? 0
                            Text(count == 1 ? "1 meeting" : "\(count) meetings").font(.caption)
                        }
                    }.accessibilityElement(children: .combine)
                }
#if os(macOS)
                .focused($keyboardRow, equals: folder.folderID)
#endif
                .accessibilityFocused($focus, equals: folder.folderID)
                .contextMenu { LibraryContextMenu(actions: folderActions(folder)) }
#if !os(macOS)
                .swipeActions {
                    Button("Delete", role: .destructive) { deletion = .folder(folder) }
                    Button("Rename") { startRename(.folder(folder)) }
                }
#endif
                .accessibilityActions { LibraryButtons(actions: folderActions(folder)) }
            }
            ForEach(visibleItems) { item in
                NavigationLink(value: item) {
                    VStack(alignment: .leading) {
                        Text(item.title)
                        if details.record(item).favorite { Label("Favorite", systemImage: "star.fill").font(.caption) }
                        if showAll || searching || favorites { Text(tree.path(item.folderID)).font(.caption) }
                        if showProvider { Text(item.service).font(.caption).foregroundStyle(.secondary) }
                    }
                }
#if os(macOS)
                .focused($keyboardRow, equals: item.meetingID)
#endif
                .accessibilityFocused($focus, equals: item.meetingID)
                .contextMenu { LibraryContextMenu(actions: meetingActions(item)) }
                .accessibilityActions { LibraryButtons(actions: meetingActions(item)) }
#if !os(macOS)
                .swipeActions {
                    Button("Delete", role: .destructive) { deletion = .meeting(item) }
                    Button("Edit") { editor = .meeting(item) }
                }
#endif
            }
            if !searching && !favorites && current == nil && !showAll && items.contains(where: { $0.inTrash }) {
                Button { showTrash = true } label: { Label("Trash", systemImage: "trash") }
            }
            if !offline && !searching && !favorites && current == nil && !showAll, let source = OlderMeeting.source {
                Button("Recover Older Meetings") {
                    do {
                        olderMeetings = try OlderMeeting.read(from: source)
                        showRecovery = true
                    } catch {
                        self.error = "Couldn’t read older meetings. The original database is unchanged."
                    }
                }
            }
            if children.isEmpty && visibleItems.isEmpty {
                Text(searching ? "No matching meetings or folders." : favorites ? "Choose Add to Favorites in meeting details." : "Use Add Meeting or New Folder to get started.").foregroundStyle(.secondary)
            }
        }
#if os(macOS)
        // Press Delete or Command-Delete on a selected meeting to move it to Trash after a confirmation.
        .onDeleteCommand { if let selection { deletion = .meeting(selection) } }
#endif
    }

    private func parent(for entry: Entry) -> UUID? {
        switch entry {
        case .meeting(let item?): return tree.ancestors(item.folderID).first?.folderID
        case .folder(let folder?): return tree.ancestors(folder.folderID).dropFirst().first?.folderID
        default: return current?.folderID
        }
    }

    private func join(_ item: Item) {
        LibraryAction.join(item, failure: { error = $0 })?.run()
    }

    private func save(_ entry: Entry, name: String, link: String, parent: UUID?) -> String? {
        if parent != nil && tree.ancestors(parent).isEmpty { return "Choose an available folder." }
        var savedID: UUID?
        switch entry {
        case .meeting(let existing):
            guard Item.validatedURL(link) != nil else { return "Enter a valid meeting link, including its scheme such as https://." }
            if let existing, !items.contains(existing) { return "This meeting was deleted." }
            let item = existing ?? Item(name: name, link: link)
            if existing == nil { context.insert(item) }
            savedID = item.meetingID
            item.name = name
            item.link = link
            item.folderID = parent
            item.folder = tree.ancestors(parent).first
        case .folder(let existing):
            if let existing, !folders.contains(existing) || !tree.canMove(existing, into: parent) {
                return "Choose a different parent folder."
            }
            if folders.contains(where: { $0 != existing && $0.parentID == parent && $0.title.searchKey == name.searchKey }) {
                return "A folder with this name already exists here."
            }
            let folder = existing ?? Folder(name: name)
            if existing == nil { context.insert(folder) }
            savedID = folder.folderID
            folder.name = name
            folder.parentID = parent
        }
        do {
            try context.save()
            if parent != current?.folderID { selection = nil }
            focus = savedID
            return nil
        } catch {
            context.rollback()
            return error.localizedDescription
        }
    }

    private func remove(_ entry: Entry) {
        switch entry {
        case .meeting(let item?):
            if selection == item { selection = nil }
            let trash = allFolders.first(where: { $0.isSystemFolder }) ?? Folder(name: "Trash")
            if trash.modelContext == nil { trash.isSystemFolder = true; context.insert(trash) }
            item.isDeleted = true
            item.folder = trash
            item.folderID = nil
        case .folder(let folder?):
            for item in items where item.folderID == folder.folderID { item.folderID = folder.parentID; item.folder = tree.ancestors(folder.parentID).first }
            for child in folders where child.parentID == folder.folderID { child.parentID = folder.parentID }
            context.delete(folder)
        default: return
        }
        do { try context.save() }
        catch {
            context.rollback()
            self.error = error.localizedDescription
        }
    }
}

private extension ContentView {
    func startRename(_ entry: Entry) {
        newName = entry.name
        rename = entry
    }

    func renameEntry(_ entry: Entry) {
        let name = newName.trimmed
        guard !name.isEmpty else { return }
        switch entry {
        case .meeting(let item?) where active.contains(item):
            item.name = name
            focus = item.meetingID
        case .folder(let folder?) where folders.contains(folder):
            guard !folders.contains(where: {
                $0 != folder && $0.parentID == folder.parentID && $0.title.searchKey == name.searchKey
            }) else {
                error = "A folder with this name already exists here."
                return
            }
            folder.name = name
            focus = folder.folderID
        default:
            error = "This item is no longer available."
            return
        }
        do { try context.save() }
        catch { context.rollback(); self.error = error.localizedDescription }
    }

    func folderActions(_ folder: Folder) -> [LibraryAction] {
        [
            LibraryAction(.renameFolder) { startRename(.folder(folder)) },
            LibraryAction(.moveFolder) { editor = .folder(folder) },
            LibraryAction(.deleteFolder, role: .destructive) { deletion = .folder(folder) }
        ]
    }

    private func deliverTest() {
        Task {
            do { try await Reminders.shared.testDelivery() }
            catch { self.error = "Check notification permissions in system settings." }
        }
    }

    private func openProject(_ command: MeetingCommand) {
        let path = command == .report ? "issues/new" : "releases"
        if let url = URL(string: "https://github.com/Techopolis/perspective-meetings/" + path) {
#if os(macOS)
            NSWorkspace.shared.open(url)
#else
            openURL(url)
#endif
        }
    }

    private func copyMeetingURL(_ url: URL) {
#if os(macOS)
        NSPasteboard.general.clearContents()
        if !NSPasteboard.general.setString(url.absoluteString, forType: .string) { error = "Couldn’t copy link." }
#else
        UIPasteboard.general.string = url.absoluteString
#endif
    }

    func meetingActions(_ item: Item) -> [LibraryAction] {
        var actions = [LibraryAction(.details) {
            selection = item
            preferredColumn = .detail
        }]
        if let url = item.url, let join = LibraryAction.join(item, failure: { error = $0 }) {
            actions.insert(join, at: 0)
            actions.append(LibraryAction(.exportEvent) { exportingEvent = item })
            actions.append(LibraryAction(.schedule) { scheduled = item })
            actions.append(LibraryAction(.copyLink) {
                if skipCopy { copyMeetingURL(url) } else { copyURL = url }
            })
        }
        actions += [
            LibraryAction(.rename) { startRename(.meeting(item)) },
            LibraryAction(.edit) { editor = .meeting(item) },
            LibraryAction(.move) { editor = .meeting(item) },
            LibraryAction(.favorite, title: details.record(item).favorite ? "Remove from Favorites" : "Add to Favorites") {
                do { try details.update(item) { $0.favorite.toggle() } }
                catch { self.error = "Couldn’t update favorites." }
            },
            LibraryAction(.more) { tools = item },
            LibraryAction(.exportSelected) { transferRequest = TransferRequest(.selected(item)) },
            LibraryAction(.delete, role: .destructive) { deletion = .meeting(item) }
        ]
        return actions
    }

#if !os(macOS)
    private var diagnosticsLog: URL { MacLog.directory.appending(path: "Meetings.log") }

    /// Every library command available on iPhone, iPad and Apple Vision Pro.
    var commands: LibraryCommands {
        var actions = [
            LibraryAction(.newMeeting) { editor = .meeting(nil) },
            LibraryAction(.newFolder) { editor = .folder(nil) },
            LibraryAction(.importJSON) { transferRequest = TransferRequest(.importFile) },
            LibraryAction(.exportJSON) { transferRequest = TransferRequest(.all) },
            LibraryAction(.due) { reminderPage = .due },
            LibraryAction(.manage) { reminderPage = .manage },
            LibraryAction(.calendar) { calendar = .calendar },
            LibraryAction(.findEvents) { calendar = .search },
            LibraryAction(.recurringEvents) { calendar = .series },
            LibraryAction(.agenda) { calendar = .calendar },
            LibraryAction(.trash) { showTrash = true },
            LibraryAction(.favorites) { showLibrary(favoritesOnly: true) },
            LibraryAction(.all) { showLibrary(favoritesOnly: false) },
            LibraryAction(.root) { showLibrary(favoritesOnly: false); showAll = false },
            LibraryAction(.refresh) {
                MeetingIndex.update()
                CalendarStore.shared.refresh()
                Reminders.shared.update()
                error = "Refreshed the meeting index, calendar and reminders."
            },
            LibraryAction(.status) {
                error = "\(children.count) folders and \(visibleItems.count) meetings displayed. \(active.count) active meetings in the library."
            },
            LibraryAction(.testNotification) {
                if OptionalPrompt.test.skip { deliverTest() } else { notificationPrompt = true }
            },
            LibraryAction(.palette) { showPalette = true },
            LibraryAction(.reviewContact) { reviewContact = true },
            LibraryAction(.exportContacts) { exportContacts = true },
            LibraryAction(.contacts) {
                if let url = URL(string: "contacts://") { openURL(url) { if !$0 { error = "Contacts isn’t available." } } }
            },
            LibraryAction(.help) {
                if let selection, visibleItems.contains(selection) {
                    contextHelp = "Open Meeting Details before joining. Use the Actions rotor on a meeting to join, schedule, copy, move, rename or share it."
                } else if favorites {
                    contextHelp = "Favorites shows starred meetings across folders. Removing a favorite keeps the meeting in its folder."
                } else {
                    contextHelp = "Search finds meetings by title, provider or folder path. Use the More menu or Command-Shift-P for every command. Command-N adds a meeting. Command-K opens Calendar."
                }
            },
            LibraryAction(.support) { showSupport = true },
            LibraryAction(.updates) { showUpdates = true },
            LibraryAction(.logs, title: "Review Diagnostics Log…") { MacLog.record(.diagnostics); showLog = true },
            LibraryAction(.report) { if OptionalPrompt.issue.skip { openProject(.report) } else { website = .report } },
            LibraryAction(.releases) { if OptionalPrompt.releases.skip { openProject(.releases) } else { website = .releases } }
        ]
        for command in MeetingCommand.allCases where command.opensSettings {
            actions.append(LibraryAction(command) { requestedSettings = command.page })
        }
        if let current {
            actions += folderActions(current)
            actions.append(LibraryAction(.up) {
                query = ""
                selection = nil
                currentID = current.parentID
                focus = current.folderID
            })
        }
        if let first = visibleItems.first {
            actions.append(LibraryAction(.meetings) { focus = first.meetingID })
        }
        if let id = children.first?.folderID {
            actions.append(LibraryAction(.folders) { focus = id })
        }
        if let selection, visibleItems.contains(selection) { actions += meetingActions(selection) }
        let saved = SavedMeetingChoice.list(items, tree: tree,
            favorite: { details.record($0).favorite }, failure: { error = $0 })
        return LibraryCommands(actions: actions, saved: saved.filter { $0.join != nil })
    }

    private var moreMenu: some View {
        Menu {
            if switchLibrary != nil {
                Button(offline ? "Return to Synced Library" : "Open On-Device Library") { switchLibrary?() }
            }
            let library = commands
            let groups = [MeetingCommand.Group.file, .edit, .view, .meeting, .folder, .calendar, .contacts, .tools, .help]
                .filter { group in MeetingCommand.allCases.contains { $0.binding.group == group && library.action($0) != nil } }
            ForEach(groups, id: \.self) { group in
                Section(group.rawValue) {
                    ForEach(MeetingCommand.allCases.filter { $0.binding.group == group }) { command in
                        if let action = library.action(command) {
                            Button(action.title, role: action.role, action: action.run)
                                .keyboardShortcut(command.menuShortcut)
                        }
                    }
                }
            }
        } label: {
            Label("More", systemImage: "ellipsis.circle")
        }
        .accessibilityLabel("More commands")
    }

    func showLibrary(favoritesOnly: Bool) {
        selection = nil
        query = ""
        currentID = nil
        favorites = favoritesOnly
        showAll = !favoritesOnly
    }
#endif

#if os(macOS)
    var commands: LibraryCommands {
        var actions = [
            LibraryAction(.newWindow) { openWindow(id: "meetings") },
            LibraryAction(.newMeeting) { editor = .meeting(nil) },
            LibraryAction(.newFolder) { editor = .folder(nil) },
            LibraryAction(.importJSON) { transferRequest = TransferRequest(.importFile) },
            LibraryAction(.exportJSON) { transferRequest = TransferRequest(.all) },
            LibraryAction(.due) { reminderPage = .due },
            LibraryAction(.manage) { reminderPage = .manage },
            LibraryAction(.calendar) { calendar = .calendar },
            LibraryAction(.findEvents) { calendar = .search },
            LibraryAction(.recurringEvents) { calendar = .series },
            LibraryAction(.agenda) { calendar = .calendar },
            LibraryAction(.trash) { showTrash = true },
            LibraryAction(.favorites) { showLibrary(favoritesOnly: true) },
            LibraryAction(.all) { showLibrary(favoritesOnly: false) },
            LibraryAction(.root) { showLibrary(favoritesOnly: false); showAll = false },
            LibraryAction(.search) { searchFocused = true },
            LibraryAction(.refresh) {
                MeetingIndex.update()
                CalendarStore.shared.refresh()
                error = "Refreshed the meeting index. The list updates automatically when saved meetings change."
            },
            LibraryAction(.status) {
                error = "\(children.count) folders and \(visibleItems.count) meetings displayed. \(active.count) active meetings in the library."
            },
            LibraryAction(.testNotification) {
                if OptionalPrompt.test.skip { deliverTest() } else { notificationPrompt = true }
            },
            LibraryAction(.palette) { showPalette = true },
            LibraryAction(.reviewContact) { reviewContact = true },
            LibraryAction(.exportContacts) { exportContacts = true },
            LibraryAction(.contacts) {
                guard let url = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.apple.AddressBook") else {
                    error = "Contacts isn’t installed."
                    return
                }
                NSWorkspace.shared.open(url)
            },
            LibraryAction(.help) {
                if searchFocused {
                    contextHelp = "Search by meeting title, provider or folder path. Escape clears your search. Command-2 focuses matching meetings."
                } else if let id = keyboardRow ?? focus, children.contains(where: { $0.folderID == id }) {
                    contextHelp = "Open the folder to browse its meetings. Use row actions to rename, move or delete it. Command-Up Arrow returns to its parent."
                } else if let selection, visibleItems.contains(selection) {
                    contextHelp = "Command-D opens details. Command-J joins a valid link. Command-Shift-L schedules an event. Use row actions to move, rename or share this meeting."
                } else if favorites {
                    contextHelp = "Favorites shows starred meetings across folders. Removing a favorite keeps the meeting in its folder. Command-3 shows all meetings."
                } else {
                    contextHelp = "Command-1 focuses subfolders. Command-2 focuses meetings. Command-E searches. Command-N creates a meeting. Command-K opens Calendar."
                }
            },
            LibraryAction(.support) { showSupport = true },
            LibraryAction(.updates) { showUpdates = true },
            LibraryAction(.logs) {
                MacLog.record(.diagnostics)
                if !NSWorkspace.shared.open(MacLog.directory) { error = "Couldn’t open diagnostics." }
            },
            LibraryAction(.report) { if OptionalPrompt.issue.skip { openProject(.report) } else { website = .report } },
            LibraryAction(.releases) { if OptionalPrompt.releases.skip { openProject(.releases) } else { website = .releases } }
        ]
        for command in MeetingCommand.allCases {
            if let page = command.page {
                actions.append(LibraryAction(command) { settingsPage = page; openSettings() })
            }
        }
        if let current {
            actions += folderActions(current)
            actions.append(LibraryAction(.up) {
                query = ""
                selection = nil
                currentID = current.parentID
                focus = current.folderID
                keyboardRow = current.folderID
            })
        }
        if let id = children.first?.folderID {
            actions.append(LibraryAction(.folders) { keyboardRow = id; focus = id })
        }
        if let first = visibleItems.first {
            actions.append(LibraryAction(.meetings) {
                selection = first
                keyboardRow = first.meetingID
                focus = first.meetingID
            })
        }
        if let selection, visibleItems.contains(selection) { actions += meetingActions(selection) }
        let saved = SavedMeetingChoice.list(items, tree: tree,
            favorite: { details.record($0).favorite }, failure: { error = $0 })
        return LibraryCommands(actions: actions, saved: saved.filter { $0.join != nil })
    }

    func showLibrary(favoritesOnly: Bool) {
        selection = nil
        query = ""
        currentID = nil
        favorites = favoritesOnly
        showAll = !favoritesOnly
    }
#endif
}

#if !os(macOS)
/// Shows the local log before it leaves the device. It records only operation names and outcomes.
private struct DiagnosticsReview: View {
    let file: URL
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        NavigationStack {
            Form {
                Text("The log lists times, operation names and whether each one worked. It never includes meeting links, titles, event text, contacts, account names or passwords. Review it before sharing.")
                Section("Log") {
                    let text = (try? String(contentsOf: file, encoding: .utf8)) ?? ""
                    Text(verbatim: text.isEmpty ? "The log is empty." : text).textSelection(.enabled)
                }
                ShareLink("Share Diagnostics Log", item: file)
            }
            .navigationTitle("Diagnostics Log")
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
        }
    }
}
#endif

#if !os(macOS)
extension MeetingCommand {
    /// Toolbar buttons already own these shortcuts, and function keys have no iPad equivalent here.
    var menuShortcut: KeyboardShortcut? {
        switch self {
        case .newMeeting, .newFolder, .calendar, .reviewContact, .settings, .help, .refresh, .status, .support:
            return nil
        default:
            return KeyboardShortcut(binding.key, modifiers: binding.modifiers)
        }
    }
}
#endif
