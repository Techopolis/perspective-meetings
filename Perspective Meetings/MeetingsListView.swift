//
//  MeetingsListView.swift
//  Perspective Meetings
//
//  Created by Michael Doise on 4/6/24.
//

import SwiftUI
import SwiftData
#if os(iOS)
import UIKit
#endif

struct MeetingsListView: View {
    @Environment(\.modelContext) private var modelContext
    @State private var displayedItems: [Item]
    let items: [Item]
    let folderName: String?
    let currentFolder: Folder?
    @Binding var selectedItem: Item?
    let onAddMeeting: () -> Void
    @State private var editMode: EditMode = .inactive
    
    init(items: [Item], folderName: String?, currentFolder: Folder?, selectedItem: Binding<Item?>, onAddMeeting: @escaping () -> Void) {
        self.items = items
        self._displayedItems = State(initialValue: items)
        self.folderName = folderName
        self.currentFolder = currentFolder
        self._selectedItem = selectedItem
        self.onAddMeeting = onAddMeeting
    }
    
    var body: some View {
        Group {
            if displayedItems.isEmpty {
                emptyStateView
            } else {
                meetingsList
            }
        }
        .navigationTitle(navigationTitle)
        //.accessibilityLabel(accessibilityTitle)
        .toolbar {
            if folderName != "Trash" {
                ToolbarItemGroup(placement: .primaryAction) {
                    EditButton()
                    Button(action: onAddMeeting) {
                        Label("Add Meeting", systemImage: "plus")
                    }
                }
            }
        }
        .environment(\.editMode, $editMode)
        .onChange(of: items) { _, newItems in
            displayedItems = newItems
        }
        .onAppear {
            // Refresh displayed items when returning to this view
            displayedItems = if folderName == "Trash" {
                items.filter { $0.folder?.name == "Trash" }
            } else if let currentFolder = currentFolder {
                items.filter { $0.folder?.id == currentFolder.id }
            } else {
                // Show all meetings except those in trash or deleted
                items.filter { !$0.isDeleted && $0.folder?.name != "Trash" }
            }
        }
    }
    
    private var emptyStateView: some View {
        ContentUnavailableView {
            if folderName == "Trash" {
                Label("Trash is Empty", systemImage: "trash")
            } else {
                Label("No Meetings", systemImage: "calendar.badge.plus")
            }
        } description: {
            if folderName == "Trash" {
                Text("Deleted meetings will appear here")
            } else {
                Text("Add a meeting to get started")
            }
        } actions: {
            if folderName != "Trash" {
                Button(action: onAddMeeting) {
                    Text("Add Meeting")
                        .font(.headline)
                        .foregroundColor(.white)
                        .padding(.horizontal, 20)
                        .padding(.vertical, 10)
                        .background(Color.accentColor)
                        .cornerRadius(10)
                }
            }
        }
    }
    
    private var meetingsList: some View {
        List(selection: $selectedItem) {
            ForEach(displayedItems) { item in
                MeetingRowView(item: item, modelContext: modelContext, onDelete: { item in
                    deleteItem(item)
                }, isInTrash: folderName == "Trash")
                .tag(item)
                .swipeActions(edge: .trailing) {
                    if item.folder?.name == "Trash" {
                        Button(role: .destructive) {
                            deleteItem(item)
                        } label: {
                            Label("Delete Forever", systemImage: "trash")
                        }
                        .accessibilityHint("Permanently delete this meeting")
                        
                        Button {
                            restoreItem(item)
                        } label: {
                            Label("Restore", systemImage: "arrow.uturn.left")
                        }
                        .tint(.blue)
                        .accessibilityHint("Restore this meeting from trash")
                    } else {
                        Button(role: .destructive) {
                            deleteItem(item)
                        } label: {
                            Label("Move to Trash", systemImage: "trash")
                        }
                        .accessibilityHint("Move this meeting to trash")
                    }
                }
            }
            .onDelete { indexSet in
                deleteItems(at: indexSet)
            }
        }
    }
    
    private func deleteItem(_ item: Item) {
        // Clear selection if needed
        if selectedItem?.id == item.id {
            selectedItem = nil
        }
        
        if folderName == "Trash" {
            // If in trash, delete permanently
            modelContext.delete(item)
            UIAccessibility.post(notification: .announcement, argument: "Meeting permanently deleted")
        } else {
            // Move to trash
            if let trashFolder = getTrashFolder() {
                // Remove from current folder if it exists
                if let currentFolder = item.folder {
                    currentFolder.items?.removeAll(where: { $0.id == item.id })
                }
                
                // Mark as deleted and move to trash
                item.isDeleted = true
                item.folder = trashFolder
                trashFolder.addItem(item)
                
                // Ensure changes are saved
                try? modelContext.save()
                
                UIAccessibility.post(notification: .announcement, argument: "Meeting moved to trash")
            }
        }
        
        // Update displayed items
        if let index = displayedItems.firstIndex(where: { $0.id == item.id }) {
            displayedItems.remove(at: index)
        }
    }
    
    private func getTrashFolder() -> Folder? {
        let descriptor = FetchDescriptor<Folder>(
            predicate: #Predicate<Folder> { $0.isSystemFolder && $0.name == "Trash" }
        )
        let trashFolders = try? modelContext.fetch(descriptor)
        return trashFolders?.first ?? Folder.createTrashFolder(modelContext: modelContext)
    }
    
    private func deleteItems(at indexSet: IndexSet) {
        for index in indexSet {
            let item = displayedItems[index]
            deleteItem(item)
        }
    }
    
    private func restoreItem(_ item: Item) {
        // Store the original folder before removing from trash
        let originalFolder = item.folder
        
        // Remove from trash folder
        originalFolder?.items?.removeAll(where: { $0.id == item.id })
        item.folder = nil
        
        // Mark as not deleted
        item.isDeleted = false
        
        // Remove from displayed items in trash view
        if let index = displayedItems.firstIndex(where: { $0.id == item.id }) {
            displayedItems.remove(at: index)
        }
        
        // Ensure the item is saved
        try? modelContext.save()
        
        UIAccessibility.post(notification: .announcement, argument: "Meeting restored")
    }
    
    private var navigationTitle: String {
        folderName ?? "All Meetings"
    }
    
    private var accessibilityTitle: String {
        /*let count = displayedItems.count
        let countText = count == 1 ? "1 meeting" : "\(count) meetings"
        if let folderName = folderName {
            return "\(folderName) folder, \(countText)"
        }
        return "All Meetings, \(countText)"
         */
        return ""
    }
}

private struct MeetingRowView: View {
    let item: Item
    let modelContext: ModelContext
    let onDelete: (Item) -> Void
    let isInTrash: Bool
    
    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(item.name ?? "Untitled")
                .font(.headline)
            
            HStack {
                meetingTypeIcon
                    .foregroundColor(.accentColor)
                    .accessibilityHidden(true)
                Text(meetingTypeName)
                    .font(.subheadline)
                    .foregroundColor(.secondary)
                Spacer()
                Text(item.timestamp, style: .relative)
                    .font(.subheadline)
                    .foregroundColor(.secondary)
            }
        }
        .padding(.vertical, 8)
        .accessibilityElement(children: .combine)
        .accessibilityLabel("\(item.name ?? "Untitled"), \(meetingTypeName), Created \(item.timestamp.formatted(date: .abbreviated, time: .shortened))")
        .accessibilityAction(named: "Join Meeting") {
            joinMeeting()
        }
        .accessibilityAction(named: "Copy Link") {
            copyLink()
        }
        /*.accessibilityAction(named: "Delete") {
            deleteMeeting()
        }*/
        
        .contextMenu {
            if item.link != nil {
                Button {
                    joinMeeting()
                } label: {
                    Label("Join Meeting", systemImage: "video.fill")
                }
                
                Button {
                    copyLink()
                } label: {
                    Label("Copy Link", systemImage: "doc.on.doc.fill")
                }
            }
            
            Button(role: .destructive) {
                deleteMeeting()
            } label: {
                Label(isInTrash ? "Delete Forever" : "Move to Trash", systemImage: "trash")
            }
            .accessibilityHint(isInTrash ? "Permanently delete this meeting" : "Move this meeting to trash")
        }
    }
    
    private var meetingTypeIcon: Image {
        let iconName: String
        if let link = item.link?.lowercased() {
            switch true {
            case link.contains("zoom"): iconName = "video.circle.fill"
            case link.contains("teams"): iconName = "person.2.circle.fill"
            case link.contains("meet"): iconName = "video.circle.fill"
            case link.contains("facetime"): iconName = "video.fill.badge.phone"
            default: iconName = "link.circle.fill"
            }
        } else {
            iconName = "link.circle.fill"
        }
        return Image(systemName: iconName)
    }
    
    private var meetingTypeName: String {
        if let link = item.link?.lowercased() {
            switch true {
            case link.contains("zoom"): return "Zoom Meeting"
            case link.contains("teams"): return "Teams Meeting"
            case link.contains("meet"): return "Google Meet"
            case link.contains("facetime"): return "FaceTime Call"
            default: return "Meeting Link"
            }
        }
        return "Meeting Link"
    }
    
    private func joinMeeting() {
        guard let link = item.link,
              let url = URL(string: link),
              UIApplication.shared.canOpenURL(url) else { return }
        UIApplication.shared.open(url)
    }
    
    private func copyLink() {
        guard let link = item.link else { return }
        UIPasteboard.general.string = link
        UIAccessibility.post(notification: .announcement, argument: "Link copied")
    }
    
    private func deleteMeeting() {
        onDelete(item)
        UIAccessibility.post(notification: .announcement, argument: "Meeting deleted")
    }
}

#Preview {
    NavigationStack {
        MeetingsListView(
            items: [],
            folderName: "Test Folder",
            currentFolder: nil,
            selectedItem: .constant(nil),
            onAddMeeting: {}
        )
    }
    .modelContainer(for: Item.self, inMemory: true)
}
