import Contacts
import Foundation

// A temporary copy of just the fields offered for review. Never export an original card wholesale.
struct SelectedCard: Identifiable {
    let id: String
    let given: String
    let family: String
    let organization: String
    let emails: [String]
    let phones: [String]

    init(_ contact: CNContact) {
        id = contact.identifier
        given = contact.isKeyAvailable(CNContactGivenNameKey) ? contact.givenName : ""
        family = contact.isKeyAvailable(CNContactFamilyNameKey) ? contact.familyName : ""
        organization = contact.isKeyAvailable(CNContactOrganizationNameKey) ? contact.organizationName : ""
        emails =
            contact.isKeyAvailable(CNContactEmailAddressesKey)
            ? contact.emailAddresses.map { String($0.value) } : []
        phones =
            contact.isKeyAvailable(CNContactPhoneNumbersKey)
            ? contact.phoneNumbers.map { $0.value.stringValue } : []
    }

    var name: String { [given, family].filter { !$0.isEmpty }.joined(separator: " ") }

    struct Fields {
        var organization = false
        var emails = true
        var phones = false
    }

    func preview(_ fields: Fields) -> [String] {
        var values = [name]
        if fields.organization { values.append(organization) }
        if fields.emails { values += emails }
        if fields.phones { values += phones }
        return values.filter { !$0.isEmpty }
    }

    static func encode(_ cards: [Self], fields: Fields) throws -> Data {
        guard !cards.isEmpty, cards.allSatisfy({ !$0.preview(fields).isEmpty }) else {
            throw CocoaError(.fileWriteUnknown)
        }
        let contacts = cards.map { card in
            let contact = CNMutableContact()
            contact.givenName = card.given
            contact.familyName = card.family
            if fields.organization { contact.organizationName = card.organization }
            if fields.emails {
                contact.emailAddresses = card.emails.map { CNLabeledValue(label: nil, value: $0 as NSString) }
            }
            if fields.phones {
                contact.phoneNumbers = card.phones.map {
                    CNLabeledValue(label: nil, value: CNPhoneNumber(stringValue: $0))
                }
            }
            return contact
        }
        return try CNContactVCardSerialization.data(with: contacts)
    }
}

#if !MEETING_TESTS
    import ContactsUI
    import SwiftUI
    import UniformTypeIdentifiers

    struct ContactExport: View {
        @Environment(\.dismiss) private var dismiss
        @State private var cards = [SelectedCard]()
        @State private var fields = SelectedCard.Fields()
        @State private var picking = false
        @State private var confirming = false
        @State private var document: CardDocument?
        @State private var exporting = false
        @State private var failed = false
        @State private var query = ""

        var body: some View {
            NavigationStack {
                Form {
                    Section("Selected contacts") {
                        Text(
                            "Only the fields shown below go into the file. Closing clears this selection. No invitations are sent."
                        )
                        #if os(macOS)
                            CardPicker(add: add)
                        #else
                            Button("Choose Contacts…") { picking = true }
                                .sheet(isPresented: $picking) {
                                    CardPicker { contacts in
                                        picking = false
                                        add(contacts)
                                    }
                                }
                        #endif
                        Toggle("Include email addresses", isOn: $fields.emails)
                        Toggle("Include phone numbers", isOn: $fields.phones)
                        Toggle("Include organization", isOn: $fields.organization)
                    }
                    Section("Review \(cards.count) contacts") {
                        if !cards.isEmpty { TextField("Filter preview only", text: $query) }
                        ForEach(cards) { card in
                            let values = card.preview(fields)
                            if query.searchKey.isEmpty
                                || values.joined(separator: " ").searchKey.contains(query.searchKey)
                            {
                                VStack(alignment: .leading) {
                                    Text(
                                        values.isEmpty
                                            ? "No selected fields available" : values.joined(separator: "\n"))
                                    Button("Remove from Export", role: .destructive) {
                                        cards.removeAll { $0.id == card.id }
                                    }.accessibilityLabel("Remove \(values.first ?? "contact") from export")
                                }
                            }
                        }
                        Button("Export \(cards.count) Contacts…") { confirming = true }
                            .disabled(
                                cards.isEmpty || cards.contains { $0.preview(fields).isEmpty }
                                    || !query.searchKey.isEmpty)
                        if !query.searchKey.isEmpty {
                            Text("Clear the filter to review all contacts before exporting.")
                        }
                    }
                }
                .formStyle(.grouped)
                .navigationTitle("Export Selected Contacts")
                .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Close") { dismiss() } } }
            }
            #if os(macOS)
                .frame(minWidth: 480, minHeight: 480)
            #endif
            .alert("Save \(cards.count) contacts to an unencrypted vCard?", isPresented: $confirming) {
                Button("Choose File Location") {
                    do {
                        document = CardDocument(data: try SelectedCard.encode(cards, fields: fields))
                        exporting = true
                    } catch { failed = true }
                }
                Button("Cancel", role: .cancel) {}
            } message: {
                Text("Anyone with the file can read the selected contact details. Choose a private location.")
            }
            .fileExporter(
                isPresented: $exporting, document: document, contentType: .vCard,
                defaultFilename: "Selected Contacts.vcf"
            ) { result in
                document = nil
                switch result {
                case .success: dismiss()
                case .failure: failed = true
                }
            }
            .alert("Couldn’t export contacts.", isPresented: $failed) { Button("OK") {} }
        }

        private func add(_ contacts: [CNContact]) {
            for contact in contacts where !cards.contains(where: { $0.id == contact.identifier }) {
                cards.append(SelectedCard(contact))
            }
            query = ""
        }
    }

    struct CardDocument: FileDocument {
        static let readableContentTypes: [UTType] = [.vCard]
        let data: Data
        init(data: Data) { self.data = data }
        init(configuration: ReadConfiguration) throws { throw CocoaError(.fileReadUnsupportedScheme) }
        func fileWrapper(configuration: WriteConfiguration) throws -> FileWrapper {
            FileWrapper(regularFileWithContents: data)
        }
    }

    #if os(macOS)
        private struct CardPicker: NSViewRepresentable {
            let add: ([CNContact]) -> Void
            func makeCoordinator() -> Coordinator { Coordinator(add) }
            func makeNSView(context: Context) -> NSButton {
                NSButton(
                    title: "Choose Contact…", target: context.coordinator, action: #selector(Coordinator.show(_:)))
            }
            func updateNSView(_ view: NSButton, context: Context) {}
            @MainActor final class Coordinator: NSObject, @MainActor CNContactPickerDelegate {
                let add: ([CNContact]) -> Void
                let picker = CNContactPicker()
                init(_ add: @escaping ([CNContact]) -> Void) { self.add = add }
                @objc func show(_ sender: NSButton) {
                    picker.delegate = self
                    picker.showRelative(to: sender.bounds, of: sender, preferredEdge: .maxY)
                }
                func contactPicker(_ picker: CNContactPicker, didSelect contact: CNContact) { add([contact]) }
            }
        }
    #else
        private struct CardPicker: UIViewControllerRepresentable {
            let add: ([CNContact]) -> Void
            func makeCoordinator() -> Coordinator { Coordinator(add) }
            func makeUIViewController(context: Context) -> CNContactPickerViewController {
                let picker = CNContactPickerViewController()
                picker.delegate = context.coordinator
                return picker
            }
            func updateUIViewController(_ view: CNContactPickerViewController, context: Context) {}
            final class Coordinator: NSObject, CNContactPickerDelegate {
                let add: ([CNContact]) -> Void
                init(_ add: @escaping ([CNContact]) -> Void) { self.add = add }
                func contactPicker(_ picker: CNContactPickerViewController, didSelect contacts: [CNContact]) {
                    add(contacts)
                }
                func contactPickerDidCancel(_ picker: CNContactPickerViewController) { add([]) }
            }
        }
    #endif
#endif

#if !MEETING_TESTS
    // The contact picker and the editor have different access requirements. Never request
    // directory access just to choose an invitation address or create a vCard.
    struct ContactReview: View {
        @Environment(\.dismiss) private var dismiss
        @State private var picking = false
        @State private var selected: [SelectedCard] = []
        @State private var pending: SelectedCard?
        @State private var presented: ContactPresentation?
        @State private var error: String?
        @State private var loading = false
        @State private var query = ""
        @State private var book = ""
        @AppStorage("contactFieldOrder") private var fieldOrder = "Organization,Emails,Phones"
        @AppStorage("hiddenContactFields") private var hidden = ""
        private var detailFields: [String] {
            let fields = fieldOrder.components(separatedBy: ",")
            return fields.count == 3 && Set(fields) == Set(["Organization","Emails","Phones"]) ?
                fields : ["Organization","Emails","Phones"]
        }
        private var fieldControls: some View {
            DisclosureGroup("Card preview fields") {
                ForEach(detailFields, id: \.self) { field in
                    Toggle("Show " + field, isOn: Binding(get: { !hidden.contains(field) }, set: { visible in
                        var values = Set(hidden.split(separator: ",").map(String.init))
                        if visible { values.remove(field) } else { values.insert(field) }
                        hidden = values.sorted().joined(separator: ",")
                    }))
                    Button("Move " + field + " up") {
                        var values = detailFields
                        guard let index = values.firstIndex(of: field), index > 0 else { return }
                        values.swapAt(index, index - 1)
                        fieldOrder = values.joined(separator: ",")
                    }.disabled(field == detailFields.first)
                }
            }
        }
        private func preview(_ row: SelectedCard) -> some View {
            DisclosureGroup("Details for " + row.displayName) {
                ForEach(detailFields.filter { !hidden.contains($0) }, id: \.self) { field in
                    if field == "Organization", !row.organization.isEmpty { Text(row.organization) }
                    if field == "Emails", !row.emails.isEmpty { Text(row.emails.joined(separator: ", ")) }
                    if field == "Phones", !row.phones.isEmpty { Text(row.phones.joined(separator: ", ")) }
                }
            }
        }
        @AppStorage("contactColumnOrder") private var columnOrder = "Name,Email,Email count"
        private var columns: [String] {
            let order = columnOrder.components(separatedBy: ",")
            return Set(order) == Set(["Name", "Email", "Email count"]) && order.count == 3
                ? order : ["Name", "Email", "Email count"]
        }
        @AppStorage("contactSort") private var sort = ContactOrder.name
        @AppStorage("contactShowEmail") private var showEmail = true
        @AppStorage("contactShowCount") private var showCount = true

        private var rows: [SelectedCard] {
            SelectedCard.sorted(selected, query: query, by: sort)
        }

        var body: some View {
            NavigationStack {
                List {
                    Text(
                        "Choose contacts to review. Opening a card may require Contacts access. Review changes before saving. Updates may sync to the contact’s account."
                    )
                    #if os(macOS)
                        CardPicker(add: select)
                        AddressBookPicker(book: $book)
                        Button("Browse Address Book") {
                            browse()
                        }.disabled(book.isEmpty || loading)
                        .onChange(of: book) { selected = []; query = "" }
                    #else
                        Button("Choose Contacts…") { picking = true }
                            .sheet(isPresented: $picking) {
                                CardPicker { contacts in
                                    picking = false
                                    select(contacts)
                                }
                            }
                        AddressBookPicker(book: $book)
                        Button("Browse Address Book") {
                            browse()
                        }.disabled(book.isEmpty || loading)
                        .onChange(of: book) { selected = []; query = "" }
                    #endif
                    if loading { ProgressView("Opening contact…") }
                    if !selected.isEmpty {
                        TextField("Search selected contacts", text: $query)
                        Picker("Sort contacts by", selection: $sort) {
                            ForEach(ContactOrder.allCases, id: \.self) { Text($0.rawValue) }
                        }
                        Toggle("Show first email", isOn: $showEmail)
                        Toggle("Show email count", isOn: $showCount)
                        fieldControls
                        DisclosureGroup("Contact column order") {
                            ForEach(columns, id: \.self) { field in
                                Button("Move " + field + " up") {
                                    var order = columns
                                    guard let index = order.firstIndex(of: field), index > 0 else { return }
                                    order.swapAt(index, index - 1)
                                    columnOrder = order.joined(separator: ",")
                                }.disabled(field == columns.first)
                            }
                        }
                        if rows.isEmpty { Text("No matching contacts.") }
                        ForEach(rows) { row in
                            Button {
                                pending = row
                            } label: {
                                VStack(alignment: .leading) {
                                    ForEach(columns, id: \.self) { field in
                                        if field == "Name" { Text(row.displayName).font(.headline) }
                                        if field == "Email", showEmail, let email = row.emails.first { Text(verbatim: email) }
                                        if field == "Email count", showCount { Text("Email addresses: \(row.emails.count)") }
                                    }
                                }.accessibilityElement(children: .combine)
                            }
                            .disabled(loading)
                            .accessibilityHint("Review or edit this contact")
                            preview(row)
                        }
                    }
                }
                .navigationTitle("Review or Edit Contact")
                .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Close") { dismiss() } } }
            }
            #if os(macOS)
                .frame(minWidth: 500, minHeight: 450)
            #endif
            .alert(
                "Open this contact for editing?",
                isPresented: Binding(
                    get: { pending != nil }, set: { if !$0 { pending = nil } }), presenting: pending
            ) { card in
                Button("Open Card") { Task { await open(card) } }
                Button("Cancel", role: .cancel) {}
            } message: { card in
                Text("Only \(card.displayName) will be fetched. No invitation will be sent.")
            }
            .sheet(
                item: $presented,
                onDismiss: {
                    // Discard stale previews after the system editor returns.
                    selected.removeAll()
                    query = ""
                }
            ) { card in
                #if os(macOS) || os(iOS)
                ContactEditor(id: card.id) { presented = nil }
                #else
                NavigationStack {
                    SystemContactCard(contact: card.contact, store: card.store)
                        .toolbar {
                            ToolbarItem(placement: .cancellationAction) {
                                Button("Close Card") { presented = nil }
                            }
                        }
                }
                #endif
            }
            .alert("Contacts", isPresented: Binding(get: { error != nil }, set: { _ in error = nil })) {
                Button("OK") {}
            } message: {
                Text(error ?? "")
            }
        }

        private func browse() {
            let chosen = book
            loading = true
            Task {
                defer { loading = false }
                do {
                    let cards = try await Task.detached { try MacDirectory.rows(chosen) }.value
                    guard chosen == book else { return }
                    selected = cards
                    query = ""
                    if cards.isEmpty { error = "No contacts available in this address book." }
                    MacLog.record(.contacts)
                } catch {
                    self.error = "Couldn’t load the address book. Check access and try again."
                    MacLog.record(.contacts, success: false)
                }
            }
        }

        private func select(_ contacts: [CNContact]) {
            for contact in contacts where !selected.contains(where: { $0.id == contact.identifier }) {
                selected.append(SelectedCard(contact))
            }
        }

        private func open(_ card: SelectedCard) async {
            guard !loading else { return }
            loading = true
            defer { loading = false }
            do {
                presented = try await ContactPresentation.load(card.id)
            } catch {
                self.error =
                    "This card is unavailable. Check Contacts access in Privacy & Security or edit it in Contacts. You can still pick an invitation address."
            }
        }
    }

    private struct ContactPresentation: Identifiable {
        let contact: CNContact
        let store: CNContactStore
        var id: String { contact.identifier }

        static func load(_ id: String) async throws -> Self {
            let store = CNContactStore()
            if CNContactStore.authorizationStatus(for: .contacts) == .notDetermined {
                guard try await store.requestAccess(for: .contacts) else {
                    throw CocoaError(.fileReadNoPermission)
                }
            }
            #if os(iOS) || os(macOS)
            let keys = [CNContactIdentifierKey as CNKeyDescriptor]
            #else
            let keys = [await MainActor.run { CNContactViewController.descriptorForRequiredKeys() }]
            #endif
            return try Self(contact: store.unifiedContact(withIdentifier: id, keysToFetch: keys), store: store)
        }
    }

    #if os(macOS)
        private struct SystemContactCard: NSViewControllerRepresentable {
            let contact: CNContact
            let store: CNContactStore
            func makeNSViewController(context: Context) -> CNContactViewController {
                let controller = CNContactViewController()
                controller.contact = contact
                return controller
            }
            func updateNSViewController(_ controller: CNContactViewController, context: Context) {}
        }
    #else
        private struct SystemContactCard: UIViewControllerRepresentable {
            let contact: CNContact
            let store: CNContactStore
            func makeUIViewController(context: Context) -> UINavigationController {
                let controller = CNContactViewController(for: contact)
                controller.contactStore = store
                controller.allowsActions = false
                controller.allowsEditing = true
                return UINavigationController(rootViewController: controller)
            }
            func updateUIViewController(_ controller: UINavigationController, context: Context) {}
        }
    #endif
#endif

enum ContactOrder: String, CaseIterable {
    case name = "Name"
    case email = "Email"
    case count = "Email count"
}

extension SelectedCard {
    var displayName: String {
        if !name.isEmpty { return name }
        if !organization.isEmpty { return organization }
        return emails.first ?? "Unnamed contact"
    }

    static func sorted(_ cards: [Self], query: String, by order: ContactOrder) -> [Self] {
        let key = query.searchKey
        return cards.filter { card in
            key.isEmpty
                || ([card.name, card.organization] + card.emails + card.phones)
                    .contains { $0.searchKey.contains(key) }
        }.sorted { a, b in
            if order == .count && a.emails.count != b.emails.count { return a.emails.count < b.emails.count }
            if order == .email {
                let comparison = (a.emails.first ?? "").localizedStandardCompare(b.emails.first ?? "")
                if comparison != .orderedSame { return comparison == .orderedAscending }
            }
            return a.displayName.localizedStandardCompare(b.displayName) == .orderedAscending
        }
    }
}

#if !MEETING_TESTS
struct BookChoice: Identifiable, Sendable {
    let id: String
    let name: String
}

enum MacDirectory {
    static func books() async throws -> [BookChoice] {
        let store = CNContactStore()
        if CNContactStore.authorizationStatus(for: .contacts) == .notDetermined {
            guard try await store.requestAccess(for: .contacts) else { throw CocoaError(.fileReadNoPermission) }
        }
        return try store.containers(matching: nil).enumerated().map { index, container in
            let kind = switch container.type {
            case .cardDAV: "iCloud or CardDAV"
            case .exchange: "Exchange"
            case .local: "On this device"
            default: "Other"
            }
            let name = container.name.trimmingCharacters(in: .whitespaces)
            return BookChoice(id: container.identifier, name: name.isEmpty ? "\(kind) address book \(index + 1)" : "\(name), \(kind)")
        }
    }

    static func rows(_ id: String) throws -> [SelectedCard] {
        let keys = [CNContactGivenNameKey, CNContactFamilyNameKey, CNContactOrganizationNameKey,
                    CNContactEmailAddressesKey, CNContactPhoneNumbersKey] as [CNKeyDescriptor]
        let request = CNContactFetchRequest(keysToFetch: keys)
        request.predicate = CNContact.predicateForContactsInContainer(withIdentifier: id)
        var rows = [SelectedCard]()
        try CNContactStore().enumerateContacts(with: request) { contact, _ in rows.append(SelectedCard(contact)) }
        return rows
    }

    static func backup(_ id: String) throws -> Data {
        guard !id.isEmpty else { throw CocoaError(.fileReadNoPermission) }
        let request = CNContactFetchRequest(keysToFetch: [CNContactVCardSerialization.descriptorForRequiredKeys(),
                                                         CNContactImageDataKey as CNKeyDescriptor])
        if id != "*" { request.predicate = CNContact.predicateForContactsInContainer(withIdentifier: id) }
        request.unifyResults = false
        var cards = [CNContact]()
        try CNContactStore().enumerateContacts(with: request) { contact, _ in cards.append(contact) }
        guard !cards.isEmpty else { throw CocoaError(.fileReadNoSuchFile) }
        #if os(macOS)
        let data = try CNContactVCardSerialization.data(with: cards)
        let restored = try CNContactVCardSerialization.contacts(with: data)
        guard restored.count == cards.count,
              zip(cards, restored).allSatisfy({ $0.imageData == nil || $1.imageData != nil })
        else { throw CocoaError(.fileWriteUnknown) }
        #else
        // iOS leaves photos out of vCard serialization, so add each one as a PHOTO property.
        var data = Data()
        for card in cards { data.append(try withPhoto(card)) }
        let restored = try CNContactVCardSerialization.contacts(with: data)
        guard restored.count == cards.count else { throw CocoaError(.fileWriteUnknown) }
        #endif
        return data
    }

    static func withPhoto(_ card: CNContact) throws -> Data {
        let base = try CNContactVCardSerialization.data(with: [card])
        guard let photo = card.imageData, !photo.isEmpty,
              var text = String(data: base, encoding: .utf8), !text.contains("\nPHOTO"),
              let end = text.range(of: "END:VCARD", options: .backwards) else { return base }
        let type = photo.starts(with: [0x89, 0x50, 0x4E, 0x47]) ? "PNG" : "JPEG"
        let value = "PHOTO;ENCODING=b;TYPE=\(type):" + photo.base64EncodedString()
        var folded = [String]()
        var rest = Substring(value)
        folded.append(String(rest.prefix(75)))
        rest = rest.dropFirst(75)
        while !rest.isEmpty {
            folded.append(" " + rest.prefix(74))
            rest = rest.dropFirst(74)
        }
        text.insert(contentsOf: folded.joined(separator: "\r\n") + "\r\n", at: end.lowerBound)
        return Data(text.utf8)
    }
}

struct AddressBookPicker: View {
    @Binding var book: String
    var allowAll = false
    @State private var choices = [BookChoice]()
    @State private var status = ""
    var body: some View {
        Button("Load Address Books…") {
            Task {
                do {
                    choices = try await MacDirectory.books()
                    book = ""
                    status = choices.isEmpty ? "No address books available." : ""
                } catch { status = "Check Contacts access in Privacy & Security." }
            }
        }
        if !status.isEmpty { Text(status) }
        if !choices.isEmpty {
            Picker("Address book", selection: $book) {
                Text("Choose an address book").tag("")
                if allowAll { Text("All accessible address books").tag("*") }
                ForEach(choices) { Text($0.name).tag($0.id) }
            }
        }
    }
}
#endif

// MARK: - Contact editing, like the Windows contact editor

/// One labeled entry such as an email, phone number, URL or related name.
struct ContactEntry: Identifiable, Equatable {
    var id = UUID()
    var source: String?
    var label: String
    var value: String
}

/// One labeled postal address.
struct AddressEntry: Identifiable, Equatable {
    var id = UUID()
    var source: String?
    var label: String
    var street = "", city = "", state = "", postalCode = "", country = ""
    var isEmpty: Bool { [street, city, state, postalCode, country].allSatisfy { $0.trimmed.isEmpty } }
}

/// The editable fields of one contact. Everything else on the card, including the photo, is left alone.
struct ContactDraft: Equatable {
    var givenName = "", middleName = "", familyName = "", nickname = ""
    var phoneticGivenName = "", phoneticFamilyName = ""
    var organization = "", department = "", jobTitle = ""
    var birthday = ""
    var emails: [ContactEntry] = []
    var phones: [ContactEntry] = []
    var urls: [ContactEntry] = []
    var related: [ContactEntry] = []
    var addresses: [AddressEntry] = []

    static let keys: [CNKeyDescriptor] = [
        CNContactIdentifierKey, CNContactGivenNameKey, CNContactMiddleNameKey, CNContactFamilyNameKey,
        CNContactNicknameKey, CNContactPhoneticGivenNameKey, CNContactPhoneticFamilyNameKey,
        CNContactOrganizationNameKey, CNContactDepartmentNameKey, CNContactJobTitleKey, CNContactBirthdayKey,
        CNContactEmailAddressesKey, CNContactPhoneNumbersKey, CNContactUrlAddressesKey,
        CNContactRelationsKey, CNContactPostalAddressesKey,
    ].map { $0 as CNKeyDescriptor }

    /// Standard labels offered for each kind of entry. Anything else is kept as a custom label.
    static let emailLabels = [CNLabelHome, CNLabelWork, CNLabelSchool, CNLabelOther]
    static let phoneLabels = [CNLabelPhoneNumberMobile, CNLabelPhoneNumberiPhone, CNLabelHome, CNLabelWork,
                              CNLabelPhoneNumberMain, CNLabelOther]
    static let urlLabels = [CNLabelURLAddressHomePage, CNLabelHome, CNLabelWork, CNLabelOther]
    static let relatedLabels = [CNLabelContactRelationSpouse, CNLabelContactRelationPartner,
                                CNLabelContactRelationChild, CNLabelContactRelationParent,
                                CNLabelContactRelationSibling, CNLabelContactRelationFriend,
                                CNLabelContactRelationAssistant, CNLabelContactRelationManager]
    static let addressLabels = [CNLabelHome, CNLabelWork, CNLabelSchool, CNLabelOther]

    static func display(_ raw: String?) -> String {
        guard let raw, !raw.isEmpty else { return "" }
        return CNLabeledValue<NSString>.localizedString(forLabel: raw)
    }

    /// Turns a typed or chosen label back into the stored form.
    static func raw(_ label: String, from standard: [String]) -> String? {
        let typed = label.trimmed
        if typed.isEmpty { return nil }
        return standard.first { display($0).caseInsensitiveCompare(typed) == .orderedSame || $0 == typed } ?? typed
    }

    init() {}

    init(_ contact: CNContact) {
        givenName = contact.givenName
        middleName = contact.middleName
        familyName = contact.familyName
        nickname = contact.nickname
        phoneticGivenName = contact.phoneticGivenName
        phoneticFamilyName = contact.phoneticFamilyName
        organization = contact.organizationName
        department = contact.departmentName
        jobTitle = contact.jobTitle
        if let day = contact.birthday, let month = day.month, let date = day.day {
            birthday = day.year.map { String(format: "%04d-%02d-%02d", $0, month, date) }
                ?? String(format: "--%02d-%02d", month, date)
        }
        emails = contact.emailAddresses.map {
            ContactEntry(source: $0.identifier, label: Self.display($0.label), value: $0.value as String)
        }
        phones = contact.phoneNumbers.map {
            ContactEntry(source: $0.identifier, label: Self.display($0.label), value: $0.value.stringValue)
        }
        urls = contact.urlAddresses.map {
            ContactEntry(source: $0.identifier, label: Self.display($0.label), value: $0.value as String)
        }
        related = contact.contactRelations.map {
            ContactEntry(source: $0.identifier, label: Self.display($0.label), value: $0.value.name)
        }
        addresses = contact.postalAddresses.map {
            AddressEntry(
                source: $0.identifier, label: Self.display($0.label), street: $0.value.street,
                city: $0.value.city, state: $0.value.state, postalCode: $0.value.postalCode,
                country: $0.value.country)
        }
    }

    /// The birthday as date components, or nil when it is blank. Throws when it isn't YYYY-MM-DD.
    func birthdayComponents() throws -> DateComponents? {
        let text = birthday.trimmed
        if text.isEmpty { return nil }
        let parts = text.split(separator: "-", omittingEmptySubsequences: false).map(String.init)
        var components = DateComponents()
        guard parts.suffix(2).allSatisfy({ $0.count == 2 }),
              parts.joined().utf8.allSatisfy({ (48...57).contains($0) }) else { throw ContactEditError.birthday }
        if parts.count == 3, parts[0].count == 4, let year = Int(parts[0]), year > 0, let month = Int(parts[1]),
            let day = Int(parts[2])
        {
            components.year = year
            components.month = month
            components.day = day
        } else if parts.count == 4, parts[0].isEmpty, parts[1].isEmpty, let month = Int(parts[2]),
            let day = Int(parts[3])
        {
            components.month = month
            components.day = day
        } else {
            throw ContactEditError.birthday
        }
        var check = components
        check.calendar = Calendar(identifier: .gregorian)
        if check.year == nil { check.year = 2000 }
        guard (1...12).contains(components.month ?? 0), check.isValidDate else { throw ContactEditError.birthday }
        return components
    }

    /// Names of the fields that differ, for the save confirmation.
    func changes(from original: Self) -> [String] {
        var names = [String]()
        let pairs: [(String, String, String)] = [
            ("First name", givenName, original.givenName), ("Middle name", middleName, original.middleName),
            ("Last name", familyName, original.familyName), ("Nickname", nickname, original.nickname),
            ("Phonetic first name", phoneticGivenName, original.phoneticGivenName),
            ("Phonetic last name", phoneticFamilyName, original.phoneticFamilyName),
            ("Organization", organization, original.organization), ("Department", department, original.department),
            ("Job title", jobTitle, original.jobTitle), ("Birthday", birthday, original.birthday),
        ]
        for (name, new, old) in pairs where new.trimmed != old.trimmed { names.append(name) }
        if emails != original.emails { names.append("Email addresses") }
        if phones != original.phones { names.append("Phone numbers") }
        if addresses != original.addresses { names.append("Addresses") }
        if urls != original.urls { names.append("URLs") }
        if related != original.related { names.append("Related names") }
        return names
    }

    /// Copies the draft onto a fresh copy of the card. Unchanged entries keep their identity.
    func apply(to contact: CNMutableContact) throws {
        let before = ContactDraft(contact)
        if givenName != before.givenName { contact.givenName = givenName.trimmed }
        if middleName != before.middleName { contact.middleName = middleName.trimmed }
        if familyName != before.familyName { contact.familyName = familyName.trimmed }
        if nickname != before.nickname { contact.nickname = nickname.trimmed }
        if phoneticGivenName != before.phoneticGivenName { contact.phoneticGivenName = phoneticGivenName.trimmed }
        if phoneticFamilyName != before.phoneticFamilyName { contact.phoneticFamilyName = phoneticFamilyName.trimmed }
        if organization != before.organization { contact.organizationName = organization.trimmed }
        if department != before.department { contact.departmentName = department.trimmed }
        if jobTitle != before.jobTitle { contact.jobTitle = jobTitle.trimmed }
        if birthday != before.birthday { contact.birthday = try birthdayComponents() }

        func labeled<T: NSObject>(_ entries: [ContactEntry], existing: [CNLabeledValue<T>], labels: [String],
                        make: (String) -> T) -> [CNLabeledValue<T>] {
            entries.filter { !$0.value.trimmed.isEmpty }.map { entry in
                let label = Self.raw(entry.label, from: labels)
                let value = make(entry.value.trimmed)
                if let old = existing.first(where: { $0.identifier == entry.source }) {
                    let storedLabel = Self.display(old.label) == entry.label ? old.label : label
                    if old.value.isEqual(value), storedLabel == old.label { return old }
                    return old.settingLabel(storedLabel, value: value)
                }
                return CNLabeledValue(label: label, value: value)
            }
        }
        contact.emailAddresses = labeled(emails, existing: contact.emailAddresses, labels: Self.emailLabels) {
            $0 as NSString
        }
        contact.phoneNumbers = labeled(phones, existing: contact.phoneNumbers, labels: Self.phoneLabels) {
            CNPhoneNumber(stringValue: $0)
        }
        contact.urlAddresses = labeled(urls, existing: contact.urlAddresses, labels: Self.urlLabels) {
            $0 as NSString
        }
        contact.contactRelations = labeled(related, existing: contact.contactRelations, labels: Self.relatedLabels) {
            CNContactRelation(name: $0)
        }
        let oldAddresses = contact.postalAddresses
        contact.postalAddresses = addresses.filter { !$0.isEmpty }.map { entry in
            let previous = oldAddresses.first(where: { $0.identifier == entry.source })
            let address = previous?.value.mutableCopy() as? CNMutablePostalAddress ?? CNMutablePostalAddress()
            address.street = entry.street.trimmed
            address.city = entry.city.trimmed
            address.state = entry.state.trimmed
            address.postalCode = entry.postalCode.trimmed
            address.country = entry.country.trimmed
            let label = Self.raw(entry.label, from: Self.addressLabels)
            if let old = previous {
                let storedLabel = Self.display(old.label) == entry.label ? old.label : label
                if old.value.isEqual(address), storedLabel == old.label { return old }
                return old.settingLabel(storedLabel, value: address)
            }
            return CNLabeledValue(label: label, value: address as CNPostalAddress)
        }
    }
}

enum ContactEditError: LocalizedError {
    case birthday, changedElsewhere, unavailable
    var errorDescription: String? {
        switch self {
        case .birthday: "Enter the birthday as year, month and day, such as 1990-04-21, or leave it blank."
        case .changedElsewhere:
            "This contact changed somewhere else since you opened it. Close it and open it again to see the latest version. Your changes were not saved."
        case .unavailable: "This contact is no longer available. It may have been deleted."
        }
    }
}

#if !MEETING_TESTS
    struct ContactEditor: View {
        let id: String
        let close: () -> Void
        @State private var original = ContactDraft()
        @State private var draft = ContactDraft()
        @State private var loaded = false
        @State private var confirming = false
        @State private var discarding = false
        @State private var error: String?
        private var changed: Bool { loaded && !draft.changes(from: original).isEmpty }
        @AppStorage("contactSectionOrder") private var order = ""
        @AppStorage("hiddenContactSections") private var hidden = ""
        private let sections = ["Name", "Work", "Birthday", "Email addresses", "Phone numbers", "Addresses", "URLs", "Related names"]
        private var ordered: [String] {
            let saved = order.components(separatedBy: ",")
            return saved.count == sections.count && Set(saved) == Set(sections) ? saved : sections
        }
        private var visible: [String] {
            let fields = ordered.filter { !hidden.components(separatedBy: ",").contains($0) }
            return fields.isEmpty ? ordered : fields
        }

        private var fieldOptions: some View {
            DisclosureGroup("Choose and Reorder Fields") {
                ForEach(ordered, id: \.self) { name in
                    Toggle("Show " + name, isOn: Binding(get: { visible.contains(name) }, set: { show in
                        var included = Set(visible)
                        if show { included.insert(name) } else { included.remove(name) }
                        guard !included.isEmpty else { return }
                        hidden = sections.filter { !included.contains($0) }.joined(separator: ",")
                    })).disabled(visible.count == 1 && visible.contains(name))
                    Button("Move " + name + " up") {
                        var names = ordered
                        guard let i = names.firstIndex(of: name), i > 0 else { return }
                        names.swapAt(i, i - 1)
                        order = names.joined(separator: ",")
                    }.disabled(ordered.first == name)
                }
                Button("Show All Fields in Default Order") { order = ""; hidden = "" }
                Text("Hidden fields keep any changes you made. Review the list of changes before saving.")
            }
        }

        var body: some View {
            NavigationStack {
                Form {
                    if loaded {
                        fieldOptions
                        ForEach(visible, id: \.self) { name in
                            contactSection(name)
                        }
                        Section {
                            Text("Photos and other card details are kept as they are. Notes can only be edited in Contacts.")
                        }
                    } else {
                        ProgressView("Loading contact")
                    }
                }
                .formStyle(.grouped)
                .navigationTitle("Edit Contact")
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("Close") { if changed { discarding = true } else { close() } }
                    }
                    ToolbarItem(placement: .confirmationAction) {
                        Button("Save Changes") {
                            do {
                                _ = try draft.birthdayComponents()
                                confirming = true
                            } catch let failure { error = failure.localizedDescription }
                        }
                        .keyboardShortcut(.defaultAction)
                        .disabled(!changed)
                    }
                }
            }
            #if os(macOS)
            .frame(minWidth: 560, minHeight: 600)
            #endif
            .interactiveDismissDisabled(changed)
            .task { if !loaded { load() } }
            .alert("Save changes to this contact?", isPresented: $confirming) {
                Button("Save Changes") { save() }
                Button("Cancel", role: .cancel) {}
            } message: {
                Text("Changed: " + draft.changes(from: original).joined(separator: ", ")
                     + ". The change syncs to every device that uses this address book.")
            }
            .alert("Discard unsaved contact changes?", isPresented: $discarding) {
                Button("Discard", role: .destructive) { close() }
                Button("Keep Editing", role: .cancel) {}
            }
            .alert("Contact", isPresented: Binding(get: { error != nil }, set: { _ in error = nil })) {
                Button("OK") {}
            } message: {
                Text(error ?? "")
            }
        }

        @ViewBuilder private func contactSection(_ name: String) -> some View {
            switch name {
            case "Name":
                Section("Name") {
                    field("First name", $draft.givenName)
                    field("Middle name", $draft.middleName)
                    field("Last name", $draft.familyName)
                    field("Nickname", $draft.nickname)
                    field("Phonetic first name", $draft.phoneticGivenName)
                    field("Phonetic last name", $draft.phoneticFamilyName)
                }
            case "Work":
                Section("Work") {
                    field("Organization", $draft.organization)
                    field("Department", $draft.department)
                    field("Job title", $draft.jobTitle)
                }
            case "Birthday":
                Section("Birthday") {
                    field("Birthday, year month day", $draft.birthday)
                    Text("Use YYYY-MM-DD, such as 1990-04-21. Use --04-21 without a year or leave blank for none.")
                }
            case "Email addresses":
                entries("Email", plural: "Email addresses", $draft.emails, labels: ContactDraft.emailLabels)
            case "Phone numbers":
                entries("Phone", plural: "Phone numbers", $draft.phones, labels: ContactDraft.phoneLabels)
            case "Addresses":
                addressSection
            case "URLs":
                entries("URL", plural: "URLs", $draft.urls, labels: ContactDraft.urlLabels)
            case "Related names":
                entries("Related name", plural: "Related names", $draft.related,
                        labels: ContactDraft.relatedLabels)
            default: EmptyView()
            }
        }

        private func field(_ title: String, _ text: Binding<String>) -> some View {
            TextField(title, text: text).accessibilityLabel(title)
        }

        @ViewBuilder
        private func label(_ name: String, _ text: Binding<String>, labels: [String]) -> some View {
            HStack {
                TextField(name + " label", text: text).accessibilityLabel(name + " label")
                Menu("Choose label") {
                    ForEach(labels, id: \.self) { raw in
                        Button(ContactDraft.display(raw)) { text.wrappedValue = ContactDraft.display(raw) }
                    }
                }
                .accessibilityLabel("Choose " + name.lowercased() + " label")
                .fixedSize()
            }
        }

        @ViewBuilder
        private func entries(_ kind: String, plural: String, _ list: Binding<[ContactEntry]>, labels: [String])
            -> some View
        {
            Section(plural) {
                ForEach(Array(list.wrappedValue.enumerated()), id: \.element.id) { index, entry in
                    let name = "\(kind) \(index + 1)"
                    label(name, list[index].label, labels: labels)
                    field(name, list[index].value)
                    Button("Remove \(name)", role: .destructive) {
                        list.wrappedValue.removeAll { $0.id == entry.id }
                    }
                }
                Button("Add \(kind.lowercased())") {
                    list.wrappedValue.append(ContactEntry(label: ContactDraft.display(labels.first), value: ""))
                }
            }
        }

        private var addressSection: some View {
            Section("Addresses") {
                ForEach(Array(draft.addresses.enumerated()), id: \.element.id) { index, entry in
                    let name = "Address \(index + 1)"
                    label(name, $draft.addresses[index].label, labels: ContactDraft.addressLabels)
                    field(name + " street", $draft.addresses[index].street)
                    field(name + " city", $draft.addresses[index].city)
                    field(name + " state or province", $draft.addresses[index].state)
                    field(name + " postal code", $draft.addresses[index].postalCode)
                    field(name + " country", $draft.addresses[index].country)
                    Button("Remove \(name)", role: .destructive) {
                        draft.addresses.removeAll { $0.id == entry.id }
                    }
                }
                Button("Add address") {
                    draft.addresses.append(AddressEntry(label: ContactDraft.display(CNLabelHome)))
                }
            }
        }

        private func fetch() throws -> CNContact {
            do { return try CNContactStore().unifiedContact(withIdentifier: id, keysToFetch: ContactDraft.keys) }
            catch { throw ContactEditError.unavailable }
        }

        private func load() {
            do {
                let contact = try fetch()
                original = ContactDraft(contact)
                draft = original
                loaded = true
            } catch let failure {
                error = failure.localizedDescription
            }
        }

        private func save() {
            do {
                let current = try fetch()
                // Check the card wasn't changed elsewhere while it was open.
                guard ContactDraft(current).sameContent(as: original) else { throw ContactEditError.changedElsewhere }
                guard let copy = current.mutableCopy() as? CNMutableContact else { throw ContactEditError.unavailable }
                try draft.apply(to: copy)
                let request = CNSaveRequest()
                request.update(copy)
                try CNContactStore().execute(request)
                MacLog.record(.contacts)
                close()
            } catch let failure as ContactEditError {
                error = failure.localizedDescription
            } catch {
                MacLog.record(.contacts, success: false)
                self.error = "Couldn’t save this contact. Check Contacts access, or edit it in the Contacts app."
            }
        }
    }
#endif

extension ContactDraft {
    /// Compares field values, ignoring the editor's own entry ids.
    func sameContent(as other: Self) -> Bool {
        func strip(_ list: [ContactEntry]) -> [ContactEntry] {
            list.map { ContactEntry(id: UUID(uuidString: "00000000-0000-0000-0000-000000000000")!, source: $0.source, label: $0.label, value: $0.value) }
        }
        func strip(_ list: [AddressEntry]) -> [AddressEntry] {
            list.map { var copy = $0; copy.id = UUID(uuidString: "00000000-0000-0000-0000-000000000000")!; return copy }
        }
        var a = self, b = other
        a.emails = strip(a.emails); b.emails = strip(b.emails)
        a.phones = strip(a.phones); b.phones = strip(b.phones)
        a.urls = strip(a.urls); b.urls = strip(b.urls)
        a.related = strip(a.related); b.related = strip(b.related)
        a.addresses = strip(a.addresses); b.addresses = strip(b.addresses)
        return a == b
    }
}
