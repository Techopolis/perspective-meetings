import SwiftUI
import SwiftData

struct ContentView: View {
    @Environment(\.modelContext) private var context
    @Environment(\.scenePhase) private var phase
    @Query private var items: [Item]
    @Query(sort: \Folder.name) private var allFolders: [Folder]
    private var folders: [Folder] { allFolders.filter { !$0.isSystemFolder && $0.folderID != nil } }
    private var active: [Item] { items.filter { !$0.inTrash } }
    @State private var showRecovery = false
    @State private var olderMeetings: [OlderMeeting] = []
    @State private var showTrash = false
    @State private var showAll = false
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
        if showAll { return Array(active.reversed()) }
        return active.reversed().filter { tree.ancestors($0.folderID).first?.folderID == parent }
    }
    private var children: [Folder] {
        let tree = tree
        let parent = current?.folderID
        if showAll { return [] }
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
                .navigationTitle(showAll ? "All Meetings" : (current?.title ?? "Meetings"))
#if os(macOS)
                .navigationSplitViewColumnWidth(min: 230, ideal: 300)
#endif
                .toolbar {
                    ToolbarItem { TransferMenu() }
                    ToolbarItem {
                        Button { editor = .folder(nil) } label: {
                            Label("New Folder", systemImage: "folder.badge.plus")
                        }.keyboardShortcut("n", modifiers: [.command, .shift])
                    }
                    ToolbarItem {
                        Button { editor = .meeting(nil) } label: {
                            Label("Add Meeting", systemImage: "plus")
                        }.keyboardShortcut("n")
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
        .onChange(of: searchSnapshot, initial: true) { MeetingIndex.update() }
        .onChange(of: MeetingNavigation.shared.requestedID, initial: true) { openRequestedMeeting() }
        .onChange(of: phase) {
            if phase == .active {
                MeetingIndex.update()
                openRequestedMeeting()
            }
        }
    }

    private func openRequestedMeeting() {
        guard phase == .active, let id = MeetingNavigation.shared.requestedID else { return }
        MeetingNavigation.shared.requestedID = nil
        do {
            let item = try MeetingStore.item(for: id, in: context)
            showAll = false
            currentID = item.folderID
            selection = item
            preferredColumn = .detail
        } catch {
            self.error = error.localizedDescription
        }
    }

    private var sidebar: some View {
        List(selection: $selection) {
            if showAll {
                Button("Back to Meetings") { showAll = false; selection = nil }
            } else if current == nil {
                Button { showAll = true; selection = nil } label: {
                    Label("All Meetings", systemImage: "video")
                }
            }
            if let current {
                Button {
                    selection = nil
                    currentID = current.parentID
                } label: {
                    Label("Back to \(tree.path(current.parentID))", systemImage: "chevron.backward")
                }
                .keyboardShortcut(.upArrow, modifiers: .command)
            }
            ForEach(children) { folder in
                Button {
                    selection = nil
                    currentID = folder.folderID
                } label: {
                    Label(folder.title, systemImage: "folder")
                }
                .contextMenu {
                    Button("Edit Folder") { editor = .folder(folder) }
                    Button("Delete Folder", role: .destructive) { deletion = .folder(folder) }
                }
                .accessibilityAction(named: "Edit Folder") { editor = .folder(folder) }
                .accessibilityAction(named: "Delete Folder") { deletion = .folder(folder) }
            }
            ForEach(visibleItems) { item in
                NavigationLink(value: item) {
                    VStack(alignment: .leading) {
                        Text(item.title)
                        Text(showAll ? tree.path(item.folderID) : item.service).font(.caption).foregroundStyle(.secondary)
                    }
                }
                .contextMenu {
                    Button("Join Meeting") { join(item) }.disabled(item.url == nil)
                    if let url = item.url {
                        Button("Copy Link") {
#if os(macOS)
                            NSPasteboard.general.clearContents()
                            NSPasteboard.general.setString(url.absoluteString, forType: .string)
#else
                            UIPasteboard.general.string = url.absoluteString
#endif
                        }
                    }
                    Button("Edit Meeting") { editor = .meeting(item) }
                    Button("Delete Meeting", role: .destructive) { deletion = .meeting(item) }
                }
                .accessibilityAction(named: "Join Meeting") { join(item) }
                // SwiftUI exposes both swipe buttons as VoiceOver actions.
                .swipeActions {
                    Button("Delete", role: .destructive) { deletion = .meeting(item) }
                    Button("Edit") { editor = .meeting(item) }
                }
            }
            if current == nil && !showAll && items.contains(where: { $0.inTrash }) {
                Button { showTrash = true } label: { Label("Trash", systemImage: "trash") }
            }
            if current == nil && !showAll, let source = OlderMeeting.source {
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
                Text("Use Add Meeting or New Folder to get started.").foregroundStyle(.secondary)
            }
        }
    }

    private func parent(for entry: Entry) -> UUID? {
        switch entry {
        case .meeting(let item?): return tree.ancestors(item.folderID).first?.folderID
        case .folder(let folder?): return tree.ancestors(folder.folderID).dropFirst().first?.folderID
        default: return current?.folderID
        }
    }

    private func join(_ item: Item) {
        Task {
            do { try await item.join() }
            catch { self.error = error.localizedDescription }
        }
    }

    private func save(_ entry: Entry, name: String, link: String, parent: UUID?) -> String? {
        if parent != nil && tree.ancestors(parent).isEmpty { return "Choose an available folder." }
        switch entry {
        case .meeting(let existing):
            guard Item.validatedURL(link) != nil else { return "Enter a valid meeting link, including its scheme such as https://." }
            if let existing, !items.contains(existing) { return "This meeting was deleted." }
            let item = existing ?? Item(name: name, link: link)
            if existing == nil { context.insert(item) }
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
            folder.name = name
            folder.parentID = parent
        }
        do {
            try context.save()
            if parent != current?.folderID { selection = nil }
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
