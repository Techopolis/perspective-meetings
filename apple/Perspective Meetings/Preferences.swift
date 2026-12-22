import SwiftUI

struct Preferences: View {
    @Environment(\.dismiss) private var dismiss
    #if os(macOS)
        @AppStorage("settingsPage") private var page = SettingsPage.meetings
        private var selection: Binding<SettingsPage?> {
            Binding(get: { page }, set: { if let value = $0 { page = value } })
        }
        @State private var accepted = false
    #else
        @State private var selection: SettingsPage?
        var initialPage: SettingsPage? = nil
        @State private var discard = false
    #endif
    @State private var saved = PreferenceSnapshot()

    @ViewBuilder private var pages: some View {
        #if !os(macOS)
        if let initialPage {
            NavigationStack {
                SettingsDetail(page: initialPage)
                    .navigationTitle(initialPage.title)
                    .toolbar { closeButtons }
            }
        } else { allPages }
        #else
        allPages
        #endif
    }

    private var allPages: some View {
        NavigationSplitView {
            #if os(macOS)
                List(SettingsPage.allCases, selection: selection) { page in
                    Label(page.title, systemImage: page.symbol).tag(page)
                }
                .navigationSplitViewColumnWidth(min: 185, ideal: 215)
            #else
                List(SettingsPage.allCases, selection: $selection) { page in
                    NavigationLink(value: page) { Label(page.title, systemImage: page.symbol) }
                }
                .navigationTitle("Settings")
                .toolbar { closeButtons }
            #endif
        } detail: {
            #if os(macOS)
                SettingsDetail(page: page).id(page)
            #else
                SettingsDetail(page: selection ?? .meetings).id(selection)
                    .toolbar { closeButtons }
            #endif
        }
        .navigationSplitViewStyle(.balanced)
    }

    var body: some View {
        pages
        #if os(macOS)
            .frame(minWidth: 675, idealWidth: 760, minHeight: 420, idealHeight: 500)
            // Like Windows Preferences: OK keeps changes, Cancel or closing the window restores them.
            .safeAreaInset(edge: .bottom) {
                HStack {
                    Text("Changes apply when you choose OK. Backups and recoveries run right away.")
                        .font(.callout)
                    Spacer()
                    Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction)
                    Button("OK") {
                        accepted = true
                        dismiss()
                    }.keyboardShortcut(.defaultAction)
                }.padding()
            }
            .onAppear {
                saved = PreferenceSnapshot()
                accepted = false
            }
            .onDisappear {
                if !accepted { saved.restore() }
                accepted = false
            }
        #endif
        .onAppear { CalendarStore.shared.refresh() }
        #if !os(macOS)
        // Like Windows Preferences, changes are kept only with Done. Cancel restores what was saved.
        .interactiveDismissDisabled()
        .confirmationDialog("Discard your settings changes?", isPresented: $discard, titleVisibility: .visible) {
            Button("Discard Changes", role: .destructive) {
                saved.restore()
                #if os(iOS)
                BackgroundRefresh.schedule()
                #endif
                dismiss()
            }
            Button("Keep Editing", role: .cancel) {}
        } message: {
            Text("Backups and recoveries you already ran are not undone.")
        }
        #endif
    }

    #if !os(macOS)
    @ToolbarContentBuilder private var closeButtons: some ToolbarContent {
        ToolbarItem(placement: .cancellationAction) {
            Button("Cancel") {
                if saved.changed { discard = true } else { dismiss() }
            }
        }
        ToolbarItem(placement: .confirmationAction) {
            Button("Done") {
                #if os(iOS)
                BackgroundRefresh.schedule()
                #endif
                dismiss()
            }
        }
    }
    #endif
}

/// The settings values as they were when Settings opened.
struct PreferenceSnapshot {
    static let keys = [
        "meetingPasteMode", "automaticReminderWindow", "allReminderEvents", "accountReminders",
        "meetingDateFormat", "zone", "destination", "duration", "showDue", "localAlerts", "snoozeMinutes",
        "extraLeads", "lead", "showProvider", "counts", "alphabetical", "eventOrder", "eventSort",
        "eventDescending", "showCalendarSource", "showCalendarProvider", "showEventEnd", "showEventRecurrence",
        "backgroundRefresh",
    ]
    private let values: [String: Any]
    private let defaults: UserDefaults

    init(_ defaults: UserDefaults = .standard) {
        self.defaults = defaults
        var values = [String: Any]()
        for key in Self.keys { values[key] = defaults.object(forKey: key) }
        self.values = values
    }

    var changed: Bool {
        Self.keys.contains { key in
            let before = values[key] as? NSObject
            let now = defaults.object(forKey: key) as? NSObject
            return before != now
        }
    }

    @MainActor func restore() {
        guard changed else { return }
        for key in Self.keys {
            if let value = values[key] { defaults.set(value, forKey: key) } else { defaults.removeObject(forKey: key) }
        }
        Reminders.shared.install()
        Reminders.shared.update()
    }
}

private struct SettingsDetail: View {
    let page: SettingsPage
    @AppStorage("meetingPasteMode") private var pasteMode = MeetingPasteMode.manual
    @AppStorage("automaticReminderWindow") private var autoWindow = false
    @AppStorage("allReminderEvents") private var allEvents = false
    @AppStorage("accountReminders") private var accountAlerts = false
    @AppStorage("backgroundRefresh") private var backgroundRefresh = false
    @State private var macOptions = false
    private var delivery: Binding<ReminderDelivery> {
        Binding(get: { ReminderDelivery(window: autoWindow, notifications: localAlerts) }, set: { value in
            autoWindow = value.window
            let wasOn = localAlerts
            localAlerts = value.notifications
            if value.notifications && !wasOn { Reminders.shared.authorize() } else { Reminders.shared.update() }
        })
    }
    @AppStorage("meetingDateFormat") private var dateFormat = MeetingDateFormat.regional
    @AppStorage("zone") private var zone = ""
    @AppStorage("destination") private var destination = ""
    @AppStorage("duration") private var duration = 60
    @AppStorage("showDue") private var showDue = true
    @AppStorage("localAlerts") private var localAlerts = true
    @AppStorage("snoozeMinutes") private var snooze = 5
    @AppStorage("extraLeads") private var extraLeads = ""
    @AppStorage("lead") private var lead = -1
    @AppStorage("showProvider") private var showProvider = true
    @AppStorage("counts") private var counts = true
    @AppStorage("alphabetical") private var alphabetical = false

    var body: some View {
        Form {
            Section {
                switch page {
                case .meetings:
                    #if os(macOS)
                        Button("Login, Menu Bar and Confirmations…") { macOptions = true }
                            .sheet(isPresented: $macOptions) { MacOptions() }
                    #else
                        Button("Confirmations…") { macOptions = true }
                            .sheet(isPresented: $macOptions) { ConfirmationOptions() }
                    #endif
                    Picker("Clipboard in New Meeting", selection: $pasteMode) {
                        ForEach(MeetingPasteMode.allCases, id: \.self) { Text($0.rawValue) }
                    }
                    Text("Ask and automatic modes read the clipboard when you open a new meeting or return to the app. Replacing an existing link always asks first.")
                    Toggle("Sort alphabetically", isOn: $alphabetical)
                    Toggle("Show meeting provider", isOn: $showProvider)
                    Toggle("Show folder counts including subfolders", isOn: $counts)
                case .calendar:
                    Picker("Calendar date format", selection: $dateFormat) {
                        ForEach(MeetingDateFormat.allCases, id: \.self) { Text($0.rawValue) }
                    }
                    Text("Example: \(dateFormat.day(Date(), in: TimeZone(identifier: zone) ?? .current))")
                    EventListSettings()
                    CalendarPicker(destination: $destination)
                    ZonePicker(zone: $zone)
                    DurationField(minutes: $duration)
                    Text(
                        "These defaults apply to new events. Choose Include Device Calendars in Calendar to use an account."
                    )
                case .reminders:
                    Picker("Reminder delivery", selection: delivery) {
                        ForEach(ReminderDelivery.allCases, id: \.self) { Text($0.title) }
                    }
                    Text("The reminder window opens Due Reminders while the app is open. Notifications use generic text without event details.")
                    Picker("Reminder event scope", selection: $allEvents) {
                        Text("Selected local reminders only").tag(false)
                        Text("All supported timed events").tag(true)
                    }
                    .onChange(of: allEvents) { Reminders.shared.update() }
                    if allEvents {
                        Toggle("Include device account calendars", isOn: $accountAlerts)
                            .onChange(of: accountAlerts) {
                                Task {
                                    if accountAlerts { await CalendarStore.shared.connect() }
                                    Reminders.shared.update()
                                }
                            }
                        Text("All events use the default lead (15 minutes if none) plus extra leads. Account reminders use the next 14 days and may duplicate Calendar alerts. They refresh when the app opens.")
                        if accountAlerts && CalendarStore.shared.status != .fullAccess {
                            Text("Full Calendar access is required for account reminders.")
                        }
                    }
                    #if os(iOS)
                    Toggle("Refresh reminders in the background", isOn: $backgroundRefresh)
                    ReminderRefreshStatus(enabled: backgroundRefresh)
                    #endif
                    Toggle("Show due reminders in the meeting list", isOn: $showDue)
                    TestNotificationButton()
                    TextField(
                        "Default snooze in minutes (1–1440)",
                        value: Binding(
                            get: { snooze },
                            set: {
                                if (1...1440).contains($0) {
                                    snooze = $0
                                    Reminders.shared.install()
                                }
                            }), format: .number.grouping(.never))
                    ReminderPicker(lead: $lead)
                        .onChange(of: lead) { Reminders.shared.update() }
                        .onChange(of: extraLeads) { Reminders.shared.update() }
                    ExtraLeads(
                        values: Binding(
                            get: { extraLeads.split(separator: ",").compactMap { Int($0) } },
                            set: { extraLeads = $0.map(String.init).joined(separator: ",") }), primary: lead)
                    Text(
                        "These defaults apply to new events. System Calendar alerts remain separate."
                    )
                case .backup:
                    TransferMenu()
                    CalendarRecovery()
                    BackupOptions()
                    Text(
                        "Keep backups private. Recover adds missing records. Replace overwrites only the selected local data. Meeting transfer excludes Trash."
                    )
                case .whatsNew:
                    #if os(iOS)
                    Text("Open a separate on-device meeting library from More. Review contact edits, see Calendar replies, and check notification scheduling in Reminders. Add the Next Meeting widget for quick access.")
                    #endif
                    Text(
                        "Search by folder path or provider. Mark favorites and keep private notes on this device. Find events by date range, browse recurring series and export a saved meeting as ICS. Customize event fields in Calendar settings. Recover local Windows backups or export selected contacts under Backup and Recovery."
                    )
                case .help:
                    #if os(macOS)
                        Text(
                            "Press Command-Shift-P to find a command. Select a meeting or open a folder to make its actions available. Use Escape to clear search."
                        )
                        ForEach(MeetingCommand.allCases) { command in
                            LabeledContent(command.rawValue, value: command.shortcut)
                                .accessibilityElement(children: .combine)
                        }
                        Text(
                            "In Calendar, press Command-F to search, Command-N for a new event, Command-T for today, and Command-left bracket or Command-right bracket to move between periods."
                        )
                    #else
                        Text(
                            "Press Command–Shift–P for the command palette. Open details before joining, or use the Join Meeting action on a row."
                        )
                        ForEach(MeetingCommand.allCases.filter { $0 != .newWindow }) { command in
                            LabeledContent(command.rawValue, value: command.shortcut)
                                .accessibilityElement(children: .combine)
                        }
                    #endif
                    Text(
                        "For accessibility reports, include your platform, input method, steps and what you heard. Omit private links and personal information."
                    )
                    Link(
                        "Report an accessibility barrier on GitHub",
                        destination: URL(string: "https://github.com/Techopolis/perspective-meetings/issues/new")!)

                }
            } header: {
                Text(page.title).accessibilityAddTraits(.isHeader)
            }
        }
        .formStyle(.grouped)
        .navigationTitle(page.title)
    }
}

private struct DurationField: View {
    @Binding var minutes: Int
    @State private var draft = ""
    @FocusState private var focused: Bool
    var body: some View {
        VStack(alignment: .leading) {
            TextField("Default duration in minutes", text: $draft)
                #if os(iOS)
                    .keyboardType(.numberPad)
                #endif
                .focused($focused)
                .onAppear { draft = String(minutes) }
                .onChange(of: draft) {
                    if let value = Int(draft), (1...1440).contains(value) { minutes = value }
                }
                .onChange(of: focused) { if !focused { draft = String(minutes) } }
            if !(1...1440).contains(Int(draft) ?? 0) {
                Text("Enter 1 to 1440 minutes. The saved duration is \(minutes) minutes.")
            }
        }
    }
}

private struct CalendarRecovery: View {
    @State private var exporting = false
    @State private var importing = false
    @State private var confirming = false
    @State private var document: JSONDocument?
    @State private var preview: CalendarBackup?
    @State private var message: String?
    private let store = CalendarStore.shared

    private func exportCalendar() {
        do {
            let backup = CalendarBackup(calendarVersion: 1, events: store.local)
            let data = try JSONEncoder().encode(backup)
            guard data.count <= MeetingArchive.limit, backup.events.count <= 5000 else {
                message = "Calendar backups support up to 5,000 events and 10 MB."
                return
            }
            document = JSONDocument(data: data)
            exporting = true
        } catch { message = error.localizedDescription }
    }

    var body: some View {
        Group {
            Button("Back Up On-Device Events…") { if OptionalPrompt.calendarBackup.skip { exportCalendar() } else { confirming = true } }
            Button("Recover On-Device Events…") { importing = true }
        }
        .alert("Export all on-device events and private links?", isPresented: $confirming) {
            Button("Export") { exportCalendar() }
            Button("Cancel", role: .cancel) {}
        }
        .fileExporter(
            isPresented: $exporting, document: document, contentType: .json, defaultFilename: "On-Device Events"
        ) {
            if case .failure = $0 { message = "Couldn’t export events." }
            document = nil
        }
        .fileImporter(isPresented: $importing, allowedContentTypes: [.json]) { result in
            do {
                let url = try result.get()
                let scoped = url.startAccessingSecurityScopedResource()
                defer { if scoped { url.stopAccessingSecurityScopedResource() } }
                let file = try FileHandle(forReadingFrom: url)
                defer { try? file.close() }
                guard let data = try file.read(upToCount: MeetingArchive.limit + 1),
                    data.count <= MeetingArchive.limit
                else {
                    throw MeetingArchive.Failure.size
                }
                let archive = try JSONDecoder().decode(CalendarBackup.self, from: data)
                let additions = try archive.additions(to: store.local)
                guard additions.allSatisfy({ $0.link.isEmpty || Item.validatedURL($0.link) != nil }) else {
                    throw MeetingArchive.Failure.link
                }
                if additions.isEmpty {
                    message = "No missing events."
                } else {
                    preview = CalendarBackup(calendarVersion: 1, events: additions)
                }
            } catch { message = "Choose a valid on-device events backup up to 10 MB." }
        }
        .alert(
            "Recover events?", isPresented: Binding(get: { preview != nil }, set: { _ in preview = nil }),
            presenting: preview
        ) { archive in
            Button("Recover") {
                Task {
                    do {
                        let added = try await store.recover(archive)
                        message =
                            "Recovered \(added) events or series. Skipped \(archive.events.count - added) conflicts."
                    } catch { message = error.localizedDescription }
                }
            }
            Button("Cancel", role: .cancel) {}
        } message: { archive in
            Text(
                "Add \(archive.events.count) missing events and their reminders on this device? Conflicts with readable account calendars will be skipped. Only recover files you trust."
            )
        }
        .alert("On-Device Events", isPresented: Binding(get: { message != nil }, set: { _ in message = nil })) {
            Button("OK") {}
        } message: {
            Text(message ?? "")
        }
    }
}

struct EventListSettings: View {
    @AppStorage("eventOrder") private var order = ""
    @AppStorage("eventSort") private var sort = EventField.start
    @AppStorage("eventDescending") private var descending = false
    @AppStorage("showCalendarSource") private var source = true
    @AppStorage("showCalendarProvider") private var provider = true
    @AppStorage("showEventEnd") private var end = true
    @AppStorage("showEventRecurrence") private var recurrence = true

    private var fields: [EventField] { EventField.ordered(order) }

    var body: some View {
        Picker("Sort events by", selection: $sort) {
            ForEach(EventField.allCases) { Text($0.rawValue).tag($0) }
        }
        Toggle("Descending order", isOn: $descending)
        Toggle("Show calendar names in event lists", isOn: $source)
        Toggle("Show meeting providers in event lists", isOn: $provider)
        Toggle("Show end times", isOn: $end)
        Toggle("Show recurrence", isOn: $recurrence)
        DisclosureGroup("Event field order") {
            Text("Title and start always appear. Hidden fields keep their position.")
            ForEach(fields) { field in
                HStack {
                    Text(field.rawValue)
                    Spacer()
                    Button("Move up", systemImage: "arrow.up") { move(field, -1) }
                        .accessibilityLabel("Move \(field.rawValue) up").disabled(field == fields.first)
                    Button("Move down", systemImage: "arrow.down") { move(field, 1) }
                        .accessibilityLabel("Move \(field.rawValue) down").disabled(field == fields.last)
                }
                .labelStyle(.iconOnly).buttonStyle(.borderless)
                .contextMenu { moves(field) }
                .accessibilityActions { moves(field) }
            }
            Button("Reset Event Field Order") { order = "" }
        }
    }

    @ViewBuilder private func moves(_ field: EventField) -> some View {
        if field != fields.first { Button("Move up") { move(field, -1) } }
        if field != fields.last { Button("Move down") { move(field, 1) } }
    }

    private func move(_ field: EventField, _ offset: Int) {
        order = EventField.move(field, by: offset, in: order)
    }
}

#if os(macOS)
import ServiceManagement

struct MacOptions: View {
    @Environment(\.dismiss) private var dismiss
    @AppStorage("showMenuBar") private var menu = true
    @AppStorage("minimizeToMenu") private var minimize = false
    @AppStorage("skipCopyPrompt") private var skip = false
    @State private var launch = false
    @State private var show = true
    @State private var hide = false
    @State private var remember = false
    @State private var skipped = Set<String>()
    @State private var message = ""
    @State private var originalLaunch = false

    var body: some View {
        VStack {
            Form {
                Toggle("Open at login", isOn: $launch)
                Toggle("Show in the menu bar", isOn: $show)
                Toggle("Hide minimized meeting windows in the menu bar", isOn: $hide).disabled(!show)
                Toggle("Skip the warning when copying a meeting link", isOn: $remember)
                DisclosureGroup("Skip other confirmations") {
                    ForEach(OptionalPrompt.allCases, id: \.rawValue) { action in
                        Toggle(action.rawValue, isOn: Binding(
                            get: { skipped.contains(action.rawValue) },
                            set: { if $0 { skipped.insert(action.rawValue) } else { skipped.remove(action.rawValue) } }))
                    }
                }
                Button("Restore Confirmation Prompts") { remember = false; skipped.removeAll() }
                Text("Deletion, replacement and invitations always require confirmation.")
                if !message.isEmpty {
                    Text(message)
                    Button("Open Login Items Settings") { SMAppService.openSystemSettingsLoginItems() }
                }
            }.formStyle(.grouped)
            HStack {
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("Apply") {
                    let service = SMAppService.mainApp
                    do {
                        if originalLaunch != launch {
                            if launch { try service.register() } else { try service.unregister() }
                            originalLaunch = launch
                        }
                        menu = show
                        minimize = show && hide
                        skip = remember
                        UserDefaults.standard.set(skipped.sorted(), forKey: "skippedPrompts")
                        if launch && service.status == .requiresApproval {
                            message = "Approve Perspective Meetings in Login Items to finish setup."
                        } else { dismiss() }
                    } catch { message = "Couldn’t change login settings. Check the installed app in Login Items." }
                }.keyboardShortcut(.defaultAction)
            }
        }.padding().frame(width: 490, height: 375)
        .onAppear {
            let status = SMAppService.mainApp.status
            launch = status == .enabled || status == .requiresApproval
            originalLaunch = launch
            if status == .requiresApproval { message = "Login requires approval in System Settings." }
            show = menu
            hide = minimize
            remember = skip
            skipped = Set(UserDefaults.standard.stringArray(forKey: "skippedPrompts") ?? [])
        }
    }
}
#endif


enum ReminderDelivery: CaseIterable {
    case both, window, notifications, neither
    init(window: Bool, notifications: Bool) {
        switch (window, notifications) {
        case (true, true): self = .both
        case (true, false): self = .window
        case (false, true): self = .notifications
        case (false, false): self = .neither
        }
    }
    var window: Bool { self == .both || self == .window }
    var notifications: Bool { self == .both || self == .notifications }
    var title: String {
        switch self {
        case .both: "Reminder window and notifications"
        case .window: "Reminder window only"
        case .notifications: "Notifications only"
        case .neither: "Neither"
        }
    }
}

/// Optional confirmations, applied only when the person chooses Apply.
struct ConfirmationOptions: View {
    @Environment(\.dismiss) private var dismiss
    @AppStorage("skipCopyPrompt") private var skip = false
    @State private var remember = false
    @State private var skipped = Set<String>()

    var body: some View {
        NavigationStack {
            Form {
                Toggle("Skip the warning when copying a meeting link", isOn: $remember)
                Section("Skip other confirmations") {
                    ForEach(OptionalPrompt.allCases, id: \.rawValue) { action in
                        Toggle(action.rawValue, isOn: Binding(
                            get: { skipped.contains(action.rawValue) },
                            set: { if $0 { skipped.insert(action.rawValue) } else { skipped.remove(action.rawValue) } }))
                    }
                }
                Button("Restore Confirmation Prompts") { remember = false; skipped.removeAll() }
                Text("Deletion, replacement and invitations always require confirmation. Changes apply when you choose Apply.")
            }
            .formStyle(.grouped)
            .navigationTitle("Confirmations")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Apply") {
                        skip = remember
                        UserDefaults.standard.set(skipped.sorted(), forKey: "skippedPrompts")
                        dismiss()
                    }
                }
            }
        }
        .onAppear {
            remember = skip
            skipped = Set(UserDefaults.standard.stringArray(forKey: "skippedPrompts") ?? [])
        }
    }
}

#if os(iOS)
private struct ReminderRefreshStatus: View {
    let enabled: Bool
    @Environment(\.scenePhase) private var phase
    @State private var refreshing = false
    @State private var available = UIApplication.shared.backgroundRefreshStatus == .available
    private let reminders = Reminders.shared

    var body: some View {
        Text("iOS decides when background refresh runs. Opening the app also refreshes reminders.")
        if enabled && !available {
            Text("Background App Refresh is unavailable. Check iOS Settings and Low Power Mode.")
            if let url = URL(string: UIApplication.openSettingsURLString) {
                Link("Open App Settings", destination: url)
            }
        }
        if let date = reminders.lastRefresh {
            LabeledContent("Last reminder check", value: date.formatted(date: .abbreviated, time: .standard))
                .accessibilityElement(children: .combine)
        }
        Text(reminders.deliveryStatus)
        Button(refreshing ? "Refreshing…" : "Refresh Reminders Now") {
            refreshing = true
            Task {
                await reminders.refreshNow()
                refreshing = false
                AccessibilityNotification.Announcement(reminders.deliveryStatus).post()
            }
        }
        .disabled(refreshing)
        .onChange(of: phase) { available = UIApplication.shared.backgroundRefreshStatus == .available }
    }
}
#endif
