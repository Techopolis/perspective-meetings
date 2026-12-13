# Perspective Meetings for Windows user guide

This guide describes the unreleased Windows source prototype, version 0.1.0.
It is a local meeting-link library with a separate daily calendar. It does not
require Outlook or a Microsoft account. Some planned release features are not
yet available; see [current limitations](#current-limitations).

## Run the application

On Windows, install Python and wxPython. In PowerShell, open the `windows`
directory and install the project:

```powershell
cd C:\code\pm\perspective-meetings\windows
python -m pip install -e .
python -m perspective_meetings
```

The install command may download dependencies. Later, run the last command
from the same directory, or double-click `run.bat` in the `windows` folder.
The batch launcher uses `python` on PATH or falls back to the Windows `py -3`
launcher. It checks for wxPython and reports how to install missing
dependencies; it does not install them automatically. If only `py` is
available, use `py -3 -m pip install -e .` for setup. This is a
developer/source launch. Unsigned portable build instructions are in the
[packaging guide](packaging/README.md); the installer is not yet validated. The project
requires Python 3.10 or later and wxPython 4.2 or later; the exact Windows,
Python and architecture support matrix has not been established.

The meeting database is stored under `%LOCALAPPDATA%\Perspective Meetings`.
The daily calendar uses a separate database in the same directory. If the
library cannot be opened, the application reports an error instead of
replacing it.

## Find your way around

The main window contains:

1. **Location:** choose All Meetings, Top level, Trash, or a folder.
2. **Search meetings and folders:** filter the current location. Search uses
   names and folder paths, not links. Trash search uses meeting names.
3. **Subfolders:** browse direct child folders. Press Enter or choose Open
   Folder to enter one; choose Go Up One Level to return to its parent.
4. **Meetings:** choose a meeting. Its folder path is shown beside its name.
   Duplicate names are allowed.
5. **New Meeting**, **Details**, and **Join Meeting** buttons.
6. A menu bar and a status bar with the current location and result counts.

Use Tab and Shift+Tab to move between controls and the arrow keys to navigate
lists. Press Enter in the meetings list to view details. Opening details does
not join the meeting. To join, choose Meeting > Join Meeting or press Ctrl+J.
Windows opens the registered handler only after that explicit action.

The File, Edit, View, Meeting, Calendar, Contacts, Tools and Help menus offer the same
commands as the command palette. Press Ctrl+Shift+P, type words from a command
name, alias or shortcut, and use the arrow keys and Enter to run a result.
Menu commands that need a selected meeting or folder are disabled until one is
selected; the palette shows unavailable commands with the reason they cannot
run. Escape closes the palette. F6 displays the current status.

Press F1 on a control in the main window, meeting or folder editor, command
palette or local calendar for offline context help. F1 in the New Folder and
Move Meeting dialogs gives dialog-level guidance. Help opens in a resizable
window with selectable, read-only text, including window and control context
when available. Use arrow keys to read, Tab to reach Close, and Escape to
return to the previous control without saving or discarding your input.
Help > User Guide opens a
short in-app guide; Help > What's New summarizes the prototype. Help > Check
for Updates opens a manual signed-metadata checker; this prototype has no
production update feed or trust configuration, and the checker does not compare
installed versions or download or install updates. Help > Open Project Releases
Page asks to open the project's releases website instead. The detailed guide
is this file. Native Windows file dialogs and message boxes are owned by
the system, so app-specific F1 help is not guaranteed inside them.

## Save and organize meetings

1. Press Ctrl+N or choose File > New Meeting.
2. Enter a name, complete meeting link and destination folder.
3. Choose OK. The link's query string and fragment are preserved.

The editor and meeting details show the detected meeting type. Zoom,
Microsoft Teams, Google Meet, Webex, FaceTime, GoTo Meeting, Jitsi Meet and
legacy BlueJeans links are recognized for known provider domains. Unrecognized
or self-hosted links show Other. Detection is offline and does not check
whether a link is safe.

While creating a new meeting, if you switch away and return with a supported
link on the clipboard, the app offers to paste it. Choose Yes to paste; if the
field already contains text, the prompt warns that it will be replaced. The
same unchanged clipboard value is not repeatedly offered. Press F6 to read
the clipboard suggestion status, or type or paste manually at any time.
The clipboard may contain private links; the prompt does not display them.

Supported link schemes are HTTP, HTTPS, Zoom (`zoommtg`, `zoomus`), Microsoft
Teams (`msteams`), Webex (`webex`, `wbx`), FaceTime and FaceTime Audio. Some
schemes require a registered Windows handler. If Windows cannot open a link,
the app reports an error; installing a meeting application is separate.

Select a meeting and use Edit > Edit Meeting to change it, or Edit > Move
Meeting to choose a different folder. Copy Meeting Link warns that the link
may contain a password before copying it to the clipboard. Clipboard contents
may be visible to other software.

To create a folder, select its parent in Location and press Ctrl+Shift+N.
With All Meetings, Top level or Trash selected, the new folder is top-level.
Folder names must be nonblank and unique among siblings after normalization.
Select a subfolder and use its context menu, Edit > Edit Selected Subfolder,
or open it and use Edit > Edit Current Folder to rename it or choose a new
parent. A folder cannot be moved inside itself or one of its descendants.
Meetings and child folders stay with the moved folder. In the subfolder list,
the context menu also offers Open and Delete.
Deleting the selected folder promotes its direct meetings and child folders to
its parent; a conflicting sibling folder name prevents deletion.

To remove a meeting, choose Edit > Delete Meeting and confirm. It moves to
Trash and is excluded from normal search and export. Select Trash, select the
meeting and choose Edit > Restore Meeting to return it to the top level.
Permanent deletion and emptying Trash are not implemented.

## Import and export meetings

Use File > Import Meetings to choose a Perspective Meetings version 1 JSON
transfer file. The app validates the complete file and previews the numbers
of folders and meetings to add and meetings to skip. Confirm to import; it
then makes transactional changes and reports the results.
Existing meeting IDs are kept, including records in Trash. Distinct meetings
with the same name are retained. Folder IDs are matched first, then normalized
sibling names; existing local folder names and locations are kept.

Use File > Export Meetings to export all active meetings and all folders,
including empty folders. Confirm the privacy warning and choose a **new**
filename. Existing files are not overwritten. The JSON file is not encrypted
and may contain passcodes; use a trusted channel and handle it as sensitive.

The format is documented in the
[Perspective Meetings transfer specification](https://github.com/Techopolis/perspective-meetings/blob/main/docs/transfer.md).
The [synthetic test export](examples/iphone-test-export.json) can be used for
iPhone testing. Compatibility has not yet been verified on an iPhone. These
files provide manual transfer, not automatic synchronization. Calendar events
are not included.

To share one active meeting rather than the whole library, select it and
choose Export Selected Meeting. The file contains that meeting and its
ancestor folders, not other meetings. It has the same privacy warning and
does not overwrite an existing file.

To exchange a calendar event rather than a meeting-library archive, select
a meeting and choose Meeting > Export Calendar Event (.ics). Enter a title and
start and end dates and times in UTC, then review and confirm the preview.
The new iCalendar file includes the complete meeting link and may contain a
passcode. It is not encrypted and does not itself send invitations. Importing
the file in another calendar application is not guaranteed.

## Back up the meeting library

Choose File > Back Up Library, accept the privacy warning and choose a new
filename. The SQLite backup contains full meeting links and is not encrypted.
It is not the JSON transfer format, and the separate local calendar is not
included. To replace the current meeting library, choose File > Restore Backup,
select a compatible meeting-library backup and confirm the replacement. The
app checks the backup before restoring it. Current meetings and folders,
including Trash, are replaced; the separate calendar is unaffected. Back up
your current library first if you may need it.

## Tray, startup and notifications

File > Preferences can enable an optional notification-area icon and choose
whether closing or minimizing hides the window. These options are off by
default. Use the tray menu to reopen the window or exit; File > Exit and Ctrl+Q
always quit. If the icon cannot be created, the window will not hide.
Preferences can also opt the current Windows user into startup at sign-in and
generic reminder notifications. These notifications do not include event
details. The app must still be running and the device awake for reminders.

Preferences also offers a calendar date format. The default follows the
Windows regional short date; ISO (year-month-day), month/day/year and
day/month/year can be selected explicitly. Reopen calendar windows after
changing it. The date field labels show the expected format; ISO dates are also
accepted. If the Windows
format is unavailable or unsupported (for example a non-Gregorian calendar
or a two-digit year), the app says so and uses ISO instead. Times and time
zones are unchanged; saved dates and provider data remain in ISO format.

Tools > Test Notification asks before requesting a Windows notification. A
successful request does not guarantee delivery: Windows notification settings
and operating-system support determine whether it appears.

### Planned settings and quiet controls

The current prototype does **not** yet provide configurable notification
sounds, manual quiet mode, scheduled quiet hours, or verified app-level Do Not
Disturb detection. These are planned, not settings you can turn on today.
Windows notification settings may independently affect whether notifications
appear or make sound; the app's current behavior has not been validated against
every Windows quiet state.

The planned experience includes a categorized, keyboard-accessible Settings
window; sound selection and an explicit preview; manual and scheduled quiet
mode; and respect for Windows Do Not Disturb. Due reminders would remain
available in the app without a burst of delayed sounds after quiet time ends.
The app must still be running and the device awake unless a separately
implemented and validated background mechanism becomes available. See the
[settings and notification requirements](../../WINDOWS-RELEASE-PRD.md#91-planned-settings-and-notification-experience)
for the detailed proposed behavior and verification requirements.

## Use the local calendar

Press Ctrl+Shift+C or choose Calendar > Open Local Calendar. The calendar displays
local events in day, week, month or agenda view. Enter an agenda date in the
format shown beside the field and choose Show date, or use Previous, Next and Today.
Ctrl+G focuses the date field; enter a date and press Enter. Choose a jump
interval of day, week, month or year, then use Previous and Next or Alt+Left
and Alt+Right. The default interval follows the current view. At the end of a
month or on leap day, jumps use the last valid day of the destination month.
Select an event and press Enter or choose Event details to read its available
details without editing it or opening its link. The list and details may
contain private meeting links. Viewing details does not discard an unsaved draft.

Choose New event, enter a title, optional meeting link, date, and start and
end times in 24-hour `HH:MM` format, then choose Save event. Choose Ends the
next day for an overnight event. Select Join selected event to open its saved
link explicitly; saving and reminders never join a meeting.
From the library, Meeting > Create Local Calendar Event from Selected Meeting
opens an unsaved local event draft prefilled with that meeting's name and link;
enter the date and times and choose Save event. This does not schedule an
external meeting or send an invitation.
Select a local event and choose Edit selected to load its fields, or Delete
selected and confirm to remove it. Unsaved changes prompt before an action that would
discard them. The calendar is local and separate from the meeting library.
When creating an event, Repeat supports a finite daily or weekly series of
2 to 366 occurrences at intervals of 1 to 30 days or weeks. When editing or
deleting a recurring event, choose one occurrence or the whole remaining series.
Enable a reminder and enter its lead time in minutes before saving an event.
Calendar > Manage Local Reminders lists reminders and lets you add another reminder
for an event that already has one, edit, delete, snooze or dismiss it.
Reminders appear in the app only while it is running and the device is awake;
they are not guaranteed and overdue reminders expire at the end of the event.
The calendar uses system-local wall time. Daylight-saving transitions and
clock changes have not been independently validated.

Use the calendar's backup and restore buttons for its separate, unencrypted
database. Restoring replaces calendar events and reminders but not meetings.
Calendar backups can include complete links and passcodes. Time-zone conversion,
monthly or indefinite recurrence and local-calendar invitations are not supported.

## Google and Outlook calendars

Google and Outlook calendar integrations are hidden in this build. Their
menus and controls are hidden, and the calendar does not automatically
connect to or refresh either provider. Local events and reminders still work.
The experimental code is retained for future development.

Connection credentials, synchronization journals and cached data from older
builds are not removed or revoked by this change. Some Google sync data,
including meeting links, may be stored unencrypted. This build provides no
in-app disconnect control; use your Google or Microsoft account's connected-app
settings if you want to revoke access, and safeguard any local data.

## Experimental iCloud Calendar

Connecting and discovering calendars have been reported to work with a live
iCloud account, but event operations have not been fully verified. Back up
important calendar data before trying it. For a source installation, run
`python -m pip install -e ".[icloud]"` from the `windows` directory.
File > Preferences > Manage iCloud account explains how to create an
app-specific password and saves your account email. You can optionally save
the app-specific password with Windows user-bound protection. In the portable
edition the protected account is in the portable data folder, but its password
normally cannot be opened on another PC or Windows account. Calendar > Open
iCloud Calendar (Experimental) opens a separate session. Connect,
create a named calendar or select one. Choose Refresh events to load or reload
the selected calendar without interrupting navigation through the calendar
list. While iCloud is working, focus moves to the
read-only status field, and returns to the results when they are ready. If an
operation fails, read the status field and tab to continue. If you did not
choose to remember the password, enter it again for each session.

To start from a saved meeting, select it and choose Meeting > Create iCloud
Calendar Event from Selected Meeting. The unsaved draft includes its title and
link; nothing is sent until you confirm creation.

Choose Contacts > Open iCloud Contacts to browse an address book and
edit supported fields on existing contacts, including names, organization,
notes, email addresses, phone numbers and their labels. The app preserves
unchanged vCard fields, including photos, and checks the contact's server
version before saving. It does not create or delete contacts or edit photos.
Only vCard 3.0 contacts can be edited; other versions, some complex cards and
shared labels must be edited in Apple Contacts. Contacts are accessed directly
on iCloud and are not stored as an offline address book.
Use Contact columns to choose and reorder the name, email-address and email-count
columns. Contact actions provides sorting and commands; the context-menu key or
Shift+F10 also opens the menu. The choices are saved in the app data folder.

Choose Select contacts for a new event to pick email addresses; search by name
or email to filter the list. With Send
invitations unchecked, selected names and email addresses are saved as plain
text in the event description, not as calendar attendees; no invitations are
sent. To ask iCloud to send invitations, check the box and confirm separately
after reviewing the event and recipients. The meeting link and event details
may be shared with invitees. The app requires iCloud to advertise automatic
scheduling, and iCloud controls delivery. If an operation's outcome is
uncertain, check Apple Calendar before trying again. Contacts have appeared in
a live account; contact editing and invitation delivery still need live testing.

Events are read and changed directly on iCloud, not copied from the local
calendar. Create, load, edit or delete timed events with an IANA time zone;
daily and weekly series have a finite occurrence count. Edits and deletions
require confirmation. A changed server version blocks the operation and
requires review. Events with unsupported recurrence or attendees cannot be
edited or deleted here, including events created with invitations. Use Apple
Calendar for those events. Selecting contacts and the meeting-link field apply
to new events only; they do not update a loaded event. Offline editing is not
available. Do not enter your main Apple Account password into Perspective
Meetings.

### Combined calendar

The View menu opens the Local, iCloud, or Combined calendar; the calendar
source control also switches between them. Configure your iCloud account in
Preferences first. If you did not save its app-specific password, you can enter
it for the current calendar session.

Use the calendar's column controls to choose, reorder and sort displayed
columns. The event context menu provides actions and sorting. Alt+Shift+Left
and Alt+Shift+Right move to the previous or next event, starting at the selected
event or the displayed date.

Choose Recurring events to browse series or individual occurrences from Local,
iCloud, or both. The view is read-only. Choose the inclusive date range for
occurrences and Refresh recurring events to load them. Unsupported patterns,
exceptions and truncated results are reported rather than silently treated as
complete; use the original calendar to make changes.

Choose Find events or press Ctrl+F in the calendar to search titles, descriptions
and participants within an inclusive date range. Search the current source or
Local and iCloud together. Local events do not store descriptions or
participants, so those fields cannot match local events. Search reports skipped
events and limits. iCloud recurring search supports all-day, UTC and supported
IANA time-zone daily, weekly, monthly and yearly series; unsupported rules,
time zones or exceptions may be omitted. Recurring iCloud results are read-only.

The combined view currently omits recurring iCloud events and some unsupported
event types; check its source status and use Apple Calendar for those events.
It can change an eligible iCloud event's title or delete it after confirmation,
but cannot create or reschedule iCloud events there. Use the separate
experimental iCloud Calendar window for supported event creation and editing.

## Keyboard reference

| Shortcut | Action |
| --- | --- |
| Ctrl+N | New meeting |
| Ctrl+Shift+N | New folder |
| Ctrl+E | Edit selected meeting |
| Ctrl+J | Explicitly join selected meeting |
| Enter in meetings | View details |
| Ctrl+Shift+C | Open calendar |
| Ctrl+F | Find events while the calendar is open |
| Ctrl+Shift+P | Open command palette |
| F5 | Refresh the meeting list |
| F6 | Display status |
| F1 | Context help for the focused control |
| Ctrl+Alt+U | Ask to open the project's releases page in a browser |
| Ctrl+Q | Exit |

The releases-page command does not download, verify or install an update.

## Privacy and troubleshooting

- Local diagnostic logs record operation names, outcomes, timings, counts and
  selected HTTP status codes. They do not intentionally include meeting
  links, event text, account names, tokens or passwords. Logs stay on this
  device; they are rotated and older files are eventually removed. Review a
  log before sharing it, including its timestamps. Help > Open Log Folder
  opens their location.
- Meeting links and transfer files can contain passwords. Do not include
  private links in issue reports. JSON exports and SQLite backups are not
  encrypted.
- If Join is unavailable, select an active meeting and check that its link is
  valid. If no application is registered for the link's scheme, Windows may
  not be able to open it.
- If import fails, check the file's version, size, UUIDs, folder references,
  names and links against the transfer specification. The 10,000,000-byte
  limit applies to the whole file.
- For a storage error, check that the local data directory is writable and that
  another process is not locking the database. Do not delete the database as
  a troubleshooting step without first safeguarding the data.
- Help > Report a Problem asks before opening the issue page. Review anything
  you submit and remove private links.

## Current limitations

This is not a generally available release. Reminders require the app to be
running and the device awake. Outlook and Google integration is hidden;
there is no automatic synchronization or configured verified updater. iPhone transfer,
Outlook with a real account, NVDA, Narrator and full Windows 10/11 acceptance
testing remain to be verified. See the [release notes](RELEASE-NOTES.md) and
[changelog](CHANGELOG.md).
