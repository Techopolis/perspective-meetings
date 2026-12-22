// swift-tools-version: 6.2
import PackageDescription

let package = Package(name: "ScheduleChecks", platforms: [.macOS(.v14)], targets: [
    .target(name: "FolderSync", path: "FolderSync"),
    .testTarget(name: "FolderSyncTests", dependencies: ["FolderSync"], path: "FolderSyncTests",
                resources: [.copy("Fixtures")]),
    .target(name: "ScheduleCore", path: "Perspective Meetings", exclude: [
        "Assets.xcassets", "Preview Content", "PrivacyInfo.xcprivacy", "Mobile.entitlements",
        "Perspective MeetingsRelease.entitlements", "Perspective_Meetings.entitlements",
        "AppleBackup.swift", "WindowsBackup.swift", "ContactExport.swift", "ReminderList.swift", "LibraryActions.swift", "ContentView.swift", "DetailView.swift", "Folder.swift", "Item.swift", "MeetingArchive.swift",
        "MeetingIntents.swift", "MeetingScreen.swift", "Perspective_MeetingsApp.swift", "TransferMenu.swift", "CalendarStore.swift",
        "CalendarView.swift", "InvitationView.swift", "PersonalDetails.swift", "Preferences.swift", "Reminders.swift"
    ], sources: ["Schedule.swift", "CalendarFile.swift", "MeetingCommand.swift"]),
    .testTarget(name: "ScheduleTests", dependencies: ["ScheduleCore"], path: "ScheduleTests")
])
