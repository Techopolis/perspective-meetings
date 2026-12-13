import json
import sys
from concurrent.futures import Future
from dataclasses import dataclass

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows wx shell")
wx = pytest.importorskip("wx")

from perspective_meetings import context_help
from perspective_meetings import icloud_contacts_ui as ui


class ContactsError(Exception):
    pass


class ContactsConflict(ContactsError):
    pass


@dataclass(frozen=True)
class Book:
    name: str
    url: str


@dataclass(frozen=True)
class Summary:
    name: str
    url: str
    emails: tuple


@dataclass(frozen=True)
class Field:
    index: int
    kind: str
    label: str
    value: str


@dataclass(frozen=True)
class Contact:
    name: str
    url: str
    etag: str
    fields: tuple


ADA = Contact("Ada Lovelace", "u/ada", '"1"', (
    Field(10, "Display name", "", "Ada Lovelace"),
    Field(20, "Email", "work", "ada@example.org"),
    Field(30, "Email", "home", "ada@home.example"),
    Field(40, "Phone", "mobile", "+1 555 0100"),
    Field(50, "Photo", "", "BASE64DATA"),
))


class FakeBackend:
    ContactsError = ContactsError
    ContactsConflict = ContactsConflict

    def __init__(self, books=None):
        self.books = books if books is not None else [Book("Contacts", "b/1")]
        self.summaries = [Summary("Zed", "u/zed", ()),
                          Summary("Ada Lovelace", "u/ada", ("ada@example.org",))]
        self.contacts = {"u/ada": ADA}
        self.saves = []
        self.loads = []
        self.save_error = None

    def discover_books(self, client):
        return list(self.books)

    def list_contacts(self, client, book):
        return list(self.summaries)

    def load_contact(self, client, url):
        self.loads.append(url)
        return self.contacts[url]

    def save_contact(self, client, contact, changes):
        self.saves.append((contact, changes))
        if self.save_error is not None:
            raise self.save_error


class ImmediateExecutor:
    def submit(self, fn):
        future = Future()
        try:
            future.set_result(fn())
        except BaseException as exc:  # noqa: BLE001
            future.set_exception(exc)
        return future

    def shutdown(self, wait=True, cancel_futures=False):
        pass


class ManualExecutor(ImmediateExecutor):
    def __init__(self):
        self.pending = []

    def submit(self, fn):
        future = Future()
        self.pending.append((fn, future))
        return future

    def run_all(self):
        while self.pending:
            fn, future = self.pending.pop(0)
            if not future.set_running_or_notify_cancel():
                continue  # cancelled, like ThreadPoolExecutor
            try:
                future.set_result(fn())
            except BaseException as exc:  # noqa: BLE001
                future.set_exception(exc)


@pytest.fixture
def app():
    yield wx.GetApp() or wx.App(False)


def make(backend=None, *, picker=False, executor=None, answers=(), parent=None):
    backend = backend or FakeBackend()
    dialog = ui.ContactsDialog(parent, object(), picker=picker, backend=backend,
                               executor=executor or ImmediateExecutor(),
                               call_after=lambda fn, *args: fn(*args))
    asked = []
    replies = list(answers)

    def ask(message, title, style):
        asked.append((title, message))
        return replies.pop(0) if replies else wx.NO

    dialog._ask = ask
    dialog.asked = asked
    return dialog, backend


def load_ada(dialog):
    dialog.contact_list.Select(0)  # sorted: Ada before Zed
    dialog.on_load(None)
    assert dialog.contact is ADA


def edit(dialog, row, value=None, label=None):
    dialog._select_field(row)
    if label is not None:
        dialog.label_ctrl.SetValue(label)
    if value is not None:
        dialog.value_ctrl.SetValue(value)


def test_single_book_lists_contacts_and_explains_privacy(app):
    dialog, _ = make()
    try:
        assert dialog.book is not None
        assert dialog.contact_list.GetItemText(0).startswith("Ada Lovelace")
        notice = dialog.notice.GetLabel()
        assert "not yet been fully verified" in notice and "session" in notice
        assert not dialog.save_button.IsEnabled()
        assert not dialog.load_button.IsEnabled()  # nothing selected yet
        assert dialog.contact is None
        help_text = context_help.context_help_for(dialog, dialog.save_button)
        assert "confirm" in help_text
        assert "session" in context_help.context_help_for(dialog, None)
    finally:
        dialog.Destroy()


def test_multiple_books_wait_for_explicit_choice(app):
    dialog, _ = make(FakeBackend([Book("A", "b/a"), Book("B", "b/b")]))
    try:
        assert dialog.book is None and not dialog.summaries
        assert dialog.book_choice.IsEnabled()
        dialog.book_choice.SetSelection(1)
        dialog.on_book(None)
        assert dialog.book.name == "B"
        assert len(dialog.summaries) == 2
    finally:
        dialog.Destroy()


def test_fields_show_type_and_label_and_unsupported_is_read_only(app):
    dialog, _ = make()
    try:
        load_ada(dialog)
        dialog._select_field(1)
        assert dialog.type_ctrl.GetValue() == "Email"
        assert dialog.label_ctrl.GetValue() == "work"
        assert dialog.value_ctrl.IsEditable() and dialog.label_ctrl.IsEditable()
        dialog._select_field(0)
        assert dialog.value_ctrl.IsEditable() and not dialog.label_ctrl.IsEditable()
        dialog._select_field(4)
        assert "read only" in dialog.type_ctrl.GetValue()
        assert not dialog.value_ctrl.IsEditable()
        assert dialog.field_list.GetItemText(4, 3) == "Read only"
    finally:
        dialog.Destroy()


def test_save_requires_confirmation_and_sends_only_changed_fields(app):
    dialog, backend = make(answers=[wx.NO, wx.YES])
    try:
        load_ada(dialog)
        edit(dialog, 1, value="ada@new.example", label="office")
        assert dialog.save_button.IsEnabled()
        dialog.on_save(None)
        assert backend.saves == []
        assert "Nothing was sent" in dialog.status.GetValue()
        dialog.on_save(None)
        _title, message = dialog.asked[-1]
        assert "ada@example.org (work)" in message and "ada@new.example (office)" in message
        assert backend.saves == [(ADA, {20: ("ada@new.example", "office")})]
        assert backend.loads == ["u/ada", "u/ada"]  # reloaded after saving
        assert dialog.drafts == {} and "Saved" in dialog.status.GetValue()
    finally:
        dialog.Destroy()


def test_revert_and_validation_prevent_bad_saves(app):
    dialog, backend = make(answers=[wx.YES])
    try:
        load_ada(dialog)
        edit(dialog, 3, value="+1 555 0199")
        dialog.on_revert(None)
        assert dialog.drafts == {} and not dialog.save_button.IsEnabled()
        edit(dialog, 0, value="   ")
        dialog.on_save(None)
        assert backend.saves == [] and dialog.asked == []
        assert "cannot be empty" in dialog.status.GetValue()
        edit(dialog, 0, value="Ada")
        edit(dialog, 1, value="not-an-email")
        dialog.on_save(None)
        assert backend.saves == [] and dialog.selected_row == 1
    finally:
        dialog.Destroy()


def test_conflict_keeps_draft_and_blocks_save_until_reload(app):
    backend = FakeBackend()
    backend.save_error = ContactsConflict("This contact changed on iCloud.")
    dialog, _ = make(backend, answers=[wx.YES, wx.NO])
    try:
        load_ada(dialog)
        edit(dialog, 0, value="Ada King")
        dialog.on_save(None)
        assert len(backend.saves) == 1
        assert dialog.needs_reload and dialog.drafts
        assert not dialog.save_button.IsEnabled()
        assert "nothing was saved" in dialog.status.GetValue()
        dialog.on_save(None)
        assert len(backend.saves) == 1  # never retried silently
    finally:
        dialog.Destroy()


def test_conflict_reload_discards_draft(app):
    backend = FakeBackend()
    backend.save_error = ContactsConflict("Changed.")
    dialog, _ = make(backend, answers=[wx.YES, wx.YES])
    try:
        load_ada(dialog)
        edit(dialog, 0, value="Ada King")
        dialog.on_save(None)
        assert backend.loads == ["u/ada", "u/ada"]
        assert dialog.drafts == {} and not dialog.needs_reload
        assert dialog.value_ctrl.GetValue() == "Ada Lovelace"
    finally:
        dialog.Destroy()


@pytest.mark.parametrize("error", [
    OSError("connection reset"),
    ContactsError("Could not save the contact (HTTP 502). Check Apple Contacts before retrying."),
    ContactsError("iCloud redirected too many times."),
])
def test_every_save_failure_keeps_draft_and_requires_reload(app, error):
    backend = FakeBackend()
    backend.save_error = error
    dialog, _ = make(backend, answers=[wx.YES, wx.YES])
    try:
        load_ada(dialog)
        edit(dialog, 0, value="Ada King")
        dialog.on_save(None)
        status = dialog.status.GetValue()
        assert dialog.needs_reload and not dialog.save_button.IsEnabled()
        assert "Apple Contacts" in status and "reload" in status
        assert "connection reset" not in status
        assert dialog.drafts == {10: ("Ada King", "")}
        assert dialog.value_ctrl.GetValue() == "Ada King"
        dialog.on_save(None)
        assert len(backend.saves) == 1  # no blind retry
        dialog.on_reload(None)  # confirms discarding the draft
        assert backend.loads == ["u/ada", "u/ada"]
        assert not dialog.needs_reload and dialog.drafts == {}
    finally:
        dialog.Destroy()


def test_switching_contact_with_unsaved_edits_asks_first(app):
    dialog, backend = make(answers=[wx.NO])
    try:
        load_ada(dialog)
        edit(dialog, 0, value="Ada King")
        dialog.on_load(None)
        assert dialog.asked[0][0] == "Unsaved Changes"
        assert backend.loads == ["u/ada"] and dialog.drafts
    finally:
        dialog.Destroy()


def test_busy_state_disables_actions_and_save_blocks_close(app):
    executor = ManualExecutor()
    dialog, backend = make(executor=executor, answers=[wx.YES])
    try:
        assert dialog.busy_kind == "books"
        assert not dialog.find_books_button.IsEnabled()
        assert "Please wait" in dialog.status.GetValue()
        executor.run_all()
        assert dialog.future is None and dialog.contact_list.IsEnabled()
        dialog.contact_list.Select(0)
        dialog.on_load(None)
        executor.run_all()
        edit(dialog, 0, value="Ada King")
        dialog.on_save(None)
        assert dialog.busy_kind == "save"
        assert not dialog.save_button.IsEnabled() and not dialog.reload_button.IsEnabled()
        assert not dialog.value_ctrl.IsEditable()
        dialog.on_close(None)
        assert not dialog.closing and "Wait" in dialog.status.GetValue()
        executor.run_all()
        assert dialog.busy_kind is None and backend.saves
    finally:
        dialog.Destroy()


def _close_event(can_veto=True):
    event = wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW)
    event.SetCanVeto(can_veto)
    return event


@pytest.mark.parametrize("picker", [False, True])
def test_close_escape_and_ok_are_refused_during_every_operation(app, picker):
    executor = ManualExecutor()
    dialog, _ = make(picker=picker, executor=executor)
    try:
        assert dialog.busy_kind == "books"
        dialog.on_close(None)  # Close button, and Escape via the ID_CANCEL escape id
        assert not dialog.closing and "Wait" in dialog.status.GetValue()
        event = _close_event()
        dialog.on_close(event)
        assert event.GetVeto() and not dialog.closing
        executor.run_all()
        for start in ("list", "load"):
            if start == "list":
                dialog.on_refresh(None)
            else:
                dialog.contact_list.Select(0)
                dialog.on_load(None)
            assert dialog.busy_kind == start
            dialog.on_close(None)
            assert not dialog.closing
            if picker:
                dialog.picked = [("Ada", "ada@example.org")]
                dialog._enable()
                assert not dialog.ok_button.IsEnabled()
                dialog.on_ok(None)
                assert dialog.result == [] and not dialog.closing
            executor.run_all()
        assert dialog.future is None
        if picker:
            assert dialog.ok_button.IsEnabled()
        dialog.on_close(None)
        assert dialog.closing and dialog.GetReturnCode() == wx.ID_CANCEL
    finally:
        dialog.Destroy()


def test_forced_close_ignores_late_result(app):
    executor = ManualExecutor()
    dialog, _ = make(executor=executor)
    dialog.on_close(_close_event(can_veto=False))  # e.g. Windows shutdown
    assert dialog.closing
    executor.run_all()  # late delivery must not touch the dialog
    assert dialog.books == []
    dialog.Destroy()
    ui._deliver_safely(dialog, Future())  # destroyed dialog: silently ignored


def test_read_errors_are_reported(app):
    backend = FakeBackend()

    def fail(client, url):
        raise ContactsError("This contact contains unsupported fields; use Apple Contacts.")

    backend.load_contact = fail
    dialog, _ = make(backend)
    try:
        dialog.contact_list.Select(0)
        dialog.on_load(None)
        assert dialog.contact is None
        assert "unsupported fields" in dialog.status.GetValue()
    finally:
        dialog.Destroy()


def test_picker_filters_names_and_emails_without_losing_correct_contact(app):
    dialog, backend = make(picker=True)
    try:
        dialog.search_contacts.SetValue("EXAMPLE.ORG")
        assert dialog.contact_list.GetItemCount() == 1
        dialog.contact_list.Select(0)
        dialog.on_load(None)
        assert backend.loads == ["u/ada"]
        dialog.search_contacts.SetValue("no matches")
        assert dialog.contact_list.GetItemCount() == 0
        dialog.search_contacts.Clear()
        assert dialog.contact_list.GetItemCount() == 2
    finally:
        dialog.Destroy()


def test_picker_requires_loading_and_returns_individual_addresses(app):
    dialog, _ = make(picker=True)
    try:
        assert dialog.field_list is None
        assert dialog.save_button is None
        assert not dialog.email_list.IsEnabled() and dialog.email_list.GetCount() == 0
        assert not dialog.ok_button.IsEnabled()
        assert "no invitations" in dialog.notice.GetLabel()
        load_ada(dialog)
        assert dialog.email_list.GetStrings() == [
            "ada@example.org (work)", "ada@home.example (home)"]
        dialog.email_list.Check(1)
        dialog._enable()
        dialog.on_add_checked(None)
        dialog.email_list.Check(1)
        dialog.on_add_checked(None)  # duplicate ignored
        assert dialog.picked == [("Ada Lovelace", "ada@home.example")]
        assert dialog.ok_button.IsEnabled()
        dialog.on_ok(None)
        assert dialog.result == [("Ada Lovelace", "ada@home.example")]
        assert dialog.GetReturnCode() == wx.ID_OK
    finally:
        dialog.Destroy()


def test_picker_remove_and_cancel_return_nothing(app):
    dialog, _ = make(picker=True)
    try:
        load_ada(dialog)
        dialog.email_list.SetCheckedItems([0, 1])
        dialog.on_add_checked(None)
        dialog.picked_list.SetSelection(0)
        dialog.on_remove_picked(None)
        assert dialog.picked == [("Ada Lovelace", "ada@home.example")]
        dialog.on_close(None)
        assert dialog.result == [] and dialog.GetReturnCode() == wx.ID_CANCEL
    finally:
        dialog.Destroy()


def test_open_contacts_returns_choices_only_in_confirmed_picker(app, monkeypatch):
    def fake_modal(self):
        self.result = [("Ada", "ada@example.org")]
        return wx.ID_OK

    monkeypatch.setattr(ui.ContactsDialog, "ShowModal", fake_modal)
    backend = FakeBackend()
    assert ui.open_contacts(None, object(), picker=True, backend=backend) == [
        ("Ada", "ada@example.org")]
    assert ui.open_contacts(None, object(), backend=backend) == []
    monkeypatch.setattr(ui.ContactsDialog, "ShowModal", lambda self: wx.ID_CANCEL)
    assert ui.open_contacts(None, object(), picker=True, backend=backend) == []


def test_standalone_contacts_opens_and_closes_its_own_client(app, monkeypatch):
    from perspective_meetings import icloud_calendar

    calls = []

    class Client:
        def close(self):
            calls.append("closed")

    client = Client()
    monkeypatch.setattr(ui.ContactsSignInDialog, "ShowModal", lambda self: (
        self.email.SetValue("person@example.test"),
        self.password.SetValue("app-password"),
        wx.ID_OK,
    )[-1])
    monkeypatch.setattr(icloud_calendar, "create_client",
                        lambda email, password: calls.append((email, password)) or client)
    monkeypatch.setattr(ui, "open_contacts", lambda parent, active: calls.append(active))
    ui.open_icloud_contacts(None)
    assert calls == [("person@example.test", "app-password"), client, "closed"]
    app.ProcessPendingEvents()


def test_real_backend_contract_is_compatible():
    contacts = pytest.importorskip("perspective_meetings.icloud_contacts")
    assert issubclass(contacts.ContactsConflict, contacts.ContactsError)
    for name in ("discover_books", "list_contacts", "load_contact", "save_contact"):
        assert callable(getattr(contacts, name))


@pytest.mark.parametrize("picker", [False, True])
def test_sorting_headings_selection_search_and_activation(app, picker):
    backend = FakeBackend()
    backend.summaries = [
        Summary("Zed", "u/zed", ("aaa@example.org", "z@example.org")),
        Summary("Ada Lovelace", "u/ada", ("zzz@example.org",)),
        Summary("Nobody", "u/none", ()),
    ]
    dialog, _ = make(backend, picker=picker)
    try:
        assert dialog.contact_list.GetColumn(0).GetText() == "Name (ascending)"
        dialog.contact_list.Select(0)
        dialog._sort_by("emails", False)
        assert [s.name for s in dialog.summaries] == ["Zed", "Ada Lovelace", "Nobody"]
        assert dialog._selected_summary().url == "u/ada"
        dialog._sort_by("emails", True)
        assert [s.name for s in dialog.summaries] == ["Ada Lovelace", "Zed", "Nobody"]
        assert dialog.contact_list.GetColumn(1).GetText() == "Email addresses (descending)"
        dialog.search_contacts.SetValue("ZZZ@EXAMPLE")
        assert [s.url for s in dialog.summaries] == ["u/ada"]
        dialog.contact_list.Select(0)
        event = wx.ListEvent(wx.wxEVT_LIST_ITEM_ACTIVATED, dialog.contact_list.GetId())
        event.SetEventObject(dialog.contact_list)
        dialog.GetEventHandler().ProcessEvent(event)
        assert backend.loads == ["u/ada"]
        dialog.search_contacts.SetValue("nobody")
        assert [s.url for s in dialog.summaries] == ["u/none"]
    finally:
        dialog.Destroy()


def test_columns_dialog_reorders_and_checks_with_keyboard_controls(app):
    with ui.ColumnsDialog(None, ["name", "emails"]) as dialog:
        dialog.columns.SetSelection(1)
        dialog._move(-1)
        assert dialog.selected_columns() == ["emails", "name"]
        dialog.columns.Check(1, False)
        dialog.columns.Check(2, True)
        assert dialog.selected_columns() == ["emails", "email_count"]
        assert dialog.columns.GetSelection() == 0


def test_column_click_toggles_sort_and_numeric_count(app):
    backend = FakeBackend()
    backend.summaries = [Summary("Ten", "u/10", tuple(str(i) for i in range(10))),
                         Summary("Two", "u/2", ("a", "b"))]
    dialog, _ = make(backend)
    try:
        event = wx.ListEvent(wx.wxEVT_LIST_COL_CLICK, dialog.contact_list.GetId())
        event.SetColumn(2)
        dialog.on_column_click(event)
        assert [s.name for s in dialog.summaries] == ["Two", "Ten"]
        assert dialog.contact_list.GetColumn(2).GetText() == "Email count (ascending)"
        dialog.on_column_click(event)
        assert [s.name for s in dialog.summaries] == ["Ten", "Two"]
        assert dialog.contact_list.GetColumn(2).GetText() == "Email count (descending)"
    finally:
        dialog.Destroy()


def test_view_preferences_round_trip_and_no_contact_data(app, tmp_path, monkeypatch):
    parent = wx.Frame(None)
    parent.database_path = tmp_path / "meetings.sqlite"
    dialog, _ = make(parent=parent)
    try:
        class FakeColumns:
            def __init__(self, parent, visible):
                assert visible == list(ui.COLUMNS)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def ShowModal(self):
                return wx.ID_OK

            def selected_columns(self):
                return ["emails", "name"]

        monkeypatch.setattr(ui, "ColumnsDialog", FakeColumns)
        dialog.contact_list.Select(0)
        dialog.on_columns(None)
        assert dialog._selected_summary().url == "u/ada"
        dialog._sort_by("email_count", True)
        assert dialog._selected_summary().url == "u/ada"
        assert "email count, descending" in dialog.sort_notice.GetLabel().lower()
        path = tmp_path / "icloud-contacts-view.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data == {"columns": ["emails", "name"], "sort": "email_count",
                        "descending": True}
        assert "Ada" not in path.read_text(encoding="utf-8")
        assert "example.org" not in path.read_text(encoding="utf-8")
        assert "saved" in dialog.preferences_notice.GetLabel()
    finally:
        dialog.Destroy()
    picker, _ = make(parent=parent, picker=True)
    try:
        assert picker.view_preferences == data
        assert picker.contact_list.GetColumn(0).GetText() == "Email addresses"
        assert picker.field_list is picker.value_ctrl is picker.save_button is None
    finally:
        picker.Destroy()
        parent.Destroy()


@pytest.mark.parametrize("contents", [
    "{", '{"columns": [], "sort": "name", "descending": false}',
    '{"columns": ["name", "name"], "sort": "name", "descending": false}',
    '{"columns": ["name"], "sort": [], "descending": false}',
    '{"columns": ["name"], "sort": "name", "descending": 1}',
])
def test_invalid_preferences_fall_back_without_contact_data(app, tmp_path, contents):
    path = tmp_path / "icloud-contacts-view.json"
    path.write_text(contents, encoding="utf-8")
    prefs, message = ui._read_preferences(path)
    assert prefs == {"columns": list(ui.COLUMNS), "sort": "name", "descending": False}
    assert "Could not read" in message
    assert path.read_text(encoding="utf-8") == contents


def test_storage_unavailable_and_write_failure_are_reported(app, tmp_path, monkeypatch):
    dialog, _ = make()
    try:
        assert "session-only" in dialog.preferences_notice.GetLabel()
        dialog._sort_by("name", True)
        assert "session-only" in dialog.preferences_notice.GetLabel()
    finally:
        dialog.Destroy()
    path = tmp_path / "missing" / "icloud-contacts-view.json"
    assert "unavailable" in ui._read_preferences(path)[1]
    parent = wx.Frame(None)
    parent.database_path = tmp_path / "meetings.sqlite"
    dialog, _ = make(parent=parent)
    try:
        def fail(*args):
            raise OSError("private path")

        monkeypatch.setattr(ui.os, "replace", fail)
        dialog._sort_by("emails", False)
        assert "session-only" in dialog.preferences_notice.GetLabel()
        assert "private path" not in dialog.preferences_notice.GetLabel()
        assert not list(tmp_path.iterdir())
    finally:
        dialog.Destroy()
        parent.Destroy()


def test_preferences_find_app_folder_through_parent_chain(app, tmp_path):
    frame = wx.Frame(None)
    frame.database_path = tmp_path / "meetings.sqlite"
    intermediate = wx.Dialog(frame)
    dialog, _ = make(parent=intermediate, picker=True)
    try:
        assert dialog.preferences_path == tmp_path / "icloud-contacts-view.json"
    finally:
        dialog.Destroy()
        intermediate.Destroy()
        frame.Destroy()


def test_copy_selected_is_explicit_and_handles_clipboard_failure(app, monkeypatch):
    class Clipboard:
        available = True
        text = None

        def Open(self):
            return self.available

        def SetData(self, data):
            self.text = data.GetText()
            return True

        def Close(self):
            pass

    clipboard = Clipboard()
    monkeypatch.setattr(ui.wx, "TheClipboard", clipboard)
    dialog, _ = make(picker=True)
    try:
        dialog.contact_list.Select(0)
        dialog._copy_selected("emails")
        assert clipboard.text == "ada@example.org"
        assert "Copied" in dialog.status.GetValue()
        clipboard.available = False
        dialog._copy_selected("name")
        assert "Could not" in dialog.status.GetValue()
    finally:
        dialog.Destroy()


@pytest.mark.parametrize("picker", [False, True])
def test_context_menu_offers_actions_without_editing_picker(app, picker, monkeypatch):
    dialog, _ = make(picker=picker)
    captured = []
    try:
        dialog.contact_list.Select(0)

        def inspect_menu(menu):
            captured.extend(item.GetItemLabelText() for item in menu.GetMenuItems())
            for item in menu.GetMenuItems():
                if item.GetSubMenu():
                    assert len(item.GetSubMenu().GetMenuItems()) == len(ui.COLUMNS)

        monkeypatch.setattr(dialog, "PopupMenu", inspect_menu)
        dialog.on_context_menu(None)
        assert "Load selected contact" in captured
        assert "Sort ascending" in captured and "Sort descending" in captured
        assert "Choose columns..." in captured
        assert "Copy name" in captured and "Copy email addresses" in captured
        assert "Refresh contacts" in captured
        assert not any("save" in item.lower() or "edit" in item.lower() for item in captured)
    finally:
        dialog.Destroy()