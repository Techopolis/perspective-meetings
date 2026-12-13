# Perspective Meetings for Windows 0.1.0

**Status:** Unreleased prototype; not a production release.

## What is available

- Create, edit, find, organize and explicitly join local meeting links. Browse,
  rename and move nested folders; their contents remain with them.
- Identify common providers offline and offer to paste a supported clipboard
  link when returning to an in-progress new meeting.
- Use a native menu bar, searchable command palette, status and offline
  control-specific F1 help in app windows; Help also includes What's New.
- Schedule local linked events, including overnight and finite daily/weekly
  repeats, with day, week, month and agenda views and optional reminders.
- Experiment with iCloud calendar and contacts, local/iCloud combined views,
  event searching, read-only recurrence browsing and configurable columns.
- Jump by day, week, month or year, focus the date field with Ctrl+G, and
  inspect selected event details without changing the event.
- Import and export Perspective Meetings version 1 JSON files. Existing meeting
  IDs, including those in Trash, are retained on import.
- Preview imports; create and restore separate unencrypted meeting-library and
  local-calendar backups.
- Export a selected meeting as JSON or a calendar event as an iCalendar file.
- Enable optional tray behavior, sign-in startup and generic reminder
  notifications, and request a test notification.
- Use the official Perspective Meetings icon.
- Start from source with `run.bat` after installing Python and wxPython.

See the [user guide](USER-GUIDE.md) for setup and detailed steps and
[what's new](WHATS-NEW.md) for a feature-oriented summary.

## Important limitations

- No production release, configured trusted update feed or in-app update
  installation. A signed portable test build has not passed release acceptance.
- Reminders require the app running and the device awake; Windows notification
  display depends on system settings.
- Configurable sounds, quiet mode, quiet hours and verified app-level Windows
  Do Not Disturb handling are planned; they are not available in this build.
- Google and Outlook calendar controls are hidden, and the calendar does not
  automatically refresh them. Previously saved account data and journals are retained. The
  prototype code remains for future development and real-account testing.
- Local calendar time-zone conversion, monthly and indefinite recurrence are
  unsupported. Meeting-library backups do not include calendar events.
- iCloud event operations and invitations require live testing. The ordinary
  combined agenda omits recurring iCloud events; recurrence browsing is
  read-only and reports unsupported patterns.
- JSON and backup files are unencrypted and may contain meeting passcodes.
- The version 1 sample round-trip has automated coverage; actual iPhone,
  VoiceOver, NVDA, Narrator, Alt+Tab clipboard and full Windows 10/11
  acceptance tests remain.
- System-owned file dialogs and message boxes do not guarantee app-specific
  F1 help.

These notes do not announce a shipping release or claim accessibility
conformance. Supported OS versions and architectures still require validation.
