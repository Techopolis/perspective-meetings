import SwiftUI

#if os(iOS) || os(visionOS)
    import SwiftUI
    import ContactsUI
    import EventKitUI
    import MessageUI

    struct InvitationView: View {
        let row: CalendarEntry
        let close: () -> Void
        @State private var addresses = [String]()
        @State private var picking = false
        @State private var reviewMail = false
        @State private var mail = false
        @State private var reviewCalendar = false
        @State private var editor = false
        @State private var failed = false

        var body: some View {
            Section("Invite People") {
                if let event = row.event, event.calendar?.allowsContentModifications == true
                {
                    Button("Edit or Review Invitees in Calendar…") { reviewCalendar = true }
                        .alert("Open the saved event in Calendar?", isPresented: $reviewCalendar) {
                            Button("Continue") { editor = true }
                            Button("Cancel", role: .cancel) {}
                        } message: {
                            Text(
                                "Add invitees in the system editor if your account allows it. Saving there may send invitations. Unsaved changes here won’t be included."
                            )
                        }
                        .sheet(isPresented: $editor) { CalendarInvitation(event: event, close: close) }
                }
                Text(
                    "Email a copy of this saved occurrence. This won’t track RSVPs or updates. Selected email addresses are used only for this draft."
                )
                ManualRecipient(addresses: $addresses)
                ForEach(addresses, id: \.self) { address in
                    Button("Remove \(address)", role: .destructive) { addresses.removeAll { $0 == address } }
                }
                Button("Choose Email from Contacts") { picking = true }
                if MFMailComposeViewController.canSendMail() {
                    Button("Review Email…") { reviewMail = true }.disabled(addresses.isEmpty)
                } else {
                    Text("Set up Apple Mail to email participants, or save the details as text or export the event as ICS.")
                }
                InvitationDetailsText(event: row.value, addresses: addresses)
            }
            .sheet(isPresented: $picking) {
                EmailPicker { email in
                    if let email, InvitationAddress.valid(email), !addresses.contains(where: { $0.caseInsensitiveCompare(email) == .orderedSame })
                    {
                        addresses.append(email)
                    }
                    picking = false
                }
            }
            .alert("Prepare email for \(addresses.count) recipients?", isPresented: $reviewMail) {
                Button("Open Draft") { mail = true }
                Button("Cancel", role: .cancel) {}
            } message: {
                Text(
                    "Mail will receive the Bcc addresses and saved event title, times and link, which may contain a passcode. Review the draft and choose Send in Mail."
                )
            }
            .sheet(isPresented: $mail) {
                MailInvitation(event: row.value, addresses: addresses) { failure in
                    mail = false
                    failed = failure
                }
            }
            .alert("Mail couldn’t send the message.", isPresented: $failed) { Button("OK") {} }
        }
    }

    struct EmailPicker: UIViewControllerRepresentable {
        let finish: (String?) -> Void

        func makeCoordinator() -> Coordinator { Coordinator(finish) }
        func makeUIViewController(context: Context) -> CNContactPickerViewController {
            let picker = CNContactPickerViewController()
            picker.displayedPropertyKeys = [CNContactEmailAddressesKey]
            picker.predicateForEnablingContact = NSPredicate(format: "emailAddresses.@count > 0")
            picker.predicateForSelectionOfContact = NSPredicate(value: false)
            picker.predicateForSelectionOfProperty = NSPredicate(format: "key == %@", CNContactEmailAddressesKey)
            picker.delegate = context.coordinator
            return picker
        }
        func updateUIViewController(_ controller: CNContactPickerViewController, context: Context) {}

        final class Coordinator: NSObject, CNContactPickerDelegate {
            let finish: (String?) -> Void
            init(_ finish: @escaping (String?) -> Void) { self.finish = finish }
            func contactPickerDidCancel(_ picker: CNContactPickerViewController) { finish(nil) }
            func contactPicker(
                _ picker: CNContactPickerViewController, didSelect contactProperty: CNContactProperty
            ) {
                finish(contactProperty.value as? String)
            }
        }
    }

    struct MailInvitation: UIViewControllerRepresentable {
        let event: Schedule
        let addresses: [String]
        var organizer: String? = nil
        let finish: (Bool) -> Void
        func makeCoordinator() -> Coordinator { Coordinator(finish) }
        func makeUIViewController(context: Context) -> MFMailComposeViewController {
            let mail = MFMailComposeViewController()
            mail.mailComposeDelegate = context.coordinator
            let body = "\(event.start.formatted()) – \(event.end.formatted())\n\(event.link)"
            if let organizer {
                // A standard invitation: recipients see the other invitees and can accept or decline.
                mail.setToRecipients(addresses.map { InvitationAddress($0).email })
                mail.setSubject("Invitation: " + event.title)
                mail.setMessageBody("You're invited.\n\n" + body, isHTML: false)
                mail.addAttachmentData(
                    CalendarFile.invitation(event, organizer: organizer, attendees: addresses),
                    mimeType: "text/calendar; method=REQUEST", fileName: "invite.ics")
            } else {
                mail.setBccRecipients(addresses)
                mail.setSubject(event.title)
                mail.setMessageBody(body, isHTML: false)
                mail.addAttachmentData(CalendarFile.encode(event), mimeType: "text/calendar", fileName: "Event.ics")
            }
            return mail
        }
        func updateUIViewController(_ controller: MFMailComposeViewController, context: Context) {}

        final class Coordinator: NSObject, MFMailComposeViewControllerDelegate {
            let finish: (Bool) -> Void
            init(_ finish: @escaping (Bool) -> Void) { self.finish = finish }
            func mailComposeController(
                _ controller: MFMailComposeViewController, didFinishWith result: MFMailComposeResult, error: Error?
            ) {
                finish(result == .failed || error != nil)
            }
        }
    }

    struct CalendarInvitation: UIViewControllerRepresentable {
        let event: EKEvent
        let close: () -> Void
        func makeCoordinator() -> Coordinator { Coordinator(close) }
        func makeUIViewController(context: Context) -> EKEventEditViewController {
            let editor = EKEventEditViewController()
            editor.eventStore = CalendarStore.shared.kit
            editor.event = event
            editor.editViewDelegate = context.coordinator
            return editor
        }
        func updateUIViewController(_ controller: EKEventEditViewController, context: Context) {}

        final class Coordinator: NSObject, EKEventEditViewDelegate {
            let close: () -> Void
            init(_ close: @escaping () -> Void) { self.close = close }
            func eventEditViewController(
                _ controller: EKEventEditViewController, didCompleteWith action: EKEventEditViewAction
            ) {
                controller.dismiss(animated: true) { if action != .canceled { self.close() } }
            }
        }
    }
#endif

private struct ManualRecipient: View {
    @Binding var addresses: [String]
    @State private var input = ""

    private var valid: Bool {
        let value = input.trimmed
        return InvitationAddress.valid(value)
            && !addresses.contains { $0.caseInsensitiveCompare(value) == .orderedSame || $0.lowercased().hasSuffix("<" + value.lowercased() + ">") }
    }

    var body: some View {
        TextField("Participant email", text: $input)
            #if os(iOS)
                .keyboardType(.emailAddress)
                .textInputAutocapitalization(.never)
            #endif
            .autocorrectionDisabled()
        Button("Add email address") {
            addresses.append(input.trimmed)
            input = ""
        }.disabled(!valid)
    }
}

#if os(macOS)
    import AppKit
    import ContactsUI
    import Contacts

    struct InvitationView: View {
        let row: CalendarEntry
        let close: () -> Void
        @State private var addresses = [String]()
        @State private var confirm = false
        @State private var failed = false
        @State private var composer = InvitationComposer()
        @State private var handoff = false
        @State private var handoffError = false

        var body: some View {
            Section("Invite People") {
                Text(
                    "Send a copy of the saved occurrence. Use Calendar for RSVP tracking. All recipients of this email can see each other’s addresses."
                )
                MacEmailPicker { email, _ in
                    if !addresses.contains(where: { $0.caseInsensitiveCompare(email) == .orderedSame }) {
                        addresses.append(email)
                    }
                }
                ManualRecipient(addresses: $addresses)
                ForEach(addresses, id: \.self) { email in
                    Button("Remove \(email)") { addresses.removeAll { $0 == email } }
                }
                Button("Review Email…") { confirm = true }.disabled(addresses.isEmpty)
                InvitationDetailsText(event: row.value, addresses: addresses)
                if row.event != nil {
                    Button("Prepare Invitations in Calendar…") { handoff = true }.disabled(addresses.isEmpty)
                }
            }
            .alert("Copy addresses and open Calendar?", isPresented: $handoff) {
                Button("Copy and Open Calendar") {
                    guard let app = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.apple.iCal") else {
                        handoffError = true
                        return
                    }
                    NSPasteboard.general.clearContents()
                    guard NSPasteboard.general.setString(addresses.joined(separator: ", "), forType: .string),
                          NSWorkspace.shared.open(app) else { handoffError = true; return }
                }
                Button("Cancel", role: .cancel) {}
            } message: {
                Text("Other apps may read these addresses: \(addresses.joined(separator: ", ")). Find \(row.value.title) in Calendar, paste into Invitees, review the participants and send there. Nothing is sent here.")
            }
            .alert("Couldn’t copy addresses or open Calendar.", isPresented: $handoffError) { Button("OK") {} }
            .alert("Prepare email for \(addresses.count) recipients?", isPresented: $confirm) {
                Button("Open Mail Draft") {
                    do { try composer.prepare(row.value, addresses: addresses) } catch { failed = true }
                }
                Button("Cancel", role: .cancel) {}
            } message: {
                Text(
                    "Mail will receive \(addresses.joined(separator: ", ")) and the saved title, times and private link. Recipients will see each other’s addresses. Review the draft and choose Send in Mail."
                )
            }
            .alert(
                "Couldn’t prepare email. Check Mail setup or export the occurrence as ICS.", isPresented: $failed
            ) {
                Button("OK") {}
            }
        }
    }

    private struct MacEmailPicker: NSViewRepresentable {
        let picked: (String, String) -> Void
        func makeCoordinator() -> Coordinator { Coordinator(picked) }
        func makeNSView(context: Context) -> NSButton {
            NSButton(
                title: "Choose Email from Contacts", target: context.coordinator,
                action: #selector(Coordinator.show(_:)))
        }
        func updateNSView(_ nsView: NSButton, context: Context) {}

        @MainActor final class Coordinator: NSObject, @MainActor CNContactPickerDelegate {
            let picked: (String, String) -> Void
            let picker = CNContactPicker()
            init(_ picked: @escaping (String, String) -> Void) { self.picked = picked }

            @objc func show(_ sender: NSButton) {
                picker.delegate = self
                picker.displayedKeys = [CNContactEmailAddressesKey]
                picker.showRelative(to: sender.bounds, of: sender, preferredEdge: .maxY)
            }
            func contactPicker(_ picker: CNContactPicker, didSelect contactProperty: CNContactProperty) {
                if contactProperty.key == CNContactEmailAddressesKey, let email = contactProperty.value as? String
                {
                    let contact = contactProperty.contact
                    let name = SelectedCard(contact).name
                    picked(email, name)
                }
            }
        }
    }

    @MainActor final class InvitationComposer: NSObject, NSSharingServiceDelegate {
        private var attachment: URL?
        private var service: NSSharingService?

        func prepare(_ event: Schedule, addresses: [String], organizer: String? = nil) throws {
            guard service == nil, let mail = NSSharingService(named: .composeEmail) else {
                throw MeetingError.unavailable
            }
            let folder = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            let url = folder.appending(path: organizer == nil ? "Event.ics" : "invite.ics")
            let data = organizer.map { CalendarFile.invitation(event, organizer: $0, attendees: addresses) }
                ?? CalendarFile.encode(event)
            try data.write(to: url, options: .withoutOverwriting)
            attachment = url
            let body = "\(event.start.formatted()) – \(event.end.formatted())\n\(event.link)"
            let items: [Any] = [organizer == nil ? body : "You're invited.\n\n" + body, url]
            guard mail.canPerform(withItems: items) else {
                cleanup()
                throw MeetingError.unavailable
            }
            service = mail
            mail.delegate = self
            mail.recipients = addresses.map { InvitationAddress($0).email }
            mail.subject = organizer == nil ? event.title : "Invitation: " + event.title
            mail.perform(withItems: items)
        }
        func sharingService(_ sharingService: NSSharingService, didShareItems items: [Any]) { cleanup() }
        func sharingService(_ sharingService: NSSharingService, didFailToShareItems items: [Any], error: Error) {
            cleanup()
        }
        private func cleanup() {
            if let attachment { try? FileManager.default.removeItem(at: attachment.deletingLastPathComponent()) }
            attachment = nil
            service = nil
        }
    }
#endif

struct EventRecipientNotes: View {
    @Binding var recipients: [String]
    @Binding var invite: Bool
    var accountCalendar = true
    @AppStorage("invitationReplyAddress") private var replyAddress = ""
    #if !os(macOS)
    @State private var picking = false
    #endif

    private func add(_ email: String, name: String) {
        guard InvitationAddress.valid(email), !recipients.contains(where: { $0.caseInsensitiveCompare(email) == .orderedSame || $0.lowercased().hasSuffix("<" + email.lowercased() + ">") }) else { return }
        recipients.append(name.isEmpty ? email : name + " <" + email + ">")
    }

    var body: some View {
        Section("Invite People") {
            Toggle("Send invitations by email", isOn: $invite)
            if invite {
                TextField("Your email address for replies", text: $replyAddress)
                    #if os(iOS)
                    .keyboardType(.emailAddress)
                    .textInputAutocapitalization(.never)
                    #endif
                    .autocorrectionDisabled()
                if !replyAddress.isEmpty && !InvitationAddress.valid(replyAddress.trimmed) {
                    Text("Enter a complete email address, such as name@example.com.")
                }
                Text("After saving, Mail opens a draft with a standard invitation. Recipients can accept or decline, and replies come to your email. Invitees can see each other. Review the draft and choose Send. The meeting link and times are shared.")
            } else if accountCalendar {
                Text("Names and addresses are saved in the event notes, visible to people with calendar access. No invitation is sent.")
            } else {
                Text("Turn on Send invitations by email to invite these people. On This Device events don't store participants.")
            }
            #if os(macOS)
            MacEmailPicker { email, name in add(email, name: name) }
            #else
            Button("Choose Email from Contacts") { picking = true }
                .sheet(isPresented: $picking) {
                    EmailPicker { email in
                        if let email { add(email, name: "") }
                        picking = false
                    }
                }
            #endif
            ManualRecipient(addresses: $recipients)
            ForEach(recipients, id: \.self) { address in
                Button("Remove \(address)") { recipients.removeAll { $0 == address } }
            }
        }
    }
}

/// Event details as plain text, shared or saved without inviting anyone.
struct InvitationDetailsText: View {
    let event: Schedule
    let addresses: [String]
    private var text: String {
        var lines = [event.title, "\(event.start.formatted(date: .complete, time: .shortened)) to \(event.end.formatted(date: .complete, time: .shortened))"]
        if !event.link.isEmpty { lines.append("Join: " + event.link) }
        if !addresses.isEmpty { lines.append("People: " + addresses.joined(separator: ", ")) }
        return lines.joined(separator: "\n")
    }
    var body: some View {
        ShareLink("Save or Share Details as Text…", item: text, subject: Text(event.title))
        Text("Saves the title, times, link and listed addresses as text. No invitation is sent. Links may contain passcodes.")
    }
}
