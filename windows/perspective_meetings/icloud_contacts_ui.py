"""Accessible, session-only iCloud contacts manager and email address picker.

All network work runs on a background worker; results are delivered to the GUI
thread with ``wx.CallAfter``. Nothing read from iCloud is written to disk.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any

import wx
import wx.lib.scrolledpanel

from .context_help import bind_context_help

# Field kinds the backend reports as editable (compared case-insensitively).
# Anything else is shown read-only and is never included in a save.
EDITABLE_KINDS = frozenset({
    "display name", "note", "email", "phone", "family name", "given name",
    "additional names", "name prefix", "name suffix", "organization",
    "organization unit",
})
LABEL_KINDS = frozenset({"email", "phone"})
REQUIRED_KINDS = frozenset({"display name", "email", "phone"})
MULTILINE_KINDS = frozenset({"note"})
EMAIL_KIND = "email"
_PREVIEW_LIMIT = 200
COLUMNS = {"name": "Name", "emails": "Email addresses", "email_count": "Email count"}
DEFAULT_COLUMNS = list(COLUMNS)


def _preferences_path(parent: wx.Window | None) -> Path | None:
    """Find the application's data folder without inventing a fallback location."""
    window = parent
    while window is not None:
        database = getattr(window, "database_path", None)
        if database is not None:
            return Path(database).parent / "icloud-contacts-view.json"
        data_dir = getattr(window, "data_dir", None)
        if data_dir is not None:
            return Path(data_dir) / "icloud-contacts-view.json"
        window = window.GetParent()
    return None


def _read_preferences(path: Path | None) -> tuple[dict, str]:
    defaults = {"columns": DEFAULT_COLUMNS.copy(), "sort": "name", "descending": False}
    if path is None:
        return defaults, "View settings are session-only: app data folder unavailable."
    try:
        if not path.parent.is_dir():
            return defaults, "View settings are session-only: app data folder unavailable."
        if not path.exists():
            return defaults, "View settings will be saved in the app data folder."
        data = json.loads(path.read_text(encoding="utf-8"))
        columns = data["columns"]
        if (not isinstance(columns, list) or not columns
                or any(not isinstance(key, str) or key not in COLUMNS for key in columns)
                or len(set(columns)) != len(columns)
                or data["sort"] not in COLUMNS
                or type(data["descending"]) is not bool):
            raise ValueError("Invalid view settings")
        # Never retain arbitrary keys from disk.
        return {key: data[key] for key in defaults}, "View settings loaded from the app data folder."
    except (OSError, ValueError, TypeError, KeyError):
        return defaults, "Could not read view settings; defaults are in use for this session."


def _write_preferences(path: Path | None, preferences: dict) -> bool:
    if path is None:
        return False
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         delete=False) as stream:
            temporary = stream.name
            json.dump({key: preferences[key] for key in ("columns", "sort", "descending")},
                      stream)
        os.replace(temporary, path)
        return True
    except OSError:
        return False
    finally:
        if temporary and os.path.exists(temporary):
            try:
                os.unlink(temporary)
            except OSError:
                pass


class ColumnsDialog(wx.Dialog):
    """Choose visible columns and their order using native keyboard controls."""

    def __init__(self, parent, visible):
        super().__init__(parent, title="Contact Columns",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.keys = list(visible) + [key for key in COLUMNS if key not in visible]
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(self, label="&Columns (check to show):"), 0, wx.ALL, 10)
        self.columns = wx.CheckListBox(self, choices=[COLUMNS[key] for key in self.keys])
        for index, key in enumerate(self.keys):
            self.columns.Check(index, key in visible)
        root.Add(self.columns, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
        row = wx.BoxSizer(wx.HORIZONTAL)
        up = wx.Button(self, label="Move &up")
        down = wx.Button(self, label="Move &down")
        row.Add(up, 0, wx.RIGHT, 8)
        row.Add(down)
        root.Add(row, 0, wx.ALL, 10)
        root.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0, wx.ALL | wx.EXPAND, 10)
        self.SetSizerAndFit(root)
        self.SetMinSize(self.FromDIP((360, 280)))
        up.Bind(wx.EVT_BUTTON, lambda event: self._move(-1))
        down.Bind(wx.EVT_BUTTON, lambda event: self._move(1))
        self.Bind(wx.EVT_BUTTON, self._ok, id=wx.ID_OK)
        self.columns.SetSelection(0)
        self.columns.SetFocus()

    def _move(self, direction):
        index = self.columns.GetSelection()
        other = index + direction
        if index == wx.NOT_FOUND or not 0 <= other < len(self.keys):
            return
        checks = [self.columns.IsChecked(i) for i in range(len(self.keys))]
        self.keys[index], self.keys[other] = self.keys[other], self.keys[index]
        checks[index], checks[other] = checks[other], checks[index]
        self.columns.Set([COLUMNS[key] for key in self.keys])
        for i, checked in enumerate(checks):
            self.columns.Check(i, checked)
        self.columns.SetSelection(other)
        self.columns.SetFocus()

    def selected_columns(self):
        return [key for i, key in enumerate(self.keys) if self.columns.IsChecked(i)]

    def _ok(self, _event):
        if not self.selected_columns():
            wx.MessageBox("Show at least one column.", "Contact Columns",
                          wx.OK | wx.ICON_WARNING, self)
            self.columns.SetFocus()
            return
        self.EndModal(wx.ID_OK)

PRIVACY_NOTICE = (
    "Experimental: contact editing has not yet been fully verified with a live iCloud account. "
    "Contacts are read from "
    "iCloud only while this window is open, are kept in memory for this session only and "
    "are never saved on this computer. Changes are sent to iCloud only after you confirm "
    "them, and a contact that changed on iCloud is never overwritten. Photos and other "
    "unsupported fields are not shown for editing and are never changed."
)
PICKER_NOTICE = (
    " Choosing addresses only fills in recipients; no invitations or messages are sent."
)


def _load_backend():
    from . import icloud_contacts
    return icloud_contacts


def _kind(field: Any) -> str:
    return str(field.kind).strip().casefold()


def is_editable(field: Any) -> bool:
    return _kind(field) in EDITABLE_KINDS


def _one_line(text: str, limit: int = _PREVIEW_LIMIT) -> str:
    flat = " ".join(str(text).split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "\u2026"


def _describe(value: str, label: str) -> str:
    shown = _one_line(value) or "(empty)"
    return f"{shown} ({label})" if label else shown


def _deliver_safely(dialog: ContactsDialog, future: Future) -> None:
    """GUI-thread entry point; ignores results for closed or destroyed dialogs."""
    try:
        if not dialog or dialog.closing:
            return
    except RuntimeError:
        return
    dialog._deliver(future)


class ContactsDialog(wx.Dialog):
    """Browse, review and carefully edit iCloud contacts; optionally pick emails."""

    def __init__(self, parent: wx.Window | None, client: Any, *, picker: bool = False,
                 backend: Any = None, executor: Any = None,
                 call_after: Callable[..., Any] | None = None):
        super().__init__(
            parent,
            title="Choose Contacts from iCloud" if picker else "iCloud Contacts",
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.backend = backend if backend is not None else _load_backend()
        self.client = client
        self.picker = picker
        self.preferences_path = _preferences_path(parent)
        self.view_preferences, self.preferences_message = _read_preferences(self.preferences_path)
        self._owns_executor = executor is None
        self.executor = executor or ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="icloud-contacts")
        self._call_after = call_after or wx.CallAfter
        self.future: Future | None = None
        self.callback: Callable[[Any], None] | None = None
        self.busy_kind: str | None = None
        self._refocus = False
        self.closing = False
        self.books: list[Any] = []
        self.book: Any = None
        self.summaries: list[Any] = []
        self.all_summaries: list[Any] = []
        self.contact: Any = None
        self.drafts: dict[int, tuple[str, str]] = {}
        self.needs_reload = False
        self.selected_row: int | None = None
        self.email_choices: list[tuple[str, str]] = []
        self.picked: list[tuple[str, str]] = []
        self.result: list[tuple[str, str]] = []
        self._build()
        self._enable()
        self.on_find_books(None)

    # ----------------------------------------------------------------- layout
    def _label(self, sizer: wx.Sizer, text: str) -> wx.StaticText:
        label = wx.StaticText(self.panel, label=text)
        sizer.Add(label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        return label

    def _build(self) -> None:
        self.panel = panel = wx.lib.scrolledpanel.ScrolledPanel(self)
        root = wx.BoxSizer(wx.VERTICAL)
        notice = PRIVACY_NOTICE + (PICKER_NOTICE if self.picker else "")
        self.notice = wx.StaticText(panel, label=notice)
        self.notice.Wrap(self.FromDIP(700))
        root.Add(self.notice, 0, wx.ALL | wx.EXPAND, 10)

        self._label(root, "&Address book:")
        self.book_choice = wx.Choice(panel)
        root.Add(self.book_choice, 0, wx.ALL | wx.EXPAND, 6)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.refresh_button = wx.Button(panel, label="&Refresh contacts")
        self.find_books_button = wx.Button(panel, label="Find address &books again")
        row.Add(self.refresh_button, 0, wx.RIGHT, 8)
        row.Add(self.find_books_button)
        root.Add(row, 0, wx.LEFT | wx.RIGHT, 10)

        self._label(root, "Search contacts by name or email:")
        self.search_contacts = wx.TextCtrl(panel)
        root.Add(self.search_contacts, 0, wx.ALL | wx.EXPAND, 6)
        self._label(root, "&Contacts:")
        self.contact_list = wx.ListCtrl(panel, size=self.FromDIP((650, 140)),
                                        style=wx.LC_REPORT | wx.LC_SINGLE_SEL)
        root.Add(self.contact_list, 1, wx.ALL | wx.EXPAND, 6)
        self.sort_notice = wx.StaticText(panel, label="")
        root.Add(self.sort_notice, 0, wx.LEFT | wx.RIGHT, 10)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.load_button = wx.Button(panel, label="Load selected co&ntact")
        self.reload_button = wx.Button(panel, label="Rel&oad loaded contact")
        self.columns_button = wx.Button(panel, label="Contact &columns...")
        self.menu_button = wx.Button(panel, label="Contact &actions...")
        row.Add(self.load_button, 0, wx.RIGHT, 8)
        row.Add(self.reload_button)
        root.Add(row, 0, wx.LEFT | wx.RIGHT, 10)
        row = wx.BoxSizer(wx.HORIZONTAL)
        row.Add(self.columns_button, 0, wx.RIGHT, 8)
        row.Add(self.menu_button)
        root.Add(row, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)

        self.loaded_text = wx.StaticText(panel, label="No contact loaded.")
        root.Add(self.loaded_text, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        # Editor controls are created only in the manager, never in the picker.
        self.field_list = self.type_ctrl = self.label_ctrl = self.value_ctrl = None
        self.revert_button = self.save_button = None
        if not self.picker:
            self._build_editor(root, panel)

        self.email_list = self.add_button = self.picked_list = self.remove_button = None
        if self.picker:
            self._label(root, "&Email addresses of the loaded contact (check to choose):")
            self.email_list = wx.CheckListBox(panel, size=self.FromDIP((650, 80)))
            root.Add(self.email_list, 0, wx.ALL | wx.EXPAND, 6)
            self.add_button = wx.Button(panel, label="A&dd checked addresses")
            root.Add(self.add_button, 0, wx.LEFT | wx.RIGHT, 10)
            self._label(root, "Chosen reci&pients:")
            self.picked_list = wx.ListBox(panel, size=self.FromDIP((650, 80)))
            root.Add(self.picked_list, 0, wx.ALL | wx.EXPAND, 6)
            self.remove_button = wx.Button(panel, label="Re&move selected recipient")
            root.Add(self.remove_button, 0, wx.LEFT | wx.RIGHT, 10)

        self.preferences_notice = wx.StaticText(panel, label=self.preferences_message)
        root.Add(self.preferences_notice, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        self._label(root, "Status:")
        self.status = wx.TextCtrl(panel, value="Not started.",
                                  style=wx.TE_READONLY | wx.TE_MULTILINE | wx.TE_NO_VSCROLL,
                                  size=self.FromDIP((-1, 44)))
        root.Add(self.status, 0, wx.ALL | wx.EXPAND, 6)

        buttons = wx.StdDialogButtonSizer()
        self.ok_button = None
        if self.picker:
            self.ok_button = wx.Button(panel, wx.ID_OK, label="&Use chosen addresses")
            buttons.AddButton(self.ok_button)
        self.close_button = wx.Button(panel, wx.ID_CANCEL,
                                      label="Cancel" if self.picker else "Close")
        buttons.AddButton(self.close_button)
        buttons.Realize()
        root.Add(buttons, 0, wx.ALL | wx.EXPAND, 10)
        panel.SetSizer(root)
        panel.SetupScrolling()
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizer(outer)
        self.SetEscapeId(wx.ID_CANCEL)
        self.SetSize(self.FromDIP((760, 860 if self.picker else 740)))
        self.SetMinSize(self.FromDIP((600, 520)))

        self._render_columns()
        bind = self.Bind
        bind(wx.EVT_CHOICE, self.on_book, self.book_choice)
        bind(wx.EVT_TEXT, self.on_search_contacts, self.search_contacts)
        bind(wx.EVT_LIST_ITEM_SELECTED, lambda _e: self._enable(), self.contact_list)
        bind(wx.EVT_LIST_ITEM_DESELECTED, lambda _e: self._enable(), self.contact_list)
        bind(wx.EVT_LIST_ITEM_ACTIVATED, self.on_load, self.contact_list)
        bind(wx.EVT_LIST_COL_CLICK, self.on_column_click, self.contact_list)
        bind(wx.EVT_LIST_ITEM_RIGHT_CLICK, self.on_contact_right_click, self.contact_list)
        bind(wx.EVT_CONTEXT_MENU, self.on_context_menu, self.contact_list)
        if not self.picker:
            bind(wx.EVT_LIST_ITEM_SELECTED, self.on_field_selected, self.field_list)
            bind(wx.EVT_TEXT, self.on_field_edit, self.label_ctrl)
            bind(wx.EVT_TEXT, self.on_field_edit, self.value_ctrl)
            bind(wx.EVT_BUTTON, self.on_revert, self.revert_button)
            bind(wx.EVT_BUTTON, self.on_save, self.save_button)
        for control, handler in (
            (self.refresh_button, self.on_refresh), (self.find_books_button, self.on_find_books),
            (self.load_button, self.on_load), (self.reload_button, self.on_reload),
            (self.columns_button, self.on_columns), (self.menu_button, self.on_context_menu),
            (self.close_button, self.on_close),
        ):
            bind(wx.EVT_BUTTON, handler, control)
        if self.picker:
            bind(wx.EVT_CHECKLISTBOX, lambda _e: self._enable(), self.email_list)
            bind(wx.EVT_LISTBOX, lambda _e: self._enable(), self.picked_list)
            bind(wx.EVT_BUTTON, self.on_add_checked, self.add_button)
            bind(wx.EVT_BUTTON, self.on_remove_picked, self.remove_button)
            bind(wx.EVT_BUTTON, self.on_ok, self.ok_button)
        bind(wx.EVT_CLOSE, self.on_close)
        self._bind_help()

    def _build_editor(self, root, panel):
        self._label(root, "Contact &fields:")
        self.field_list = wx.ListCtrl(panel, size=self.FromDIP((650, 140)),
                                      style=wx.LC_REPORT | wx.LC_SINGLE_SEL)
        for column, (title, width) in enumerate((("Type", 140), ("Label", 110),
                                                 ("Value", 300), ("State", 90))):
            self.field_list.InsertColumn(column, title, width=self.FromDIP(width))
        root.Add(self.field_list, 1, wx.ALL | wx.EXPAND, 6)

        self._label(root, "Field type:")
        self.type_ctrl = wx.TextCtrl(panel, style=wx.TE_READONLY)
        root.Add(self.type_ctrl, 0, wx.ALL | wx.EXPAND, 6)
        self._label(root, "Field &label (email and phone only, for example home or work):")
        self.label_ctrl = wx.TextCtrl(panel)
        root.Add(self.label_ctrl, 0, wx.ALL | wx.EXPAND, 6)
        self._label(root, "Field &value:")
        self.value_ctrl = wx.TextCtrl(panel, style=wx.TE_MULTILINE,
                                      size=self.FromDIP((-1, 60)))
        root.Add(self.value_ctrl, 0, wx.ALL | wx.EXPAND, 6)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.revert_button = wx.Button(panel, label="Rever&t field")
        self.save_button = wx.Button(panel, label="&Save changes...")
        row.Add(self.revert_button, 0, wx.RIGHT, 8)
        row.Add(self.save_button)
        root.Add(row, 0, wx.LEFT | wx.RIGHT, 10)

    def _bind_help(self) -> None:
        topics = {
            self.book_choice: "Choose an iCloud address book. Its contacts are listed automatically.",
            self.refresh_button: "Read the contact list of the chosen address book again.",
            self.find_books_button: "Look up your iCloud address books again.",
            self.contact_list: "Select a contact, then press Enter or Load selected contact "
                               "to read its fields from iCloud. Column headings show the sort "
                               "direction. Use Contact actions or the context menu to sort.",
            self.columns_button: "Choose which contact columns appear and their order.",
            self.menu_button: "Open contact actions, including sorting and copying.",
            self.search_contacts: "Filter the current address book by contact name or email. "
                                  "Clear the search to show all contacts.",
            self.load_button: "Load the selected contact's current fields and version from iCloud.",
            self.reload_button: "Read the loaded contact from iCloud again, discarding unsaved "
                                "edits after confirmation. Required after a conflict.",
            self.field_list: "Editable fields of the loaded contact. Select one to review or "
                             "edit it below. Photos and unsupported fields are not listed.",
            self.type_ctrl: "The kind of the selected field. The kind cannot be changed.",
            self.label_ctrl: "The label of an email address or phone number, such as home or "
                             "work. Other fields have no label.",
            self.value_ctrl: "The value of the selected field. Display name, email and phone "
                             "cannot be empty. Only notes may span several lines.",
            self.revert_button: "Undo your unsaved edits to the selected field.",
            self.save_button: "Review and confirm all changed fields before they are sent to "
                              "iCloud. If the contact changed on iCloud, nothing is saved.",
            self.status: "Progress, results and errors for the current operation.",
            self.close_button: "Close this window once no iCloud operation is running. "
                               "Unsaved edits are discarded after confirmation; contacts "
                               "are not stored locally.",
        }
        if self.picker:
            topics.update({
                self.email_list: "Email addresses of the loaded contact. Check the ones to use, "
                                 "then choose Add checked addresses. Load a contact first.",
                self.add_button: "Add the checked email addresses to the chosen recipients.",
                self.picked_list: "Recipients that will be returned. No invitation is sent.",
                self.remove_button: "Remove the selected recipient from the chosen list.",
                self.ok_button: "Return the chosen addresses. No invitation or message is sent.",
            })
        fallback = (("Choose individual email addresses from your iCloud contacts"
                     if self.picker else "Browse and carefully edit your iCloud contacts") +
                    ". " + PRIVACY_NOTICE + (PICKER_NOTICE if self.picker else ""))
        bind_context_help(self, {key: value for key, value in topics.items() if key is not None},
                          fallback, title="iCloud Contacts Help")
    # -------------------------------------------------------------- utilities
    def _ask(self, message: str, title: str, style: int) -> int:
        return wx.MessageBox(message, title, style, self)

    def _set_status(self, text: str) -> None:
        self.status.ChangeValue(text)

    def _changes(self) -> dict[int, tuple[str, str]]:
        if self.contact is None:
            return {}
        result = {}
        for field in self.contact.fields:
            pair = self.drafts.get(field.index)
            if is_editable(field) and pair is not None and pair != (field.value, field.label):
                result[field.index] = pair
        return result

    def _discard_ok(self) -> bool:
        if not self._changes():
            return True
        name = self.contact.name if self.contact is not None else "this contact"
        return self._ask(f"Discard unsaved changes to \u201c{name}\u201d?", "Unsaved Changes",
                         wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING) == wx.YES

    def _selected_field(self) -> Any:
        if self.contact is None or self.selected_row is None:
            return None
        return self.contact.fields[self.selected_row]

    def _enable(self) -> None:
        idle = self.future is None
        loaded = self.contact is not None
        field = self._selected_field()
        self.book_choice.Enable(idle and bool(self.books))
        self.find_books_button.Enable(idle)
        self.refresh_button.Enable(idle and self.book is not None)
        self.contact_list.Enable(bool(self.summaries))
        self.load_button.Enable(idle and self.contact_list.GetFirstSelected() != wx.NOT_FOUND)
        self.reload_button.Enable(idle and loaded)
        if not self.picker:
            self.field_list.Enable(loaded)
            editable = idle and field is not None and is_editable(field)
            # Read-only text stays enabled so screen readers can still read it.
            self.type_ctrl.Enable(field is not None)
            self.value_ctrl.Enable(field is not None)
            self.value_ctrl.SetEditable(editable)
            self.label_ctrl.Enable(field is not None)
            self.label_ctrl.SetEditable(editable and _kind(field) in LABEL_KINDS)
            self.revert_button.Enable(editable and field.index in self.drafts)
            self.save_button.Enable(idle and loaded and not self.needs_reload
                                    and bool(self._changes()))
        if self.picker:
            self.email_list.Enable(bool(self.email_choices))
            self.add_button.Enable(bool(self.email_list.GetCheckedItems()))
            self.picked_list.Enable(bool(self.picked))
            self.remove_button.Enable(self.picked_list.GetSelection() != wx.NOT_FOUND)
            self.ok_button.Enable(idle and bool(self.picked))

    # ------------------------------------------------------------ async work
    def _start(self, kind: str, work: Callable[[], Any], callback: Callable[[Any], None],
               message: str) -> None:
        focus = wx.Window.FindFocus()
        future = self.executor.submit(work)
        self.future, self.callback, self.busy_kind = future, callback, kind
        self._set_status(message + " Please wait.")
        self._enable()
        # Keep keyboard focus on something readable instead of a disabled button.
        self._refocus = focus is not None and not focus.IsEnabled()
        if self._refocus:
            self.status.SetFocus()
        future.add_done_callback(lambda done: self._call_after(_deliver_safely, self, done))

    def _deliver(self, future: Future) -> None:
        if future is not self.future:
            return
        kind, callback = self.busy_kind, self.callback
        self.future = self.callback = self.busy_kind = None
        failed = True
        try:
            result = future.result()
        except self.backend.ContactsConflict as exc:
            self._on_conflict(exc)
        except self.backend.ContactsError as exc:
            self._on_error(kind, str(exc), uncertain=False)
        except Exception:  # noqa: BLE001 - network/library failures; never show internals
            self._on_error(kind, "", uncertain=True)
        else:
            failed = False
            callback(result)
        self._enable()
        self.panel.Layout()
        if failed:
            wx.Bell()
        refocus, self._refocus = self._refocus, False
        if refocus and self.future is None and not failed:
            target = {"books": self.book_choice, "list": self.contact_list,
                      "load": self.email_list if self.picker else self.field_list,
                      "save": self.field_list}.get(kind)
            if target is not None and target.IsEnabled():
                target.SetFocus()

    def _on_error(self, kind: str | None, message: str, *, uncertain: bool) -> None:
        if kind == "save":
            # Any save failure (HTTP errors, redirects, lost connections) may hide a
            # change that reached iCloud, so never allow a blind retry of the draft.
            self.needs_reload = True
            reason = message if (message and not uncertain) else "Saving failed."
            self._set_status(
                f"{reason} The change may or may not have reached iCloud. Check the contact "
                "in Apple Contacts, then reload it here before saving again. Your edits are "
                "still shown for reference.")
            return
        detail = message or "Could not reach iCloud. Check your connection and try again."
        if kind == "books":
            self._set_books([])
            self._set_status(f"Could not read address books. {detail}")
        elif kind == "list":
            self._set_contacts([])
            self._set_status(f"Could not read contacts. {detail}")
        else:
            self._clear_contact()
            self._set_status(f"Could not load the contact. {detail}")

    def _on_conflict(self, error: Exception) -> None:
        self.needs_reload = True
        choice = self._ask(
            f"{error}\n\nNothing was saved. Choose Yes to reload the current iCloud version "
            "and discard your edits. Choose No to keep your edits on screen for reference; "
            "saving stays blocked until you reload the contact.",
            "Contact Changed on iCloud", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING)
        if choice == wx.YES and self.contact is not None:
            self._load_url(self.contact.url, "Reloading the iCloud version.")
        else:
            self._set_status("Conflict: nothing was saved. Reload the contact before saving; "
                             "your edits are shown for reference only.")

    # ----------------------------------------------------------- address book
    def on_find_books(self, _event: Any) -> None:
        if self.future is not None or not self._discard_ok():
            return
        backend, client = self.backend, self.client
        self._start("books", lambda: backend.discover_books(client), self._books_found,
                    "Finding iCloud address books.")

    def _set_books(self, books: list[Any]) -> None:
        self.books = list(books)
        self.book = None
        self.book_choice.Set([str(book.name) for book in self.books])
        self._set_contacts([])
        self._clear_contact()

    def _books_found(self, books: list[Any]) -> None:
        self._set_books(books)
        if not self.books:
            self._set_status("No iCloud address books were found.")
        elif len(self.books) == 1:
            self.book_choice.SetSelection(0)
            self._choose_book(0)
        else:
            self._set_status(f"Found {len(self.books)} address books. Choose one.")

    def on_book(self, _event: Any) -> None:
        index = self.book_choice.GetSelection()
        if index == wx.NOT_FOUND or self.future is not None:
            return
        if self.book is not None and self.books[index] is self.book:
            return
        if not self._discard_ok():
            previous = self.books.index(self.book) if self.book in self.books else wx.NOT_FOUND
            self.book_choice.SetSelection(previous)
            return
        self._choose_book(index)

    def _choose_book(self, index: int) -> None:
        self.book = self.books[index]
        self._set_contacts([])
        self._clear_contact()
        self._list_contacts()

    def on_refresh(self, _event: Any) -> None:
        if self.future is None and self.book is not None:
            self._list_contacts()

    def _list_contacts(self) -> None:
        backend, client, book = self.backend, self.client, self.book
        self._start("list", lambda: backend.list_contacts(client, book), self._contacts_listed,
                    f"Reading contacts from \u201c{book.name}\u201d.")

    def _set_contacts(self, summaries: list[Any]) -> None:
        self.all_summaries = list(summaries)
        self._filter_contacts()

    def _filter_contacts(self) -> None:
        selected = self._selected_summary()
        selected_url = selected.url if selected is not None else None
        query = self.search_contacts.GetValue().strip().casefold()
        matching = [
            summary for summary in self.all_summaries
            if query in str(summary.name).casefold()
            or any(query in str(email).casefold() for email in summary.emails)
        ]
        key = self.view_preferences["sort"]
        matching.sort(key=lambda s: (str(s.name).casefold(), str(s.url)))
        # Empty names/addresses remain last in either direction.
        present = [s for s in matching if self._sort_value(s, key) != ""]
        missing = [s for s in matching if self._sort_value(s, key) == ""]
        present.sort(key=lambda s: self._sort_value(s, key),
                     reverse=self.view_preferences["descending"])
        self.summaries = present + missing
        self.contact_list.DeleteAllItems()
        for row, summary in enumerate(self.summaries):
            for col, column in enumerate(self.view_preferences["columns"]):
                text = self._column_text(summary, column)
                if col == 0:
                    self.contact_list.InsertItem(row, text)
                else:
                    self.contact_list.SetItem(row, col, text)
            if selected_url is not None and summary.url == selected_url:
                self.contact_list.Select(row)
                self.contact_list.Focus(row)

    @staticmethod
    def _column_text(summary, column):
        if column == "name":
            return str(summary.name) or "(no name)"
        if column == "emails":
            return ", ".join(str(email) for email in summary.emails) or "(no email address)"
        return str(len(summary.emails))

    @staticmethod
    def _sort_value(summary, column):
        if column == "name":
            return str(summary.name).strip().casefold()
        if column == "emails":
            return ", ".join(str(email) for email in summary.emails).strip().casefold()
        return len(summary.emails)

    def _selected_summary(self):
        index = self.contact_list.GetFirstSelected()
        return self.summaries[index] if 0 <= index < len(self.summaries) else None

    def _render_columns(self):
        self.contact_list.ClearAll()
        sort = self.view_preferences["sort"]
        direction = "descending" if self.view_preferences["descending"] else "ascending"
        self.sort_notice.SetLabel(f"Sorted by {COLUMNS[sort]}, {direction}.")
        for index, key in enumerate(self.view_preferences["columns"]):
            title = COLUMNS[key]
            if key == self.view_preferences["sort"]:
                title += " (descending)" if self.view_preferences["descending"] else " (ascending)"
            self.contact_list.InsertColumn(index, title, width=self.FromDIP(
                300 if key == "emails" else 180))

    def _save_view(self):
        saved = _write_preferences(self.preferences_path, self.view_preferences)
        self.preferences_message = ("View settings saved in the app data folder." if saved else
                                    "Could not save view settings; changes are session-only.")
        self.preferences_notice.SetLabel(self.preferences_message)
        self.panel.Layout()

    def _sort_by(self, key, descending):
        self.view_preferences["sort"] = key
        self.view_preferences["descending"] = descending
        # Preserve selection before ClearAll removes the native selection.
        selected = self._selected_summary()
        self._render_columns()
        self._filter_contacts()
        self._restore_selection(selected)
        self._save_view()
        self._set_status(f"Sorted by {COLUMNS[key]}, "
                         f"{'descending' if descending else 'ascending'}.")
        self._enable()

    def _restore_selection(self, selected):
        if selected is not None:
            for index, summary in enumerate(self.summaries):
                if summary.url == selected.url:
                    self.contact_list.Select(index)
                    self.contact_list.Focus(index)
                    break

    def on_column_click(self, event):
        key = self.view_preferences["columns"][event.GetColumn()]
        descending = (not self.view_preferences["descending"]
                      if self.view_preferences["sort"] == key else False)
        self._sort_by(key, descending)

    def on_columns(self, _event):
        with ColumnsDialog(self, self.view_preferences["columns"]) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            selected = self._selected_summary()
            self.view_preferences["columns"] = dialog.selected_columns()
            self._render_columns()
            self._filter_contacts()
            self._restore_selection(selected)
            self._save_view()
            self._enable()

    def on_context_menu(self, _event):
        menu = wx.Menu()
        try:
            def add(target, label, handler, enabled=True):
                item = target.Append(wx.ID_ANY, label)
                item.Enable(enabled)
                target.Bind(wx.EVT_MENU, handler, item)

            selected = self._selected_summary()
            add(menu, "Load selected contact", self.on_load,
                selected is not None and self.future is None)
            add(menu, "Reload loaded contact", self.on_reload,
                self.contact is not None and self.future is None)
            menu.AppendSeparator()
            for descending in (False, True):
                submenu = wx.Menu()
                for key, label in COLUMNS.items():
                    add(submenu, label, lambda event, k=key, d=descending: self._sort_by(k, d))
                menu.AppendSubMenu(submenu, "Sort descending" if descending else "Sort ascending")
            add(menu, "Choose columns...", self.on_columns)
            menu.AppendSeparator()
            add(menu, "Copy name", lambda event: self._copy_selected("name"), selected is not None)
            add(menu, "Copy email addresses", lambda event: self._copy_selected("emails"),
                selected is not None and bool(selected.emails))
            add(menu, "Refresh contacts", self.on_refresh,
                self.book is not None and self.future is None)
            self.PopupMenu(menu)
        finally:
            menu.Destroy()

    def on_contact_right_click(self, event):
        index = event.GetIndex()
        if 0 <= index < len(self.summaries):
            self.contact_list.Select(index)
            self.contact_list.Focus(index)
        self.on_context_menu(event)

    def _copy_selected(self, column):
        summary = self._selected_summary()
        if summary is None:
            return
        text = str(summary.name) if column == "name" else ", ".join(summary.emails)
        if wx.TheClipboard.Open():
            try:
                success = wx.TheClipboard.SetData(wx.TextDataObject(text))
            finally:
                wx.TheClipboard.Close()
        else:
            success = False
        self._set_status("Copied to the clipboard." if success else "Could not open the clipboard.")

    def on_search_contacts(self, _event: Any) -> None:
        self._filter_contacts()
        self._set_status(f"Showing {len(self.summaries)} of {len(self.all_summaries)} contacts.")
        self._enable()

    def _contacts_listed(self, summaries: list[Any]) -> None:
        self._set_contacts(summaries)
        hint = " Load a contact to see its fields" + (
            " and choose its addresses." if self.picker else ".")
        self._set_status(f"{len(self.summaries)} contacts in \u201c{self.book.name}\u201d." +
                         (hint if self.summaries else ""))
    # ---------------------------------------------------------------- contact
    def on_load(self, _event: Any) -> None:
        if self.future is not None:
            return
        index = self.contact_list.GetFirstSelected()
        if index == wx.NOT_FOUND:
            self._set_status("Select a contact first.")
            return
        if not self._discard_ok():
            return
        summary = self.summaries[index]
        self._load_url(summary.url, f"Loading \u201c{summary.name}\u201d.")

    def on_reload(self, _event: Any) -> None:
        if self.future is None and self.contact is not None and self._discard_ok():
            self._load_url(self.contact.url, f"Reloading \u201c{self.contact.name}\u201d.")

    def _load_url(self, url: str, message: str) -> None:
        backend, client = self.backend, self.client
        self._start("load", lambda: backend.load_contact(client, url), self._loaded, message)

    def _clear_contact(self) -> None:
        self.contact = None
        self.drafts = {}
        self.needs_reload = False
        self.selected_row = None
        if not self.picker:
            self.field_list.DeleteAllItems()
            for control in (self.type_ctrl, self.label_ctrl, self.value_ctrl):
                control.ChangeValue("")
        self.loaded_text.SetLabel("No contact loaded.")
        self.email_choices = []
        if self.picker:
            self.email_list.Clear()

    def _loaded(self, contact: Any) -> None:
        self._clear_contact()
        self.contact = contact
        if not self.picker:
            for row, field in enumerate(contact.fields):
                self.field_list.InsertItem(row, str(field.kind))
                self._show_row(row)
        editable = sum(1 for field in contact.fields if is_editable(field))
        self.loaded_text.SetLabel(f"Loaded contact: {contact.name}")
        extra = ""
        if self.picker:
            emails = [field for field in contact.fields
                      if _kind(field) == EMAIL_KIND and field.value.strip()]
            self.email_choices = [(str(contact.name or field.value).strip(), field.value.strip())
                                  for field in emails]
            self.email_list.Set([_describe(field.value.strip(), field.label) for field in emails])
            extra = f" {len(emails)} email addresses can be chosen."
        if self.picker:
            self._set_status(f"Loaded \u201c{contact.name}\u201d.{extra}")
        else:
            self._set_status(f"Loaded \u201c{contact.name}\u201d: {editable} editable fields.")
        if contact.fields and not self.picker:
            self._select_field(0)

    def _show_row(self, row: int) -> None:
        field = self.contact.fields[row]
        value, label = self.drafts.get(field.index, (field.value, field.label))
        if not is_editable(field):
            state = "Read only"
        elif field.index in self._changes():
            state = "Changed"
        else:
            state = "Editable"
        self.field_list.SetItem(row, 1, _one_line(label))
        self.field_list.SetItem(row, 2, _one_line(value))
        self.field_list.SetItem(row, 3, state)

    def on_field_selected(self, event: wx.ListEvent) -> None:
        self._select_field(event.GetIndex())

    def _select_field(self, row: int) -> None:
        if self.contact is None or not 0 <= row < len(self.contact.fields):
            return
        self.selected_row = row
        if self.field_list.GetFirstSelected() != row:
            self.field_list.Select(row)
            self.field_list.Focus(row)
        field = self.contact.fields[row]
        value, label = self.drafts.get(field.index, (field.value, field.label))
        kind = str(field.kind) + ("" if is_editable(field) else " (read only)")
        self.type_ctrl.ChangeValue(kind)
        self.label_ctrl.ChangeValue(label)
        self.value_ctrl.ChangeValue(value)
        self._enable()

    def on_field_edit(self, _event: Any) -> None:
        field = self._selected_field()
        if field is None or not is_editable(field) or self.future is not None:
            return
        label = self.label_ctrl.GetValue() if _kind(field) in LABEL_KINDS else field.label
        pair = (self.value_ctrl.GetValue(), label)
        if pair == (field.value, field.label):
            self.drafts.pop(field.index, None)
        else:
            self.drafts[field.index] = pair
        self._show_row(self.selected_row)
        self._enable()

    def on_revert(self, _event: Any) -> None:
        field = self._selected_field()
        if field is not None:
            self.drafts.pop(field.index, None)
            self._show_row(self.selected_row)
            self._select_field(self.selected_row)
            self._set_status(f"Reverted the {field.kind} field.")

    def _validate(self, changes: dict[int, tuple[str, str]]) -> str | None:
        for row, field in enumerate(self.contact.fields):
            if field.index not in changes:
                continue
            value, label = changes[field.index]
            kind = _kind(field)
            problem = None
            if kind in REQUIRED_KINDS and not value.strip():
                problem = f"{field.kind} cannot be empty."
            elif kind not in MULTILINE_KINDS and ("\n" in value or "\r" in value):
                problem = f"{field.kind} must be a single line."
            elif kind == EMAIL_KIND and ("@" not in value or " " in value.strip()):
                problem = "Enter a valid email address."
            elif label != field.label and (not label.strip() or any(c in label for c in "\r\n\t")):
                problem = "A changed label must be a single, non-empty line."
            if problem:
                self._select_field(row)
                return problem
        return None

    def on_save(self, _event: Any) -> None:
        changes = self._changes()
        if self.future is not None or self.contact is None or not changes:
            return
        if self.needs_reload:
            self._set_status("Reload the contact before saving.")
            return
        problem = self._validate(changes)
        if problem:
            self._set_status(f"Not saved: {problem}")
            wx.Bell()
            return
        lines = [f"Save these changes to \u201c{self.contact.name}\u201d on iCloud?", ""]
        for field in self.contact.fields:
            if field.index in changes:
                lines.append(f"{field.kind}: {_describe(field.value, field.label)} \u2192 "
                             f"{_describe(*changes[field.index])}")
        lines += ["", ("Photos and other fields are not changed. If the contact changed on "
                      "iCloud since you loaded it, nothing will be saved.")]
        if self._ask("\n".join(lines), "Confirm iCloud Contact Change",
                     wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING) != wx.YES:
            self._set_status("Save cancelled. Nothing was sent to iCloud.")
            return
        backend, client, contact = self.backend, self.client, self.contact

        def work():
            backend.save_contact(client, contact, dict(changes))
            try:
                return backend.load_contact(client, contact.url), None
            except Exception as exc:  # noqa: BLE001 - the save itself already succeeded
                return None, exc

        self._start("save", work, self._saved, f"Saving \u201c{contact.name}\u201d to iCloud.")

    def _saved(self, result: tuple[Any, Exception | None]) -> None:
        contact, _reload_error = result
        if contact is not None:
            self._loaded(contact)
            self._set_status(f"Saved \u201c{contact.name}\u201d and reloaded it from iCloud.")
        else:
            self._clear_contact()
            self._set_status("Saved, but the contact could not be reloaded. Load it again "
                             "before making more changes.")

    # ----------------------------------------------------------------- picker
    def _show_picked(self) -> None:
        self.picked_list.Set([f"{name} <{email}>" for name, email in self.picked])

    def on_add_checked(self, _event: Any) -> None:
        known = {email.casefold() for _, email in self.picked}
        added = 0
        for index in self.email_list.GetCheckedItems():
            name, email = self.email_choices[index]
            if email.casefold() not in known:
                self.picked.append((name, email))
                known.add(email.casefold())
                added += 1
            self.email_list.Check(index, False)
        self._show_picked()
        self._set_status(f"Added {added} addresses; {len(self.picked)} recipients chosen.")
        self._enable()

    def on_remove_picked(self, _event: Any) -> None:
        index = self.picked_list.GetSelection()
        if index == wx.NOT_FOUND:
            return
        _name, email = self.picked.pop(index)
        self._show_picked()
        if self.picked:
            self.picked_list.SetSelection(min(index, len(self.picked) - 1))
        self._set_status(f"Removed {email}; {len(self.picked)} recipients chosen.")
        self._enable()

    def on_ok(self, _event: Any) -> None:
        if self.future is not None:
            self._wait_message()
            return
        if not self.picked or not self._discard_ok():
            return
        self.result = list(self.picked)
        self._finish_dialog(wx.ID_OK)

    # ------------------------------------------------------------------ close
    def on_close(self, event: Any) -> None:
        veto = isinstance(event, wx.CloseEvent) and event.CanVeto()
        # The parent shares this client; it must not regain it while a worker uses it.
        # Only a non-vetoable close (for example Windows shutdown) skips this.
        if self.future is not None and (veto or not isinstance(event, wx.CloseEvent)):
            self._wait_message()
            if veto:
                event.Veto()
            return
        if (veto or not isinstance(event, wx.CloseEvent)) and not self._discard_ok():
            if veto:
                event.Veto()
            return
        self.result = []
        self._finish_dialog(wx.ID_CANCEL)

    def _wait_message(self) -> None:
        if self.busy_kind == "save":
            text = "Saving to iCloud. Wait until it finishes so the outcome is known."
        else:
            text = "Working with iCloud. Wait until it finishes before closing."
        self._set_status(text)
        wx.Bell()

    def shutdown(self) -> None:
        """Ignore pending results and release the worker without waiting on the network."""
        self.closing = True
        if self.future is not None:
            self.future.cancel()
        if self._owns_executor:
            self.executor.shutdown(wait=False, cancel_futures=True)

    def _finish_dialog(self, code: int) -> None:
        self.shutdown()
        if self.IsModal():
            self.EndModal(code)
        else:
            self.SetReturnCode(code)
            self.Hide()


def open_contacts(parent: wx.Window | None, client: Any, *, picker: bool = False,
                  backend: Any = None) -> list[tuple[str, str]]:
    """Show the modal contacts window.

    Returns ``[(name, email), ...]`` when ``picker`` is true and the user confirms,
    otherwise ``[]``. No invitation or message is sent. The caller keeps ownership
    of ``client``; Close, Escape and OK are refused while a worker is using it, so
    the client is idle when this returns (except after a non-vetoable close).
    """
    dialog = ContactsDialog(parent, client, picker=picker, backend=backend)
    try:
        code = dialog.ShowModal()
        return list(dialog.result) if picker and code == wx.ID_OK else []
    finally:
        dialog.shutdown()
        dialog.Destroy()


class ContactsSignInDialog(wx.Dialog):
    def __init__(self, parent: wx.Window | None, account=None):
        super().__init__(parent, title="Connect to iCloud Contacts")
        root = wx.BoxSizer(wx.VERTICAL)
        notice = wx.StaticText(
            self, label="Enter your Apple Account email and app-specific password. "
                        "Account storage is configured in Preferences."
        )
        notice.Wrap(self.FromDIP(460))
        root.Add(notice, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(self, label="Apple Account &email:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.email = wx.TextCtrl(self, value=account["email"] if account else "")
        root.Add(self.email, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(self, label="App-specific &password:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.password = wx.TextCtrl(self, value=account["password"] if account else "",
                                    style=wx.TE_PASSWORD)
        root.Add(self.password, 0, wx.ALL | wx.EXPAND, 10)
        buttons = wx.StdDialogButtonSizer()
        connect = wx.Button(self, wx.ID_OK, "Connect")
        connect.SetDefault()
        buttons.AddButton(connect)
        buttons.AddButton(wx.Button(self, wx.ID_CANCEL, "Cancel"))
        buttons.Realize()
        root.Add(buttons, 0, wx.ALL | wx.EXPAND, 10)
        self.SetSizerAndFit(root)
        bind_context_help(
            self,
            {self.email: "Enter your Apple Account email address.",
             self.password: "Enter your app-specific password, not your main Apple Account password."},
            "Connect to iCloud contacts. Account storage is configured in Preferences.",
            title="iCloud Contacts Help",
        )
        self.email.SetFocus()


def open_icloud_contacts(parent: wx.Window | None) -> None:
    """Open a standalone contacts session without requiring a calendar session."""
    from . import icloud_calendar
    from .icloud_account import account_for_window

    account = account_for_window(parent)
    with ContactsSignInDialog(parent, account) as dialog:
        while dialog.ShowModal() == wx.ID_OK:
            email = dialog.email.GetValue()
            password = dialog.password.GetValue()
            dialog.password.Clear()
            try:
                client = icloud_calendar.create_client(email, password)
            except icloud_calendar.ICloudError as exc:
                wx.MessageBox(str(exc), "iCloud Contacts", wx.OK | wx.ICON_ERROR, parent)
                continue
            finally:
                password = ""
            try:
                open_contacts(parent, client)
            finally:
                client.close()
            break