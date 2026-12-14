import SwiftUI
import SwiftData

// This isolated app exercises AppKit's rendered menu items with the test-only URL opener.
@main struct MenuChecks: App {
    @State private var commands = LibraryCommands(actions: [], saved: [])

    var body: some Scene {
        WindowGroup {
            Text("Testing synthetic meeting menus")
                .frame(width: 420, height: 160)
                .focusedSceneValue(\.libraryCommands, commands)
                .task {
                    NSApp.setActivationPolicy(.regular)
                    NSApp.activate()
                    do { try await check() }
                    catch { print(error); exit(1) }
                }
        }.commands {
            SidebarCommands()
            MeetingsMenu()
            CommandMenu("Row Actions") { LibraryButtons(actions: commands.actions) }
        }
    }

    func require(_ condition: Bool, _ message: String) {
        if !condition { print("FAILED", message); exit(1) }
    }

    func menu(_ title: String, in parent: NSMenu? = NSApp.mainMenu) -> NSMenu {
        parent?.update()
        guard let result = parent?.item(withTitle: title)?.submenu else {
            print("Missing", title, parent?.items.map(\.title) ?? [])
            exit(1)
        }
        result.delegate?.menuNeedsUpdate?(result)
        result.update()
        return result
    }

    // SwiftUI installs focused commands asynchronously after the window becomes key.
    func waitForCommand(_ command: MeetingCommand, enabled: Bool) async throws {
        try await Task.sleep(for: .milliseconds(350))
        NSApp.windows.first(where: { $0.canBecomeKey })?.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        for attempt in 0..<80 {
            if attempt % 15 == 0 && NSApp.keyWindow == nil {
                NSApp.windows.first(where: { $0.canBecomeKey })?.makeKeyAndOrderFront(nil)
                NSApp.activate()
            }
            try await Task.sleep(for: .milliseconds(100))
            guard NSApp.isActive, NSApp.keyWindow != nil else { continue }
            let menu = menu("Meeting")
            if menu.item(withTitle: "Join Saved Meeting")?.isEnabled == true,
               menu.item(withTitle: command.rawValue)?.isEnabled == enabled,
               let sub = menu.item(withTitle: "Join Saved Meeting")?.submenu {
                sub.delegate?.menuNeedsUpdate?(sub)
                sub.update()
                if !sub.items.isEmpty { return }
            }
        }
        require(false, "Timed out waiting for focused commands. Active window: " + String(NSApp.keyWindow != nil))
    }

    func check() async throws {
        let container = try ModelContainer(for: Item.self, Folder.self, configurations:
            ModelConfiguration(isStoredInMemoryOnly: true, cloudKitDatabase: .none))
        let context = container.mainContext
        let folder = Folder(name: "Work")
        context.insert(folder)
        let home = Item(name: "Review", link: "https://example.invalid/home")
        let work = Item(name: "Review", link: "https://example.invalid/work?pwd=secret")
        work.folderID = folder.folderID
        let trash = Item(name: "Removed", link: "https://example.invalid/trash")
        let invalid = Item(name: "Invalid", link: "file:///invalid")
        let items = [home, work, trash, invalid]
        for item in items { context.insert(item) }
        try context.save()
        let bin = Folder(name: "Trash")
        bin.isSystemFolder = true
        context.insert(bin)
        trash.folder = bin
        trash.isDeleted = true
        try context.save()
        var failures = 0
        func choices(_ query: String = "") -> [SavedMeetingChoice] {
            SavedMeetingChoice.list(items, tree: FolderTree([folder]), query: query,
                favorite: { $0 === work }, failure: { _ in failures += 1 })
        }
        let saved = choices().filter { $0.join != nil }
        require(saved.map(\.label) == ["Review — Work", "Review — Meetings"], "order, privacy or filtering")
        require(choices("wórk").map(\.item) == [work], "folder search")
        commands = LibraryCommands(actions: [], saved: saved)
        try await waitForCommand(.join, enabled: false)
        let meeting = menu("Meeting")
        require(meeting.item(withTitle: "Join Meeting")?.isEnabled == false, "no selection")
        require(meeting.item(withTitle: MeetingCommand.exportEvent.rawValue)?.isEnabled == false, "selection required for ICS")
        require(MeetingCommand.join.unavailableReason.contains("valid link"), "Join guidance")
        let submenu = menu("Join Saved Meeting", in: meeting)
        require(submenu.items.map(\.title) == saved.map(\.label), "submenu contents")
        require(TestSystem.opened.isEmpty, "opened without activation")
        submenu.performActionForItem(at: 0)
        try await Task.sleep(for: .milliseconds(200))
        require(TestSystem.opened == [work.url!], "submenu target")
        var calendarRoutes = [MeetingCommand]()
        let routes: [MeetingCommand] = [.exportEvent, .findEvents, .recurringEvents, .exportContacts, .reviewContact, .logs, .updates, .support]
        commands = LibraryCommands(actions: [saved[1].join!] + routes.map { command in
            LibraryAction(command) { calendarRoutes.append(command) }
        }, saved: saved)
        try await waitForCommand(.join, enabled: true)
        let updated = menu("Meeting")
        let join = updated.item(withTitle: "Join Meeting")
        require(join?.isEnabled == true && join?.keyEquivalent == "j" &&
            join?.keyEquivalentModifierMask == .command, "selected Join shortcut")
        let shortcut = NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: .command,
            timestamp: 0, windowNumber: NSApp.keyWindow!.windowNumber, context: nil,
            characters: "j", charactersIgnoringModifiers: "j", isARepeat: false, keyCode: 38)!
        require(NSApp.mainMenu?.performKeyEquivalent(with: shortcut) == true, "Command-J dispatch")
        try await Task.sleep(for: .milliseconds(200))
        require(TestSystem.opened == [work.url!, home.url!], "selected meeting target")
        for command in routes {
            let parent = menu(command.binding.group.rawValue)
            let index = parent.indexOfItem(withTitle: command.rawValue)
            require(index >= 0 && parent.items[index].isEnabled, command.rawValue)
            parent.performActionForItem(at: index)
        }
        try await Task.sleep(for: .milliseconds(200))
        require(calendarRoutes == routes, "calendar menu routing")
        let row = menu("Row Actions")
        row.performActionForItem(at: row.indexOfItem(withTitle: "Join Meeting"))
        try await Task.sleep(for: .milliseconds(200))
        require(TestSystem.opened == [work.url!, home.url!, home.url!], "row action target")
        home.isDeleted = true
        home.folder = bin
        try context.save()
        saved[1].join!.run()
        try await Task.sleep(for: .milliseconds(200))
        require(TestSystem.opened.count == 3 && failures == 1, "stale action")
        print("Calendar routes, saved submenu, selected Join, Command-J binding, row buttons and stale action passed")
        exit(0)
    }
}
