# Changelog

## Unreleased — Windows 0.1.0 prototype

### Added

- Source-run wxPython application, SQLite meeting library, nested folder
  navigation and editing, search, explicit joining, Trash and restore.
- Native menus, command palette, status, control-specific offline F1 help,
  an in-app What's New summary and a release-page link.
- Local daily agenda with event creation, editing and deletion.
- Perspective Meetings version 1 JSON import and export, including duplicate
  ID handling, transactional import and a synthetic iPhone test export.
- Unencrypted meeting-library backup to a new SQLite file.
- `run.bat` source launcher with dependency checks.
- User guide, release notes, what's new and a workspace status log.
- Meeting-library and calendar backup restore, with separate calendar backups.
- Import preview, optional tray behavior and test notification.
- Calendar day/week/month/agenda views and in-app reminders.
- Calendar date focus shortcut, selectable day/week/month/year jumps, and
  read-only event details.
- Linked local calendar events, overnight events, finite daily/weekly repeats,
  optional generic reminders and opt-in per-user sign-in startup.
- Selected-meeting JSON export, iCalendar export and privacy-limited local logs.
- Offline detection of common meeting providers and an explicit clipboard
  paste offer when returning to an in-progress new meeting.
- Official Perspective Meetings window and tray icon.

### Planned, not implemented

- Categorized settings, notification sounds, manual and scheduled quiet mode,
  and validated Windows Do Not Disturb handling.
- Google and Outlook integrations are hidden; their existing experimental
  code and previously saved account data are retained for future work.

### Limitations

This is not a signed release. Reminders require the app running and the device
awake. Outlook real-account testing is outstanding. Cross-device,
screen-reader and release acceptance testing is also outstanding.
