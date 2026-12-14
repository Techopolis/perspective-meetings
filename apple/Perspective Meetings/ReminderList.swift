import SwiftUI

enum ReminderPage: String, Identifiable {
    case due = "Due Reminders"
    case manage = "Manage Local Reminders"
    var id: String { rawValue }
}

struct ReminderList: View {
    @AppStorage("meetingDateFormat") private var dateFormat = MeetingDateFormat.regional
    let page: ReminderPage
    var closeWindow: (() -> Void)? = nil
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openURL) private var openURL
    @State private var edit: CalendarEntry?
    @State private var problem: String?
    @State private var snooze = String(UserDefaults.standard.object(forKey: "snoozeMinutes") as? Int ?? 5)
    private let reminders = Reminders.shared

    var body: some View {
        let now = Date()
        let plan = reminders.plan(at: now)
        let changes = plan.upcoming.map(\.time) + plan.live.values.map(\.end)
        NavigationStack {
            TimelineView(.explicit([now] + changes.sorted())) { context in
                let current = reminders.plan(at: context.date)
                List {
                    if page == .due {
                        TextField("Snooze minutes", text: $snooze)
                        if current.due.isEmpty { Text("No reminders due.") }
                        ForEach(current.due, id: \.reminderID) { event in
                            Section {
                                #if os(macOS)
                                Text(reminders.source(event))
                                #endif
                                Text(dateFormat.timestamp(event.start, in: .current))
                                if let url = Item.validatedURL(event.link) {
                                    Button("Join \(event.title)") {
                                        openURL(url) { opened in
                                            if opened {
                                                reminders.resolve(event)
                                            } else {
                                                problem = "Couldn’t open the meeting link."
                                            }
                                        }
                                    }
                                }
                                Button("Snooze \(event.title)") {
                                    guard let minutes = Int(snooze), (1...1440).contains(minutes),
                                        reminders.resolve(event, snooze: minutes)
                                    else {
                                        problem = "Choose 1 to 1440 minutes and a time before the event ends."
                                        return
                                    }
                                }
                                Button("Dismiss \(event.title)") { reminders.resolve(event) }
                            } header: {
                                Text(event.title).accessibilityAddTraits(.isHeader)
                            }
                        }
                    } else {
                        Text(
                            "Select an on-device event to change explicit reminders. Automatic reminders are managed in Settings."
                        )
                        let events = CalendarStore.shared.local.compactMap { series in
                            series.occurrences().first { $0.end > context.date }
                        }.sorted { $0.start < $1.start }
                        if events.isEmpty { Text("No upcoming events on this device.") }
                        ForEach(events) { event in
                            Button {
                                edit = CalendarEntry(value: event)
                            } label: {
                                VStack(alignment: .leading) {
                                    Text(event.title).font(.headline)
                                    Text(dateFormat.timestamp(event.start, in: .current))
                                    Text(
                                        event.leads.isEmpty
                                            ? "No reminders"
                                            : event.leads.map {
                                                $0 == 0 ? "At start" : "\($0) minutes before"
                                            }.joined(separator: ", "))
                                    if let decision = current.decisions[event.reminderID] {
                                        if let wake = decision.snoozeUntil, wake > context.date {
                                            Text("Snoozed until \(dateFormat.timestamp(wake, in: .current))")
                                        } else if decision.snoozeUntil == nil {
                                            Text("Dismissed")
                                        }
                                    }
                                }
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .contentShape(Rectangle())
                                .accessibilityElement(children: .combine)
                            }
                        }
                    }
                }
            }
            .navigationTitle(page.rawValue)
            .toolbar { Button("Done") { if let closeWindow { closeWindow() } else { dismiss() } }.keyboardShortcut(.cancelAction) }
        }
        #if os(macOS)
            .frame(minWidth: 470, minHeight: 430)
        #endif
        .sheet(item: $edit) { entry in
            EditReminders(entry: entry)
        }
        .alert("Reminder", isPresented: Binding(get: { problem != nil }, set: { _ in problem = nil })) {
            Button("OK") {}
        } message: {
            Text(problem ?? "")
        }
    }
}

struct ExtraLeads: View {
    @Binding var values: [Int]
    let primary: Int
    @State private var input = ""
    var body: some View {
        Section("Additional on-device reminders") {
            ForEach(values, id: \.self) { minutes in
                Button(minutes == 0 ? "Remove reminder at start" : "Remove reminder \(minutes) minutes before") {
                    values.removeAll { $0 == minutes }
                }
            }
            TextField("Minutes before, 0 to 10080", text: $input)
            Button("Add reminder") {
                guard let minutes = Int(input), (0...10080).contains(minutes),
                    minutes != primary, !values.contains(minutes)
                else { return }
                values = (values + [minutes]).sorted(by: >)
                input = ""
            }.disabled(
                values.count >= 16 || !(0...10080).contains(Int(input) ?? -1) || values.contains(Int(input) ?? -1)
                    || primary == Int(input))
        }
    }
}

struct DueReminderButton: View {
    let show: () -> Void
    @AppStorage("showDue") private var enabled = true

    var body: some View {
        if enabled {
            let now = Date()
            let snapshot = Reminders.shared.plan(at: now)
            let changes = snapshot.upcoming.map(\.time) + snapshot.due.map(\.end)
            TimelineView(.explicit([now] + changes.sorted())) { context in
                let count = Reminders.shared.plan(at: context.date).due.count
                if count > 0 {
                    Button(
                        count == 1 ? "1 reminder due" : "\(count) reminders due", systemImage: "bell.badge",
                        action: show
                    )
                    .padding(6)
                }
            }
        }
    }
}

struct TestNotificationButton: View {
    @State private var confirm = false
    @State private var message: String?
    private func test() {
            Task {
                do { try await Reminders.shared.testDelivery() } catch {
                    message = "Check notification permissions in system settings."
                }
            }
    }
    var body: some View {
        Button("Test Notification") {
            #if os(macOS)
            if OptionalPrompt.test.skip { test() } else { confirm = true }
            #else
            test()
            #endif
        }.alert("Request a test notification?", isPresented: $confirm) {
            Button("Test") { test() }
            Button("Cancel", role: .cancel) {}
        }.alert("Test Notification", isPresented: Binding(get: { message != nil }, set: { _ in message = nil })) {
            Button("OK") {}
        } message: {
            Text(message ?? "")
        }
    }
}

struct EditReminders: View {
    @AppStorage("meetingDateFormat") private var dateFormat = MeetingDateFormat.regional
    let entry: CalendarEntry
    @Environment(\.dismiss) private var dismiss
    @State private var lead: Int
    @State private var extras: [Int]
    @State private var scope = Schedule.Scope.single
    @State private var failure: String?

    init(entry: CalendarEntry) {
        self.entry = entry
        _lead = State(initialValue: entry.value.lead)
        _extras = State(initialValue: entry.value.additionalLeads ?? [])
    }

    var body: some View {
        NavigationStack {
            Form {
                Section("On This Device") {
                    Text(entry.value.title).font(.headline)
                    Text(dateFormat.timestamp(entry.value.start, in: .current, detailed: true))
                    if entry.value.frequency != .once {
                        Picker("Apply to", selection: $scope) {
                            ForEach(Schedule.Scope.allCases, id: \.self) { Text($0.rawValue) }
                        }
                    }
                    ReminderPicker(lead: $lead)
                }
                ExtraLeads(values: $extras, primary: lead)
                Button("Remove All Reminders", role: .destructive) {
                    lead = -1
                    extras = []
                }.disabled(lead < 0 && extras.isEmpty)
            }
            .formStyle(.grouped)
            .navigationTitle("Edit Reminders")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save") { save() }
                        .disabled(lead == entry.value.lead && extras == (entry.value.additionalLeads ?? []))
                }
            }
        }
        #if os(macOS)
            .frame(minWidth: 460, minHeight: 440)
        #endif
        .alert(
            "Couldn’t Save Reminders", isPresented: Binding(get: { failure != nil }, set: { _ in failure = nil })
        ) {
            Button("OK") {}
        } message: {
            Text(failure ?? "")
        }
    }

    private func save() {
        let store = CalendarStore.shared
        guard let series = store.local.first(where: { $0.id == entry.value.id }) else {
            failure = "The event is no longer available."
            return
        }
        var updated = series.draft(for: entry.value, scope: scope)
        updated.lead = lead
        updated.additionalLeads = extras.filter { $0 != lead }
        do {
            try store.save(updated, original: entry, destination: "", scope: scope)
            dismiss()
        } catch { failure = error.localizedDescription }
    }
}
