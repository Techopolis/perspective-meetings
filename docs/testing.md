# Testing Perspective Meetings

## Automated Apple checks

Run `bash apple/Tests/run.sh` on a Mac with Xcode selected. The runner builds temporary stores from two previous schemas, upgrades them and exercises recovery, folder identity, Trash, URL handling, duplicate-name choices, cancellation and search routing. It substitutes a test URL opener and removes its scratch directory on exit.

## Manual checks

Use sample links such as `https://example.org/one` and `https://example.org/two`.

- Save two meetings called Standup in Home and Work. Restart. Verify both paths in All Meetings and open each detail without launching the browser.
- With VoiceOver, check the mobile editor order of Cancel, New Meeting, Save, then the form. Confirm the title is announced once and Save is disabled until a name is entered. Cancel and check that nothing was added.
- Use keyboard navigation to create, edit, join and delete. Check focus after closing each dialog.
- Delete one meeting and check that search excludes it. Restore it and confirm that it appears once at the top level.
- On a signed Apple test build, check Siri disambiguation, Spotlight details and two-device sync. Use test accounts and synthetic records. Verify upgrade from 1.2 separately from the local simulator build.
- With both local stores present, recover one older meeting twice. Verify it appears once and stays excluded from recovery after moving it to Trash.

## Calendar and transfer regression checks

Run `swift test --package-path apple` for DST, recurrence, overnight boundaries, reminder planning, ICS and additive recovery. To exercise both transfer implementations, run `WINDOWS_REFERENCE=/path/to/trusted/windows-v2.0.0 bash apple/Tests/run.sh`. This optional check imports the Windows Python library and transfer modules. It uses an in-memory SQLite database and the synthetic fixture from docs.

Use a fresh simulator with no personal accounts for interactive checks.

- Decline calendar access. Save a linked local event with an alert. Reopen it, edit its duration, then try to save another with the same start and link. Expect one event and one alert.
- Allow access. Check local data remains visible. Add, edit and remove a test event on a disposable calendar. Verify read-only calendars are absent from the destination picker.
- With VoiceOver and large text, navigate week and month by heading. Check time zone announcements, start versus end, return focus and keyboard commands. Repeat in iPad split view.
- Test Join, Snooze and Dismiss with a synthetic link on a dedicated test device. Check notification denial and revoked calendar access. Verify there is no duplicate app alert for an account event.
- Review a draft using test contacts, then cancel. Never send invitations in these checks.
- Cancel a JSON preview, then confirm and repeat. Verify Trash stays unchanged. Repeat local calendar recovery and verify no new reminders or duplicate events.

### Mac Join menus

Run **bash apple/Tests/menu.sh** with a graphical Mac session. A temporary SwiftUI window activates briefly. It uses an in-memory library and a recording URL opener to check the saved-meeting submenu, duplicate titles, folder search, Trash, selection, Command-J and the shared row buttons. Check context-click and VoiceOver rotor interaction by hand.

### Windows backup and Contacts checks

With WINDOWS_REFERENCE pointing to the tagged Community Access 2.0.0 source, run **bash apple/Tests/run.sh**. It generates a temporary combined ZIP and both standalone databases using the Windows code. The Swift harness compares the components and checks reimport, Trash, overnight recurrence, alert leads, a damaged archive and truncation. It also serializes a synthetic contact in memory and verifies that unselected fields are absent. No address book is opened.

On a disposable device profile, check native contact selection, removal, field toggles and export cancellation. Check the recovery time zone and component counts before confirming. Test field ordering with VoiceOver and keyboard event navigation across date headings.
