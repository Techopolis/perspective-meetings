# Mac release checks against Windows 2.0.0

Reference [Jeff Bishop’s Windows source at 763fe62](https://github.com/Community-Access/perspective-meetings-windows/tree/763fe62) and [user guide](https://github.com/Community-Access/perspective-meetings-windows/blob/763fe62/USER-GUIDE.md). See [existing Apple evidence](apple-parity.md). A gap includes partial implementations. Check means the full scenario still needs proof. The two hidden Google and Outlook commands are excluded while SHOW_REMOTE_CALENDARS is false. Planned quiet controls are outside this released baseline.

Run `python3 scripts/check_mac_parity.py /path/to/windows-source` against the extracted reference. Add `--release` to fail on open rows. Repeat on each Windows update and review changed guide sections, dialogs, settings and release notes separately. The script checks inventory and recorded results. It cannot observe accessibility or verify a claim.

Use a clean Mac profile and a separate upgraded one. Use synthetic meetings, test accounts and disposable backups. Run each row by keyboard and with VoiceOver, including focus return, spoken status, disabled actions, cancellation and error recovery. Compare outcomes with the Windows release. For Pass, replace the dash with a link to evidence naming the Mac build, system version, steps, expected and observed outcomes and accessibility results. Retest affected rows after changes. Require every row to pass on the release candidate. A handoff to another app must still achieve the same outcome.

## Local development evidence

The standard Mac build, the ad hoc portable Mac build and the iOS simulator build compiled. The Swift test suite passed 19 tests. The synthetic menu harness exercised Help routes, saved meeting commands and stale selection. The regression harness exercised combined backup checksums, standalone calendar decoding, replacement in an in-memory local library, migrations and Windows transfer. These checks used synthetic data. No release candidate has passed hands-on accessibility review.

Three differences still need work. Apple vCard serialization cannot guarantee every original server property. Contact changes and conflicts use the native editor. Calendar handles provider invitations after a manual recipient handoff. See [Mac workflow notes](user-guide.md#mac-workflows) and [test steps](testing.md#mac-parity-regression).

## Acceptance scenarios

| Windows commands or workflow | State | Required Mac outcome | Evidence |
| --- | --- | --- | --- |
| New Meeting / Edit Meeting / Move Meeting | Check | Save and move across folders, preserving query, fragment and supported provider schemes. Reject invalid links. | - |
| New Folder / Edit Current Folder / Edit Selected Subfolder | Check | Retain sibling focus after creation, reject duplicate names and cycles, move nested content intact. | - |
| Delete Current Folder / Delete Selected Subfolder | Check | Promote children and block name conflicts without data loss. | - |
| Delete Meeting / Restore Meeting / Trash | Check | Confirm deletion, exclude from search and export, restore to root. | - |
| Meetings View / All Meetings / Top-level Meetings / Open Selected Subfolder / Go Up One Level | Check | Navigate nested paths and distinguish identical names. | - |
| Focus Search / Focus Subfolders / Focus Meetings | Check | Find folders and meetings, clear with Escape, verify focus and result counts. | - |
| Refresh / Read Status | Check | F5 refreshes the active view and F6 announces correct status. | - |
| Meeting Details / Join Meeting / Copy Meeting Link | Check | Return only shows details, Join opens once, missing handlers report failure and copying warns about passcodes. | - |
| Import Meetings / Export Meetings / Export Selected Meeting | Check | Round-trip Windows JSON, preserve paths, skip duplicate IDs, reject invalid inputs atomically. | - |
| Export Calendar Event (.ics) | Check | Open exported timed event in another calendar and verify link, escaping, zone and duration. | - |
| Back Up | Check | Select any combination of library, local events, account events and contacts in one archive. Verify ranges, manifest and private-data warning. | - |
| Back Up iCloud Contacts | Check | Export an address book with original card fields and photos intact, report skipped cards. | - |
| Restore Backup / Restore Combined Backup | Check | Offer confirmed replacement of selected local stores alongside additive recovery. Preserve unrelated stores and roll back on corruption. Never overwrite iCloud. | - |
| Preferences | Check | Apply or cancel changes, remember eligible prompts, restore prompts, always confirm destructive operations and invitations. | - |
| Exit | Check | Quit cleanly from app and menu bar, reopen without duplicate reminders. | - |
| Events View / Open Calendar / Show Local Calendar | Check | Browse day, week, month and agenda offline. Test Today, direct date entry, leap day, jumps, column order and sorting. | - |
| Show iCloud Calendar / Show Combined Calendar / iCloud Calendar | Check | Select and create calendars, refresh, combine one account calendar with local events, report partial results and permission loss. | - |
| Create Local Calendar Event from Selected Meeting / Create iCloud Calendar Event from Selected Meeting | Check | Prefill title and link, preserve draft on review, respect calendar, duration and zone defaults. Verify remote save and conflict handling. | - |
| Local Reminders / View Due Reminders | Check | Add, edit, remove, group, snooze per action, dismiss, expire and explicitly join. Check relaunch and changed start time. | - |
| Test Notification | Check | Confirm request, test allowed and denied states, verify generic lock-screen text and actions. | - |
| iCloud Contacts / iCloud Contacts View | Check | Select address books, search, sort, customize columns and field order, edit labeled fields, preserve photos and detect conflicts. | - |
| Command Palette | Check | Find by title, shortcut and aliases. Explain unavailable commands and dispatch once to the focused window. | - |
| User Guide and Keyboard Shortcuts / What's New | Check | Read offline help, shortcuts, changes and limits. Verify F1 for each focused control. | - |
| Open Project Releases Page / Report a Problem / About | Check | Verify correct Mac project, public issue warning, cancellation, version and credits. | - |
| Check for Updates | Check | Check the correct Mac distribution channel and report availability or failure without installing automatically. | - |
| Get Help from Support | Check | Review optional fields, copy a long message and open an unsent draft. Verify no automatic attachments and no-mail fallback. | - |
| Open Log Folder | Check | Open rotating local diagnostics. Verify synthetic links, titles, account identifiers and secrets never appear. | - |
| Workflow — clipboard | Check | Offer a new supported link once on return, allow opt-in auto-fill only if empty, confirm replacement and handle denied access. | - |
| Workflow — startup | Check | Opt into login launch and minimize to menu bar, reopen, disable and verify after login. | - |
| Workflow — dates | Check | Select regional, ISO, MDY and DMY. Verify entry, labels, persistence and unchanged event times. | - |
| Workflow — reminders | Check | Choose window, notification, both or neither. Select explicit local or all supported events, opt into account notices, test offline and background refresh. | - |
| Workflow — invitations | Check | Mix typed and selected recipients. Save details as text without inviting, or separately confirm provider delivery. Verify on a controlled recipient account. | - |
| Workflow — recurrence | Check | Test overnight, DST, daily and weekly limits, one versus remaining changes, exclusions and remote version conflicts. | - |
| Workflow — event search | Check | Find by title, notes and participants across sources, include boundary dates, report omissions and compare series with occurrences. | - |
| Workflow — distribution | Check | Verify signed installation, upgrades and a portable workflow with isolated data. Document any unresolved platform constraints. | - |
