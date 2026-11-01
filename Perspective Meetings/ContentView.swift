//
//  ContentView.swift
//  Perspective Meetings
//
//  Created by Michael Doise on 4/6/24.
//

import SwiftUI
import SwiftData

struct ContentView: View {
    // MARK: - Properties
    @Environment(\.modelContext) private var modelContext
    @Query(
        filter: #Predicate<Item> { item in
            !item.isDeleted && 
            (item.folder?.isSystemFolder != true || item.folder == nil)
        },
        sort: \Item.timestamp,
        order: .reverse
    ) private var items: [Item]
    @Query(filter: #Predicate<Folder> { !$0.isSystemFolder }) private var folders: [Folder]
    @Query(filter: #Predicate<Folder> { $0.isSystemFolder && $0.name == "Trash" }) private var trashFolder: [Folder]
    
    @State private var showAddMeetingSheet = false
    @State private var showNewFolderAlert = false
    @State private var newMeetingName = ""
    @State private var newMeetingLink = ""
    @State private var newFolderName = ""
    @State private var selectedFolder: Folder?
    @State private var selectedItem: Item?
    @State private var selectedFolderForNewMeeting: Folder?
    @State private var columnVisibility = NavigationSplitViewVisibility.automatic
    
    // MARK: - Computed Properties
    private var filteredItems: [Item] {
        if let folder = selectedFolder {
            return folder.items?.sorted { $0.timestamp > $1.timestamp } ?? []
        }
        return items // Show all items when no folder is selected
    }
    
    private var trash: Folder? {
        if trashFolder.isEmpty {
            return Folder.createTrashFolder(modelContext: modelContext)
        }
        return trashFolder.first
    }
    
    // MARK: - View Body
    var body: some View {
        NavigationSplitView(columnVisibility: $columnVisibility) {
            sidebarContent
        } content: {
            contentView
        } detail: {
            detailView
        }
        .navigationSplitViewStyle(.automatic)
        #if os(visionOS)
        .navigationSplitViewColumnWidth(min: 200, ideal: 250, max: 300)
        #endif
        .sheet(isPresented: $showAddMeetingSheet) {
            addMeetingSheet
        }
        .alert("New Folder", isPresented: $showNewFolderAlert) {
            newFolderAlert
        }
        .onAppear {
            #if os(visionOS)
            columnVisibility = .all
            #endif
        }
        #if targetEnvironment(macCatalyst)
        .onAppear {
            // Observer for new meeting
            NotificationCenter.default.addObserver(
                forName: NSNotification.Name("ShowAddMeetingSheet"),
                object: nil,
                queue: .main
            ) { _ in
                showAddMeetingSheet = true
            }
            
            // Observer for new folder
            NotificationCenter.default.addObserver(
                forName: NSNotification.Name("ShowNewFolderAlert"),
                object: nil,
                queue: .main
            ) { _ in
                showNewFolderAlert = true
            }
        }
        #endif
    }
    
    // MARK: - Navigation Views
    private var sidebarContent: some View {
        List {
            Section {
                NavigationLink {
                    MeetingsListView(
                        items: items,
                        folderName: nil,
                        currentFolder: nil,
                        selectedItem: $selectedItem,
                        onAddMeeting: {
                            selectedFolderForNewMeeting = nil
                            showAddMeetingSheet.toggle()
                        }
                    )
                } label: {
                    Label("All Meetings", systemImage: "calendar")
                        .badge(items.count)
                        .accessibilityLabel("All Meetings")
                        .accessibilityValue(meetingCountText(for: nil))
                }
            }
            
            Section("Folders") {
                ForEach(folders) { folder in
                    NavigationLink {
                        MeetingsListView(
                            items: folder.items?.sorted { $0.timestamp > $1.timestamp } ?? [],
                            folderName: folder.name,
                            currentFolder: folder,
                            selectedItem: $selectedItem,
                            onAddMeeting: {
                                selectedFolderForNewMeeting = folder
                                showAddMeetingSheet.toggle()
                            }
                        )
                    } label: {
                        Label(folder.name ?? "Untitled", systemImage: "folder")
                            .badge(folder.items?.count ?? 0)
                            .accessibilityLabel("\(folder.name ?? "Untitled") folder")
                            .accessibilityValue(meetingCountText(for: folder))
                            .accessibilityRotor("Delete") { [folder] in
                                AccessibilityRotorEntry(folder.name ?? "Untitled", textRange: (folder.name ?? "Untitled").startIndex..<(folder.name ?? "Untitled").endIndex) {
                                    modelContext.delete(folder)
                                }
                            }
                    }
                }
                .onDelete(perform: deleteFolders)
            }
            
            if let trash = trash, (trash.items?.count ?? 0) > 0 {
                Section {
                    NavigationLink {
                        MeetingsListView(
                            items: trash.items?.sorted { $0.timestamp > $1.timestamp } ?? [],
                            folderName: "Trash",
                            currentFolder: trash,
                            selectedItem: $selectedItem,
                            onAddMeeting: { }
                        )
                    } label: {
                        Label("Trash", systemImage: "trash")
                            .badge(trash.items?.count ?? 0)
                            .accessibilityLabel("Trash")
                            .accessibilityValue("\(trash.items?.count ?? 0) deleted meetings")
                    }
                }
            }
        }
        .navigationTitle("Meetings")
        .toolbar {
            ToolbarItem(placement: .primaryAction) {
                Button(action: { showNewFolderAlert.toggle() }) {
                    Label("New Folder", systemImage: "folder.badge.plus")
                }
            }
        }
    }
    
    private var contentView: some View {
        NavigationStack {
            MeetingsListView(
                items: filteredItems,
                folderName: selectedFolder?.name,
                currentFolder: selectedFolder,
                selectedItem: $selectedItem,
                onAddMeeting: {
                    selectedFolderForNewMeeting = selectedFolder
                    showAddMeetingSheet.toggle()
                }
            )
        }
    }
    
    private var detailView: some View {
        NavigationStack {
            if let item = selectedItem {
                DetailView(item: item)
            } else {
                ContentUnavailableView("Select a Meeting", systemImage: "calendar.badge.plus")
            }
        }
    }
    
    // MARK: - Subviews
    private var addMeetingSheet: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("Meeting Name", text: $newMeetingName)
                    TextField("Meeting Link", text: $newMeetingLink)
                        .autocorrectionDisabled()
                        .textInputAutocapitalization(.never)
                        .keyboardType(.URL)
                }
                
                Section {
                    Picker("Folder", selection: $selectedFolderForNewMeeting) {
                        Text("None").tag(nil as Folder?)
                        ForEach(folders) { folder in
                            Text(folder.name ?? "Untitled").tag(folder as Folder?)
                        }
                    }
                }
            }
            .navigationTitle("New Meeting")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") {
                        showAddMeetingSheet = false
                    }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Add") {
                        addItem()
                        showAddMeetingSheet = false
                    }
                }
            }
        }
        .presentationDetents([.medium])
    }
    
    private var newFolderAlert: some View {
        Group {
            TextField("Folder Name", text: $newFolderName)
            Button("Save") {
                addFolder()
                newFolderName = ""
            }
            Button("Cancel", role: .cancel) { }
        }
    }
    
    // MARK: - Methods
    private func addFolder() {
        let folder = Folder(name: newFolderName.isEmpty ? "Untitled" : newFolderName)
        modelContext.insert(folder)
    }
    
    private func deleteFolders(_ indexSet: IndexSet) {
        for index in indexSet {
            modelContext.delete(folders[index])
        }
    }
    
    private func addItem() {
        let newItem = Item(
            name: newMeetingName.isEmpty ? "New Meeting" : newMeetingName,
            link: newMeetingLink.isEmpty ? "https://example.com" : newMeetingLink
        )
        if let folder = selectedFolderForNewMeeting {
            folder.addItem(newItem)
        }
        modelContext.insert(newItem)
        
        // Reset form
        newMeetingName = ""
        newMeetingLink = ""
        selectedFolderForNewMeeting = nil
    }
    
    private func meetingCountText(for folder: Folder?) -> String {
        let count = if let folder = folder {
            folder.items?.count ?? 0
        } else {
            items.count  // Show total count for All Meetings
        }
        
        switch count {
        case 0: return "No meetings"
        case 1: return "1 meeting"
        default: return "\(count) meetings"
        }
    }
}

#Preview {
    ContentView()
        .modelContainer(for: Item.self, inMemory: true)
}
