# Testing Perspective Meetings

## Automated Apple checks

Run `bash apple/Tests/run.sh` on a Mac with Xcode selected. The runner builds temporary stores from two previous schemas, upgrades them and exercises recovery, folder identity, Trash, URL handling, duplicate-name choices, cancellation and search routing. It substitutes a test URL opener and removes its scratch directory on exit.

## Manual checks

Use sample links such as `https://example.org/one` and `https://example.org/two`.

- Save two meetings called Standup in Home and Work. Restart. Verify both paths in All Meetings and open each detail without launching the browser.
- With VoiceOver, check the mobile editor order of Cancel, New Meeting, Save, then the form. Confirm the title is announced once and Save is disabled until a name is entered. Cancel and check that nothing was added.
- Use keyboard navigation to create, edit, join and delete. Check focus after closing each dialog. On Windows repeat with Narrator or NVDA when the client is available.
- Delete one meeting and check that search excludes it. Restore it and confirm that it appears once at the top level.
- On a signed Apple test build, check Siri disambiguation, Spotlight details and two-device sync. Use test accounts and synthetic records. Verify upgrade from 1.2 separately from the local simulator build.
- With both local stores present, recover one older meeting twice. Verify it appears once and stays excluded from recovery after moving it to Trash.
