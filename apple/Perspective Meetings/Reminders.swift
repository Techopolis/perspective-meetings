import SwiftUI
import UserNotifications

@MainActor @Observable
final class Reminders: NSObject, UNUserNotificationCenterDelegate {
    static let shared = Reminders()
    private let center = UNUserNotificationCenter.current()
    #if !MEETING_TESTS
    private var accounts = [Schedule]()
    private(set) var lastRefresh: Date?
    private(set) var deliveryStatus = "Checking notification settings…"
    private var shown = Set<String>()
    private var timer: Timer?
    /// Set when new reminders become due and the person asked for the reminder window.
    var presentDue = false
    #if os(macOS)
    private var panel: NSPanel?
    #endif
    func source(_ event: Schedule) -> String {
        accounts.contains(where: { $0.id == event.id }) ? "Account calendar" : "On This Device"
    }
    #endif
    private var work: Task<Void, Never>?
    private(set) var decisions =
        (UserDefaults.standard.data(forKey: "reminderDecisions").flatMap {
            try? JSONDecoder().decode([String: ReminderPlan.Decision].self, from: $0)
        }) ?? [:]
    private var notificationsEnabled: Bool { UserDefaults.standard.object(forKey: "localAlerts") as? Bool ?? true }
    private var minutes: Int {
        let value = UserDefaults.standard.integer(forKey: "snoozeMinutes")
        return (1...1440).contains(value) ? value : 5
    }

    func install() {
        center.delegate = self
        let join = UNNotificationAction(
            identifier: "join", title: "Join", options: [.foreground, .authenticationRequired])
        let snooze = UNNotificationAction(identifier: "later", title: "Snooze \(minutes) minutes")
        let dismiss = UNNotificationAction(identifier: "dismiss", title: "Dismiss")
        center.setNotificationCategories([
            UNNotificationCategory(
                identifier: "meeting", actions: [join, snooze, dismiss], intentIdentifiers: []),
            UNNotificationCategory(identifier: "event", actions: [snooze, dismiss], intentIdentifiers: []),
        ])
    }

    func testDelivery() async throws {
        guard try await center.requestAuthorization(options: [.alert, .sound]) else {
            throw MeetingError.unavailable
        }
        let content = UNMutableNotificationContent()
        content.title = "Perspective Meetings"
        content.body = "Test reminder. Notifications are working."
        content.sound = .default
        try await center.add(UNNotificationRequest(identifier: "testReminder", content: content, trigger: nil))
    }

    func authorize() {
        guard notificationsEnabled else {
            update()
            return
        }
        Task {
            if (try? await center.requestAuthorization(options: [.alert, .sound])) != true {
                CalendarStore.shared.notice =
                    "Allow notifications in Settings for on-device reminders. You can still review due reminders in the app."
            }
            update()
        }
    }

    func plan(at now: Date = Date()) -> ReminderPlan {
        var events = CalendarStore.shared.local
        var defaults = [Int]()
        #if !MEETING_TESTS
        let prefs = UserDefaults.standard
        if prefs.bool(forKey: "allReminderEvents") {
            let lead = prefs.object(forKey: "lead") as? Int ?? -1
            let extra = (prefs.string(forKey: "extraLeads") ?? "").split(separator: ",").compactMap { Int($0) }
            events += accounts
            defaults = [lead >= 0 ? lead : 15] + extra
        }
        #endif
        return ReminderPlan(events: events, decisions: decisions, now: now, defaults: defaults)
    }

    /// The soonest event with a reminder and a valid link that has not ended.
    func nextJoinable(at now: Date = Date()) -> Schedule? {
        plan(at: now).live.values
            .filter { $0.end > now && Item.validatedURL($0.link) != nil }
            .min { $0.start < $1.start }
    }

    /// Runs one full refresh and waits for it, for background refresh.
    func refreshNow() async {
        update()
        await work?.value
    }

    private func save(_ values: [String: ReminderPlan.Decision]) {
        guard values != decisions, let data = try? JSONEncoder().encode(values) else { return }
        decisions = values
        UserDefaults.standard.set(data, forKey: "reminderDecisions")
    }

    @discardableResult func resolve(_ event: Schedule, snooze: Int? = nil) -> Bool {
        let now = Date()
        guard plan(at: now).live[event.reminderID] == event else { return false }
        let wake = snooze.map { now.addingTimeInterval(Double($0) * 60) }
        if let wake, wake >= event.end || wake <= now { return false }
        var values = decisions
        values[event.reminderID] = .init(snoozeUntil: wake, expires: event.end)
        save(values)
        update()
        return true
    }

    func update() {
        let prior = work
        prior?.cancel()
        work = Task {
            await prior?.value
            guard !Task.isCancelled else { return }
            await reconcile()
        }
    }

    private func reconcile() async {
        let pending = await center.pendingNotificationRequests()
        let delivered = await center.deliveredNotifications()
        let settings = await center.notificationSettings()
        guard !Task.isCancelled else { return }
        #if !MEETING_TESTS
        refreshAccounts()
        #endif
        let snapshot = plan()
        #if !MEETING_TESTS
        scheduleWindow(snapshot)
        #endif
        #if os(iOS) && !MEETING_TESTS
        QuickActions.update(next: nextJoinable())
        #endif
        save(snapshot.decisions)
        let allowed = notificationsEnabled && [.authorized, .provisional].contains(settings.authorizationStatus)
        let wanted = snapshot.upcoming.prefix(allowed ? 60 : 0)
        let identifiers = Set(wanted.map(\.id))
        center.removePendingNotificationRequests(
            withIdentifiers: pending.map(\.identifier).filter {
                $0.hasPrefix("pm.") && !identifiers.contains($0)
            })
        let dueIDs = Set(snapshot.due.map(\.reminderID))
        center.removeDeliveredNotifications(
            withIdentifiers: delivered.compactMap {
                let id = $0.request.identifier
                guard id.hasPrefix("pm.") else { return nil }
                let key = $0.request.content.userInfo["occurrence"] as? String ?? id
                return allowed && dueIDs.contains(key) ? nil : id
            })
        if allowed && snapshot.upcoming.count > wanted.count {
            CalendarStore.shared.notice =
                "The next 60 notifications are scheduled. Reopen the app to schedule later reminders."
        }
        var queued = 0
        for alert in wanted {
            guard !Task.isCancelled else { return }
            let content = UNMutableNotificationContent()
            content.title = "Calendar reminder"
            content.body = "Event time: \(alert.event.start.formatted(date: .abbreviated, time: .shortened))."
            content.sound = .default
            content.categoryIdentifier = alert.event.link.isEmpty ? "event" : "meeting"
            content.userInfo = ["occurrence": alert.event.reminderID]
            content.threadIdentifier = alert.event.reminderID
            var calendar = Calendar(identifier: .gregorian)
            calendar.timeZone = .gmt
            let parts = calendar.dateComponents(
                [.timeZone, .year, .month, .day, .hour, .minute, .second], from: alert.time)
            let trigger = UNCalendarNotificationTrigger(dateMatching: parts, repeats: false)
            do {
                try await center.add(
                    UNNotificationRequest(identifier: alert.id, content: content, trigger: trigger))
                queued += 1
            } catch { CalendarStore.shared.notice = "Couldn’t schedule a reminder. Check notification settings." }
        }
        #if !MEETING_TESTS
        guard !Task.isCancelled else { return }
        lastRefresh = Date()
        if !notificationsEnabled { deliveryStatus = "Notifications turned off in the app." }
        else if !allowed { deliveryStatus = "Notifications need permission in Settings." }
        else if queued != wanted.count { deliveryStatus = "Scheduled \(queued) of \(wanted.count) notifications. Try refreshing again." }
        else if snapshot.upcoming.count > queued { deliveryStatus = "Next \(queued) notifications scheduled. Refresh later to queue more." }
        else { deliveryStatus = "\(queued) upcoming notifications scheduled." }
        #endif
    }

    nonisolated func userNotificationCenter(
        _ center: UNUserNotificationCenter, willPresent notification: UNNotification
    ) async -> UNNotificationPresentationOptions {
        [.banner, .sound]
    }

    nonisolated func userNotificationCenter(
        _ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse
    ) async {
        let request = response.notification.request
        let id = request.content.userInfo["occurrence"] as? String ?? request.identifier
        await handle(id, action: response.actionIdentifier)
    }

    private func handle(_ id: String, action: String) async {
        #if !MEETING_TESTS
        refreshAccounts()
        #endif
        guard let event = plan().due.first(where: { $0.reminderID == id }) else { return }
        switch action {
        case "join":
            guard let url = Item.validatedURL(event.link) else { return }
            #if os(macOS)
                let opened = NSWorkspace.shared.open(url)
            #else
                let opened = await UIApplication.shared.open(url)
            #endif
            if opened { resolve(event) } else { CalendarStore.shared.notice = "Couldn’t open this meeting link." }
        case "later":
            if !resolve(event, snooze: minutes) {
                CalendarStore.shared.notice = "Snooze must end before the event ends."
            }
        case "dismiss": resolve(event)
        case UNNotificationDefaultActionIdentifier:
            #if os(iOS) && !MEETING_TESTS
            MeetingNavigation.shared.requestedScreen = .due
            #endif
        default: break
        }
    }
}

#if !MEETING_TESTS
import EventKit
import CryptoKit

extension Reminders {
    private func refreshAccounts() {
        let prefs = UserDefaults.standard
        accounts = []
        guard prefs.bool(forKey: "allReminderEvents"), prefs.bool(forKey: "accountReminders") else { return }
        let store = CalendarStore.shared
        store.refresh()
        guard store.status == .fullAccess else {
            store.notice = "Account reminders need full Calendar access."
            return
        }
        let now = Date()
        let predicate = store.kit.predicateForEvents(withStart: now, end: now.addingTimeInterval(14 * 86400), calendars: nil)
        accounts = store.kit.events(matching: predicate).compactMap { event in
            guard !event.isAllDay, event.status != .canceled,
                  let start = event.startDate, let end = event.endDate, end > now,
                  let calendar = event.calendar else { return nil }
            let key = calendar.calendarIdentifier + "|" + event.calendarItemIdentifier
            let digest = SHA256.hash(data: Data(key.utf8))
            let id = digest.withUnsafeBytes { UUID(uuid: $0.loadUnaligned(as: uuid_t.self)) }
            return Schedule(id: id, title: event.title ?? "Untitled", link: Item.validatedURL(event.url?.absoluteString)?.absoluteString ?? "",
                            start: start, end: end, zone: (event.timeZone ?? .current).identifier)
        }
    }

    private func scheduleWindow(_ snapshot: ReminderPlan) {
        timer?.invalidate()
        let prefs = UserDefaults.standard
        var next = snapshot.upcoming.first?.time
        if prefs.bool(forKey: "accountReminders") && prefs.bool(forKey: "allReminderEvents") {
            next = min(next ?? .distantFuture, Date().addingTimeInterval(86400))
        }
        let due = Set(snapshot.due.map(\.reminderID))
        if prefs.bool(forKey: "automaticReminderWindow") {
            if !due.subtracting(shown).isEmpty {
                #if os(macOS)
                if panel == nil {
                    let window = NSPanel(contentViewController: NSHostingController(rootView:
                        ReminderList(page: .due, closeWindow: { [weak self] in self?.panel?.orderOut(nil) })))
                    window.isReleasedWhenClosed = false
                    window.hidesOnDeactivate = false
                    window.title = "Due Reminders"
                    window.styleMask.insert(.resizable)
                    window.center()
                    panel = window
                }
                panel?.orderFrontRegardless()
                #else
                presentDue = true
                #endif
            }
            shown = due
            #if os(macOS)
            if due.isEmpty { panel?.orderOut(nil) }
            #endif
            if let end = snapshot.due.map(\.end).min() { next = min(next ?? .distantFuture, end) }
        } else {
            shown = []
            #if os(macOS)
            panel?.orderOut(nil)
            #endif
        }
        if let next {
            timer = Timer.scheduledTimer(withTimeInterval: max(1, next.timeIntervalSinceNow + 0.25), repeats: false) { _ in
                Task { @MainActor in Reminders.shared.update() }
            }
        }
    }
}
#endif
