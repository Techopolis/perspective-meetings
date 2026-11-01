//
//  DetailView.swift
//  Perspective Meetings
//
//  Created by Michael Doise on 4/21/24.
//

import SwiftUI
import SwiftData
import EventKit
import EventKitUI

struct DetailView: View {
    let item: Item
    @Environment(\.openURL) private var openURL
    @Environment(\.modelContext) private var modelContext
    @Query(filter: #Predicate<Folder> { !$0.isSystemFolder }) private var folders: [Folder]
    @State private var showEditSheet = false
    @State private var editedName: String = ""
    @State private var editedLink: String = ""
    @State private var selectedFolder: Folder?
    @State private var showCopyConfirmation = false
    @State private var calendarError: String?
    @State private var showCalendarError = false
    
    var body: some View {
        ScrollView {
            VStack(spacing: 24) {
                // Meeting Type Header
                HStack {
                    meetingTypeIcon
                        .font(.system(size: 40))
                        .foregroundColor(.accentColor)
                        .accessibilityHidden(true)
                    VStack(alignment: .leading) {
                        Text(meetingTypeName)
                            .font(.title2.bold())
                            .accessibilityHidden(true)
                        Text("Created \(item.timestamp.formatted(.relative(presentation: .named)))")
                            .foregroundStyle(.secondary)
                            .accessibilityHidden(true)
                    }
                    Spacer()
                }
                .padding()
                .background(Color.accentColor.opacity(0.1))
                .clipShape(RoundedRectangle(cornerRadius: 12))
                .accessibilityElement(children: .combine)
                .accessibilityLabel("\(item.name ?? "Untitled"), \(meetingTypeName), created \(item.timestamp.formatted(.relative(presentation: .named)))")
                
                // Meeting Details
                VStack(alignment: .leading, spacing: 16) {
                    detailRow(title: "Name", value: item.name ?? "Untitled")
                    
                    if let folder = item.folder {
                        detailRow(title: "Folder", value: folder.name ?? "Untitled")
                    }
                    
                    if let link = item.link {
                        VStack(alignment: .leading, spacing: 8) {
                            Text("Meeting Link")
                                .font(.subheadline)
                                .foregroundStyle(.secondary)
                            Button(action: { openURL(URL(string: link)!) }) {
                                Text(link)
                                    .font(.body)
                                    .foregroundColor(.accentColor)
                                    .multilineTextAlignment(.leading)
                            }
                            .buttonStyle(.plain)
                        }
                    }
                }
                .padding(.horizontal)
                
                // Quick Actions
                VStack(spacing: 12) {
                    if let link = item.link {
                        Button(action: { 
                            openURL(URL(string: link)!)
                        }) {
                            Label("Join Meeting", systemImage: "video.fill")
                                .font(.headline)
                                .frame(maxWidth: .infinity)
                        }
                        .buttonStyle(.borderedProminent)
                        .controlSize(.large)
                        
                        Button(action: {
                            UIPasteboard.general.string = link
                            showCopyConfirmation = true
                            UIAccessibility.post(notification: .announcement, argument: "Meeting link copied to clipboard")
                        }) {
                            Label("Copy Link", systemImage: "doc.on.doc.fill")
                                .font(.headline)
                                .frame(maxWidth: .infinity)
                        }
                        .buttonStyle(.bordered)
                        .controlSize(.large)
                        
                        Button(action: {
                            addToCalendar()
                        }) {
                            Label("Add to Calendar", systemImage: "calendar.badge.plus")
                                .font(.headline)
                                .frame(maxWidth: .infinity)
                        }
                        .buttonStyle(.bordered)
                        .controlSize(.large)
                        
                        ShareLink(
                            item: "\(item.name ?? "Untitled")\n\(link)",
                            subject: Text(item.name ?? "Meeting Invitation"),
                            message: Text("Join my meeting")
                        ) {
                            Label("Share Meeting", systemImage: "square.and.arrow.up")
                                .font(.headline)
                                .frame(maxWidth: .infinity)
                        }
                        .buttonStyle(.bordered)
                        .controlSize(.large)
                    }
                }
                .padding()
                .overlay {
                    if showCopyConfirmation {
                        VStack {
                            Spacer()
                            Text("Link copied!")
                                .foregroundStyle(.white)
                                .padding()
                                .background(.black.opacity(0.75))
                                .clipShape(RoundedRectangle(cornerRadius: 8))
                                .padding(.bottom)
                        }
                        .transition(.move(edge: .bottom))
                        .onAppear {
                            DispatchQueue.main.asyncAfter(deadline: .now() + 2) {
                                withAnimation {
                                    showCopyConfirmation = false
                                }
                            }
                        }
                    }
                }
            }
            .padding(.vertical)
        }
        .navigationBarTitleDisplayMode(.inline)
        .toolbarBackground(.visible, for: .navigationBar)
        .toolbar {
            ToolbarItem(placement: .primaryAction) {
                Button(action: {
                    editedName = item.name ?? ""
                    editedLink = item.link ?? ""
                    selectedFolder = item.folder?.name == "Trash" ? item.folder : (item.folder?.isSystemFolder == false ? item.folder : nil)
                    showEditSheet = true
                }) {
                    Text("Edit")
                }
            }
        }
        .sheet(isPresented: $showEditSheet) {
            NavigationStack {
                Form {
                    Section {
                        TextField("Meeting Name", text: $editedName)
                        TextField("Meeting Link", text: $editedLink)
                            .autocorrectionDisabled()
                            .textInputAutocapitalization(.never)
                            .keyboardType(.URL)
                    }
                    
                    Section {
                        Picker("Folder", selection: $selectedFolder) {
                            Text("None").tag(nil as Folder?)
                            if item.folder?.name == "Trash" {
                                Text("Trash").tag(item.folder as Folder?)
                            }
                            ForEach(folders) { folder in
                                Text(folder.name ?? "Untitled").tag(folder as Folder?)
                            }
                        }
                    }
                }
                .navigationTitle("Edit Meeting")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("Cancel") {
                            showEditSheet = false
                        }
                    }
                    ToolbarItem(placement: .confirmationAction) {
                        Button("Save") {
                            updateItem()
                            showEditSheet = false
                        }
                    }
                }
            }
            .presentationDetents([.medium])
        }
        .task {
            // Only donate to Spotlight
            donateMeetingToSpotlight()
        }
        .alert("Calendar Access", isPresented: $showCalendarError, presenting: calendarError) { _ in
            Button("OK", role: .cancel) { }
        } message: { error in
            Text(error)
        }
    }
    
    private func updateItem() {
        // Update name and link
        item.name = editedName.isEmpty ? "Untitled" : editedName
        item.link = editedLink.isEmpty ? "https://example.com" : editedLink
        
        // Handle folder changes and trash restoration
        if item.folder?.name == "Trash" {
            // If item is in trash and we're moving it to a new folder or no folder
            item.folder?.items?.removeAll(where: { $0.id == item.id })
            if let newFolder = selectedFolder {
                newFolder.addItem(item)
            }
            // If no folder selected, item will be restored without a folder
        } else if item.folder != selectedFolder {
            // Normal folder change for non-trash items
            item.folder?.items?.removeAll(where: { $0.id == item.id })
            if let newFolder = selectedFolder {
                newFolder.addItem(item)
            }
        }
    }
    
    private func detailRow(title: String, value: String) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title)
                .font(.subheadline)
                .foregroundStyle(.secondary)
            Text(value)
                .font(.body)
        }
    }
    
    private var meetingTypeIcon: Image {
        let iconName: String
        if let link = item.link?.lowercased() {
            switch true {
            case link.contains("zoom"): iconName = "video.bubble.left.fill"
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
    
    private func donateMeetingToSpotlight() {
        guard let link = item.link?.trimmingCharacters(in: .whitespacesAndNewlines),
              !link.isEmpty,
              let name = item.name else {
            print("Failed to donate: missing link or name")
            return
        }

        // Function to create a URL with a valid scheme
        func createValidURL(from string: String) -> URL? {
            // First try creating URL directly
            if let url = URL(string: string) {
                // If URL has a valid scheme, use it
                if let scheme = url.scheme, !scheme.isEmpty {
                    return url
                }
                
                // If URL is valid but missing scheme, try adding https://
                if let httpsURL = URL(string: "https://" + string) {
                    return httpsURL
                }
            }
            
            // If the string doesn't contain ://, try prepending https://
            if !string.contains("://") {
                if let url = URL(string: "https://" + string) {
                    return url
                }
            }
            
            return nil
        }
        
        // Try to create a valid URL
        guard let validURL = createValidURL(from: link) else {
            print("Failed to donate: could not create valid URL with scheme")
            return
        }
        
        // Final validation check
        guard let scheme = validURL.scheme, !scheme.isEmpty else {
            print("Failed to donate: final URL scheme validation failed")
            return
        }

        // Create and configure the activity
        let activityId = UUID()
        let activity = NSUserActivity(activityType: "com.yourapp.meeting")
        
        activity.title = "Join \(name)"
        activity.userInfo = ["id": activityId.uuidString]
        activity.isEligibleForSearch = true
        activity.isEligibleForPrediction = true
        activity.persistentIdentifier = NSUserActivityPersistentIdentifier(activityId.uuidString)
        activity.webpageURL = validURL
        activity.becomeCurrent()

        print("Donated meeting to Spotlight: \(name) with URL: \(validURL)")
    }
    
    private func removeMeetingFromTrash() {
        // Invalidate the user activity before deleting
        invalidateUserActivity(for: item)
        
        // Delete the item from the model context
        modelContext.delete(item)
        
        print("Permanently deleted meeting and cleaned up its user activity")
    }
    
    private func invalidateUserActivity(for item: Item) {
        guard let activityId = item.activityId else {
            print("Failed to invalidate: missing activityId")
            return
        }

        let activity = NSUserActivity(activityType: "com.yourapp.meeting")
        activity.persistentIdentifier = NSUserActivityPersistentIdentifier(activityId)
        activity.invalidate()

        print("Invalidated user activity for meeting: \(item.name ?? "Untitled")")
    }
    
    private func addToCalendar() {
        let eventStore = EKEventStore()
        
        Task {
            do {
                let granted = try await eventStore.requestFullAccessToEvents()
                if !granted {
                    calendarError = "Calendar access was denied. Please enable it in Settings."
                    showCalendarError = true
                    return
                }
                
                let event = EKEvent(eventStore: eventStore)
                event.title = item.name ?? "Untitled Meeting"
                if let link = item.link {
                    event.location = link
                    event.notes = "Meeting Link: \(link)"
                }
                event.startDate = Calendar.current.date(bySettingHour: 9, minute: 0, second: 0, of: Date()) ?? Date()
                event.endDate = Calendar.current.date(bySettingHour: 10, minute: 0, second: 0, of: Date()) ?? Date()
                event.calendar = eventStore.defaultCalendarForNewEvents
                
                await MainActor.run {
                    let eventController = EKEventEditViewController()
                    eventController.event = event
                    eventController.eventStore = eventStore
                    eventController.editViewDelegate = CalendarDelegate.shared
                    
                    if let windowScene = UIApplication.shared.connectedScenes.first as? UIWindowScene,
                       let viewController = windowScene.keyWindow?.rootViewController {
                        viewController.present(eventController, animated: true)
                    } else {
                        calendarError = "Could not present calendar view. Please try again."
                        showCalendarError = true
                    }
                }
            } catch {
                calendarError = "Failed to access calendar: \(error.localizedDescription)"
                showCalendarError = true
            }
        }
    }
}

class CalendarDelegate: NSObject, EKEventEditViewDelegate {
    static let shared = CalendarDelegate()
    
    func eventEditViewController(_ controller: EKEventEditViewController, didCompleteWith action: EKEventEditViewAction) {
        controller.dismiss(animated: true)
        
        if action != .canceled {
            DispatchQueue.main.async {
                UIAccessibility.post(notification: .announcement, argument: "Meeting added to calendar")
            }
        }
    }
}

#Preview {
    NavigationStack {
        DetailView(item: Item(name: "Team Standup", link: "https://zoom.us/j/123456789"))
    }
    .modelContainer(for: Item.self, inMemory: true)
}
