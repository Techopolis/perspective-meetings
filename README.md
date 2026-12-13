# Perspective Meetings

Save a meeting once, then find it by name when it’s time to join. Perspective Meetings keeps links in folders and opens them in the appropriate app or browser. You can keep two meetings called “Standup” and distinguish them by folder.

## Apple app

| Platform | Status | Start here |
| --- | --- | --- |
| iPhone and iPad, macOS, visionOS | SwiftUI app and migration tests | [Build the Apple app](apple/README.md) |

Jeff Bishop leads [Perspective Meetings for Windows](https://github.com/Community-Access/perspective-meetings-windows) in Community Access. Please file Windows issues there.

The Apple app supports keyboard shortcuts, VoiceOver actions, Siri and Spotlight. Signed builds use SwiftData with private iCloud sync. The local simulator build runs without an iCloud account.

## Get started

- [Using Perspective Meetings](docs/user-guide.md) covers saving, joining and restoring meetings.
- [Shared behavior](docs/behavior.md) describes the data and actions each platform needs.
- [Testing](docs/testing.md) includes keyboard, screen reader and upgrade checks.
- [Contributing](CONTRIBUTING.md) explains how to submit a change or report an issue.

Never paste a real meeting invitation or passcode into a public issue. Use a sample such as `https://example.org/standup`.

## Contributors

Michael Doise created the original Apple app. Thank you to everyone who contributes code, documentation and accessibility feedback.

[![Contributors to Perspective Meetings](https://contrib.rocks/image?repo=Techopolis/perspective-meetings)](https://github.com/Techopolis/perspective-meetings/graphs/contributors)

[View the contributor list on GitHub](https://github.com/Techopolis/perspective-meetings/graphs/contributors) · Image by [contrib.rocks](https://contrib.rocks).

## License

[MIT](LICENSE)
