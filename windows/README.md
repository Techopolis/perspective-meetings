# Perspective Meetings for Windows

This is an early, local-first wxPython meeting library. Create and organize
meeting links, search by name or folder, view details, explicitly join, move
meetings to Trash, restore them, and save a meeting-library backup. A local
calendar supports day, week, month and agenda views, event editing and
in-app reminders while running. The
native menu bar and command palette share the same actions. The experience is
inspired by QUILL; it does not require QUILL or share its data.

Commands that require a selected meeting are disabled until one is selected;
the palette shows why an unavailable command cannot run. Help > Check for
Updates opens a manual metadata checker (no production update configuration is
provided); Help > Open Project Releases Page asks to open the website and is
not the checker. Meeting > Create Local Calendar Event from Selected Meeting
opens an unsaved local-event draft, not an external meeting invitation.

File > Import Meetings and Export Meetings use the
[Perspective Meetings version 1 transfer format](../docs/transfer.md) and support
the [shared example](../docs/meetings-v1.json).
Import preserves local records, including meetings in Trash; export includes
active meetings and folders. JSON transfers contain full links and are not
encrypted. iPhone interoperability still needs testing on a compatible device.
The [synthetic test export](examples/iphone-test-export.json) contains no real
meeting links or passcodes.

## Run from source

On Windows, install a supported Python and wxPython, then from this directory:

```powershell
python -m pip install -e .
python -m perspective_meetings
```

For experimental iCloud calendar and contacts access, install optional dependencies
with `python -m pip install -e ".[icloud]"`. These features have not been verified
fully with a live iCloud account; back up important calendar and contact data before
trying them. See [iCloud instructions](USER-GUIDE.md#experimental-icloud-calendar).

After installing dependencies, double-click [run.bat](run.bat) to start the
app from source. The launcher reports missing Python or wxPython; it does not
install dependencies.

The database is stored in `%LOCALAPPDATA%\Perspective Meetings`. Backups contain
full meeting links, which can include passwords. They are not encrypted; store
and transfer them carefully. The meeting-library backup does **not** include
the separately stored local calendar, which has its own backup and restore.
File > Preferences enables optional tray, startup and notification features.
Google and Outlook calendar integrations are hidden in this build. Existing
account and synchronization data is retained, but is not used to refresh
calendars. See [calendar instructions](USER-GUIDE.md#use-the-local-calendar)
and [Google and Outlook calendars](USER-GUIDE.md#google-and-outlook-calendars).

## Keyboard

- `Ctrl+N`: New meeting; `Ctrl+Shift+N`: New folder.
- `Ctrl+E`: Edit the selected meeting; `Ctrl+J`: explicitly join it.
- `Enter` in the meetings list: view details without joining.
- `Ctrl+Shift+C`: open the calendar.
- In the calendar, `Ctrl+G`: focus Go to date; `Alt+Left` and `Alt+Right`:
  jump backward or forward by the selected interval.
- `Ctrl+Shift+P`: Search and run commands; `F1`: offline context help in app windows.
- `F5`: Refresh; `F6`: read status; `Ctrl+Q`: exit.
- `Ctrl+Alt+U`: open the releases page with confirmation. This does not
  verify or install updates.

Use the Location list to select a folder, the top level, all meetings, or
Trash. New folders are created inside the selected folder; otherwise they are
created at the top level. Browse direct children in Subfolders; use Edit or
the subfolder context menu to rename, move or delete a folder. A folder cannot
be moved inside itself or a descendant. Deleting a folder promotes its contents
to its parent. Restored meetings return to the top level.

## Development and current limitations

Run `python -m pytest` from this directory. Test the keyboard workflow with NVDA
and Narrator on Windows; automated tests do not establish screen-reader
accessibility. Native Windows file dialogs and message boxes do not guarantee
app-specific F1 help.

Reminders require the app to run and the device to be awake. Google and
Outlook integrations are hidden and have not been tested with real accounts.
Calendar events use local date and time; finite daily and weekly recurrence and
overnight events are supported, but local events do not have time-zone conversion.
iCloud access is experimental and requires an online connection. No automatic
synchronization or configured verified updater exists. Google sign-in has not
been tested with a live account. This is not a release-ready build; see the
[shared behavior](../docs/behavior.md) and [testing guidance](../docs/testing.md).

For detailed instructions, see the [user guide](USER-GUIDE.md),
[what's new](WHATS-NEW.md), [release notes](RELEASE-NOTES.md) and
[changelog](CHANGELOG.md).
