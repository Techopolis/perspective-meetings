"""Native, keyboard-first meeting library."""

from __future__ import annotations

import hashlib
import os
import sqlite3
import sys
from pathlib import Path

import wx

from . import __version__, features
from .commands import Command
from .context_help import bind_context_help, handle_context_help_key, set_context_help
from .icons import icon_bundle
from .library import Library, validate_url
from .meeting_provider import detect_meeting_provider
from .runtime_paths import meeting_database_path
from .settings import (
    Preferences,
    get_startup_registration,
    load_preferences,
    restore_startup_registration,
    save_preferences,
    set_startup_registration,
    startup_registration_available,
)


def reminder_notifications_available() -> bool:
    if sys.platform != "win32":
        return False
    try:
        from wx.adv import NotificationMessage
    except (ImportError, RuntimeError):
        return False
    return NotificationMessage is not None


GUIDE = """Perspective Meetings

Create a meeting with Ctrl+N, enter a name and a complete meeting link, and
choose a folder. Use the folder list and Search to find saved meetings.
Select a meeting and press Enter to view details. Nothing opens until you
choose Join Meeting (Ctrl+J). Links may contain passwords.

The editor and details identify common meeting providers offline; Other means
the provider was not recognized, not that the link is safe. When you return
to an in-progress new meeting with a supported clipboard link, choose whether
to paste it. F6 reads the clipboard suggestion status in the new-meeting window.

Use Subfolders to open a child folder or go up one level. Edit a selected
subfolder from its context menu, or edit the current folder from the Edit menu.
Moving a folder keeps its meetings and subfolders together.

Use File to create meetings, folders, or a sensitive backup. Edit provides
editing, moving, copying, deleting, and restoring. View switches between all
meetings, top-level meetings, and Trash. Deleted meetings are restored to
the top level. Deleting a folder promotes its contents to its parent.

File also imports and exports Perspective Meetings version 1 JSON files.
Import keeps meetings already saved, including those in Trash. Exported files
contain private links and are not encrypted.

Press Ctrl+Shift+P to search all commands by name or shortcut. Unavailable
commands show why they cannot run. Use the arrow keys to choose a command and
Enter to run it. F6 reads the current status.
Press F1 for help with the focused control. Help > User Guide opens these
instructions, and Help > What's New summarizes current features and known
limitations. The detailed USER-GUIDE.md is beside run.bat in the source folder.
Closing the application saves completed changes.

Open the local calendar with Ctrl+Shift+C and choose a day, week, month or
agenda view. Paste a link into a local event and optionally set reminders.
Meeting > Create Local Calendar Event from Selected Meeting prefills an
unsaved local event draft; it does not send an invitation. Reminders work only while
the app runs and the device is awake. Calendar backups are separate and may
contain private links.
In the calendar, Ctrl+G focuses the date field. Choose a day, week, month or
year jump and use Previous/Next or Alt+Left/Alt+Right. Select an event and press
Enter or choose Event details to inspect it without editing or opening its link.

Google and Outlook calendar integrations are hidden in this build. Existing
connection data is retained, but is not used to refresh calendars.
Calendar > Open iCloud Calendar (Experimental) offers direct iCloud calendar
and contact access with an app-specific password. Meeting > Create iCloud
Calendar Event from Selected Meeting starts an unsaved draft with that meeting
link. Contact selection never sends invitations by itself; sending is optional
and requires separate confirmation. This feature has not been tested with a
live iCloud account. Back up important calendar and contact data before use.

File > Preferences offers optional tray, sign-in startup and reminder
notifications. Tools > Test Notification requests a Windows notification.
Help > Open Log Folder opens privacy-limited local diagnostic logs. Check for
Updates opens a manual checker, but no production update service is configured
in this build; Open Project Releases Page asks to open the website instead.
iPhone, Outlook and screen-reader testing remain unverified. Backups and
exports are not encrypted.
"""

WHATS_NEW = """What's New in Perspective Meetings for Windows

• Keep meeting names, links, and nested folders in a local library. Browse,
  rename, and move folders; search meetings, view details, join explicitly,
  and edit, move, copy, delete, or restore meetings.
• Identify common meeting providers and offer to paste a clipboard link when
  returning to a new-meeting draft.
• Create and restore local SQLite backups; preview and import or export
  version 1 JSON files.
  Transfers and backups can contain private meeting links and are not encrypted.
• Use the command palette (Ctrl+Shift+P), keyboard shortcuts, and context-
  sensitive offline F1 help throughout the main window and app dialogs.
• Schedule saved meetings, paste links into local events, create finite daily
  or weekly repeats, and receive in-app reminders while the app runs.
• Enable tray or notification behavior in Preferences.
• Google and Outlook integration is hidden in this build.
• Experimental iCloud calendar and contacts access is available with an
  app-specific password. Optional invitations require separate confirmation;
  live iCloud testing remains.

Key limitations: reminders require an awake device and the running app.
Outlook sign-in and iPhone transfer have not been verified. Automatic
synchronization and update installation are not implemented. This build has no
configured trusted update feed. Native OS file dialogs and message boxes cannot
reliably be customized with this app's F1 help.
"""


def data_path() -> Path:
    return meeting_database_path()


def _record_diagnostic_event(event: str, *, status: str) -> None:
    from .diagnostics import log_event

    log_event(event, status=status)


class MeetingDialog(wx.Dialog):
    def __init__(self, parent: MainFrame, meeting: dict | None = None):
        super().__init__(parent, title="Edit Meeting" if meeting else "New Meeting",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.parent_frame = parent
        self.meeting = meeting
        self._clipboard_away = False
        self._clipboard_generation = 0
        self._clipboard_prompting = False
        self._clipboard_last_offered = None
        self._clipboard_disposed = False
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(self, label="&Name:"), 0, wx.ALL, 8)
        self.name = wx.TextCtrl(self, value=meeting["name"] if meeting else "")
        root.Add(self.name, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        root.Add(wx.StaticText(self, label="Meeting &link:"), 0, wx.ALL, 8)
        self.url = wx.TextCtrl(self, value=meeting["url"] if meeting else "")
        root.Add(self.url, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        root.Add(wx.StaticText(self, label="Detected meeting &type:"), 0, wx.ALL, 8)
        self.provider = wx.TextCtrl(self, style=wx.TE_READONLY)
        root.Add(self.provider, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        self.url.Bind(wx.EVT_TEXT, self._on_link_changed)
        self._on_link_changed(None)
        root.Add(wx.StaticText(self, label="&Folder:"), 0, wx.ALL, 8)
        self.folder_ids = [None] + [folder["id"] for folder in parent.folders]
        self.folder = wx.Choice(self, choices=["Top level"] + [
            parent.folder_path(folder["id"]) for folder in parent.folders
        ])
        folder_id = meeting["folder_id"] if meeting else parent.current_folder()
        self.folder.SetSelection(self.folder_ids.index(folder_id) if folder_id in self.folder_ids else 0)
        root.Add(self.folder, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        if meeting is None:
            root.Add(wx.StaticText(self, label="Clipboard suggestion &status:"), 0, wx.ALL, 8)
            self.clipboard_status = wx.TextCtrl(
                self, value="Clipboard suggestions are available after returning. "
                            "Press F6 to read this status.",
                style=wx.TE_READONLY,
            )
            root.Add(self.clipboard_status, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        root.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0, wx.EXPAND | wx.ALL, 8)
        self.SetSizerAndFit(root)
        self.SetMinSize(self.FromDIP((480, 260)))
        self.Bind(wx.EVT_BUTTON, self.on_save, id=wx.ID_OK)
        self.name.SetFocus()
        bind_context_help(
            self,
            {
                self.name: "Enter the meeting name. This is the label shown in your library.",
                self.url: "Enter the complete meeting link. Links can contain passwords; "
                          "help does not display or inspect the current value.",
                self.provider: "The meeting type is detected from the link without contacting "
                               "a server. Other means the provider was not recognized; "
                               "detection does not verify that a link is safe.",
                self.folder: "Choose where this meeting appears. Top level keeps it outside "
                             "a folder.",
            },
            "This window creates or edits one meeting. Choose OK to save or Cancel to leave "
            "the library unchanged. F1 never saves or clears your current entries.",
            title="Meeting Help",
        )
        if meeting is None:
            self._context_help_topics[self.clipboard_status] = (
                "Read the clipboard suggestion status here. You can always type or paste "
                "a link manually. Press F6 to focus this status."
            )
            self.Bind(wx.EVT_CHAR_HOOK, self._on_clipboard_key)
            self.Bind(wx.EVT_WINDOW_DESTROY, self._on_clipboard_destroy)
            wx.GetApp().Bind(wx.EVT_ACTIVATE_APP, self._on_clipboard_app_activation)

    def _on_link_changed(self, _event: wx.CommandEvent | None) -> None:
        link = self.url.GetValue()
        self.provider.SetValue(detect_meeting_provider(link) if validate_url(link)
                               else "Not detected")

    def _on_clipboard_key(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_F6 and event.GetModifiers() == wx.MOD_NONE:
            self.clipboard_status.SetFocus()
        else:
            event.Skip()

    def _on_clipboard_destroy(self, event: wx.WindowDestroyEvent) -> None:
        if event.GetEventObject() == self:
            self._dispose_clipboard_events()
        event.Skip()

    def _dispose_clipboard_events(self) -> None:
        if self.meeting is None and not self._clipboard_disposed:
            self._clipboard_disposed = True
            self._clipboard_generation += 1
            wx.GetApp().Unbind(wx.EVT_ACTIVATE_APP, handler=self._on_clipboard_app_activation)

    def Destroy(self) -> bool:
        # Top-level destruction is deferred by wx; invalidate queued work now.
        self._dispose_clipboard_events()
        return super().Destroy()

    def _clipboard_dialog_ready(self) -> bool:
        return (bool(self) and not self._clipboard_disposed and not self.IsBeingDeleted()
                and self.IsShown() and self.IsModal() and self.IsEnabled()
                and not self._clipboard_prompting)

    def _on_clipboard_app_activation(self, event: wx.ActivateEvent) -> None:
        self._clipboard_generation += 1
        if not event.GetActive():
            # A disabled dialog has another modal on top, including F1 help.
            self._clipboard_away = self._clipboard_dialog_ready()
        else:
            away, self._clipboard_away = self._clipboard_away, False
            if away and self._clipboard_dialog_ready():
                wx.CallAfter(self._check_clipboard_on_return, self._clipboard_generation)
        event.Skip()

    def _check_clipboard_on_return(self, generation: int) -> None:
        if (generation != self._clipboard_generation or not self._clipboard_dialog_ready()
                or wx.GetActiveWindow() != self):
            return
        try:
            clipboard = wx.TheClipboard
            if not clipboard or not clipboard.Open():
                raise RuntimeError("Clipboard unavailable")
            try:
                text = ""
                if clipboard.IsSupported(wx.DataFormat(wx.DF_TEXT)):
                    data = wx.TextDataObject()
                    if not clipboard.GetData(data):
                        raise RuntimeError("Clipboard read failed")
                    text = data.GetText()
            finally:
                clipboard.Close()
        except (wx.wxAssertionError, RuntimeError, OSError):
            # Never include platform errors: they can contain sensitive data.
            self.clipboard_status.SetValue(
                "Clipboard unavailable. You can still type or paste the link manually. "
                "Press F6 to read this status."
            )
            return
        self.clipboard_status.SetValue(
            "Clipboard checked. You can also type or paste the link manually. "
            "Press F6 to read this status."
        )
        if not validate_url(text):
            return
        digest = hashlib.sha256(text.encode("utf-8", errors="surrogatepass")).digest()
        if digest == self._clipboard_last_offered:
            return
        self._clipboard_last_offered = digest
        previous = self.url.GetValue()
        message = "A supported link is on the clipboard. Paste it into the meeting link field?"
        if previous:
            message += "\n\nThis will replace the existing text in that field."
        focus = wx.Window.FindFocus()
        self._clipboard_prompting = True
        try:
            answer = wx.MessageBox(
                message, "Paste meeting link?", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self
            )
        finally:
            self._clipboard_prompting = False
        if (self._clipboard_dialog_ready() and wx.GetActiveWindow() == self
                and answer == wx.YES and self.url.GetValue() == previous):
            self.url.SetValue(text.strip())
        if (self._clipboard_dialog_ready() and wx.GetActiveWindow() == self and focus
                and not focus.IsBeingDeleted() and focus.IsEnabled()):
            focus.SetFocus()

    def on_save(self, _event: wx.CommandEvent) -> None:
        name, url = self.name.GetValue(), self.url.GetValue()
        folder_id = self.folder_ids[self.folder.GetSelection()]
        try:
            if self.meeting:
                self.parent_frame.library.edit_meeting(self.meeting["id"], name, url, folder_id)
            else:
                self.parent_frame.library.add_meeting(name, url, folder_id)
        except (ValueError, sqlite3.Error, OSError) as exc:
            wx.MessageBox(str(exc), "Could not save meeting", wx.OK | wx.ICON_ERROR, self)
            return
        self.EndModal(wx.ID_OK)


class FolderDialog(wx.Dialog):
    def __init__(self, parent: MainFrame, folder: dict):
        super().__init__(parent, title="Edit Folder",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.parent_frame = parent
        self.folder = folder
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(self, label="Folder &name:"), 0, wx.ALL, 8)
        self.name = wx.TextCtrl(self, value=folder["name"])
        root.Add(self.name, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        root.Add(wx.StaticText(self, label="&Parent folder:"), 0, wx.ALL, 8)
        candidates = [f for f in parent.folders if parent.can_parent_folder(folder["id"], f["id"])]
        self.folder_ids = [None] + [f["id"] for f in candidates]
        self.parent_choice = wx.Choice(
            self, choices=["Top level"] + [parent.folder_path(f["id"]) for f in candidates]
        )
        index = (self.folder_ids.index(folder["parent_id"])
                 if folder["parent_id"] in self.folder_ids else wx.NOT_FOUND)
        self.parent_choice.SetSelection(index)
        root.Add(self.parent_choice, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        root.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0, wx.EXPAND | wx.ALL, 8)
        self.SetSizerAndFit(root)
        self.SetMinSize(self.FromDIP((480, 210)))
        self.Bind(wx.EVT_BUTTON, self.on_save, id=wx.ID_OK)
        bind_context_help(
            self,
            {
                self.name: "Enter the folder name. Names must be unique within the parent folder.",
                self.parent_choice: "Choose the parent folder, or Top level. A folder cannot be "
                                    "placed inside itself or one of its subfolders.",
            },
            "Rename or move this folder. Its meetings and subfolders stay inside it. "
            "Choose OK to save or Cancel to leave it unchanged.",
            title="Edit Folder Help",
        )
        self.name.SetFocus()

    def on_save(self, _event: wx.CommandEvent) -> None:
        try:
            if self.parent_choice.GetSelection() == wx.NOT_FOUND:
                raise ValueError("Choose an available parent folder before saving.")
            self.parent_frame.library.edit_folder(
                self.folder["id"], self.name.GetValue(),
                self.folder_ids[self.parent_choice.GetSelection()],
            )
        except (ValueError, sqlite3.Error, OSError) as exc:
            wx.MessageBox(str(exc), "Could not save folder", wx.OK | wx.ICON_ERROR, self)
            return
        self.EndModal(wx.ID_OK)


class PreferencesDialog(wx.Dialog):
    def __init__(self, parent: MainFrame):
        super().__init__(parent, title="Preferences",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.parent_frame = parent
        current = parent.preferences
        root = wx.BoxSizer(wx.VERTICAL)
        description = wx.StaticText(
            self, label="The tray icon is optional. Closing to tray keeps the app running."
        )
        root.Add(description, 0, wx.ALL, 10)
        self.tray_enabled = wx.CheckBox(self, label="Enable notification-area &icon")
        self.close_to_tray = wx.CheckBox(self, label="&Close window to tray instead of exiting")
        self.minimize_to_tray = wx.CheckBox(self, label="&Minimize window to tray")
        self.start_at_sign_in = wx.CheckBox(self, label="Start Perspective Meetings at sign-in")
        self.start_at_sign_in.Enable(startup_registration_available())
        self.reminder_notifications = wx.CheckBox(
            self, label="Show an optional Windows notification when a reminder is due"
        )
        self.reminder_notifications.Enable(reminder_notifications_available())
        self.reminder_notifications.SetValue(current.reminder_notifications)
        startup_description = wx.StaticText(
            self,
            label=(
                "This optional per-user Windows Run entry can be removed here. "
                "The app must be running for in-app reminders; portable startup uses "
                "the current executable location, so moving the folder can break it."
            ),
        )
        startup_description.Wrap(self.FromDIP(440))
        notification_description = wx.StaticText(
            self,
            label=(
                "The notification contains no event or meeting details. Windows settings "
                "control delivery; it is not guaranteed. The in-app reminder still appears "
                "while the app is running and the device is awake."
            ),
        )
        notification_description.Wrap(self.FromDIP(440))
        self.tray_enabled.SetValue(current.tray_enabled)
        self.close_to_tray.SetValue(current.close_to_tray)
        self.minimize_to_tray.SetValue(current.minimize_to_tray)
        self.start_at_sign_in.SetValue(current.start_at_sign_in)
        for control in (
            self.tray_enabled, self.close_to_tray, self.minimize_to_tray,
            self.start_at_sign_in, self.reminder_notifications,
        ):
            root.Add(control, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(startup_description, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(notification_description, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        from .date_format import DateFormat, FORMATS

        self.date_format_keys = list(FORMATS)
        root.Add(wx.StaticText(self, label="Calendar date &format:"), 0,
                 wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.date_format = wx.Choice(self, choices=list(FORMATS.values()))
        self.date_format.SetSelection(self.date_format_keys.index(current.date_format))
        root.Add(self.date_format, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        regional = DateFormat("windows")
        regional_note = ("Windows regional short date: " + regional.label
                         + ". Changes apply when calendar windows are reopened.")
        note = wx.StaticText(self, label=regional_note)
        note.Wrap(self.FromDIP(440))
        root.Add(note, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.icloud_account_button = wx.Button(self, label="Manage iCloud &account...")
        self.icloud_account_button.Enable(parent.preferences_path is not None)
        root.Add(self.icloud_account_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(wx.StaticText(self, label="iCloud account changes are saved separately."),
                 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0, wx.EXPAND | wx.ALL, 10)
        self.SetSizerAndFit(root)
        self.SetMinSize(self.FromDIP((520, 390)))
        self.tray_enabled.Bind(wx.EVT_CHECKBOX, self.on_tray_changed)
        self.icloud_account_button.Bind(wx.EVT_BUTTON, self.on_icloud_account)
        self.Bind(wx.EVT_BUTTON, self.on_save, id=wx.ID_OK)
        bind_context_help(
            self,
            {
                self.tray_enabled: "Enable an optional Windows notification-area icon and menu.",
                self.close_to_tray: "When enabled, closing the window hides it instead of exiting. "
                                    "Use File > Exit or the tray menu to quit.",
                self.minimize_to_tray: "When enabled, minimizing hides the window in the tray.",
                self.start_at_sign_in: (
                    "Explicitly create or remove a per-user Windows Run entry. This launches "
                    "the app at sign-in and may make in-app reminders available after sign-in; "
                    "delivery is not guaranteed. Portable entries use the current executable "
                    "path and can stop working if the portable folder is moved."
                ),
                self.reminder_notifications: (
                    "When enabled, request a generic Windows notification when a local "
                    "reminder becomes due. It never includes event titles or links. Windows "
                    "settings control whether it is delivered; the in-app reminder remains "
                    "available while the app is running."
                ),
                self.date_format: (
                    "Choose the date format for calendar entry and display. "
                    + regional_note
                ),
                self.icloud_account_button: "Configure the optional iCloud account and "
                                            "choose whether to save its app-specific password.",
            },
            "Choose optional tray behavior and whether to register this app to start at "
            "sign-in for your Windows user. No startup registration is created unless you "
            "select the option and choose OK. Changes apply only after choosing OK.",
            title="Preferences Help",
        )
        self.on_tray_changed(None)
        self.tray_enabled.SetFocus()

    def on_icloud_account(self, _event) -> None:
        from .icloud_account_ui import open_icloud_account_settings

        self.parent_frame.run_handler(
            lambda: open_icloud_account_settings(self, self.parent_frame.preferences_path.parent)
        )

    def on_tray_changed(self, _event) -> None:
        enabled = self.tray_enabled.GetValue()
        self.close_to_tray.Enable(enabled)
        self.minimize_to_tray.Enable(enabled)
        if not enabled:
            self.close_to_tray.SetValue(False)
            self.minimize_to_tray.SetValue(False)

    def on_save(self, _event) -> None:
        try:
            self.parent_frame.apply_preferences(Preferences(
                tray_enabled=self.tray_enabled.GetValue(),
                close_to_tray=self.close_to_tray.GetValue(),
                minimize_to_tray=self.minimize_to_tray.GetValue(),
                start_at_sign_in=self.start_at_sign_in.GetValue(),
                reminder_notifications=self.reminder_notifications.GetValue(),
                date_format=self.date_format_keys[self.date_format.GetSelection()],
            ))
        except (ValueError, OSError) as exc:
            wx.MessageBox(str(exc), "Could not save preferences", wx.OK | wx.ICON_ERROR, self)
            return
        self.EndModal(wx.ID_OK)


class Palette(wx.Dialog):
    def __init__(self, parent: MainFrame):
        super().__init__(parent, title="Command Palette",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.commands = parent.commands
        self.filtered: list[Command] = []
        self.chosen: Command | None = None
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(self, label="&Search commands:"), 0, wx.ALL, 8)
        self.search = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER)
        root.Add(self.search, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        self.status = wx.StaticText(self, label="")
        root.Add(self.status, 0, wx.EXPAND | wx.ALL, 8)
        root.Add(wx.StaticText(self, label="&Commands:"), 0, wx.LEFT | wx.RIGHT, 8)
        self.results = wx.ListBox(self)
        root.Add(self.results, 1, wx.EXPAND | wx.ALL, 8)
        buttons = self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL)
        root.Add(buttons, 0, wx.EXPAND | wx.ALL, 8)
        self.SetSizer(root)
        self.SetSize(self.FromDIP((650, 450)))
        self.search.Bind(wx.EVT_TEXT, self.refresh)
        self.search.Bind(wx.EVT_TEXT_ENTER, self.accept)
        self.results.Bind(wx.EVT_LISTBOX_DCLICK, self.accept)
        self.Bind(wx.EVT_BUTTON, self.accept, id=wx.ID_OK)
        self.Bind(wx.EVT_CHAR_HOOK, self.on_key)
        set_context_help(
            self,
            {
                self.search: "Search command names, aliases, or keyboard shortcuts. "
                             "Use Down to move to the results.",
                self.results: "Choose a command with the arrow keys, then press Enter. "
                              "Unavailable commands explain what is needed.",
            },
            "The command palette filters available actions. Choose OK or press Enter to run "
            "the selected command; Cancel returns without running one.",
            title="Command Palette Help",
        )
        self.refresh()
        self.search.SetFocus()

    def refresh(self, _event: wx.Event | None = None) -> None:
        self.filtered = [c for c in self.commands if c.matches(self.search.GetValue())]
        labels = []
        for command in self.filtered:
            reason = command.reason()
            label = command.title + (f" — {command.shortcut}" if command.shortcut else "")
            labels.append(label + (f" — unavailable: {reason}" if reason else ""))
        self.results.Set(labels)
        if labels:
            self.results.SetSelection(0)
        self.status.SetLabel(f"{len(labels)} commands. Use arrows to select, Enter to run.")
        self.Layout()

    def on_key(self, event: wx.KeyEvent) -> None:
        if handle_context_help_key(self, event):
            return
        if event.GetKeyCode() == wx.WXK_DOWN and self.search.HasFocus() and self.filtered:
            self.results.SetFocus()
        elif event.GetKeyCode() == wx.WXK_RETURN and self.results.HasFocus():
            self.accept(event)
        else:
            event.Skip()

    def accept(self, _event: wx.Event) -> None:
        index = self.results.GetSelection()
        if index == wx.NOT_FOUND:
            return
        command = self.filtered[index]
        reason = command.reason()
        if reason:
            wx.MessageBox(reason, "Command unavailable", wx.OK | wx.ICON_INFORMATION, self)
            return
        self.chosen = command
        self.EndModal(wx.ID_OK)


class MainFrame(wx.Frame):
    def __init__(
        self, library: Library, database_path: Path | None = None, log_path: Path | None = None
    ):
        super().__init__(None, title="Perspective Meetings", size=(850, 580))
        self.SetIcons(icon_bundle())
        self.library = library
        self.database_path = database_path
        self.log_path = Path(log_path) if log_path is not None else None
        self.preferences_path = database_path.parent / "preferences.json" if database_path else None
        self.preferences = Preferences()
        self.preferences_error = ""
        self.tray = None
        self.test_notification = None
        self.reminder_notification = None
        self.reminder_scheduler = None
        self._exiting = False
        self._focus_before_tray = None
        if self.preferences_path:
            try:
                self.preferences = load_preferences(self.preferences_path)
            except (OSError, ValueError) as exc:
                self.preferences_error = str(exc)
                wx.MessageBox(
                    "Preferences could not be loaded and were not changed. "
                    "Fix or move the preferences file before changing settings.\n" + str(exc),
                    "Preferences unavailable", wx.OK | wx.ICON_ERROR, self,
                )
        self.folders: list[dict] = []
        self.records: list[dict] = []
        self.folder_keys: list[str] = []
        self.child_folder_ids: list[str] = []
        self.commands: list[Command] = []
        self.menu_items: list[tuple[wx.MenuItem, Command]] = []
        panel = wx.Panel(self)
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(panel, label="&Location:"), 0, wx.ALL, 8)
        self.location = wx.Choice(panel)
        root.Add(self.location, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        root.Add(wx.StaticText(panel, label="&Search meetings and folders:"), 0, wx.ALL, 8)
        self.search = wx.TextCtrl(panel)
        root.Add(self.search, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        root.Add(wx.StaticText(panel, label="Subfolde&rs (Enter to open):"), 0, wx.ALL, 8)
        self.child_folders = wx.ListBox(panel)
        root.Add(self.child_folders, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        folder_buttons = wx.BoxSizer(wx.HORIZONTAL)
        self.open_folder_button = wx.Button(panel, label="&Open Folder")
        self.up_folder_button = wx.Button(panel, label="Go &Up One Level")
        self.open_folder_button.Bind(wx.EVT_BUTTON, lambda _e: self.run_handler(self.open_child_folder))
        self.up_folder_button.Bind(wx.EVT_BUTTON, lambda _e: self.run_handler(self.parent_folder))
        folder_buttons.Add(self.open_folder_button, 0, wx.RIGHT, 8)
        folder_buttons.Add(self.up_folder_button)
        root.Add(folder_buttons, 0, wx.ALL, 8)
        root.Add(wx.StaticText(panel, label="Meet&ings (Enter for details):"), 0, wx.ALL, 8)
        self.list = wx.ListBox(panel)
        root.Add(self.list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        self.action_buttons = {}
        for label, handler in [("&New Meeting", self.new_meeting), ("&Details", self.details),
                               ("&Join Meeting", self.join)]:
            button = wx.Button(panel, label=label)
            button.Bind(wx.EVT_BUTTON, lambda _e, h=handler: self.run_handler(h))
            self.action_buttons[handler.__name__] = button
            buttons.Add(button, 0, wx.RIGHT, 8)
        root.Add(buttons, 0, wx.ALL, 8)
        panel.SetSizer(root)
        self.CreateStatusBar()
        self.make_menus()
        self.location.Bind(wx.EVT_CHOICE, lambda _e: self.refresh())
        self.search.Bind(wx.EVT_TEXT, lambda _e: self.refresh())
        self.list.Bind(wx.EVT_LISTBOX, lambda _e: self.update_meeting_actions())
        self.list.Bind(wx.EVT_LISTBOX_DCLICK, lambda _e: self.run_handler(self.details))
        self.list.Bind(wx.EVT_CHAR_HOOK, self.on_list_key)
        self.list.Bind(wx.EVT_CONTEXT_MENU, self.context_menu)
        self.child_folders.Bind(wx.EVT_LISTBOX_DCLICK, lambda _e: self.run_handler(self.open_child_folder))
        self.child_folders.Bind(wx.EVT_CHAR_HOOK, self.on_folder_key)
        self.child_folders.Bind(wx.EVT_CONTEXT_MENU, self.folder_context_menu)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        self.Bind(wx.EVT_ICONIZE, self.on_iconize)
        self.refresh_locations()
        self.refresh()
        self.list.SetFocus()
        if self.preferences.tray_enabled:
            try:
                from .tray import AppTray
                self.tray = AppTray(self)
            except (OSError, RuntimeError) as exc:
                wx.MessageBox(
                    f"The tray icon is unavailable. The window will remain accessible.\n{exc}",
                    "Tray unavailable", wx.OK | wx.ICON_WARNING, self,
                )
        bind_context_help(
            self,
            {
                self.location: "Choose All Meetings, Top level, Trash, or a folder to filter "
                               "the meeting list.",
                self.search: "Filter meetings by meeting name or folder path. Clear the field "
                             "to remove the search filter.",
                self.list: "Use the arrow keys to select a meeting. Enter or Details opens "
                           "its information; Join Meeting explicitly opens its link.",
                self.child_folders: "Choose a direct subfolder and press Enter to open it. "
                                    "Use the context menu to edit or delete it. "
                                    "The Location list also shows full folder paths.",
                self.open_folder_button: "Open the selected subfolder.",
                self.up_folder_button: "Go to the current folder's parent, or the top level.",
                self.action_buttons["new_meeting"]: "Create a meeting by entering its name, "
                                                    "complete link, and optional folder.",
                self.action_buttons["details"]: "Show the selected meeting's details. This "
                                                "does not open its link.",
                self.action_buttons["join"]: "Open the selected meeting link with its "
                                             "registered Windows handler. Links may contain passwords.",
            },
            "Perspective Meetings main window. Use Location and Search to find meetings, "
            "then select one for Details or Join Meeting. Open Help > User Guide for the full "
            "offline guide and keyboard shortcuts, or Help > What's New for current features "
            "and limitations.",
            title="Perspective Meetings Help",
        )

    def register(self, menu: wx.Menu, title: str, label: str, handler,
                 shortcut: str = "", aliases: str = "", reason=lambda: "") -> None:
        command = Command(title, label, handler, shortcut, aliases, reason)
        self.commands.append(command)
        item = menu.Append(wx.ID_ANY, label + (f"\t{shortcut}" if shortcut else ""))
        self.menu_items.append((item, command))
        self.Bind(wx.EVT_MENU, lambda _e, c=command: self.execute(c), item)
        self.Bind(wx.EVT_UPDATE_UI, lambda e, c=command: e.Enable(not c.reason()), item)

    def make_menus(self) -> None:
        bar = wx.MenuBar()
        file = wx.Menu()
        self.register(file, "New Meeting", "&New Meeting", self.new_meeting, "Ctrl+N", "add")
        self.register(file, "New Folder", "New &Folder", self.new_folder, "Ctrl+Shift+N", "add")
        self.register(file, "Import Meetings", "&Import Meetings", self.import_meetings,
                      aliases="transfer json")
        self.register(file, "Export Meetings", "&Export Meetings", self.export_meetings,
                      aliases="share transfer json iphone")
        self.register(file, "Back Up Library", "&Back Up Library", self.backup)
        self.register(file, "Restore Backup", "&Restore Backup", self.restore_backup,
                      aliases="recover database")
        self.register(file, "Preferences", "&Preferences", self.show_preferences, "Ctrl+,",
                      aliases="settings options", reason=self.preferences_reason)
        file.AppendSeparator()
        self.register(file, "Exit", "E&xit", self.exit_app, "Ctrl+Q", "quit")
        bar.Append(file, "&File")
        edit = wx.Menu()
        self.register(edit, "Edit Meeting", "&Edit Meeting", self.edit_meeting, "Ctrl+E",
                      reason=self.active_reason)
        self.register(edit, "Move Meeting", "&Move Meeting", self.move_meeting,
                      reason=self.active_reason)
        self.register(edit, "Copy Meeting Link", "&Copy Meeting Link", self.copy_link,
                      reason=self.active_reason)
        self.register(edit, "Delete Meeting", "&Delete Meeting", self.delete_meeting,
                      reason=self.active_reason)
        self.register(edit, "Restore Meeting", "&Restore Meeting", self.restore_meeting,
                      reason=self.trashed_reason)
        self.register(edit, "Edit Current Folder", "Edit Current F&older", self.edit_folder,
                      aliases="rename move parent subfolder", reason=self.folder_reason)
        self.register(edit, "Delete Current Folder", "Delete Current &Folder", self.delete_folder,
                      reason=self.folder_reason)
        self.register(edit, "Edit Selected Subfolder", "Edit Selected S&ubfolder",
                      self.edit_child_folder, aliases="rename move folder",
                      reason=self.child_folder_reason)
        self.register(edit, "Delete Selected Subfolder", "De&lete Selected Subfolder",
                      self.delete_child_folder, reason=self.child_folder_reason)
        bar.Append(edit, "&Edit")
        view = wx.Menu()
        self.register(view, "All Meetings", "&All Meetings", lambda: self.select_location("all"))
        self.register(view, "Top-level Meetings", "Top-&level Meetings",
                      lambda: self.select_location("root"))
        self.register(view, "Trash", "&Trash", lambda: self.select_location("trash"))
        self.register(view, "Open Selected Subfolder", "Open Sub&folder", self.open_child_folder,
                      aliases="navigate child", reason=self.child_folder_reason)
        self.register(view, "Go Up One Level", "Go &Up One Level", self.parent_folder,
                      aliases="parent folder", reason=self.folder_reason)
        self.register(view, "Refresh", "&Refresh", self.reload, "F5")
        self.register(view, "Read Status", "Read &Status", self.read_status, "F6")
        for title, label, source in (
            ("Show Local Calendar", "Show Local Cale&ndar", "Local"),
            ("Show iCloud Calendar", "Show &iCloud Calendar", "iCloud"),
            ("Show Combined Calendar", "Show &Combined Calendar", "Combined"),
        ):
            self.register(view, title, label,
                          lambda selected=source: self.open_calendar_source(selected),
                          reason=lambda: "" if self.database_path else "Calendar storage is unavailable.")
        bar.Append(view, "&View")
        meeting = wx.Menu()
        self.register(meeting, "Meeting Details", "Meeting &Details", self.details,
                      reason=self.selected_reason)
        self.register(meeting, "Join Meeting", "&Join Meeting", self.join, "Ctrl+J",
                      aliases="open launch", reason=self.join_reason)
        self.register(
            meeting, "Export Calendar Event (.ics)", "Export Calendar &Event (.ics)",
            self.export_calendar_event, aliases="ics calendar export event",
            reason=self.active_reason,
        )
        self.register(
            meeting, "Export Selected Meeting", "Export Selected &Meeting",
            self.export_selected_meeting, aliases="export meeting json",
            reason=self.active_reason,
        )
        self.register(
            meeting, "Create Local Calendar Event from Selected Meeting",
            "Create &Local Calendar Event from Selected Meeting...",
            self.schedule_selected_meeting,
            aliases="schedule selected meeting reminder calendar",
            reason=self.schedule_selected_reason,
        )
        self.register(
            meeting, "Create iCloud Calendar Event from Selected Meeting",
            "Create &iCloud Calendar Event from Selected Meeting...",
            self.schedule_selected_icloud_meeting,
            aliases="apple icloud schedule selected meeting invite",
            reason=self.active_reason,
        )
        bar.Append(meeting, "&Meeting")
        calendar = wx.Menu()
        self.register(calendar, "Open Calendar", "&Open Local Calendar",
                      self.open_calendar, "Ctrl+Shift+C", "agenda events local calendar",
                      reason=lambda: "" if self.database_path else "Calendar storage is unavailable.")
        self.register(calendar, "Local Reminders", "&Manage Local Reminders", self.open_reminders,
                      aliases="snooze dismiss",
                      reason=lambda: "" if self.database_path else "Calendar storage is unavailable.")
        self.register(calendar, "iCloud Calendar", "Open iCloud &Calendar (Experimental)...",
                      self.open_icloud, aliases="apple caldav connect events")
        if features.SHOW_REMOTE_CALENDARS:
            self.register(calendar, "Outlook Calendar", "&Outlook Calendar", self.open_outlook,
                          aliases="microsoft graph account",
                          reason=lambda: "" if self.database_path else "Account storage is unavailable.")
            self.register(calendar, "Google Calendar", "&Google Calendar", self.open_google,
                          aliases="google read only events",
                          reason=lambda: "" if self.database_path else "Account storage is unavailable.")
        bar.Append(calendar, "&Calendar")
        contacts = wx.Menu()
        self.register(contacts, "iCloud Contacts", "Open iCloud &Contacts (Experimental)...",
                      self.open_icloud_contacts, aliases="apple carddav address book")
        bar.Append(contacts, "Cont&acts")
        tools = wx.Menu()
        self.register(tools, "Command Palette", "&Command Palette", self.palette, "Ctrl+Shift+P",
                      "find commands")
        self.register(tools, "Test Notification", "&Test Notification", self.notify_test,
                      aliases="windows alerts")
        bar.Append(tools, "&Tools")
        help_menu = wx.Menu()
        self.register(help_menu, "User Guide and Keyboard Shortcuts", "&User Guide",
                      self.help, "F1", "help shortcuts")
        self.register(help_menu, "What's New", "What's &New", self.whats_new,
                      aliases="changes features")
        self.register(help_menu, "Open Project Releases Page", "Open Project &Releases Page...",
                      self.check_releases, "Ctrl+Alt+U",
                      "GitHub changelog website")
        self.register(help_menu, "Check for Updates", "&Check for Updates...",
                      self.check_for_updates, aliases="update updater signed metadata")
        self.register(help_menu, "Report a Problem", "Report a &Problem", self.report_problem,
                      aliases="issue support")
        self.register(help_menu, "About", "&About", self.about)
        self.register(
            help_menu, "Open Log Folder", "Open Log &Folder", self.open_log_folder,
            aliases="diagnostics logs", reason=self.log_folder_reason,
        )
        bar.Append(help_menu, "&Help")
        self.SetMenuBar(bar)

    def execute(self, command: Command) -> None:
        reason = command.reason()
        if reason:
            wx.MessageBox(reason, "Command unavailable", wx.OK | wx.ICON_INFORMATION, self)
            return
        self.run_handler(command.handler)

    def run_handler(self, handler) -> None:
        try:
            handler()
        except (ValueError, sqlite3.Error, OSError) as exc:
            wx.MessageBox(str(exc), "Perspective Meetings", wx.OK | wx.ICON_ERROR, self)

    def folder_path(self, folder_id: str | None) -> str:
        folders = {f["id"]: f for f in self.folders}
        names, seen = [], set()
        while folder_id:
            if folder_id in seen:
                names.append("[cycle]")
                break
            seen.add(folder_id)
            folder = folders.get(folder_id)
            if folder is None:
                names.append("[missing folder]")
                break
            names.append(folder["name"])
            folder_id = folder["parent_id"]
        return " / ".join(reversed(names)) or "Top level"

    def can_parent_folder(self, folder_id: str, candidate_id: str | None) -> bool:
        parents = {folder["id"]: folder["parent_id"] for folder in self.folders}
        seen = set()
        while candidate_id is not None:
            if candidate_id == folder_id or candidate_id in seen or candidate_id not in parents:
                return False
            seen.add(candidate_id)
            candidate_id = parents[candidate_id]
        return True

    def refresh_locations(self, selected: str | None = None) -> None:
        if selected is None and self.location.GetSelection() != wx.NOT_FOUND:
            selected = self.folder_keys[self.location.GetSelection()]
        self.folders = self.library.list_folders()
        self.folder_keys = ["all", "root", "trash"] + [f["id"] for f in self.folders]
        self.location.Set(["All Meetings", "Top level", "Trash"] +
                          [self.folder_path(f["id"]) for f in self.folders])
        self.location.SetSelection(self.folder_keys.index(selected) if selected in self.folder_keys else 0)

    def current_key(self) -> str:
        return self.folder_keys[self.location.GetSelection()]

    def current_folder(self) -> str | None:
        key = self.current_key()
        return None if key in ("all", "root", "trash") else key

    def select_location(self, key: str) -> None:
        self.location.SetSelection(self.folder_keys.index(key))
        self.refresh()
        self.list.SetFocus()

    def refresh(self, selected_id: str | None = None) -> None:
        if selected_id is None and self.list.GetSelection() != wx.NOT_FOUND:
            selected_id = self.records[self.list.GetSelection()]["id"]
        key = self.current_key()
        query = self.search.GetValue()
        selected_folder = self.child_folders.GetSelection()
        selected_folder_id = (self.child_folder_ids[selected_folder]
                              if selected_folder != wx.NOT_FOUND
                              and selected_folder < len(self.child_folder_ids) else None)
        if key == "trash":
            children = []
        else:
            parent_id = None if key in ("all", "root") else key
            folder_ids = {folder["id"] for folder in self.folders}
            children = [
                folder for folder in self.folders
                if folder["parent_id"] == parent_id
                or (parent_id is None and folder["parent_id"] not in folder_ids)
            ]
        self.child_folder_ids = [folder["id"] for folder in children]
        self.child_folders.Set([folder["name"] for folder in children])
        if children:
            index = (self.child_folder_ids.index(selected_folder_id)
                     if selected_folder_id in self.child_folder_ids else 0)
            self.child_folders.SetSelection(index)
        self.open_folder_button.Enable(bool(children))
        self.up_folder_button.Enable(self.current_folder() is not None)
        if key == "trash":
            records = [r for r in self.library.list_meetings(include_deleted=True) if r["deleted"]]
            if query:
                needle = query.casefold()
                records = [r for r in records if needle in r["name"].casefold()]
        else:
            records = self.library.search(query)
            if key == "root":
                records = [r for r in records if r["folder_id"] is None]
            elif key != "all":
                records = [r for r in records if r["folder_id"] == key]
        self.records = records
        self.list.Set([f'{r["name"]} — {self.folder_path(r["folder_id"])}' for r in records])
        index = next((i for i, r in enumerate(records) if r["id"] == selected_id), 0)
        if records:
            self.list.SetSelection(index)
        self.update_meeting_actions()
        self.SetStatusText(f"{self.location.GetStringSelection()}: {len(records)} meeting(s), "
                           f"{len(children)} subfolder(s)")

    def update_meeting_actions(self) -> None:
        self.action_buttons["details"].Enable(not self.selected_reason())
        self.action_buttons["join"].Enable(not self.join_reason())

    def reload(self) -> None:
        self.refresh_locations()
        self.refresh()

    def selected(self) -> dict | None:
        index = self.list.GetSelection()
        return self.records[index] if index != wx.NOT_FOUND and index < len(self.records) else None

    def selected_reason(self) -> str:
        return "" if self.selected() else "Select a meeting first."

    def active_reason(self) -> str:
        record = self.selected()
        if not record:
            return "Select a meeting first."
        return "Restore this meeting from Trash first." if record["deleted"] else ""

    def schedule_selected_reason(self) -> str:
        reason = self.active_reason()
        if reason:
            return reason
        if self.database_path is None:
            return "Local calendar storage is unavailable."
        return ""

    def trashed_reason(self) -> str:
        record = self.selected()
        return "" if record and record["deleted"] else "Select a meeting in Trash."

    def join_reason(self) -> str:
        reason = self.active_reason()
        if reason:
            return reason
        return "" if validate_url(self.selected()["url"]) else "Edit the invalid meeting link first."

    def folder_reason(self) -> str:
        return "" if self.current_folder() else "Select a folder in Location first."

    def preferences_reason(self) -> str:
        if not self.preferences_path:
            return "Preferences storage is unavailable."
        return "Preferences could not be loaded; fix the preferences file first." if self.preferences_error else ""

    def child_folder_reason(self) -> str:
        index = self.child_folders.GetSelection()
        return "" if 0 <= index < len(self.child_folder_ids) else "Select a subfolder first."

    def new_meeting(self) -> None:
        with MeetingDialog(self) as dialog:
            if dialog.ShowModal() == wx.ID_OK:
                self.refresh()

    def edit_meeting(self) -> None:
        if self.active_reason():
            return
        record = self.selected()
        with MeetingDialog(self, record) as dialog:
            if dialog.ShowModal() == wx.ID_OK:
                self.refresh(record["id"])

    def new_folder(self) -> None:
        with wx.TextEntryDialog(self, "Folder name:", "New Folder") as dialog:
            bind_context_help(
                dialog, {},
                "Enter a folder name and choose OK to create it in the selected folder, "
                "or at the top level if no folder is selected. Cancel leaves it unchanged.",
                title="New Folder Help",
            )
            while dialog.ShowModal() == wx.ID_OK:
                try:
                    folder_id = self.library.add_folder(dialog.GetValue(), self.current_folder())
                except (ValueError, sqlite3.Error, OSError) as exc:
                    wx.MessageBox(str(exc), "Could not create folder", wx.OK | wx.ICON_ERROR, dialog)
                    continue
                self.refresh_locations(folder_id)
                self.refresh()
                break

    def edit_folder(self) -> None:
        folder_id = self.current_folder()
        if folder_id is None:
            return
        self.edit_folder_id(folder_id)

    def edit_child_folder(self) -> None:
        if self.child_folder_reason():
            return
        self.edit_folder_id(self.child_folder_ids[self.child_folders.GetSelection()])

    def edit_folder_id(self, folder_id: str) -> None:
        folder = next((f for f in self.folders if f["id"] == folder_id), None)
        if folder is None:
            raise ValueError("The selected folder no longer exists. Refresh and try again.")
        with FolderDialog(self, folder) as dialog:
            if dialog.ShowModal() == wx.ID_OK:
                self.refresh_locations()
                self.refresh()

    def open_child_folder(self) -> None:
        index = self.child_folders.GetSelection()
        if index == wx.NOT_FOUND or index >= len(self.child_folder_ids):
            raise ValueError("Select a subfolder first.")
        self.select_location(self.child_folder_ids[index])
        if self.child_folder_ids:
            self.child_folders.SetFocus()

    def parent_folder(self) -> None:
        folder_id = self.current_folder()
        if folder_id is None:
            return
        folder = next((f for f in self.folders if f["id"] == folder_id), None)
        parent_id = folder["parent_id"] if folder else None
        self.select_location(parent_id if parent_id in self.folder_keys else "root")
        self.child_folders.SetFocus()

    def delete_folder(self) -> None:
        folder_id = self.current_folder()
        if folder_id is None:
            return
        self.delete_folder_id(folder_id)

    def delete_child_folder(self) -> None:
        if self.child_folder_reason():
            return
        self.delete_folder_id(self.child_folder_ids[self.child_folders.GetSelection()])

    def delete_folder_id(self, folder_id: str) -> None:
        folder = next((f for f in self.folders if f["id"] == folder_id), None)
        if folder is None:
            raise ValueError("The selected folder no longer exists. Refresh and try again.")
        if wx.MessageBox(f'Delete "{folder["name"]}"? Its meetings and child folders move '
                         "to its parent.",
                         "Delete Folder", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self) == wx.YES:
            current = self.current_key()
            self.library.delete_folder(folder_id)
            if current == folder_id:
                current = folder["parent_id"] or "root"
            self.refresh_locations(current)
            self.refresh()

    def move_meeting(self) -> None:
        if self.active_reason():
            return
        record = self.selected()
        ids = [None] + [f["id"] for f in self.folders]
        choices = ["Top level"] + [self.folder_path(f["id"]) for f in self.folders]
        with wx.SingleChoiceDialog(self, "Choose a destination:", "Move Meeting", choices) as dialog:
            bind_context_help(
                dialog, {},
                "Choose the destination folder and select OK to move the meeting. "
                "Choose Cancel to leave it where it is.",
                title="Move Meeting Help",
            )
            if dialog.ShowModal() == wx.ID_OK:
                self.library.edit_meeting(record["id"], record["name"], record["url"],
                                          ids[dialog.GetSelection()])
                self.refresh(record["id"])

    def delete_meeting(self) -> None:
        if self.active_reason():
            return
        record = self.selected()
        if wx.MessageBox(f'Move "{record["name"]}" to Trash?', "Delete Meeting",
                         wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self) == wx.YES:
            self.library.delete_meeting(record["id"])
            self.refresh()

    def restore_meeting(self) -> None:
        if self.trashed_reason():
            return
        self.library.restore_meeting(self.selected()["id"])
        self.refresh()

    def details(self) -> None:
        record = self.selected()
        if not record:
            wx.MessageBox("Select a meeting first.", "Meeting Details", wx.OK, self)
            return
        provider = detect_meeting_provider(record["url"])
        wx.MessageBox(f'{record["name"]}\nFolder: {self.folder_path(record["folder_id"])}\n'
                      f'Meeting type: {provider}\n'
                      f'Link: {record["url"]}\n\nLinks may contain passwords.',
                      "Meeting Details", wx.OK | wx.ICON_INFORMATION, self)

    def join(self) -> None:
        reason = self.join_reason()
        if reason:
            wx.MessageBox(reason, "Cannot join", wx.OK | wx.ICON_INFORMATION, self)
            return
        selected_id = self.selected()["id"]
        record = next((r for r in self.library.list_meetings() if r["id"] == selected_id), None)
        if not record or not validate_url(record["url"]):
            self.reload()
            wx.MessageBox("The meeting was deleted or its link is no longer valid.",
                          "Cannot join", wx.OK | wx.ICON_INFORMATION, self)
            return
        os.startfile(record["url"].strip())

    def copy_link(self) -> None:
        if self.active_reason():
            return
        if wx.MessageBox("The link may contain a password. Copy it to the clipboard?",
                         "Copy Meeting Link", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING,
                         self) != wx.YES:
            return
        if not wx.TheClipboard.Open():
            raise OSError("Could not open the clipboard. Please try again.")
        try:
            if not wx.TheClipboard.SetData(wx.TextDataObject(self.selected()["url"])):
                raise OSError("Could not copy the meeting link.")
        finally:
            wx.TheClipboard.Close()
        self.SetStatusText("Meeting link copied. It may contain a password.")

    def backup(self) -> None:
        if wx.MessageBox("This backup contains private meeting links and is not encrypted. "
                         "Local calendar events are not included. Continue?",
                         "Back Up Library", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING,
                         self) != wx.YES:
            return
        with wx.FileDialog(self, "Save backup", wildcard="SQLite database (*.sqlite3)|*.sqlite3",
                           defaultFile="perspective-backup.sqlite3",
                           style=wx.FD_SAVE) as dialog:
            if dialog.ShowModal() == wx.ID_OK:
                destination = Path(dialog.GetPath())
                if destination.exists():
                    raise ValueError("Choose a new backup file; existing files are not overwritten.")
                self.library.backup(destination)
                self.SetStatusText("Backup saved. Keep it private.")

    def restore_backup(self) -> None:
        with wx.FileDialog(self, "Choose meeting-library backup",
                           wildcard="SQLite database (*.sqlite3)|*.sqlite3",
                           style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            source = Path(dialog.GetPath())
        if wx.MessageBox(
            "Restore this meeting-library backup? This replaces all current meetings and "
            "folders, including Trash. Local calendar events are not affected. "
            "Create a current backup first if you need to keep them.",
            "Restore Backup", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        ) != wx.YES:
            return
        self.library.restore_backup(source)
        self.reload()
        self.SetStatusText("Meeting library restored from backup.")
        wx.MessageBox("Meeting library restored.", "Restore complete",
                      wx.OK | wx.ICON_INFORMATION, self)

    def import_meetings(self) -> None:
        from .transfer import import_archive, prepare_import, preview_import

        with wx.FileDialog(self, "Import Perspective Meetings JSON",
                           wildcard="JSON files (*.json)|*.json",
                           style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            path = Path(dialog.GetPath())
        archive = prepare_import(path)
        preview = preview_import(self.library, archive)
        if wx.MessageBox(
            f'Meetings to add: {preview["meetings_added"]}.\n'
            f'Already saved or in Trash: {preview["meetings_skipped"]}.\n'
            f'Folders to add: {preview["folders_added"]}.\n\n'
            "Existing meetings and folders will be kept. Import this file?",
            "Import Meetings", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self,
        ) != wx.YES:
            return
        result = import_archive(self.library, archive)
        self.reload()
        message = (f'Meetings added: {result["meetings_added"]}. '
                   f'Already saved or in Trash: {result["meetings_skipped"]}. '
                   f'Folders added: {result["folders_added"]}.')
        self.SetStatusText(message)
        wx.MessageBox(message, "Import complete", wx.OK | wx.ICON_INFORMATION, self)

    def export_meetings(self) -> None:
        from .transfer import export_file

        if wx.MessageBox(
            "Export all active meetings and folders? Links may contain passwords. "
            "The JSON file is not encrypted; keep it private.",
            "Export Meetings", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        ) != wx.YES:
            return
        with wx.FileDialog(self, "Export Perspective Meetings JSON",
                           wildcard="JSON files (*.json)|*.json",
                           defaultFile="perspective-meetings.json", style=wx.FD_SAVE) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            destination = Path(dialog.GetPath())
        export_file(self.library, destination)
        self.SetStatusText("Meetings exported. Keep the file private.")
        wx.MessageBox("Meetings exported. Keep the file private.",
                      "Export complete", wx.OK | wx.ICON_INFORMATION, self)

    def export_selected_meeting(self) -> None:
        _record_diagnostic_event("meeting_export", status="started")
        try:
            selected = self.selected()
            if selected is None or self.active_reason():
                raise ValueError(self.active_reason() or "Select a meeting first.")
            meeting_id = selected["id"]
            self._current_active_meeting(meeting_id)
            if wx.MessageBox(
                "Export the selected meeting? Its full link may contain a password. "
                "The JSON file is not encrypted; keep it private.",
                "Export Selected Meeting", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
            ) != wx.YES:
                _record_diagnostic_event("meeting_export", status="cancelled")
                return
            with wx.FileDialog(
                self, "Export Selected Perspective Meeting",
                wildcard="JSON files (*.json)|*.json",
                defaultFile="perspective-meeting.json", style=wx.FD_SAVE,
            ) as dialog:
                if dialog.ShowModal() != wx.ID_OK:
                    _record_diagnostic_event("meeting_export", status="cancelled")
                    return
                destination = Path(dialog.GetPath())
            self._current_active_meeting(meeting_id)
            from .transfer import export_file

            export_file(self.library, destination, meeting_ids=[meeting_id])
            self.SetStatusText("Selected meeting exported. Keep the file private.")
            wx.MessageBox(
                "Selected meeting exported. Keep the file private.",
                "Export complete", wx.OK | wx.ICON_INFORMATION, self,
            )
        except (OSError, ValueError, sqlite3.Error):
            _record_diagnostic_event("meeting_export", status="failed")
            raise
        _record_diagnostic_event("meeting_export", status="success")

    def _current_active_meeting(self, meeting_id: str) -> dict:
        record = next(
            (row for row in self.library.list_meetings(include_deleted=True)
             if row["id"] == meeting_id),
            None,
        )
        if record is None or record["deleted"]:
            raise ValueError("The selected meeting is no longer available. Refresh and select it again.")
        return record

    def palette(self) -> None:
        focus = wx.Window.FindFocus()
        with Palette(self) as dialog:
            dialog.ShowModal()
            command = dialog.chosen
        if focus:
            focus.SetFocus()
        if command:
            self.execute(command)

    def show_preferences(self) -> None:
        reason = self.preferences_reason()
        if reason:
            raise ValueError(reason)
        with PreferencesDialog(self) as dialog:
            dialog.ShowModal()

    def notify_test(self) -> None:
        if wx.MessageBox(
            "Request a Windows test notification? Delivery depends on Windows notification settings.",
            "Test Notification", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_INFORMATION, self,
        ) != wx.YES:
            return
        from wx.adv import NotificationMessage

        notification = NotificationMessage(
            "Perspective Meetings", "This is a test notification.", parent=self
        )
        if not notification.Show():
            raise OSError("Windows could not request the test notification.")
        self.test_notification = notification
        wx.MessageBox(
            "The notification was requested. Windows settings determine whether it is displayed.",
            "Test Notification", wx.OK | wx.ICON_INFORMATION, self,
        )

    def notify_due_reminder(self) -> None:
        if not self.preferences.reminder_notifications:
            return
        try:
            from wx.adv import NotificationMessage

            notification = NotificationMessage(
                "Perspective Meetings",
                "A local reminder is due. Open Perspective Meetings to review it.",
                parent=self,
            )
            if not notification.Show():
                raise OSError("The Windows notification request was declined.")
        except (ImportError, AttributeError, OSError, RuntimeError) as exc:
            raise OSError(
                "The optional Windows notification could not be requested. "
                "The in-app reminder is still available."
            ) from exc
        self.reminder_notification = notification

    def apply_preferences(self, preferences: Preferences) -> None:
        reason = self.preferences_reason()
        if reason:
            raise ValueError(reason)
        candidate = None
        if preferences.tray_enabled and self.tray is None:
            from .tray import AppTray
            candidate = AppTray(self)
        startup_changed = preferences.start_at_sign_in != self.preferences.start_at_sign_in
        startup_snapshot = None
        startup_updated = False
        try:
            if startup_changed:
                startup_snapshot = get_startup_registration()
                set_startup_registration(preferences.start_at_sign_in)
                startup_updated = True
            save_preferences(self.preferences_path, preferences)
        except (OSError, ValueError):
            if candidate is not None:
                candidate.Destroy()
            if startup_updated:
                try:
                    restore_startup_registration(startup_snapshot)
                except OSError as rollback_error:
                    raise OSError(
                        "Could not save preferences, and the previous sign-in startup "
                        "registration could not be restored. Review Preferences before "
                        "changing startup again."
                    ) from rollback_error
            raise
        if not preferences.tray_enabled and self.tray is not None:
            self.tray.Destroy()
            self.tray = None
        elif candidate is not None:
            self.tray = candidate
        self.preferences = preferences
        if self.reminder_scheduler is not None:
            self.reminder_scheduler.on_due = (
                self.notify_due_reminder if preferences.reminder_notifications else None
            )
        self.SetStatusText("Preferences saved.")

    def restore_from_tray(self) -> None:
        self.Show()
        self.Iconize(False)
        self.Raise()
        focus = self._focus_before_tray
        self._focus_before_tray = None
        if focus is not None and not focus.IsBeingDeleted() and focus.IsEnabled():
            focus.SetFocus()
        else:
            self.list.SetFocus()

    def _remember_tray_focus(self) -> None:
        focus = wx.Window.FindFocus()
        if focus is not None and focus is not self:
            self._focus_before_tray = focus

    def open_calendar_from_tray(self) -> None:
        self.restore_from_tray()
        self.run_handler(self.open_calendar)

    def preferences_from_tray(self) -> None:
        self.restore_from_tray()
        self.run_handler(self.show_preferences)

    def reminders_from_tray(self) -> None:
        self.restore_from_tray()
        self.run_handler(self.open_reminders)

    def exit_app(self) -> None:
        self._exiting = True
        self.Close()

    def open_calendar(self) -> None:
        if self.database_path is None:
            raise ValueError("Calendar storage is unavailable.")
        from .calendar_ui import open_calendar

        open_calendar(self, self.database_path)

    def open_calendar_source(self, source: str) -> None:
        if self.database_path is None:
            raise ValueError("Calendar storage is unavailable.")
        from .calendar_ui import open_calendar

        open_calendar(self, self.database_path, initial_source=source)

    def schedule_selected_meeting(self) -> None:
        reason = self.active_reason()
        if reason:
            raise ValueError(reason)
        if self.database_path is None:
            raise ValueError("Calendar storage is unavailable.")
        selected = self.selected()
        if selected is None:
            raise ValueError("Select a meeting first.")
        record = self._current_active_meeting(selected["id"])
        from .calendar_ui import open_calendar

        open_calendar(
            self,
            self.database_path,
            meeting={"name": record["name"], "url": record["url"]},
        )

    def open_reminders(self) -> None:
        if self.database_path is None:
            raise ValueError("Calendar storage is unavailable.")
        from .reminder_ui import open_reminders

        open_reminders(self, self.database_path)

    def open_icloud_setup(self) -> None:
        from .icloud_setup import open_icloud_setup

        open_icloud_setup(self)

    def open_icloud(self) -> None:
        from .icloud_ui import open_icloud

        open_icloud(self)

    def open_icloud_contacts(self) -> None:
        from .icloud_contacts_ui import open_icloud_contacts

        open_icloud_contacts(self)

    def schedule_selected_icloud_meeting(self) -> None:
        reason = self.active_reason()
        if reason:
            raise ValueError(reason)
        selected = self.selected()
        if selected is None:
            raise ValueError("Select a meeting first.")
        record = self._current_active_meeting(selected["id"])
        from .icloud_ui import open_icloud

        open_icloud(self, meeting={"name": record["name"], "url": record["url"]})

    def export_calendar_event(self) -> None:
        reason = self.active_reason()
        if reason:
            raise ValueError(reason)
        from .ics_ui import export_meeting_event

        selected = self.selected()
        if selected is None:
            raise ValueError("Select a meeting first.")
        export_meeting_event(self, self._current_active_meeting(selected["id"]))

    def log_folder_reason(self) -> str:
        return "" if self.log_path else (
            "The diagnostics log folder is unavailable because log creation failed."
        )

    def open_log_folder(self) -> None:
        if self.log_folder_reason():
            raise ValueError(self.log_folder_reason())
        folder = self.log_path.parent
        open_folder = getattr(os, "startfile", None)
        if open_folder is None:
            raise OSError("Opening the diagnostics log folder is unavailable on this system.")
        try:
            open_folder(str(folder))
        except OSError as exc:
            raise OSError("Could not open the diagnostics log folder.") from exc

    def open_outlook(self) -> None:
        if self.database_path is None:
            raise ValueError("Account storage is unavailable.")
        from .outlook_ui import open_outlook

        open_outlook(self, self.database_path.parent, meetings_provider=self.library.list_meetings)

    def open_google(self) -> None:
        if self.database_path is None:
            raise ValueError("Account storage is unavailable.")
        from .google_ui import open_google

        open_google(self, self.database_path.parent)

    def start_reminders(self) -> None:
        if self.database_path is None:
            return
        from .reminder_ui import ReminderScheduler

        try:
            self.reminder_scheduler = ReminderScheduler(
                self,
                self.database_path,
                on_due=self.notify_due_reminder if self.preferences.reminder_notifications else None,
            )
            self.reminder_scheduler.start()
        except (ValueError, sqlite3.Error, OSError, RuntimeError) as exc:
            if self.reminder_scheduler is not None:
                self.reminder_scheduler.stop()
                self.reminder_scheduler = None
            wx.MessageBox(
                f"Local reminders could not start: {exc}",
                "Local reminders", wx.OK | wx.ICON_ERROR, self,
            )

    def read_status(self) -> None:
        wx.MessageBox(self.GetStatusBar().GetStatusText(), "Status", wx.OK, self)

    def help(self) -> None:
        with wx.Dialog(self, title="Perspective Meetings Guide",
                       style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER) as dialog:
            root = wx.BoxSizer(wx.VERTICAL)
            text = wx.TextCtrl(dialog, value=GUIDE, style=wx.TE_MULTILINE | wx.TE_READONLY)
            text.SetName("User guide")
            root.Add(text, 1, wx.EXPAND | wx.ALL, 8)
            root.Add(dialog.CreateStdDialogButtonSizer(wx.OK), 0, wx.EXPAND | wx.ALL, 8)
            dialog.SetSizer(root)
            dialog.SetSize(self.FromDIP((680, 500)))
            bind_context_help(
                dialog,
                {
                    text: "This read-only guide contains offline instructions and keyboard "
                          "shortcuts. F1 does not close the guide.",
                },
                "This is the offline user guide. Read the instructions, then choose OK or "
                "press Escape to return to the application.",
                title="User Guide Help",
            )
            text.SetFocus()
            dialog.ShowModal()

    def whats_new(self) -> None:
        with wx.Dialog(self, title="What's New",
                       style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER) as dialog:
            root = wx.BoxSizer(wx.VERTICAL)
            text = wx.TextCtrl(dialog, value=WHATS_NEW,
                               style=wx.TE_MULTILINE | wx.TE_READONLY)
            root.Add(text, 1, wx.EXPAND | wx.ALL, 8)
            root.Add(dialog.CreateStdDialogButtonSizer(wx.OK), 0, wx.EXPAND | wx.ALL, 8)
            dialog.SetSizer(root)
            dialog.SetSize(self.FromDIP((680, 500)))
            bind_context_help(
                dialog,
                {
                    text: "This offline summary lists implemented features and known "
                          "limitations. It does not check for or install updates.",
                },
                "This is the offline What's New summary. Choose OK or press Escape to return.",
                title="What's New Help",
            )
            text.SetFocus()
            dialog.ShowModal()

    def about(self) -> None:
        wx.MessageBox(f"Perspective Meetings for Windows {__version__}\n"
                      "A local-first meeting link library.\n\n"
                      "Inspired by QUILL's accessible Windows experience.",
                      "About Perspective Meetings", wx.OK | wx.ICON_INFORMATION, self)

    def open_site(self, message: str, url: str) -> None:
        if wx.MessageBox(message, "Open Web Browser",
                         wx.YES_NO | wx.NO_DEFAULT | wx.ICON_INFORMATION, self) != wx.YES:
            return
        if not wx.LaunchDefaultBrowser(url):
            raise OSError("Could not open the web browser.")

    def check_releases(self) -> None:
        self.open_site(
            "Open the project's releases page? This version does not check, verify or install updates.",
            "https://github.com/Techopolis/perspective-meetings/releases",
        )

    def check_for_updates(self) -> None:
        from .updater_ui import open_update_check

        open_update_check(self)

    def report_problem(self) -> None:
        self.open_site(
            "Open the project's issue page? Do not include private meeting links or passwords.",
            "https://github.com/Techopolis/perspective-meetings/issues",
        )

    def on_list_key(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self.run_handler(self.details)
        else:
            event.Skip()

    def on_folder_key(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self.run_handler(self.open_child_folder)
        else:
            event.Skip()

    def context_menu(self, _event: wx.ContextMenuEvent) -> None:
        menu = wx.Menu()
        titles = {"Meeting Details", "Join Meeting", "Edit Meeting", "Move Meeting",
                  "Copy Meeting Link", "Delete Meeting", "Restore Meeting"}
        for command in self.commands:
            if command.title in titles:
                item = menu.Append(wx.ID_ANY, command.title)
                item.Enable(not command.reason())
                menu.Bind(wx.EVT_MENU, lambda _e, c=command: self.execute(c), item)
        self.PopupMenu(menu)
        menu.Destroy()

    def folder_context_menu(self, _event: wx.ContextMenuEvent) -> None:
        menu = wx.Menu()
        titles = {"Open Selected Subfolder", "Edit Selected Subfolder", "Delete Selected Subfolder"}
        for command in self.commands:
            if command.title in titles:
                item = menu.Append(wx.ID_ANY, command.title)
                item.Enable(not command.reason())
                menu.Bind(wx.EVT_MENU, lambda _e, c=command: self.execute(c), item)
        self.PopupMenu(menu)
        menu.Destroy()

    def on_close(self, event: wx.CloseEvent) -> None:
        logging_off = (event.GetEventType() != wx.wxEVT_CLOSE_WINDOW
                       and event.GetLoggingOff())
        if (not self._exiting and not logging_off and self.preferences.close_to_tray
                and self.tray is not None
                and event.CanVeto()):
            self._remember_tray_focus()
            self.Hide()
            event.Veto()
            return
        if self.tray is not None:
            self.tray.Destroy()
            self.tray = None
        if self.reminder_scheduler is not None:
            self.reminder_scheduler.stop()
            self.reminder_scheduler = None
        self.library.close()
        event.Skip()

    def on_iconize(self, event: wx.IconizeEvent) -> None:
        if event.IsIconized() and self.preferences.minimize_to_tray and self.tray is not None:
            self._remember_tray_focus()
            self.Hide()
        event.Skip()


def main() -> None:
    app = wx.App(False)
    log_path = None
    try:
        path = data_path()
        try:
            from .diagnostics import setup_logging

            log_path = setup_logging(path.parent)
            _record_diagnostic_event("app_start", status="started")
        except (OSError, RuntimeError, ValueError):
            wx.MessageBox(
                "The local diagnostics log could not be created. "
                "Live diagnostic logging is unavailable; the application can still run.",
                "Diagnostics unavailable", wx.OK | wx.ICON_WARNING,
            )
        library = Library(path)
    except (OSError, sqlite3.Error, RuntimeError, ValueError) as exc:
        _record_diagnostic_event("app_start", status="failed")
        wx.MessageBox(f"Could not open the meeting library:\n{exc}", "Perspective Meetings",
                      wx.OK | wx.ICON_ERROR)
        sys.exit(1)
    try:
        frame = MainFrame(library, path, log_path)
    except (OSError, sqlite3.Error, RuntimeError, ValueError) as exc:
        _record_diagnostic_event("app_start", status="failed")
        library.close()
        wx.MessageBox(f"Could not start Perspective Meetings:\n{exc}", "Perspective Meetings",
                      wx.OK | wx.ICON_ERROR)
        sys.exit(1)
    frame.Show()
    _record_diagnostic_event("app_start", status="success")
    frame.start_reminders()
    try:
        app.MainLoop()
    finally:
        _record_diagnostic_event("app_exit", status="success")
