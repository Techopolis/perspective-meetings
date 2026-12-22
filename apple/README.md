# Apple development

One SwiftUI target supports iOS and iPadOS 17.4+, macOS 14+ and visionOS 1.3+. Use Xcode 27 or later with the relevant SDKs. No external packages are required.

## Run locally

From the repository root on a Mac, start one iPhone simulator in Xcode and run the following commands.

```sh
bash apple/build-local.sh
xcrun simctl install booted "apple/build/Build/Products/Debug-iphonesimulator/Perspective Meetings.app"
xcrun simctl launch booted online.techopolis.Perspective-Meetings.Local
```

If several simulators are running, replace `booted` with a device ID from `xcrun simctl list devices booted`. The script uses a separate bundle ID and the `LOCAL_MEETINGS` compilation condition. Data stays in the simulator between launches. Removing the local app removes its data.

## Build for Mac

```sh
cd apple
xcodebuild -scheme 'Perspective Meetings' -destination 'generic/platform=macOS' \
  -configuration Debug -derivedDataPath build CODE_SIGNING_ALLOWED=NO \
  PRODUCT_BUNDLE_IDENTIFIER=online.techopolis.Perspective-Meetings.Local \
  SWIFT_ACTIVE_COMPILATION_CONDITIONS='$(inherited) LOCAL_MEETINGS' build
```

For device testing, open `apple/Perspective Meetings.xcodeproj`. Use your own team and identifiers. For sync testing, configure your own CloudKit container, push capability and mobile app group in Signing & Capabilities, entitlements and MeetingIntents.swift. Unsigned builds need local storage to run. Keep signing changes out of pull requests.

## Source map

- ContentView.swift manages navigation, folders, recovery and Trash.
- DetailView.swift contains the meeting details and shared editor.
- Item.swift and Folder.swift define the persisted records and link validation.
- MeetingIntents.swift opens the store and handles Siri, Spotlight and older stores.
- Tests contains the original and 1.2 schemas and a standalone test runner. Run `bash apple/Tests/run.sh` from the repository root.

The iOS app embeds MeetingsWidget. It reads a title and start and end times from the shared app group. Meeting links stay in the app.
