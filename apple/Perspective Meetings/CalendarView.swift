import EventKit
import SwiftUI
import UniformTypeIdentifiers
#if os(iOS) || os(visionOS)
import MessageUI
import EventKitUI
#endif

struct CalendarView: View {
    @AppStorage("meetingDateFormat") private var dateFormat = MeetingDateFormat.regional
    var meeting: Item?
    var initialListing: EventListing = .calendar
    @State private var listing = EventListing.calendar
    @State private var firstDay = Date()
    @State private var lastDay = Date()
    @State private var initializedRange = false
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var phase
    @AppStorage("zone") private var zone = ""
    @AppStorage("destination") private var destination = ""
    @AppStorage("duration") private var duration = 60
    @AppStorage("lead") private var lead = -1
    @State private var store = CalendarStore.shared
    @State private var date = Date()
    @State private var period = Period.agenda
    @State private var jump = "View"
    @State private var source = "all"
    @State private var includeLocal = false
    @Environment(\.openURL) private var openURL
    @AppStorage("showCalendarSource") private var showSource = true
    @AppStorage("showCalendarProvider") private var showProvider = true
    @AppStorage("eventOrder") private var order = ""
    @AppStorage("eventSort") private var sort = EventField.start
    @AppStorage("eventDescending") private var descending = false
    @AppStorage("showEventEnd") private var showEnd = true
    @AppStorage("showEventRecurrence") private var showRecurrence = true
    @FocusState private var keyboardEvent: String?
    @State private var targetEvent: String?
    @State private var reminders: ReminderPage?
    @AppStorage("extraLeads") private var extraLeads = ""
    @State private var creatingCalendar = false
    @State private var query = ""
    #if os(macOS)
        @FocusState private var searching: Bool
    #endif
    @State private var rows = [CalendarEntry]()
    @State private var draft: CalendarEntry?
    @State private var started = false
    @State private var importing = false
    @AccessibilityFocusState private var focusedEvent: String?
    @State private var lastEvent: String?
    @AccessibilityFocusState private var heading: Bool

    private var calendar: Calendar {
        var result = Calendar.current
        result.timeZone = TimeZone(identifier: zone) ?? .current
        return result
    }

    private var selectedRange: DateInterval? {
        if listing == .calendar { return period.range(date, in: calendar) }
        return EventListing.inclusiveRange(first: firstDay, last: lastDay, calendar: calendar)
    }

    private var range: DateInterval { selectedRange ?? DateInterval(start: firstDay, duration: 0) }

    private var rangeLabel: String {
        let start = dateFormat.day(range.start, in: calendar.timeZone)
        let end = dateFormat.day(range.end.addingTimeInterval(-1), in: calendar.timeZone)
        return start == end ? start : "\(start) – \(end)"
    }

    private var list: some View {
        List {
            Picker("Browse", selection: $listing) {
                ForEach(EventListing.allCases) { Text($0.rawValue).tag($0) }
            }
            if listing == .calendar {
                Picker("View", selection: $period) {
                    ForEach(Period.allCases, id: \.self) { Text($0.rawValue) }
                }
            } else {
                CalendarDateInput(label: "First day", selection: $firstDay)
                CalendarDateInput(label: "Last day, inclusive", selection: $lastDay)
                if listing == .series {
                    Text(
                        "Each series shows its first match in the range. Choose Recurring Occurrences for every match."
                    )
                }
                if listing == .series || listing == .occurrences {
                    Text("Account results depend on Calendar sync. Detached exceptions may appear separately.")
                }
                Button("Refresh Events") {
                    reload()
                    heading = true
                }.keyboardShortcut("r")
                    .disabled(selectedRange == nil)
            }
            Picker("Show calendars", selection: $source) {
                Text("All calendars").tag("all")
                Text("On This Device").tag("local")
                if store.status == .fullAccess {
                    ForEach(store.kit.calendars(for: .event), id: \.calendarIdentifier) { calendar in
                        Text("\(calendar.title), \(calendar.source.title)").tag(calendar.calendarIdentifier)
                    }
                }
            }
            if source != "all" && source != "local" {
                Toggle("Also show On This Device events", isOn: $includeLocal)
            }
            if listing == .calendar {
                Picker("Jump by", selection: $jump) {
                    ForEach(["View", "Day", "Week", "Month", "Year"], id: \.self) { Text($0) }
                }
                CalendarDateInput(label: "Go to date", selection: $date, jumpShortcut: true)
                HStack {
                    Button("Previous", systemImage: "chevron.left") { move(-1) }.keyboardShortcut("[")
                    Spacer()
                    Button("Today") { date = Date() }.keyboardShortcut("t")
                    Spacer()
                    Button("Next", systemImage: "chevron.right") { move(1) }.keyboardShortcut("]")
                }.buttonStyle(.borderless)
            }
            Section("Reminders") {
                Button("View Due Reminders") { reminders = .due }
                Button("Manage Local Reminders") { reminders = .manage }
            }
            if selectedRange != nil {
                resultsSection
            } else {
                Text("Choose dates in order, up to 366 days including both endpoints.")
                    .accessibilityAddTraits(.isHeader)
            }
            Section("Calendars") {
                if store.status == .fullAccess {
                    Button("Create Calendar…") { creatingCalendar = true }
                    Text(
                        "Showing On This Device and calendars from your accounts. Account events may sync with others."
                    )
                } else if store.status == .denied || store.status == .restricted {
                    Text(
                        "Showing On This Device. Check Calendar access in Privacy & Security to include account calendars."
                    )
                } else {
                    Button("Include Device Calendars") {
                        Task {
                            await store.connect()
                            reload()
                        }
                    }
                }
                Button("Import ICS…") { importing = true }
                Group {
                    Text("Calendar Help").accessibilityAddTraits(.isHeader)
                    Text(
                        "Find Events searches the selected dates, including available account notes, locations and participants. Agenda covers 30 days. Use Command–[ or Command–] to move. On This Device stays in this app. Account calendars manage their own alerts. Open a saved meeting and choose Schedule Meeting to use its link."
                    )
                }
            }
        }
    }

    private var results: [CalendarEntry] {
        let key = query.searchKey
        let filtered = rows.filter { row in
            let matchesSource = source == "all" || (row.event?.calendar?.calendarIdentifier ?? "local") == source
                || (includeLocal && row.event == nil)
            return matchesSource && row.matches(key)
        }
        let listed = listing.filter(filtered, seriesID: \.seriesID)
        let keyField = sort
        let reverse = descending
        return listed.sorted { lhs, rhs in
            let order: ComparisonResult
            switch keyField {
            case .start: order = lhs.value.start.compare(rhs.value.start)
            case .end: order = lhs.value.end.compare(rhs.value.end)
            default: order = lhs.field(keyField).localizedStandardCompare(rhs.field(keyField))
            }
            if order == .orderedSame { return lhs.value.start < rhs.value.start }
            return order == (reverse ? .orderedDescending : .orderedAscending)
        }
    }

    @ViewBuilder private var resultsSection: some View {
        let matches = results
        Text(rangeLabel).font(.headline).accessibilityAddTraits(.isHeader).accessibilityFocused($heading)
        Text("\(matches.count) results")
        if matches.isEmpty {
            Text("No matching events in this range.")
        } else {
            HStack {
                Button("Previous Event") { step(-1, in: matches) }
                    .keyboardShortcut(.leftArrow, modifiers: [.option, .shift])
                Spacer()
                Button("Next Event") { step(1, in: matches) }
                    .keyboardShortcut(.rightArrow, modifiers: [.option, .shift])
            }.buttonStyle(.borderless)
            if sort == .start {
                let groups = Dictionary(grouping: matches) {
                    calendar.startOfDay(for: max(range.start, $0.value.start))
                }
                ForEach(groups.keys.sorted(by: { descending ? $0 > $1 : $0 < $1 }), id: \.self) { day in
                    Section {
                        eventRows(groups[day] ?? [])
                    } header: {
                        Text(dateFormat.day(day, in: calendar.timeZone, weekday: true)).accessibilityAddTraits(
                            .isHeader)
                    }
                }
            } else {
                Section("Sorted by \(sort.rawValue)") { eventRows(matches) }
            }
        }
    }

    private func step(_ delta: Int, in matches: [CalendarEntry]) {
        let current = keyboardEvent ?? focusedEvent ?? targetEvent
        let index =
            matches.firstIndex { $0.id == current }.map { $0 + delta } ?? (delta > 0 ? 0 : matches.count - 1)
        guard !matches.isEmpty else { return }
        let id = matches[min(max(0, index), matches.count - 1)].id
        targetEvent = id
        keyboardEvent = id
        focusedEvent = id
    }

    private func eventRows(_ entries: [CalendarEntry]) -> some View {
        ForEach(entries) { row in
            Button {
                draft = row
            } label: {
                VStack(alignment: .leading) {
                    ForEach(EventField.ordered(order)) { field in
                        switch field {
                        case .title: Text(row.value.title).font(.headline)
                        case .start:
                            if row.event?.isAllDay == true {
                                Text("All day, \(dateFormat.day(row.value.start, in: calendar.timeZone))")
                            } else {
                                Text("Starts \(dateFormat.timestamp(row.value.start, in: calendar.timeZone))")
                            }
                        case .end:
                            if showEnd && row.event?.isAllDay != true {
                                Text("Ends \(dateFormat.timestamp(row.value.end, in: calendar.timeZone))")
                            }
                        case .source:
                            if showSource { Text(row.source).foregroundStyle(.secondary) }
                        case .provider:
                            if showProvider, let url = Item.validatedURL(row.value.link) {
                                Text(Item.provider(url)).font(.caption)
                            }
                        case .recurrence:
                            if showRecurrence && row.seriesID != nil { Text(row.field(.recurrence)) }
                        }
                    }
                }.accessibilityElement(children: .combine)
            }
            .id(row.id)
            .focused($keyboardEvent, equals: row.id)
            .accessibilityFocused($focusedEvent, equals: row.id)
            .contextMenu { eventActions(row) }
            .accessibilityActions { eventActions(row) }
        }
    }

    @ViewBuilder private func eventActions(_ row: CalendarEntry) -> some View {
        Button("Event Details") { draft = row }
        if let url = Item.validatedURL(row.value.link) {
            Button("Join Meeting") {
                openURL(url) { if !$0 { store.notice = "Couldn’t open this meeting link." } }
            }
        }
        Menu("Sort Events By") {
            ForEach(EventField.allCases) { field in
                Button(field.rawValue) { sort = field }
            }
            Toggle("Descending order", isOn: $descending)
        }
        if row.event == nil {
            Button("Edit Reminders") { reminderEntry = row }
        }
    }

    @State private var reminderEntry: CalendarEntry?

    var body: some View {
        NavigationStack {
            ScrollViewReader { reader in
                list.onChange(of: targetEvent) {
                    if let targetEvent { reader.scrollTo(targetEvent, anchor: .center) }
                }
            }
            #if os(macOS)
                .safeAreaInset(edge: .top) {
                    HStack {
                        TextField("Search displayed events", text: $query)
                        .focused($searching)
                        .onExitCommand {
                            query = ""
                            searching = false
                        }
                        Button("Find Events") { searching = true }.keyboardShortcut("f")
                    }.padding(8)
                }
            #else
                .searchable(text: $query, prompt: "Search displayed events")
            #endif
            .navigationTitle("Calendar")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Done") { dismiss() } }
                ToolbarItem(placement: .primaryAction) {
                    Button("Add Event", systemImage: "plus") { newEvent(nil) }.keyboardShortcut("n")
                }
            }
        }
        .environment(\.timeZone, calendar.timeZone)
        #if os(macOS)
            .frame(minWidth: 510, minHeight: 530)
        #endif
        .onAppear {
            if !initializedRange {
                initializedRange = true
                firstDay = date
                lastDay = calendar.date(byAdding: .day, value: 29, to: date) ?? date
                listing = initialListing
            }
            reload()
            if !started, let meeting {
                started = true
                newEvent(meeting)
            }
        }
        .onChange(of: range) { reload() }
        .onChange(of: phase) { if phase == .active { reload() } }
        .onReceive(NotificationCenter.default.publisher(for: .EKEventStoreChanged)) { _ in reload() }
        .onChange(of: draft?.id) { if let draft { lastEvent = draft.id } }
        .onChange(of: store.local) { reload() }
        .sheet(
            item: $draft,
            onDismiss: {
                reload()
                if let lastEvent, rows.contains(where: { $0.id == lastEvent }) {
                    targetEvent = lastEvent
                    keyboardEvent = lastEvent
                    focusedEvent = lastEvent
                } else {
                    heading = true
                }
            }
        ) { row in
            EventEditor(
                row: row, creating: row.isNew,
                destination: row.isNew ? newDestination : row.event?.calendar?.calendarIdentifier ?? ""
            ) {
                date = $0
                query = ""
                reload()
            }
        }
        .sheet(item: $reminderEntry) { EditReminders(entry: $0) }
        .sheet(item: $reminders) { ReminderList(page: $0) }
        .sheet(isPresented: $creatingCalendar) {
            NewCalendar {
                source = $0
                reload()
            }
        }
        .fileImporter(isPresented: $importing, allowedContentTypes: [.calendarEvent]) { result in
            do {
                let url = try result.get()
                let scoped = url.startAccessingSecurityScopedResource()
                defer { if scoped { url.stopAccessingSecurityScopedResource() } }
                let file = try FileHandle(forReadingFrom: url)
                defer { try? file.close() }
                let value = try CalendarFile.decode(file.read(upToCount: 1_000_001) ?? Data())
                draft = CalendarEntry(value: value, isNew: true)
            } catch { store.notice = error.localizedDescription }
        }
        .alert("Calendar", isPresented: Binding(get: { store.notice != nil }, set: { _ in store.notice = nil })) {
            Button("OK") {}
        } message: {
            Text(store.notice ?? "")
        }
    }

    private var newDestination: String {
        if source == "local" { return "" }
        return source == "all" ? destination : source
    }

    private func reload() {
        store.refresh()
        if source != "local" && source != "all"
            && (store.status != .fullAccess || store.kit.calendar(withIdentifier: source) == nil)
        {
            source = "all"
        }
        rows = selectedRange.map { store.entries($0) } ?? []
    }

    private func move(_ direction: Int) {
        let units: [String: Calendar.Component] = [
            "Day": .day, "Week": .weekOfYear, "Month": .month, "Year": .year,
        ]
        if let unit = units[jump] {
            date = calendar.date(byAdding: unit, value: direction, to: date) ?? date
            heading = true
            return
        }
        date =
            calendar.date(
                byAdding: period.component, value: direction * (period == .agenda ? 30 : 1),
                to: range.start) ?? date
        heading = true
    }

    private func newEvent(_ item: Item?) {
        let start: Date
        if calendar.isDateInToday(date) {
            start = Date(timeIntervalSince1970: (Date().timeIntervalSince1970 / 900).rounded(.down) * 900 + 900)
        } else {
            start = calendar.date(bySettingHour: 9, minute: 0, second: 0, of: date) ?? date
        }
        draft = CalendarEntry(
            value: Schedule(
                title: item?.title ?? "", link: item?.link ?? "", start: start,
                end: start.addingTimeInterval(Double(duration * 60)), zone: calendar.timeZone.identifier,
                lead: lead, additionalLeads: extraLeads.split(separator: ",").compactMap { Int($0) }), isNew: true)
    }
}

struct EventEditor: View {
    @AppStorage("meetingDateFormat") private var dateFormat = MeetingDateFormat.regional
    private var eventZone: TimeZone { TimeZone(identifier: value.zone) ?? .current }
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openURL) private var openURL
    let row: CalendarEntry
    let creating: Bool
    let saved: (Date) -> Void
    @State private var value: Schedule
    @State private var destination: String
    @State private var error: String?
    @State private var deleting = false
    @State private var confirmingAccountChange = false
    @State private var exporting = false
    @State private var confirm = false
    @State private var scope = Schedule.Scope.single
    @State private var discard = false
    private let series: Schedule
    private let initialDestination: String
    private let store = CalendarStore.shared

    private var original: Schedule { series.draft(for: row.value, scope: scope) }
    @State private var recipients: [String] = []
    @State private var invite = false
    @State private var confirmingInvite = false
    @AppStorage("invitationReplyAddress") private var replyAddress = ""
    #if os(macOS)
    @State private var composer = InvitationComposer()
    #else
    @State private var inviteMail: Schedule?
    @State private var calendarDraft: EKEvent?
    @State private var confirmCalendarInvite = false
    @State private var showCalendarDraft = false
    #endif
    private var sendsInvitations: Bool { creating && invite && !recipients.isEmpty }
    private var changed: Bool { value != original || destination != initialDestination || !recipients.isEmpty }
    private var recurring: Bool { !creating && row.event == nil && row.value.frequency != .once }

    init(row: CalendarEntry, creating: Bool, destination: String, saved: @escaping (Date) -> Void) {
        self.row = row
        self.creating = creating
        self.saved = saved
        var initial = row.value
        if !creating, row.event == nil,
            let series = CalendarStore.shared.local.first(where: { $0.id == row.value.id })
        {
            initial = series
        }
        series = initial
        initialDestination = destination
        _value = State(initialValue: initial.draft(for: row.value, scope: .single))
        _destination = State(initialValue: destination)
    }

    var body: some View {
        NavigationStack {
            Form {
                if creating || row.editable {
                    fields
                } else {
                    Text(value.title).font(.headline)
                    Text(value.start..<value.end, format: .interval)
                    Text(row.source)
                    Text(
                        "Use Calendar to change this event. Shared invitations, series, all-day events and complex alerts are read-only here."
                    )
                }
                if creating {
                    EventRecipientNotes(recipients: $recipients, invite: $invite, accountCalendar: !destination.isEmpty)
                    #if os(iOS)
                    if !destination.isEmpty && !invite {
                        Section("Calendar invitations") {
                            Button("Invite and Track Replies in Calendar…") { confirmCalendarInvite = true }
                            Text("Review this draft in Calendar and add invitees there. Supported accounts track replies. Selected addresses are never added automatically or saved in notes by this option.")
                        }
                    }
                    #endif
                }
                if let account = row.event {
                    if let location = account.location, !location.isEmpty {
                        LabeledContent("Location", value: location)
                    }
                    if let notes = account.notes, !notes.isEmpty {
                        Section("Event notes") { Text(verbatim: notes).textSelection(.enabled) }
                    }
                    if let attendees = account.attendees, !attendees.isEmpty {
                        Section("Participants") {
                            ForEach(attendees.indices, id: \.self) { index in
                                let person = attendees[index]
                                LabeledContent(person.name ?? person.url.absoluteString,
                                               value: Self.response(person.participantStatus))
                                    .accessibilityElement(children: .combine)
                            }
                        }
                    }
                }
                if let url = Item.validatedURL(value.link) {
                    Button("Join Meeting") { openURL(url) { if !$0 { error = "Couldn’t open this link." } } }
                }
                if !creating && row.event?.isAllDay != true {
                    Button("Export This Occurrence as ICS…") { if OptionalPrompt.calendarFile.skip { exporting = true } else { confirm = true } }
                    InvitationView(row: row) { dismiss() }.disabled(changed)
                }
                if !creating && row.editable {
                    Button("Delete Event", role: .destructive) { deleting = true }
                }
            }
            .formStyle(.grouped)
            .navigationTitle(creating ? "New Event" : "Event Details")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Close") { if changed { discard = true } else { dismiss() } }
                }
                if creating || row.editable {
                    ToolbarItem(placement: .confirmationAction) {
                        Button("Save") {
                            if creating && invite && recipients.isEmpty {
                                error = "Add an email recipient or turn off email invitations."
                            } else if sendsInvitations {
                                // Invitations always need their own confirmation, like Windows.
                                if InvitationAddress.valid(replyAddress.trimmed) { confirmingInvite = true }
                                else { error = "Enter your email address for replies before sending invitations." }
                            } else if creating && !destination.isEmpty && recipients.isEmpty && OptionalPrompt.createEvent.skip {
                                save()
                            } else if row.event != nil || !destination.isEmpty {
                                confirmingAccountChange = true
                            } else {
                                save()
                            }
                        }.keyboardShortcut(.defaultAction).disabled(!creating && !changed)
                    }
                }
            }
        }
        .environment(\.timeZone, TimeZone(identifier: value.zone) ?? .current)
        #if os(macOS)
            .frame(minWidth: 500, minHeight: 520)
        #endif
        .interactiveDismissDisabled(changed)
        .alert(
            row.simpleSeries ? "Save this occurrence only?" : "Save to the account calendar?",
            isPresented: $confirmingAccountChange
        ) {
            Button("Save") { save() }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("The title, dates and meeting link may sync with other people who can access the calendar." +
                 (recipients.isEmpty ? "" : " Save these addresses in shared notes without inviting them: " + recipients.joined(separator: ", ")))
        }
        .alert("Send invitations to \(recipients.count) \(recipients.count == 1 ? "person" : "people")?", isPresented: $confirmingInvite) {
            Button("Save and Prepare Invitations") { save(inviting: true) }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("Invitees: \(recipients.joined(separator: ", ")). They will see the title, times, meeting link and each other’s addresses. Replies go to \(replyAddress.trimmed). Mail opens a draft for you to review and send." + (destination.isEmpty ? "" : " The event is also saved to the account calendar."))
        }
        #if !os(macOS)
        .alert("Review this event in Calendar?", isPresented: $confirmCalendarInvite) {
            Button("Open Calendar Draft") { prepareCalendarInvitation(copy: false) }
            if !recipients.isEmpty {
                Button("Copy Addresses and Open Draft") { prepareCalendarInvitation(copy: true) }
            }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("Add invitees in Calendar before saving. Saving can share the title, times and link with invitees and people with calendar access. Cancel there to return without saving." +
                (recipients.isEmpty ? "" : " You can copy these addresses for five minutes and paste them in Invitees. Other apps on this device may read them. " + recipients.joined(separator: ", ")))
        }
        .sheet(isPresented: $showCalendarDraft, onDismiss: { calendarDraft = nil }) {
            if let event = calendarDraft {
                CalendarInvitation(event: event) {
                    saved(event.startDate ?? value.start)
                    Reminders.shared.update()
                    dismiss()
                }
            }
        }
        .sheet(item: $inviteMail, onDismiss: { dismiss() }) { event in
            MailInvitation(event: event, addresses: recipients, organizer: replyAddress.trimmed) { failure in
                inviteMail = nil
                if failure { CalendarStore.shared.notice = "Mail couldn’t send the invitation. The event was saved." }
            }
        }
        #endif
        .alert("Discard unsaved event changes?", isPresented: $discard) {
            Button("Discard", role: .destructive) { dismiss() }
            Button("Keep Editing", role: .cancel) {}
        }
        .alert(
            recurring || row.simpleSeries ? "Delete " + scope.rawValue.lowercased() + "?" : "Delete event?",
            isPresented: $deleting
        ) {
            Button("Delete", role: .destructive) {
                do {
                    try store.remove(row, scope: scope)
                    dismiss()
                } catch { self.error = error.localizedDescription }
            }
            Button("Cancel", role: .cancel) {}
        }
        .alert("Export saved title, times and private link?", isPresented: $confirm) {
            Button("Export") { exporting = true }
            Button("Cancel", role: .cancel) {}
        }
        .fileExporter(
            isPresented: $exporting, document: EventDocument(data: CalendarFile.encode(row.value)),
            contentType: .calendarEvent, defaultFilename: "Event.ics"
        ) {
            if case .failure = $0 { error = "Couldn’t export this event." }
        }
        .alert("Event", isPresented: Binding(get: { error != nil }, set: { _ in error = nil })) {
            Button("OK") {}
        } message: {
            Text(error ?? "")
        }
    }

    private static func response(_ status: EKParticipantStatus) -> String {
        switch status {
        case .accepted: "Accepted"
        case .declined: "Declined"
        case .tentative: "Tentative"
        case .pending: "Awaiting reply"
        case .delegated: "Delegated"
        case .completed: "Completed"
        case .inProcess: "In progress"
        default: "Response unavailable"
        }
    }

    #if !os(macOS)
    private func prepareCalendarInvitation(copy: Bool) {
        do {
            var draft = value
            draft.title = draft.title.trimmed
            draft.link = draft.link.trimmed
            if draft.zone.isEmpty { draft.zone = TimeZone.current.identifier }
            let addresses = recipients.map { InvitationAddress($0).email }
            guard addresses.allSatisfy(InvitationAddress.valid),
                  let event = try store.save(draft, original: nil, destination: destination,
                                             prepareForCalendar: true) else { throw CalendarStore.Failure.invalid }
            #if os(iOS)
            if copy && !addresses.isEmpty {
                UIPasteboard.general.setItems([[UTType.plainText.identifier: addresses.joined(separator: ", ")]],
                    options: [.localOnly: true, .expirationDate: Date().addingTimeInterval(300)])
            }
            #endif
            calendarDraft = event
            showCalendarDraft = true
        } catch { self.error = error.localizedDescription }
    }
    #endif

    private func save(inviting: Bool = false) {
        do {
            value.title = value.title.trimmed
            if value.zone.isEmpty { value.zone = TimeZone.current.identifier }
            value.link = value.link.trimmed
            try store.save(
                value, original: creating ? nil : row, destination: destination, scope: scope,
                recipientNotes: inviting ? [] : recipients)
            saved(value.start)
            guard inviting else { return dismiss() }
            #if os(macOS)
            do { try composer.prepare(value, addresses: recipients, organizer: replyAddress.trimmed) }
            catch { CalendarStore.shared.notice = "The event was saved, but Mail couldn’t open. Open the event and save its details as text." }
            dismiss()
            #else
            if MFMailComposeViewController.canSendMail() {
                inviteMail = value
            } else {
                CalendarStore.shared.notice = "The event was saved. Set up Apple Mail to send invitations, or open the event and save its details as text."
                dismiss()
            }
            #endif
        } catch { self.error = error.localizedDescription }
    }

    @ViewBuilder private var fields: some View {
        if row.simpleSeries {
            Text("Changes and deletion apply only to this occurrence. Use Calendar for the full series.")
        }
        if recurring {
            Picker("Apply changes or deletion to", selection: $scope) {
                ForEach(Schedule.Scope.allCases, id: \.self) { Text($0.rawValue) }
            }
            .disabled(changed)
            .onChange(of: scope) { value = original }
            if changed { Text("Save or discard changes before changing the scope.") }
            Text(row.value.start..<row.value.end, format: .interval)
        }
        TextField("Event title", text: $value.title).accessibilityLabel("Event title")
        TextField("Meeting link (optional)", text: $value.link).autocorrectionDisabled().accessibilityLabel(
            "Meeting link, optional")
        if creating {
            CalendarPicker(destination: $destination)
                .disabled(!recipients.isEmpty)
            if !recipients.isEmpty { Text("Remove recipients to change calendars.") }
        } else {
            Text(row.source)
        }
        if !destination.isEmpty { Text("This calendar may sync the title and link with other people.") }
        ZonePicker(zone: $value.zone)
        Text("Starts \(dateFormat.timestamp(value.start, in: eventZone, detailed: true))")
            .accessibilityAddTraits(.isHeader)
        CalendarDateInput(
            label: "Starts",
            selection: Binding(
                get: { value.start },
                set: { date in
                    value.end = date.addingTimeInterval(value.end.timeIntervalSince(value.start))
                    value.start = date
                }), includesTime: true
        )
        let duration = Int(value.end.timeIntervalSince(value.start) / 60)
        Picker(
            "Event duration",
            selection: Binding(
                get: { duration },
                set: { minutes in
                    value.end = value.start.addingTimeInterval(Double(minutes * 60))
                })
        ) {
            ForEach(Set([15, 30, 45, 60, 90, 120, duration]).sorted(), id: \.self) {
                Text("\($0) minutes")
            }
        }
        Text("Ends \(dateFormat.timestamp(value.end, in: eventZone, detailed: true))")
            .accessibilityAddTraits(.isHeader)
        CalendarDateInput(label: "Ends", selection: $value.end, includesTime: true)
        if creating || (row.event == nil && (!recurring || scope != .single)) {
            Picker("Repeat", selection: $value.frequency) {
                ForEach(Schedule.Frequency.allCases, id: \.self) { Text($0.rawValue) }
            }
            if value.frequency != .once {
                Picker(
                    value.frequency == .daily ? "Every (days)" : "Every (weeks)",
                    selection: Binding(
                        get: { value.repeatInterval ?? 1 }, set: { value.repeatInterval = $0 })
                ) {
                    ForEach(1...30, id: \.self) { Text("\($0)") }
                }
                TextField("Occurrences (2–366)", value: $value.count, format: .number)
            }
        }
        ReminderPicker(lead: $value.lead)
        if destination.isEmpty {
            ExtraLeads(
                values: Binding(get: { value.additionalLeads ?? [] }, set: { value.additionalLeads = $0 }),
                primary: value.lead)
        }
        if let minutes = value.leads.max(), value.start.addingTimeInterval(Double(minutes) * -60) <= Date() {
            Text("The first reminder time has passed. Choose a later start or a shorter lead time.")
        }
    }
}

struct CalendarPicker: View {
    @Binding var destination: String
    var body: some View {
        let calendars = CalendarStore.shared.writable
        Picker("Calendar", selection: $destination) {
            Text("On This Device").tag("")
            if !destination.isEmpty && !calendars.contains(where: { $0.calendarIdentifier == destination }) {
                Text("Unavailable — choose a calendar").tag(destination)
            }
            ForEach(calendars, id: \.calendarIdentifier) { calendar in
                Text("\(calendar.title), \(calendar.source.title)").tag(calendar.calendarIdentifier)
            }
        }
    }
}

struct ZonePicker: View {
    @Binding var zone: String
    var body: some View {
        Picker("Time zone", selection: $zone) {
            Text("Device time zone").tag("")
            ForEach(Set(TimeZone.knownTimeZoneIdentifiers + [zone, "UTC"]).subtracting([""]).sorted(), id: \.self)
            {
                Text($0.replacingOccurrences(of: "_", with: " ")).tag($0)
            }
        }
    }
}

struct ReminderPicker: View {
    @Binding var lead: Int
    var body: some View {
        Picker("Reminder", selection: $lead) {
            Text("None").tag(-1)
            Text("At start").tag(0)
            ForEach(Set([5, 10, 15, 30, 60, 1440, lead]).filter { $0 > 0 }.sorted(), id: \.self) {
                Text("\($0) minutes before").tag($0)
            }
        }
    }
}

private struct EventDocument: FileDocument {
    static let readableContentTypes: [UTType] = [.calendarEvent]
    let data: Data
    init(data: Data) { self.data = data }
    init(configuration: ReadConfiguration) throws {
        guard let bytes = configuration.file.regularFileContents else { throw CalendarFile.Failure.unsupported }
        data = bytes
    }
    func fileWrapper(configuration: WriteConfiguration) throws -> FileWrapper {
        FileWrapper(regularFileWithContents: data)
    }
}

private struct NewCalendar: View {
    let created: (String) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var name = ""
    @State private var account = ""
    @State private var confirm = false
    @State private var failure: String?
    private let store = CalendarStore.shared

    private var sources: [EKSource] {
        var seen = Set<String>()
        return store.writable.compactMap { $0.source }.filter { seen.insert($0.sourceIdentifier).inserted }
    }

    var body: some View {
        NavigationStack {
            Form {
                TextField("Calendar name", text: $name)
                Picker("Account", selection: $account) {
                    Text("Choose an account").tag("")
                    ForEach(sources, id: \.sourceIdentifier) { Text($0.title).tag($0.sourceIdentifier) }
                }
                Text("The new calendar may sync to other devices. Some accounts don’t allow calendar creation.")
            }
            .formStyle(.grouped)
            .navigationTitle("New Calendar")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Create…") { if OptionalPrompt.createCalendar.skip { create() } else { confirm = true } }.disabled(account.isEmpty || name.trimmed.isEmpty)
                }
            }
        }
        .alert(
            "Create \(name.trimmed) in \(sources.first { $0.sourceIdentifier == account }?.title ?? "this account")?",
            isPresented: $confirm
        ) {
            Button("Create") { create() }
            Button("Cancel", role: .cancel) {}
        }
        .alert(
            "Couldn’t create calendar", isPresented: Binding(get: { failure != nil }, set: { _ in failure = nil })
        ) {
            Button("OK") {}
        } message: {
            Text(failure ?? "")
        }
    }

    private func create() {
        store.refresh()
        guard let source = sources.first(where: { $0.sourceIdentifier == account }) else {
            failure = "The selected account is unavailable."
            return
        }
        guard
            !store.kit.calendars(for: .event).contains(where: {
                $0.source.sourceIdentifier == account && $0.title.searchKey == name.searchKey
            })
        else {
            failure = "This name already exists in the account."
            return
        }
        let calendar = EKCalendar(for: .event, eventStore: store.kit)
        calendar.title = name.trimmed
        calendar.source = source
        do {
            try store.kit.saveCalendar(calendar, commit: true)
            created(calendar.calendarIdentifier)
            dismiss()
        } catch { failure = "Check Calendar before retrying. " + error.localizedDescription }
    }
}

// File-only workflow. Never creates a local or account calendar record.
struct MeetingEventExport: View {
    @AppStorage("meetingDateFormat") private var dateFormat = MeetingDateFormat.regional
    let item: Item
    @Environment(\.dismiss) private var dismiss
    @AppStorage("zone") private var zone = ""
    @AppStorage("duration") private var duration = 60
    @State private var title = ""
    @State private var start = Date()
    @State private var end = Date()
    @State private var initialized = false
    @State private var preview: Schedule?
    @State private var document: EventDocument?
    @State private var exporting = false
    @State private var failed = false

    private var timeZone: TimeZone { TimeZone(identifier: zone) ?? .current }
    private var draft: Schedule {
        Schedule(
            title: title.trimmed, link: item.url?.absoluteString ?? "", start: start, end: end,
            zone: timeZone.identifier)
    }

    var body: some View {
        NavigationStack {
            Form {
                TextField("Event title", text: $title)
                Text("Time zone \(timeZone.identifier)")
                CalendarDateInput(
                    label: "Starts",
                    selection: Binding(
                        get: { start },
                        set: { next in
                            end = next.addingTimeInterval(end.timeIntervalSince(start))
                            start = next
                        }), includesTime: true)
                CalendarDateInput(label: "Ends", selection: $end, includesTime: true)
                if !draft.valid { Text("Enter a title and an end after the start, within 366 days.") }
                if item.inTrash || item.url == nil { Text("This meeting is unavailable.") }
                Text("Only a file will be created. No calendar event will be saved and no invitations sent.")
                Button("Review Export…") {
                    if OptionalPrompt.calendarFile.skip {
                        document = EventDocument(data: CalendarFile.encode(draft))
                        exporting = true
                    } else { preview = draft }
                }
                    .disabled(!draft.valid || item.inTrash || item.url == nil)
                    .keyboardShortcut(.defaultAction)
            }
            .formStyle(.grouped)
            .navigationTitle("Export Calendar Event")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
            }
        }
        .environment(\.timeZone, timeZone)
        #if os(macOS)
            .frame(minWidth: 460, minHeight: 360)
        #endif
        .onAppear {
            guard !initialized else { return }
            initialized = true
            title = item.title
            start = Date(timeIntervalSince1970: (Date().timeIntervalSince1970 / 900).rounded(.down) * 900 + 900)
            end = start.addingTimeInterval(Double(duration) * 60)
        }
        .alert(
            "Export unencrypted ICS file?",
            isPresented: Binding(
                get: { preview != nil }, set: { if !$0 { preview = nil } }), presenting: preview
        ) { event in
            Button("Export") {
                document = EventDocument(data: CalendarFile.encode(event))
                exporting = true
            }
            Button("Cancel", role: .cancel) {}
        } message: { event in
            Text(
                "\(event.title)\n\(dateFormat.timestamp(event.start, in: .current)) – \(dateFormat.timestamp(event.end, in: .current)) (device time)\nThe full meeting link may contain a passcode."
            )
        }
        .fileExporter(
            isPresented: $exporting, document: document, contentType: .calendarEvent,
            defaultFilename: "Event.ics"
        ) { result in
            switch result {
            case .success: dismiss()
            case .failure: failed = true
            }
        }
        .alert("Couldn’t export the event.", isPresented: $failed) { Button("OK") {} }
    }
}

struct CalendarDateInput: View {
    let label: String
    @Binding var selection: Date
    var includesTime = false
    var jumpShortcut = false
    @Environment(\.timeZone) private var zone
    @AppStorage("meetingDateFormat") private var format = MeetingDateFormat.regional
    @State private var typing = false
    @State private var input = ""
    @FocusState private var focused: Bool

    var body: some View {
        DatePicker(label, selection: $selection, displayedComponents: includesTime ? [.date, .hourAndMinute] : .date)
        Button("Type date for \(label) — \(format.day(selection, in: zone))") {
            input = (format == .regional ? MeetingDateFormat.iso : format).day(selection, in: zone)
            typing = true
        }
        .keyboardShortcut(jumpShortcut ? KeyboardShortcut("g") : nil)
        .sheet(isPresented: $typing) {
            let proposed = format.replacingDay(input, of: selection, in: zone, preservingTime: includesTime)
            VStack(alignment: .leading, spacing: 12) {
                Text(label).font(.headline).accessibilityAddTraits(.isHeader)
                TextField(format == .regional || format == .iso ? "YYYY-MM-DD" : "\(format.rawValue) or YYYY-MM-DD",
                          text: $input).focused($focused)
                if let proposed {
                    Text(includesTime ? format.timestamp(proposed, in: zone, detailed: true)
                         : format.day(proposed, in: zone, weekday: true))
                } else {
                    Text(includesTime ? "Enter a valid date on which the selected time exists." : "Enter a valid date in the indicated format.")
                }
                HStack {
                    Button("Cancel") { typing = false }.keyboardShortcut(.cancelAction)
                    Button("Apply Date") {
                        if let proposed { selection = proposed }
                        typing = false
                    }.disabled(proposed == nil).keyboardShortcut(.defaultAction)
                }
            }.padding()
            #if os(macOS)
            .frame(minWidth: 380)
            #endif
            .onAppear { focused = true }
        }
    }
}
