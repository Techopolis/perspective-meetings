# What's new in the Windows prototype

Perspective Meetings is taking shape as a local-first Windows companion.

## A meeting library at your fingertips

Save meeting links, browse and manage nested folders, and search by meeting or
folder name. Rename or move folders without detaching their contents. See
details without joining; Join is always a separate action. Deleted meetings go
to Trash and can be restored.
The meeting editor detects common providers from links without contacting a
server. When you return to an in-progress new meeting with a supported link on
the clipboard, you can choose whether to paste it.

## Keyboard-friendly navigation

Explore the native menus or press Ctrl+Shift+P to search commands. F6 displays
status and F1 opens help for the focused control in app windows. Help > What's
New also presents an offline summary. The
[keyboard reference](USER-GUIDE.md#keyboard-reference) lists the shortcuts.
App-specific F1 help is not guaranteed inside system-owned file dialogs and
message boxes.

## Local calendar and manual transfer

Open the local calendar with Ctrl+Shift+C to browse day, week, month or agenda
views, schedule a saved meeting, paste links, create overnight or finite
daily/weekly events, and set reminders. The app must be running and the device
awake. The calendar works without Outlook or sign-in. Use Ctrl+G to focus the
date, choose day/week/month/year jumps, and open event details without changing
the event. Google and Outlook integrations are hidden in this build; no
background refresh occurs and previously saved connection data is retained.
Use File > Import Meetings or Export Meetings to exchange
the agreed version 1 JSON format. Files can contain passwords, so keep them
private. Actual iPhone testing is still needed.

Import now shows a preview. Meeting and calendar backups can be restored
separately. File > Preferences enables optional tray, sign-in startup and
generic reminder notifications; Tools > Test Notification requests a Windows
notification after confirmation. The Windows
window and tray use the official Perspective Meetings artwork.

## Experimental iCloud calendar and contacts

Configure an iCloud account in File > Preferences. Saving the app-specific
password is optional and uses Windows protection. The View menu can show local,
iCloud or combined calendars. Choose visible columns and their order, sort
events, browse recurring series and occurrences, or press Ctrl+F in the calendar
to search. The Contacts menu opens contacts independently; search by name or
email when choosing contacts for a new event.

The ordinary combined agenda omits recurring iCloud events. Recurrence views
are read-only, and unsupported patterns and search limits are reported. Live
iCloud event changes, invitation delivery, full keyboard operation and screen
reader behavior still need testing. See the [user guide](USER-GUIDE.md) for
details and limitations.

## Try it from source

After installing Python and wxPython, run `run.bat` or start the module as
described in the [user guide](USER-GUIDE.md#run-the-application). This is
an early prototype, not a finished release. See [release notes](RELEASE-NOTES.md)
for missing features and validation still required.

## Planned, not yet available

Richer settings, configurable reminder sounds, quiet mode and quiet hours, and
verified Windows Do Not Disturb handling are specified but not implemented.
See the [planned settings overview](USER-GUIDE.md#planned-settings-and-quiet-controls).
