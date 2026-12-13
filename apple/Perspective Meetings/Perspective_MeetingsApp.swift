import SwiftUI
import SwiftData

@main
struct Perspective_MeetingsApp: App {
#if os(macOS)
    @Environment(\.openWindow) private var openWindow
#endif
    var body: some Scene {
        WindowGroup(id: "meetings") {
            ContentView()
        }
        .modelContainer(MeetingStore.container)
#if os(macOS)
        .defaultSize(width: 880, height: 560)
        .commands {
            SidebarCommands()
            CommandGroup(replacing: .newItem) {
                Button("New Window") { openWindow(id: "meetings") }
                    .keyboardShortcut("n", modifiers: [.command, .option])
            }
        }
#endif
    }
}
