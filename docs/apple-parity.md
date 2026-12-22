# Apple parity checklist

Use the [Mac release checks](mac-parity.md) for the full Windows comparison. The implementation notes below describe work in progress and do not certify parity.

Compared with [Perspective Meetings for Windows 2.0.0](https://github.com/Community-Access/perspective-meetings-windows/releases/tag/v2.0.0) at 763fe62, including its source, guide, changelog and release notes. Thanks to Jeff Bishop and Community Access for the Windows reference and Michael Doise and Techopolis for the Apple app. Apple baseline c095d4c includes OSAF guidance, JSON transfer, folder management, sharing, Siri, Spotlight, Trash and recovery.

## iOS 2.0 build 49

The [iPhone and iPad guide](user-guide.md#choose-a-library-on-iphone-or-ipad) explains how to switch libraries. Replacement works only on local data. The synced library accepts additive recovery. The app saves a checked undo copy before replacement and tries to restore the previous calendar if the library write fails. The two stores cannot commit atomically across a device shutdown.

The contact editor reviews changes, preserves unedited card fields and checks for conflicts against the device contact. Cloud changes that have not reached the device cannot be detected. Calendar can manage invitations and replies on supported accounts. Add invitees in its editor. Email invitations expose recipients to one another and do not update reply status in the app. App reminders supplement Calendar alarms. iOS controls background refresh.

In an isolated iPhone simulator on iOS 27.3, a UI test created a sample folder, checked that it disappeared in the synced library, reopened the on-device library and verified the folder persisted. The test also checked that More opened Backup and Recovery directly. All 23 Swift tests and the Windows 2.0.0 compatibility, migration and menu checks passed. Defensive checks covered malformed invitations, invalid Trash references, pending edits, failed replacement writes and damaged archives. Live accounts, VoiceOver speech, lock-screen actions and delivery to actual invitees still need hands-on testing.

## Earlier internal beta

Build 48 includes selected-contact vCard export, Windows backup import, calendar list customization and reminders. Contact card editing, contextual F1 help, individual account-series changes and separate account event export were implemented after this archive. Verify the installed build before testing those changes.

## Implemented locally

- [x] Calendar uses day, week, month and 30-day agenda lists with date headings, inclusive search up to 366 days across calendars, account notes and participants, recurring series and occurrence lists, keyboard commands and saved-meeting scheduling. EventKit reads system accounts with full access. On This Device uses a separate local file. The SwiftData and CloudKit schemas are unchanged.
- [x] Timed events support overnight dates, defaults, time zones, links, finite daily or weekly repeats and alerts. Local edits and deletions support one, remaining or all occurrences. Repeats support intervals of 1–30 and counts of 2–366. Calendar filters, date jumps and confirmed account calendar creation are available. Supported finite daily and weekly account series allow confirmed single-occurrence edits and deletion. Complex rules, attendees, detached occurrences, all-day events and complex alerts use Calendar. Calendar manages account alarms. iOS and Mac can also schedule independent app reminders for account events. Local reminders include multiple leads, a due list, configurable snooze, persistent dismissal, notification testing and explicit Join when linked.
- [x] Search by meeting, provider or folder path, nested counts, scene selection, focus targets, user-initiated paste, provider matching, individual v1 export and confirmed import preview. Favorites and private notes stay local.
- [x] iPhone, iPad and visionOS offer Calendar's editor for supported invitations. [EventKit attendees are read-only](https://developer.apple.com/documentation/eventkit/ekcalendaritem/attendees). Selected and typed addresses can go into a reviewed Mail draft with a saved ICS occurrence. The Mac composer exposes all recipients to each other. Email copies of saved occurrences on iOS use Bcc. Mail copies do not manage RSVPs.
- [x] Settings include event field visibility, order, sorting and direction, previous and next event shortcuts, new-event preferences, help, What’s New and separate additive library and local event recovery. Selected-contact vCard export includes a field review and confirmation. Windows 2.0.0 ZIP and standalone SQLite recovery support local data with an explicit source time zone and additive recovery. Selective Apple backup includes optional Trash and date filtering. ICS supports direct export from a meeting, Windows 2.0.0 published event import, a single timed event, simple named zones and finite daily or weekly import. No meeting credentials are included in notification content.

- [x] Mac command menus, keyboard shortcuts, command palette, status item and split settings. The Contacts menu opens Apple Contacts or lets you review selected cards in a native editor. The local app can export timed account occurrences separately without participants, notes or account alerts. Mac Help includes a public App Store version check and a local diagnostics folder. The login and menu bar settings include optional confirmation preferences.

## Verified with synthetic data

- [x] Mac menu harness exercised ICS export, Find Events and Recurring Events command routing, Join Saved Meeting without selection, Command-J dispatch with selection, shared row buttons and a stale action after moving to Trash. The mock opener recorded only the expected synthetic links.

- [x] Unsigned iOS Simulator, macOS and visionOS Simulator builds. Swift Testing cases include both Chicago DST transitions, range boundaries, reminder timing and identity, overnight and weekly events, ICS folding and recovery deduplication.
- [x] Synthetic contact search and sorting, vCard field exclusion, account snapshot filtering and EventKit rule eligibility passed. Tagged Windows backups passed standalone and combined recovery checks, including repeated meeting import, Trash, recurring overnight events, reminders and corruption rejection. Original and 1.2 store regression runner, Trash, recovery, metadata, intent routing, URL handling and tagged Windows → Apple → Windows v1 comparison, including selected export. A synthetic overnight ICS generated by the tagged Windows exporter also passed Apple import.
- [x] Fresh iPhone simulator on iOS 27.3. Checked accessibility targets, denied and allowed calendar access, local save and relaunch, EventKit create/edit/delete, agenda and week, favorite action, meeting-to-event prefill and duplicate alert. Observed one generic foreground notification five minutes before start. The temporary simulator was removed.

- [x] Fresh iPad simulator on iOS 27.3. Created a daily series, changed the first occurrence and checked that the second was unchanged. Checked reminder editing and in-app dismissal with notification permission denied.

## Remaining checks and limits

- [ ] Hands-on VoiceOver focus and rotor, date picker announcements, large text, keyboard, iPad multitasking, macOS and visionOS interaction. Automation reported generic date picker roles. Date summaries provide separate headings.
- [ ] Physical-device notification actions, locked and background delivery, denial and revocation. The app queues up to 60 local alerts and refreshes on activation. Actual delivery depends on system settings.
- [ ] Live account permissions and sync for iCloud, Google and Microsoft, CloudKit cross-device sync, real Siri and Spotlight, Contacts and invitation delivery. No messages were sent.
- [ ] Protected contact fields and complex invitations rely on Contacts and Calendar. Mac combined backups can include account occurrences and address-book vCards. Original server fields may not all survive. Recover adds records and checks conflicts. Replace creates an undo copy first and is limited to the on-device calendar and local libraries on iOS and portable Mac. Complex ICS files and RSVP delivery through Mail are unsupported.

See the [user guide](user-guide.md) and [test instructions](testing.md).
