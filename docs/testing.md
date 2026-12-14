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

## Mac parity regression

Use a disposable profile and synthetic data. Build the isolated Mac edition with `bash apple/build-portable.sh /private/tmp/pm-portable`. It uses a separate bundle identifier and local ad hoc signing. Confirm the signature with `codesign --verify --strict`. Distribution signing, notarization and upgrades require independent checks.

- Save a meeting, favorite, private note and local event. Quit and switch folders. Verify separation and reopen the first folder. Verify a second Mac can open a copy after quitting.
- Confirm cancellation leaves the login, menu bar and optional prompt settings unchanged. Test minimize and reopen in multiple windows and disable the menu bar while a window is hidden.
- Exercise all four reminder delivery combinations and opt in to a test account. Check duplicate lead times, wake, permission revocation, offline events and a newly edited event. Verify system alarms remain unchanged.
- Back up a synthetic address book including a photo and custom labels. Compare the extracted vCard with the source and document omitted fields. Export account occurrences, inspect dates and participants and confirm no account writes. Damage one component and confirm rejection.
- Replace one local component, then restore the previous copy. Check a failed save leaves the original intact. Verify library replacement is unavailable in the CloudKit build.
- Verify screen reader labels, order, focus return and error announcements in each workflow. For invitation tests, review the handoff using controlled addresses and cancel before sending unless delivery is explicitly authorized.
