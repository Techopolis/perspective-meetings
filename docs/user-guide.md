# Using Perspective Meetings on Apple devices

## Save and join

Choose **Add Meeting**, enter a name, paste the full link, choose a folder and select **Save**. Select the saved meeting to review it. **Join Meeting** opens its link. **Share Meeting** shares the link, which may include a passcode.

Use **New Folder** to organize meetings. **All Meetings** shows the folder path below each name. Deleting a folder moves its contents up one level.

Try “Hey Siri, join Standup in Perspective Meetings.” If there are multiple matches, choose the folder you want. Opening a Spotlight result shows details without joining.

## Keyboard and VoiceOver

Use Command-N for a meeting, Shift-Command-N for a folder and Command-Up to move up a folder. On Mac, Command-Shift-M edits and Command-J joins. On iPad, Command-E edits from meeting details. In the editor, Escape cancels and Return activates Save when available.

On a meeting row, use VoiceOver actions to join, edit or delete. Open the row to reach the detail buttons.

## Find a missing meeting

1. At the top level, check **All Meetings** for a meeting saved in another folder.
2. If **Trash** appears, open it and choose **Restore**. The meeting returns to the top level.
3. On mobile devices with both an older standalone store and a shared store, choose **Recover Older Meetings** at the top level. Select each meeting you want to copy. Links already saved or in Trash are skipped.

Recovery reads a temporary copy of the older database on this device. It cannot recover a database removed with an app uninstall. Allow time for iCloud changes to arrive before recovering meetings.

## Transfer meetings with a JSON file

Choose **Export Meetings to JSON** in Settings under **Backup and Recovery**. On Mac, **Transfer Meetings** in the sidebar opens this section. Confirm and save the file somewhere private. It contains all active meetings and folders, including any passcodes in links. Trash is excluded. If a saved link is invalid, correct it before exporting.

Move the file to the other device. On Apple devices, choose **Import Meetings from JSON** under **Backup and Recovery**. Review the folder, new meeting and skipped meeting counts. Choose Import to apply the changes or Cancel to leave the library unchanged. Existing meetings with matching IDs stay as they are, including those in Trash. The app reports how many it added and skipped.

Transfers are manual. Later edits and deletions do not propagate through the file.

In meeting details, **Export Meeting as JSON** includes only that meeting and its folder path. **Share Meeting** still shares the link. Favorites and private notes stay on this device and are excluded from both. Keep a separate copy of important notes before removing the app.

## Find and schedule a meeting

Search by name, provider or folder path. Folder counts include subfolders. Use the Favorites action on a meeting row or open details to change it. Manual paste is the default. On Mac, Settings → Meeting List → Clipboard in New Meeting lets you choose Ask before pasting or Automatically fill an empty link. These modes check the clipboard when you return from another app with New Meeting active. Both ask before replacing text. F6 reads clipboard status. If access is unavailable, paste manually.

In Settings → Calendar, choose a regional, YYYY-MM-DD, MM/DD/YYYY or DD/MM/YYYY date display. Native date pickers follow system settings. On Mac, use Type Date beside a picker to enter the selected numeric format or YYYY-MM-DD. In regional mode, type YYYY-MM-DD. Command-G opens date entry in the calendar view. Review the date and press Return to apply or Escape to cancel. Event entry preserves the clock time in the chosen time zone. If the time does not exist on the new date, change the time first.

Choose **Schedule Meeting** in details or open **Calendar** with Command-K and choose **Add Event**. Check the destination. **On This Device** works without calendar access and stays in this app. **Include Device Calendars** requests full access. Account calendars can sync the title and private link to other people with access. The accounts available depend on system Calendar settings and permissions.

Choose Day, Week, Month or Agenda. Agenda shows 30 days. Use Previous and Next or Command-left bracket and Command-right bracket. Navigate by heading to find dates with events. An overnight event appears if any part overlaps the displayed period. Search covers the displayed range.

In **Browse**, choose **Find Events** to search up to 366 days, including the first and last dates. With Calendar permission, search also covers available account event notes, locations and participants. Choose **Recurring Series** to see the first matching occurrence of each series. Choose **Recurring Occurrences** to see every match. Detached account events may appear separately. Use Refresh Events after account changes.

Choose the time zone before setting times. Adjust the end date for overnight events. Daily and weekly series support 2 to 366 occurrences every 1 to 30 days or weeks. For a local series, choose This occurrence, This and following occurrences, or Entire series before editing or deleting. An individually edited event becomes independent. A previously removed occurrence stays excluded.

Use **Show calendars** to select one account calendar. Turn on **Also show On This Device events** to include local entries. **Jump by** changes how Previous and Next work. For accounts that support calendar creation, choose **Create Calendar**, select an account and confirm. Check the account in Calendar before retrying a failed creation. For eligible daily and weekly account series, changes apply to the selected occurrence only. Confirm before saving. Use the system Calendar app to change a whole account series, all-day events, invitations or complex alerts.

In **Settings → Calendar**, choose a sort field and direction. Sorting by start groups results under date headings. Other choices sort across the range. In **Event field order**, use Move Up or Move Down to arrange the details read on each row. Title and start always appear. You can hide end times, calendar names, meeting providers or recurrence. The event context menu also offers sorting.

Choose Previous Event or Next Event to move through the results. With a keyboard, use Option-Shift-Left Arrow or Option-Shift-Right Arrow. Moving focus does not open the link.

## Reminders and invitations

In Settings, choose Reminders to configure the default alert, extra on-device lead times, snooze duration and delivery. Test Notification requests permission if needed. Account alarms use the system Calendar. Mac can optionally schedule additional app reminders.

In Calendar, use **Manage Local Reminders** to change or remove reminders. To edit a particular occurrence, use Edit Reminders on its calendar row. **View Due Reminders** works even if notification permission is denied. Reminders for an occurrence share one row. Join opens the saved link, Snooze defers it and Dismiss stops further alerts for that occurrence. Reminders expire at the end. Up to 60 future notifications are queued. Reopen the app to schedule later ones.

On iPhone and iPad, select a writable account for a new event. Leave **Send invitations by email** off, then choose **Invite and Track Replies in Calendar**. Add invitees in the Calendar editor. You can explicitly copy selected email addresses for five minutes on this device and paste them into Invitees. Review the list before saving. Cancel to return to the draft without creating the event. Open a saved event to read the responses your provider reports under Participants.

On iPhone, iPad and visionOS, open a saved, supported account event and choose **Edit or Review Invitees in Calendar**. If your provider offers invitees, review the recipients before saving there. For an email copy of a saved timed event, choose or type participant addresses and review them before opening Mail. **Mac recipients can see one another’s addresses.** Other supported platforms use Bcc. Choose Send in Mail only after reviewing the draft. Sending an ICS copy does not track responses.

## Back up and recover

In Settings under **Backup and Recovery**, choose **Export Meetings to JSON** for the active library or **Back Up On-Device Events** for local events and reminders. Both files are unencrypted. Recovery adds missing records and keeps existing ones. Neither file includes account calendars, contacts, Trash, favorites or notes.

For one file containing the library with Trash, on-device calendar data, or both, choose **Back Up Selected Data**. A date range includes entire series with at least one overlapping occurrence. In **Recover Apple Backup**, check the counts and choose what to add. Existing IDs stay unchanged. If an occurrence matches a local or readable account event by start time and title or link, recovery skips the entire incoming series. Without calendar access, only local events can be checked. These unencrypted JSON backups are specific to Apple. They exclude favorites and private meeting notes. Mac also offers optional account exports below.

### Choose a library on iPhone or iPad

Open **More → Open On-Device Library** to work with a separate set of meetings, folders, favorites, private notes and Trash. Choose **Return to Synced Library** to switch back. Switching leaves both libraries intact. Siri and Spotlight use the synced library. Both views use the same on-device calendar and reminder settings.

For an Apple or Windows backup, **Recover** adds missing records to the open library. To replace the entire local library, open the on-device library first, then choose **More → Backup and Recovery**. Select the library, the on-device calendar or both. Review the replacement warning. **Replace** removes all selected local records absent from the backup, including events outside a backed-up date range. The app saves a copy under **Pre-Recovery Copies** first. Save that copy privately to Files and use **Recover Apple Backup** to open it. The synced meeting library only allows additive recovery.

### Recover a Windows backup

1. In **Settings → Backup and Recovery**, expand **Recover from Windows**. Set the time zone used on the original Windows PC. Windows local timestamps do not specify a zone.
2. Choose a trusted Perspective Meetings for Windows 2.0.0 combined ZIP or standalone library or calendar SQLite backup. The app checks the ZIP manifest and component hashes. A checksum cannot establish who created a backup.
3. Review the counts, then select the library including Trash, the on-device calendar, or both. Choose **Recover** to add missing items. Existing items stay in place. Meetings may sync through your Apple account.
4. Check the results. The app preserves regular daily and weekly series. Exceptions or changed durations can produce separate events. Only pending, unsnoozed reminders transfer. Ambiguous or nonexistent clock times prevent recovery. Account calendars and contacts in the ZIP are excluded.

The input and total decompressed data must each fit within 32 MiB. The converted Apple backup must fit within 10 MB and 5,000 events or series. Use smaller date ranges for large calendars.

### Export account events

Under Backup and Recovery, expand **Export Account Events**. Select a calendar and up to 366 days. Review the number of timed occurrences and skipped events. A separate unencrypted Apple backup stores titles, time zones, dates and supported links. It excludes invitation recipients, notes, locations, alerts and all-day events. Repeats become individual occurrences. **Recover Apple Backup** adds missing copies to On This Device and never writes back to an account.

### Review a contact

Use **Review or Edit Contact** in the library toolbar or Mac Contacts menu. Pick sample contacts, then search or sort the selected cards by name, email or email count. Opening a card requires access to that contact. On iPhone, iPad or Mac, use **Choose and Reorder Fields** to arrange the form. Hidden sections retain unsaved changes. Review the changed fields before confirming **Save Changes**. Changes may sync to the original account. If the app detects that the card changed elsewhere, reopen it before editing again. Use Contacts for notes and photos. The temporary selection clears after closing the editor. If access is unavailable, you can still choose an email address for an invitation.

### Export selected contacts

Choose **Export Selected Contacts** in Backup and Recovery or the Mac Contacts menu. Select contacts in the system picker. Review names and optional emails, phone numbers and organizations. Clear the preview filter before exporting. Only the listed fields are included. Labels, notes, addresses, photos and contact groups are omitted. Confirm and choose a private location for the unencrypted vCard. This sends no invitations.

### Exchange calendar events

To create an ICS file without saving an event, open a meeting and choose **Export Calendar Event (.ics)**. Enter dates and times, review the preview and choose Export. The file includes the full meeting link and may include a passcode. Exporting sends no invitations.

Calendar also exports a saved occurrence as ICS. Windows 2.0.0 meeting ICS files can be imported. Import ICS opens a draft for one timed event in UTC or a supported named time zone. Simple daily or weekly rules with a count are supported. Check the title, time and link before saving. Use Calendar for other ICS formats.


## iPhone and iPad commands

Settings works like Windows Preferences. Changes are kept when you choose Done. Cancel asks before discarding them and restores your previous settings. Backups and recoveries you ran are not undone.

The More button in the meeting list holds every library command, grouped as File, View, Calendar, Contacts, Tools and Help. With a keyboard, press Command-Shift-P for the command palette. Commands that need a selection explain why they are unavailable.

- **Settings > Meeting List** offers clipboard paste for new meetings: manual, ask first, or fill an empty link automatically. iOS may ask for permission to paste. **Confirmations** lets you skip optional prompts or restore them. Choose Done to keep the changes.
- **Settings > Reminders** has one Reminder delivery choice: reminder window, notifications, both or neither. The reminder window opens Due Reminders while the app is open. Reminder event scope can cover all supported timed events, including device account calendars for the next 14 days. **Refresh Reminders Now** checks the schedule and announces the notification count or a permission message.
- **Backup and Recovery** can add account calendar occurrences and an address book, with photos, to one combined backup. Recovery can replace the on-device library, calendar or both after confirmation. An undo copy is saved first under Pre-Recovery Copies.
- **Review or Edit Contact** can load an address book, then search, sort and order fields.
- **Invite people like Windows**: in a new event, choose contacts or type addresses under Invite People. With Send invitations by email off, account events save the names in the notes and nothing is sent. Turn it on, enter your email for replies, and choose Save. After a separate confirmation, Mail opens a draft with a standard invitation that recipients can accept or decline. Invitees can see one another’s addresses. Replies come to your email and do not update the event. Invitations can save details as text without sending anything.
- **Help** includes Get Help from Support, Check for Updates and Review Diagnostics Log. The log holds only times, operation names and results.
- **In place of the Windows tray**, touch and hold the app icon for quick actions: Join Next Meeting (shown with its start time only), Due Reminders, Calendar and New Meeting. The same actions are App Shortcuts for Siri, Spotlight, the Action button and Control Center. For example, say "Join my next meeting in Perspective Meetings."
- **Next Meeting widget**: add it to the Home Screen or Lock Screen. It shows your next meeting with a reminder and a link, its start time and a Join button. The title is hidden while the device is locked, and no link or passcode is stored in the widget.
- **In place of starting at Windows sign-in**, turn on Settings > Reminders > Refresh reminders in the background. iOS decides when it runs. Background App Refresh must be on.

## Mac menus and settings

Mac Settings works like Windows Preferences. Choose OK to keep changes. Cancel, Escape or closing the window restores the previous settings. Backups and recoveries run right away.

Use Command-comma to open Settings. Choose Calendar in the sidebar to enter the default duration in minutes. Choose Reminders to set the default alert.

The Meeting menu acts on the selected meeting. The Folder menu acts on the open folder. The Calendar menu opens the calendar or schedules a selected meeting. For a specific row, open its context menu or use VoiceOver actions. Rename changes only the name. Move opens the editor where you can choose a folder.

Select a meeting and press **Command-J** or choose **Meeting → Join Meeting**. You can also use Join Meeting from the row’s context menu or VoiceOver actions. With the library window active, choose **Meeting → Join Saved Meeting** to pick a meeting directly, even with no selection.

The Perspective Meetings menu bar item lists saved meetings with favorites first. Search by name, provider or folder path. Choose Details to open a meeting or Join to launch its link. Turn the menu bar item off in Settings under Meeting List.


### Mac keyboard shortcuts

Press Command-Shift-P to search the command palette. Press F1 for help with the current library selection or search. Command-slash opens the full shortcut list. Command-Option-U asks before opening project releases. On some keyboards, hold Fn or Globe to use function keys. Commands that need a selection remain disabled until you choose a meeting or open a folder.

| Task | Shortcut |
| --- | --- |
| New meeting or folder | Command-N or Command-Shift-N |
| Focus search and clear it | Command-E and Escape |
| Focus subfolders or meetings | Command-1 or Command-2 |
| Top level or up one level | Command-Option-1 or Command-Up |
| All Meetings, Favorites or Trash | Command-3, Command-4 or Command-5 |
| Open details or join | Command-D or Command-J |
| Edit or rename meeting | Command-Shift-M or Command-R |
| Rename current folder | Command-Shift-R |
| Copy meeting link | Command-Option-L |
| Export selected meeting as ICS | Command-Shift-I |
| Find events by date range | Command-Option-F |
| Recurring events | Command-Shift-K |
| Schedule selected meeting | Command-Shift-L |
| Open Calendar | Command-Shift-C or Command-K |
| Due reminders or manage local reminders | Command-7 or Command-8 |
| Test notification | Command-Option-Shift-T |
| Review or edit contact | Command-Option-C |
| Export selected contacts | Command-Option-Shift-C |
| Previous or next event | Option-Shift-Left Arrow or Option-Shift-Right Arrow |
| Find events in Calendar | Command-F |
| Import or export library | Command-Option-I or Command-Option-E |
| Open Apple Contacts | Command-Option-3 |
| Refresh or read status | F5 or F6 |
| Open local logs | Command-Option-Shift-D |
| Check for updates | Command-Option-Shift-U |

Schedule Meeting opens one editor for both on-device and account calendars. Select the destination before saving. Open Apple Contacts launches the system app without copying or sending contact data.

## Get private help on Mac

Choose **Help → Get Help from Support** or press Command-Option-F2. Enter a subject and message. Review the preview, including the app and macOS versions. Remove any meeting links, passcodes or personal details. Choose **Open Email Draft** to review the message in Mail, or **Copy Message** for webmail. The form uses support@community-access.org and attaches no logs. You decide whether to send it.

## Mac workflows

### Login, menu bar and prompts

Open **Settings → Meeting List → Login, Menu Bar and Confirmations**. Choose whether to open at login and hide minimized windows. Choose **Apply** to save or **Cancel** to leave this panel unchanged. If macOS requests approval, follow the Login Items link. Open Meetings in the menu bar restores a hidden window. **Restore Confirmation Prompts** takes effect when you apply. Changing these preferences cannot suppress confirmation of deletion, replacement or invitations.

### Reminder delivery

In **Settings → Reminders**, choose the reminder window, notifications, both or neither. You can always open Due Reminders. To add alerts for events without explicit reminders, turn on **Apply reminders to all timed events**. If the default is None, this mode uses 15 minutes. It keeps explicit leads and combines duplicate times.

Account reminders require full Calendar access and a separate opt-in. The app reads the next 14 days of timed events, refreshes when Calendar reports changes and on wake, and queues up to 60 future notifications. Calendar can also issue its own alerts. The reminder window requires the app to be running. Closing the window leaves reminders pending.

### Address books, notes and invitations

In **Contacts → Review or Edit Contact**, load address books, choose one and select **Browse Address Book**. Search and sort the results. Reorder columns and customize the organization, email and phone previews. Open a card to edit through macOS. Reload after editing.

When creating an account event, add contacts or typed addresses to the notes. Anyone with access to those notes may see the addresses. Saving notes sends no invitations. To request RSVPs on a saved account event, choose **Prepare Invitations in Calendar**. Confirm copying the addresses, find the event in Calendar, paste into Invitees, review and send there. Other apps can read the clipboard. An emailed ICS copy does not track responses.

### Combined backup and replacement

Under **Backup and Recovery**, choose any combination of local data, account calendar occurrences and a selected address book or all accessible address books. Account calendar copies cover up to 366 days across readable calendars and can include locations, notes, participants and links. Choose a private destination. The combined Mac JSON file is unencrypted and limited to 128 MiB, with a 10 MB local component. The checksums detect corruption and do not authenticate the file. To export only contacts, use **Back Up Contacts as vCard**. Apple may omit unsupported fields.

Choose **Recover Apple Backup** to extract account occurrences as JSON and contacts as vCard. Neither action writes to an account. Choose **Recover** to add missing local records. To replace local data, select only one component, review the warning and confirm **Replace**. This removes records outside the backup, including dates outside a selected range. **Show Pre-Recovery Copies** opens the unencrypted undo files. Use Recover Apple Backup on the previous copy to reverse replacement. The standard iCloud library supports additive recovery only. The portable edition also allows local library replacement.

### Diagnostics, updates and portable data

**Help → Open Log Folder** shows local operation names, times and outcomes. Each log rotates at about 128 KiB and one previous log is retained. Review before sharing. **Check for Updates** queries the public Apple listing on demand. Check beta versions separately in TestFlight.

The portable development build asks for a writable folder. Keep the entire **Perspective Meetings Data** directory together and quit before moving it. It holds meetings, local events, notes, favorites, diagnostic logs and recovery copies. Use one running copy per directory. Preferences, permissions and system notifications remain on the Mac. The portable library does not sync with CloudKit.

## Editing contacts on the Mac

Like Windows, choose Contacts, open an address book, select a contact and choose Open Card. The Mac now opens an editor with names, phonetic names, nickname, organization, department, job title, birthday (YYYY-MM-DD), and labeled email addresses, phone numbers, addresses, URLs and related names. Each entry has a label field with a Choose label menu, and Add and Remove buttons. Save Changes lists what changed and asks before saving. If the contact changed somewhere else while it was open, nothing is saved and you are asked to open it again. Photos and other card details are kept. Notes must be edited in Contacts. On iPhone and iPad, the Apple contact editor opens instead.
