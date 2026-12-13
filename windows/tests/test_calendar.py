import sqlite3
import threading
import time
from concurrent.futures import Future
from datetime import date, datetime, timedelta, timezone

import pytest

from perspective_meetings.calendar_store import (
    CalendarStore,
    calendar_database_path,
    validate_event,
)


def test_combined_calendar_filter_and_stale_results(tmp_path, monkeypatch):
    import wx

    from perspective_meetings import features
    from perspective_meetings.calendar_sources import google_item
    from perspective_meetings.calendar_ui import CalendarDialog

    monkeypatch.setattr(features, "SHOW_REMOTE_CALENDARS", True)
    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    store.add_event("Local", date.today().isoformat(), "12:00", "13:00")
    dialog = CalendarDialog(None, store)
    try:
        dialog.source_choice.SetStringSelection("All")
        day = date.today().isoformat()
        item = google_item({"id": "g", "summary": "Google", "start": {"date": day},
                            "end": {"date": date.fromordinal(date.today().toordinal() + 1).isoformat()}})
        result = Future()
        result.set_result(([item], "connected"))
        dialog._remote_loaded("Google", dialog._generation - 1, result)
        assert dialog.agenda.GetCount() == 1
        dialog._remote_loaded("Google", dialog._generation, result)
        assert dialog.agenda.GetCount() == 2
        assert dialog.agenda.GetString(0).startswith("Google")
        dialog.source_choice.SetStringSelection("Local")
        dialog.on_source_choice(None)
        assert dialog.agenda.GetCount() == 1
        assert dialog.events[0]["title"] == "Local"
        dialog.source_choice.SetStringSelection("Google")
        dialog.on_source_choice(None)
        dialog._remote_loaded("Google", dialog._generation, result)
        assert dialog.events[0]["_agenda_item"].event_id == "g"
        failure = Future()
        failure.set_exception(RuntimeError("private link"))
        dialog._remote_loaded("Google", dialog._generation, failure)
        assert dialog.agenda.GetCount() == 0
        assert "unavailable" in dialog.source_status.GetLabel()
        assert "private link" not in dialog.source_status.GetLabel()
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_google_remote_edit_requires_confirmations_and_sends_only_title(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    dialog = CalendarDialog(None, store)
    calls = []

    class Client:
        calendar_name = "Work"

        def update_event(self, *args, **kwargs):
            calls.append((args, kwargs))

    class Entry:
        def __init__(self, *args, **kwargs):
            self.changes = {"title": "Updated"}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def ShowModal(self):
            return wx.ID_OK

    snapshot = {"id": "g", "etag": '"version"', "summary": "Original",
                "start": {"date": "2026-02-01"}, "end": {"date": "2026-02-02"}}
    try:
        monkeypatch.setattr("perspective_meetings.calendar_ui.RemoteEditDialog", Entry)
        answers = iter([wx.YES, wx.NO])
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: next(answers))
        monkeypatch.setattr(dialog, "_submit_remote", lambda source, operation, done: operation())
        dialog._confirm_remote("Google", (Client(), snapshot), delete=False)
        assert calls == [(("g", '"version"', {"summary": "Updated"}), {
            "calendar_confirmed": True, "notifications_confirmed": True, "send_updates": "none"
        })]
        calls.clear()
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.NO)
        dialog._confirm_remote("Google", (Client(), snapshot), delete=False)
        assert not calls
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_google_reschedule_preserves_zone_and_rejects_bad_offsets():
    from perspective_meetings.calendar_ui import _google_time_changes

    snapshot = {
        "start": {"dateTime": "2026-03-07T09:00:00-05:00", "timeZone": "America/New_York"},
        "end": {"dateTime": "2026-03-07T10:00:00-05:00", "timeZone": "America/New_York"},
    }
    changes = _google_time_changes(snapshot, "2026-03-08T09:00:00-04:00",
                                   "2026-03-08T10:00:00-04:00")
    assert changes["start"]["timeZone"] == "America/New_York"
    assert changes["start"]["dateTime"] == "2026-03-08T09:00:00-04:00"
    with pytest.raises(ValueError):
        _google_time_changes(snapshot, "2026-03-08T09:00:00-05:00",
                             "2026-03-08T10:00:00-05:00")
    with pytest.raises(ValueError):
        _google_time_changes(snapshot, "2026-03-08T02:30:00-05:00",
                             "2026-03-08T03:30:00-04:00")
    with pytest.raises(ValueError):
        _google_time_changes(snapshot, "2026-03-08T10:00:00-04:00",
                             "2026-03-08T09:00:00-04:00")
    all_day = {"start": {"date": "2026-02-01"}, "end": {"date": "2026-02-02"}}
    assert _google_time_changes(all_day, "2026-02-03", "2026-02-04") == {
        "start": {"date": "2026-02-03"}, "end": {"date": "2026-02-04"}
    }
    with pytest.raises(ValueError):
        _google_time_changes(all_day, "2026-02-03", "2026-02-03")


def test_google_remote_edit_sends_confirmed_dates_without_touching_other_fields(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    dialog = CalendarDialog(None, store)
    calls = []

    class Client:
        calendar_name = "Work"

        def update_event(self, *args, **kwargs):
            calls.append((args, kwargs))

    class Entry:
        def __init__(self, *args):
            self.changes = {"start": {"date": "2026-02-03"}, "end": {"date": "2026-02-04"}}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def ShowModal(self):
            return wx.ID_OK

    snapshot = {"id": "g", "etag": '"version"', "summary": "Original",
                "start": {"date": "2026-02-01"}, "end": {"date": "2026-02-02"}}
    try:
        monkeypatch.setattr("perspective_meetings.calendar_ui.RemoteEditDialog", Entry)
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
        monkeypatch.setattr(dialog, "_submit_remote", lambda source, operation, done: operation())
        dialog._confirm_remote("Google", (Client(), snapshot), delete=False)
        assert calls == [(("g", '"version"', {
            "start": {"date": "2026-02-03"}, "end": {"date": "2026-02-04"}
        }), {"calendar_confirmed": True, "notifications_confirmed": True, "send_updates": "all"})]
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_outlook_remote_edit_sends_confirmed_utc_time_changes(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_ui import CalendarDialog
    from perspective_meetings.outlook import EventSnapshot

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    dialog = CalendarDialog(None, store)
    calls = []
    start = datetime(2026, 2, 2, 9, tzinfo=timezone.utc)
    end = datetime(2026, 2, 2, 10, tzinfo=timezone.utc)

    class Client:
        account = {"username": "test@example.invalid"}

        def update_event(self, *args, **kwargs):
            calls.append((args, kwargs))

    class Entry:
        def __init__(self, *args):
            self.changes = {"start": start, "end": end}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def ShowModal(self):
            return wx.ID_OK

    snapshot = EventSnapshot("id", '"v"', "account", "Planning", "2026-02-01T10:00:00",
                             "2026-02-01T11:00:00", "UTC", "UTC", 0, False)
    try:
        monkeypatch.setattr("perspective_meetings.calendar_ui.RemoteEditDialog", Entry)
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
        monkeypatch.setattr(dialog, "_submit_remote", lambda source, operation, done: operation())
        dialog._confirm_remote("Outlook", (Client(), snapshot), delete=False)
        assert calls == [((snapshot,), {
            "subject": None, "start": start, "end": end,
            "confirmed_preview": True, "confirmed_invitations": True,
        })]
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_remote_edit_dialog_validates_and_exposes_context_help(monkeypatch):
    import wx

    from perspective_meetings.calendar_ui import RemoteEditDialog
    from perspective_meetings.context_help import context_help_for
    from perspective_meetings.outlook import EventSnapshot

    app = wx.App.Get() or wx.App(False)
    snapshot = EventSnapshot("id", '"v"', "account", "Planning", "2026-02-01T10:00:00.0000000",
                             "2026-02-01T11:00:00.0000000", "UTC", "UTC", 0, False)
    dialog = RemoteEditDialog(None, "Outlook", "Planning", snapshot)
    completed = []
    try:
        monkeypatch.setattr(dialog, "EndModal", completed.append)
        dialog.change_time.SetValue(True)
        dialog.on_change_time(None)
        assert dialog.start_input.IsEnabled()
        assert "UTC" in context_help_for(dialog, dialog.start_input)
        dialog.start_input.SetValue("2026-02-02T09:00:00Z")
        dialog.end_input.SetValue("2026-02-02T10:00:00Z")
        dialog.on_preview(None)
        assert completed == [wx.ID_OK]
        assert dialog.changes == {
            "start": datetime(2026, 2, 2, 9, tzinfo=timezone.utc),
            "end": datetime(2026, 2, 2, 10, tzinfo=timezone.utc),
        }
    finally:
        dialog.Destroy()
        del app


def test_remote_edit_dialog_blocks_unsupported_outlook_timezone():
    import wx

    from perspective_meetings.calendar_ui import RemoteEditDialog
    from perspective_meetings.outlook import EventSnapshot

    app = wx.App.Get() or wx.App(False)
    snapshot = EventSnapshot("id", '"v"', "account", "Planning", "2026-02-01T10:00:00",
                             "2026-02-01T11:00:00", "Pacific Standard Time",
                             "Pacific Standard Time", 0, False)
    dialog = RemoteEditDialog(None, "Outlook", "Planning", snapshot)
    try:
        assert not dialog.change_time.IsEnabled()
        assert not dialog.start_input.IsEnabled()
    finally:
        dialog.Destroy()
        del app


def test_remote_load_uses_only_saved_accounts_without_interactive_sign_in(tmp_path, monkeypatch):
    from perspective_meetings.calendar_ui import CalendarDialog
    from perspective_meetings.outlook import OutlookClient

    calls = []

    def restore(_self):
        calls.append("silent")
        return None

    monkeypatch.setattr(OutlookClient, "restore", restore)
    monkeypatch.setattr(OutlookClient, "connect",
                        lambda *_: pytest.fail("Interactive sign-in must not be automatic"))
    start = datetime(2026, 2, 1, tzinfo=timezone.utc)
    assert CalendarDialog._load_remote("Outlook", tmp_path, start, start + timedelta(days=1)) == (
        [], "not connected"
    )
    assert CalendarDialog._load_remote("Google", tmp_path, start, start + timedelta(days=1)) == (
        [], "not connected"
    )
    assert calls == ["silent"]


def test_combined_calendar_refreshes_off_ui_thread_when_opened_and_navigated(tmp_path, monkeypatch):
    import wx

    from perspective_meetings import features
    from perspective_meetings.calendar_ui import CalendarDialog

    monkeypatch.setattr(features, "SHOW_REMOTE_CALENDARS", True)
    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    calls = []

    def load(source, _path, start, end):
        calls.append((source, start, end, threading.current_thread() is threading.main_thread()))
        return [], "connected"

    monkeypatch.setattr(CalendarDialog, "_load_remote", staticmethod(load))
    dialog = CalendarDialog(None, store, data_dir=tmp_path)
    try:
        dialog.source_choice.SetStringSelection("All")
        dialog.on_source_choice(None)
        deadline = time.monotonic() + 5
        while any(state == "loading" for state in dialog._source_states.values()):
            app.Yield()
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert {call[0] for call in calls} == {"Google", "Outlook", "iCloud"}
        assert not any(call[3] for call in calls)
        dialog._navigate(dialog.view_date + timedelta(days=1))
        deadline = time.monotonic() + 5
        while any(state == "loading" for state in dialog._source_states.values()):
            app.Yield()
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert len(calls) == 6
        for source in ("Google", "Outlook", "iCloud"):
            dates = [call[1].date() for call in calls if call[0] == source]
            assert dates[0] != dates[1]
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_local_source_does_not_refresh_remote_or_expose_unfinished_controls(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    store.add_event("Local", date.today().isoformat(), "09:00", "10:00")
    saved_account = tmp_path / "google-agenda-account.dat"
    saved_account.write_bytes(b"existing account data")
    calls = []
    monkeypatch.setattr(CalendarDialog, "_load_remote",
                        staticmethod(lambda *args: calls.append(args)))
    dialog = CalendarDialog(None, store, data_dir=tmp_path, meeting_database=tmp_path / "meetings.sqlite3")
    try:
        dialog.refresh_agenda()
        assert not calls
        assert [event["title"] for event in dialog.events] == ["Local"]
        assert dialog.source_choice.IsShown()
        assert dialog.source_choice.GetStringSelection() == "Local"
        for control in (dialog.google_settings_button, dialog.google_review_button,
                        dialog.google_sync_button, dialog.outlook_sync_button):
            assert not control.IsShown()
        assert saved_account.read_bytes() == b"existing account data"
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_agenda_details_and_join_require_a_selected_event(tmp_path):
    import wx

    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    store.add_event("Meeting", date.today().isoformat(), "09:00", "10:00")
    dialog = CalendarDialog(None, store)
    try:
        assert not dialog.details_button.IsEnabled()
        assert not dialog.join_button.IsEnabled()
        dialog.agenda.SetSelection(0)
        dialog.on_agenda_selection(None)
        assert dialog.details_button.IsEnabled()
        assert dialog.join_button.IsEnabled()
        dialog.view_date += timedelta(days=1)
        dialog.refresh_agenda()
        assert not dialog.details_button.IsEnabled()
        assert not dialog.join_button.IsEnabled()
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_outlook_remote_delete_requires_separate_cancellation_confirmation(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_ui import CalendarDialog
    from perspective_meetings.outlook import EventSnapshot

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    dialog = CalendarDialog(None, store)
    calls = []

    class Client:
        account = {"username": "test@example.invalid"}

        def delete_event(self, *args, **kwargs):
            calls.append((args, kwargs))

    snapshot = EventSnapshot("id", '"v"', "account", "Planning", "2026-02-01T10:00:00",
                             "2026-02-01T11:00:00", "UTC", "UTC", 1, False)
    try:
        monkeypatch.setattr(dialog, "_submit_remote", lambda source, operation, done: operation())
        answers = iter([wx.YES, wx.NO])
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: next(answers))
        dialog._confirm_remote("Outlook", (Client(), snapshot), delete=True)
        assert not calls
        answers = iter([wx.YES, wx.YES])
        dialog._confirm_remote("Outlook", (Client(), snapshot), delete=True)
        assert calls == [((snapshot,), {
            "confirmed_preview": True, "confirmed_cancellation": True,
        })]
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_calendar_store_is_separate_and_persists_events(tmp_path):
    meeting_database = tmp_path / "meetings.sqlite3"
    meeting_database.write_bytes(b"meeting database remains unchanged")
    store = CalendarStore(meeting_database)
    try:
        assert store.path == tmp_path / "meetings.calendar.sqlite3"
        event_id = store.add_event("  Planning  ", "2026-12-12", "09:00", "10:30")
    finally:
        store.close()
    assert meeting_database.read_bytes() == b"meeting database remains unchanged"

    reopened = CalendarStore(meeting_database)
    try:
        assert reopened.list_events("2026-12-12") == [
            {
                "id": event_id,
                "title": "Planning",
                "date": "2026-12-12",
                "start": "09:00",
                "end": "10:30",
                "overnight": False,
                "series_id": None,
                "occurrence_index": None,
                "recurrence_frequency": None,
                "recurrence_interval": None,
                "occurrence_count": None,
                "meeting_link": "",
            }
        ]
    finally:
        reopened.close()


def test_agenda_is_chronological_and_event_crud_is_persistent(tmp_path):
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    try:
        late = store.add_event("Later", "2026-12-12", "14:00", "15:00")
        early = store.add_event("Earlier", "2026-12-12", "09:00", "09:30")
        same_time = store.add_event("Also early", "2026-12-12", "09:00", "10:00")
        assert [event["id"] for event in store.list_events("2026-12-12")] == [
            early,
            same_time,
            late,
        ]

        store.edit_event(early, "Updated", "2026-12-13", "08:00", "09:00")
        assert [event["title"] for event in store.list_events("2026-12-12")] == [
            "Also early",
            "Later",
        ]
        assert store.list_events("2026-12-13")[0]["title"] == "Updated"
        store.delete_event(same_time)
        assert [event["id"] for event in store.list_events("2026-12-12")] == [late]
        with pytest.raises(ValueError, match="no longer exists"):
            store.delete_event(same_time)
        assert store.list_events("2026-12-12") == [
            {
                "id": late,
                "title": "Later",
                "date": "2026-12-12",
                "start": "14:00",
                "end": "15:00",
                "overnight": False,
                "series_id": None,
                "occurrence_index": None,
                "recurrence_frequency": None,
                "recurrence_interval": None,
                "occurrence_count": None,
                "meeting_link": "",
            }
        ]
    finally:
        store.close()


@pytest.mark.parametrize(
    "values",
    [
        (" ", "2026-12-12", "09:00", "10:00"),
        ("Event", "2026-2-12", "09:00", "10:00"),
        ("Event", "2026-02-30", "09:00", "10:00"),
        ("Event", "2026-12-12", "9:00", "10:00"),
        ("Event", "2026-12-12", "24:00", "25:00"),
        ("Event", "2026-12-12", "10:00", "10:00"),
        ("Event", "2026-12-12", "11:00", "10:00"),
    ],
)
def test_invalid_event_values_are_rejected(values):
    with pytest.raises(ValueError):
        validate_event(*values)


def test_unknown_schema_is_rejected_without_changing_existing_data(tmp_path):
    meeting_database = tmp_path / "meetings.sqlite3"
    calendar_path = calendar_database_path(meeting_database)
    with sqlite3.connect(calendar_path) as db:
        db.execute("CREATE TABLE important_data (value TEXT)")
        db.execute("INSERT INTO important_data VALUES ('preserve me')")
        db.execute("PRAGMA user_version = 73")

    with pytest.raises(ValueError, match="unsupported schema"):
        CalendarStore(meeting_database)

    with sqlite3.connect(calendar_path) as db:
        assert db.execute("SELECT value FROM important_data").fetchone() == ("preserve me",)
        assert db.execute("PRAGMA user_version").fetchone() == (73,)
        assert db.execute(
            "SELECT name FROM sqlite_master WHERE name = 'events'"
        ).fetchone() is None


def test_event_changes_rollback_when_target_does_not_exist(tmp_path):
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    try:
        event_id = store.add_event("Keep me", "2026-12-12", "09:00", "10:00")
        with pytest.raises(ValueError, match="no longer exists"):
            store.edit_event("missing", "Changed", "2026-12-13", "09:00", "10:00")
        assert store.list_events("2026-12-12")[0]["id"] == event_id
        assert store.list_events("2026-12-13") == []
    finally:
        store.close()


def test_native_calendar_dialog_shows_agenda_and_saves_local_event(tmp_path):
    import wx

    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    dialog = CalendarDialog(None, store)
    try:
        assert dialog.agenda.GetCount() == 0
        dialog.on_new(None)
        dialog.title_input.SetValue("Local planning")
        dialog.date_input.SetValue(dialog.view_date.isoformat())
        dialog.start_input.SetValue("09:00")
        dialog.end_input.SetValue("10:00")
        dialog.on_save(None)
        assert [event["title"] for event in store.list_events(dialog.view_date.isoformat())] == [
            "Local planning"
        ]
        assert dialog.agenda.GetCount() == 1
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_calendar_preserves_unsaved_form_when_navigation_is_cancelled(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    dialog = CalendarDialog(None, store)
    try:
        original_date = dialog.view_date
        dialog.title_input.SetValue("Draft")
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.NO)
        dialog.on_next(None)
        assert dialog.view_date == original_date
        assert dialog.title_input.GetValue() == "Draft"
        dialog.on_new(None)
        assert dialog.title_input.GetValue() == "Draft"
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_calendar_does_not_duplicate_save_after_refresh_error(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    dialog = CalendarDialog(None, store)
    try:
        dialog.title_input.SetValue("Saved once")
        dialog.start_input.SetValue("09:00")
        dialog.end_input.SetValue("10:00")
        original = store.list_events
        monkeypatch.setattr(store, "list_events", lambda _: (_ for _ in ()).throw(sqlite3.OperationalError()))
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.OK)
        dialog.on_save(None)
        monkeypatch.setattr(store, "list_events", original)
        dialog.on_save(None)
        assert len(store.list_events(dialog.view_date.isoformat())) == 1
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_calendar_range_is_chronological(tmp_path):
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    try:
        store.add_event("Second", "2026-12-13", "08:00", "09:00")
        store.add_event("First", "2026-12-12", "10:00", "11:00")
        store.add_event("Outside", "2026-12-14", "08:00", "09:00")
        assert [e["title"] for e in store.list_events_range("2026-12-12", "2026-12-13")] == [
            "First", "Second"
        ]
        assert len(store.list_events_range("2026-12-13")) == 2
    finally:
        store.close()


def test_calendar_backup_and_restore_preserve_library_and_reject_overwrite(tmp_path):
    path = tmp_path / "meetings.sqlite3"
    path.write_bytes(b"meeting library")
    backup = tmp_path / "calendar-backup.sqlite3"
    store = CalendarStore(path)
    try:
        event = store.add_event("Original", "2026-12-12", "09:00", "10:00", 15)
        store.backup_to(backup)
        with pytest.raises(FileExistsError):
            store.backup_to(backup)
        store.edit_event(event, "Changed", "2026-12-12", "09:00", "10:00", None)
        store.validate_backup(backup)
        store.restore_from(backup)
        assert store.list_events("2026-12-12")[0]["title"] == "Original"
        assert store.list_reminders(event)[0]["lead_minutes"] == 15
        assert path.read_bytes() == b"meeting library"
    finally:
        store.close()


def test_invalid_backup_does_not_replace_calendar(tmp_path):
    path = tmp_path / "meetings.sqlite3"
    invalid = tmp_path / "invalid.sqlite3"
    with sqlite3.connect(invalid) as db:
        db.execute("CREATE TABLE unrelated (value TEXT)")
    store = CalendarStore(path)
    try:
        store.add_event("Keep", "2026-12-12", "09:00", "10:00")
        with pytest.raises(ValueError):
            store.restore_from(invalid)
        assert store.list_events("2026-12-12")[0]["title"] == "Keep"
        with pytest.raises(ValueError):
            store.restore_from(store.path)
    finally:
        store.close()


def test_calendar_view_navigation_and_reminder_form(tmp_path):
    from datetime import date

    import wx

    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    store.add_event("Monday", "2026-12-07", "09:00", "10:00")
    store.add_event("Saturday", "2026-12-12", "09:00", "10:00")
    dialog = CalendarDialog(None, store)
    try:
        dialog._navigate(date(2026, 12, 12))
        dialog.view_choice.SetStringSelection("Week")
        dialog.on_view_choice(None)
        assert [e["title"] for e in dialog.events] == ["Monday", "Saturday"]
        dialog.view_choice.SetStringSelection("Agenda")
        dialog.on_view_choice(None)
        assert [e["title"] for e in dialog.events] == ["Saturday"]
        dialog.title_input.SetValue("Draft")
        dialog.view_choice.SetStringSelection("Month")
        dialog.on_view_choice(None)
        assert dialog.title_input.GetValue() == "Draft"
        dialog.date_input.SetValue("2026-12-12")
        dialog.start_input.SetValue("11:00")
        dialog.end_input.SetValue("12:00")
        dialog.reminder_enabled.SetValue(True)
        dialog.reminder_minutes.SetValue("20")
        dialog.on_save(None)
        event = next(e for e in store.list_events("2026-12-12") if e["title"] == "Draft")
        assert store.list_reminders(event["id"])[0]["lead_minutes"] == 20
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_calendar_jump_units_and_date_focus_preserve_drafts(tmp_path, monkeypatch):
    from datetime import date

    import wx

    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    dialog = CalendarDialog(None, store)
    try:
        dialog._navigate(date(2024, 2, 29))
        dialog.jump_choice.SetStringSelection("Year")
        dialog.on_next(None)
        assert dialog.view_date == date(2025, 2, 28)
        dialog.jump_choice.SetStringSelection("Month")
        dialog.on_previous(None)
        assert dialog.view_date == date(2025, 1, 28)
        dialog.jump_choice.SetStringSelection("Week")
        dialog.on_next(None)
        assert dialog.view_date == date(2025, 2, 4)
        dialog.jump_choice.SetStringSelection("Day")
        dialog.on_previous(None)
        assert dialog.view_date == date(2025, 2, 3)
        dialog.title_input.SetValue("Draft")
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.NO)
        dialog.on_next(None)
        assert dialog.view_date == date(2025, 2, 3)
        dialog.on_focus_date(None)
        assert dialog.title_input.GetValue() == "Draft"
        dialog.agenda_date.SetValue("2026-03-15")
        dialog.on_go_to_date(None)
        assert dialog.view_date == date(2025, 2, 3)
        assert dialog.title_input.GetValue() == "Draft"
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_calendar_details_are_read_only_and_do_not_discard_draft(tmp_path, monkeypatch):
    import wx

    from perspective_meetings import calendar_ui

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    store.add_event("Meeting", "2026-12-12", "09:00", "10:00",
                    meeting_link="https://example.invalid/meet?passcode=test")
    dialog = calendar_ui.CalendarDialog(None, store)
    shown = []

    class Details:
        def __init__(self, _parent, text):
            shown.append(text)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def ShowModal(self):
            return wx.ID_CLOSE

    try:
        dialog._navigate(date(2026, 12, 12))
        dialog.agenda.SetSelection(0)
        dialog.title_input.SetValue("Unsaved draft")
        monkeypatch.setattr(calendar_ui, "EventDetailsDialog", Details)
        dialog.on_details(None)
        assert "Title: Meeting" in shown[0]
        assert "https://example.invalid/meet?passcode=test" in shown[0]
        assert dialog.title_input.GetValue() == "Unsaved draft"
        assert store.list_events("2026-12-12")[0]["title"] == "Meeting"
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_event_details_dialog_exposes_read_only_copyable_text():
    import wx

    from perspective_meetings.calendar_ui import EventDetailsDialog
    from perspective_meetings.context_help import context_help_for

    app = wx.App.Get() or wx.App(False)
    dialog = EventDetailsDialog(None, "Title: Example")
    try:
        assert dialog.details.GetValue() == "Title: Example"
        assert not dialog.details.IsEditable()
        assert "private" in context_help_for(dialog, dialog.details)
    finally:
        dialog.Destroy()
        del app


def test_version_one_calendar_is_migrated_without_losing_events(tmp_path):
    from perspective_meetings import calendar_store

    path = tmp_path / "meetings.sqlite3"
    calendar_path = calendar_database_path(path)
    with sqlite3.connect(calendar_path) as db:
        db.execute("""CREATE TABLE events (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, event_date TEXT NOT NULL,
            start_time TEXT NOT NULL, end_time TEXT NOT NULL)""")
        db.execute("INSERT INTO events VALUES ('a', 'Old', '2026-12-12', '09:00', '10:00')")
        db.execute(f"PRAGMA application_id = {calendar_store._APPLICATION_ID}")
        db.execute("PRAGMA user_version = 1")
    store = CalendarStore(path)
    try:
        assert store.list_events("2026-12-12")[0]["title"] == "Old"
        assert store.list_reminders() == []
        assert store._db.execute("PRAGMA user_version").fetchone()[0] == 4
    finally:
        store.close()


def test_v2_migration_preserves_event_identity_reminders_and_foreign_key(tmp_path):
    from perspective_meetings import calendar_store

    path = calendar_database_path(tmp_path / "meetings.sqlite3")
    with sqlite3.connect(path) as db:
        db.execute("""CREATE TABLE events (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, event_date TEXT NOT NULL,
            start_time TEXT NOT NULL, end_time TEXT NOT NULL,
            CHECK (start_time < end_time))""")
        db.execute("CREATE INDEX events_by_date_time ON events(event_date, start_time, end_time, title)")
        db.execute("""CREATE TABLE reminders (
            id TEXT PRIMARY KEY, event_id TEXT NOT NULL REFERENCES events(id) ON DELETE CASCADE,
            lead_minutes INTEGER NOT NULL CHECK (lead_minutes >= 0),
            state TEXT NOT NULL DEFAULT 'pending'
                CHECK (state IN ('pending', 'dismissed', 'expired')),
            snooze_until REAL, time_zone TEXT NOT NULL DEFAULT 'system-local')""")
        db.execute("CREATE INDEX reminders_by_event ON reminders(event_id)")
        db.execute("INSERT INTO events VALUES ('event-1', 'Keep', '2026-12-12', '09:00', '10:00')")
        db.execute("INSERT INTO reminders VALUES ('reminder-1', 'event-1', 15, 'dismissed', NULL, 'system-local')")
        db.execute(f"PRAGMA application_id = {calendar_store._APPLICATION_ID}")
        db.execute("PRAGMA user_version = 2")
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    try:
        event = store.list_events("2026-12-12")[0]
        assert event["id"] == "event-1" and event["overnight"] is False
        assert store.list_reminders()[0]["id"] == "reminder-1"
        assert store.list_reminders()[0]["state"] == "dismissed"
        assert store._db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert store._db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert event["meeting_link"] == ""
        store.backup_to(tmp_path / "migrated-backup.sqlite3")
        store.validate_backup(tmp_path / "migrated-backup.sqlite3")
    finally:
        store.close()


def test_overnight_event_uses_explicit_next_day_end_and_round_trips_backup(tmp_path):
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    backup = tmp_path / "calendar.sqlite3"
    try:
        event = store.add_event(
            "Night shift", "2026-12-12", "23:00", "01:00", 30, overnight=True
        )
        assert store.list_events("2026-12-12")[0]["overnight"] is True
        store.backup_to(backup)
        store.delete_event(event)
        store.restore_from(backup)
        assert store.list_events("2026-12-12")[0]["overnight"] is True
        with pytest.raises(ValueError, match="earlier"):
            store.add_event("Ambiguous", "2026-12-12", "09:00", "10:00", overnight=True)
    finally:
        store.close()


def test_finite_recurrence_occurrences_support_explicit_series_or_single_edits(tmp_path):
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    try:
        first = store.add_event(
            "Practice", "2026-12-01", "09:00", "10:00", 15,
            recurrence_frequency="weekly", recurrence_interval=2, occurrence_count=3,
        )
        occurrences = store.list_events_range("2026-12-01", "2027-01-31")
        assert [event["date"] for event in occurrences] == [
            "2026-12-01", "2026-12-15", "2026-12-29"
        ]
        assert [event["occurrence_index"] for event in occurrences] == [1, 2, 3]
        assert len(store.list_reminders()) == 3
        backup = tmp_path / "recurrence-backup.sqlite3"
        store.backup_to(backup)
        store.validate_backup(backup)

        second = occurrences[1]
        store.edit_event(second["id"], "One exception", "2026-12-16", "10:00", "11:00",
                         overnight=False)
        assert store.list_events("2026-12-16")[0]["title"] == "One exception"
        store.edit_series(first, "Practice moved", "2026-12-02", "20:00", "21:00")
        shifted = store.list_events_range("2026-12-02", "2027-01-02")
        assert [event["date"] for event in shifted] == [
            "2026-12-02", "2026-12-17", "2026-12-30"
        ]
        assert all(event["title"] == "Practice moved" for event in shifted)
        assert all(event["start"] == "20:00" for event in shifted)

        store.delete_event(shifted[1]["id"])
        assert len(store.list_events_range("2026-12-02", "2027-01-02")) == 2
        store.delete_series(first)
        assert store.list_events_range("2026-12-02", "2027-01-02") == []
        assert store.list_reminders() == []
    finally:
        store.close()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"recurrence_frequency": "monthly", "occurrence_count": 2},
        {"recurrence_frequency": "daily", "recurrence_interval": 31, "occurrence_count": 2},
        {"recurrence_frequency": "weekly", "occurrence_count": 367},
        {"occurrence_count": True},
        {"recurrence_interval": True},
    ],
)
def test_recurrence_limits_reject_without_partial_events(tmp_path, kwargs):
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    try:
        with pytest.raises(ValueError):
            store.add_event("Too much", "2026-12-12", "09:00", "10:00", **kwargs)
        assert store.list_events_range("2026-12-12") == []
    finally:
        store.close()


def test_calendar_ui_creates_weekly_overnight_recurrence(tmp_path):
    import wx

    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    dialog = CalendarDialog(None, store)
    try:
        dialog.title_input.SetValue("Overnight practice")
        dialog.date_input.SetValue("2026-12-12")
        dialog.start_input.SetValue("23:00")
        dialog.end_input.SetValue("01:00")
        dialog.overnight_input.SetValue(True)
        dialog.recurrence_choice.SetSelection(2)
        dialog.recurrence_interval.SetValue("1")
        dialog.recurrence_count.SetValue("3")
        dialog.on_save(None)
        events = store.list_events_range("2026-12-12", "2027-01-02")
        assert [event["date"] for event in events] == [
            "2026-12-12", "2026-12-19", "2026-12-26"
        ]
        assert all(event["overnight"] for event in events)
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_calendar_ui_requires_explicit_scope_for_recurrence_edits_and_deletes(
    tmp_path, monkeypatch
):
    import wx

    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    start = date.today()
    store.add_event(
        "Series", start.isoformat(), "09:00", "10:00",
        recurrence_frequency="daily", occurrence_count=2,
    )
    original_ids = {
        event["id"] for event in store.list_events_range(start.isoformat())
    }
    dialog = CalendarDialog(None, store)
    try:
        dialog._navigate(start)
        dialog.agenda.SetSelection(0)
        dialog.on_edit(None)
        dialog.title_input.SetValue("Z exception")
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.NO)
        dialog.on_save(None)
        events = store.list_events_range(start.isoformat())
        assert len(events) == 2
        assert sum(event["title"] == "Z exception" for event in events) == 1
        dialog._navigate(start)
        exception_id = next(event["id"] for event in dialog.events if event["title"] == "Z exception")
        dialog.agenda.SetSelection(next(
            index for index, event in enumerate(dialog.events) if event["id"] == exception_id
        ))
        dialog.on_delete(None)
        remaining = store.list_events_range(start.isoformat())
        assert len(remaining) == 1
        assert remaining[0]["series_id"] is not None
        assert remaining[0]["id"] in original_ids - {exception_id}
        assert remaining[0]["title"] == "Series"
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_event_link_persists_edits_and_is_optional(tmp_path):
    path = tmp_path / "meetings.sqlite3"
    link = "https://example.invalid/meeting?pwd=full%2Bpasscode&name=Deb#join"
    store = CalendarStore(path)
    event = store.add_event("Deb's meeting", "2026-12-12", "09:00", "10:00",
                            meeting_link=link)
    store.close()
    store = CalendarStore(path)
    try:
        assert store.get_event(event)["meeting_link"] == link
        store.edit_event(event, "Renamed", "2026-12-12", "09:00", "10:00")
        assert store.get_event(event)["meeting_link"] == link
        replacement = "https://example.invalid/other?token=keep&pwd=unchanged"
        store.edit_event(event, "Renamed", "2026-12-12", "09:00", "10:00",
                         meeting_link=replacement)
        assert store.get_event(event)["meeting_link"] == replacement
        with pytest.raises(ValueError, match="unsupported"):
            store.edit_event(event, "Do not save", "2026-12-12", "09:00", "10:00",
                             meeting_link="javascript:alert('secret')")
        assert store.get_event(event)["title"] == "Renamed"
        assert store.get_event(event)["meeting_link"] == replacement
        store.edit_event(event, "No link", "2026-12-12", "09:00", "10:00",
                         meeting_link="")
        assert store.get_event(event)["meeting_link"] == ""
    finally:
        store.close()


def test_recurring_overnight_links_edit_and_backup_without_loss(tmp_path):
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    link = "https://example.invalid/night?pwd=keep%2Fthis&room=1"
    backup = tmp_path / "private-calendar.sqlite3"
    try:
        first = store.add_event(
            "Night meeting", "2026-12-12", "23:00", "01:00", 15,
            overnight=True, recurrence_frequency="daily", occurrence_count=3,
            meeting_link=link,
        )
        events = store.list_events_range("2026-12-12")
        assert all(event["meeting_link"] == link for event in events)
        second = events[1]["id"]
        store.edit_event(second, "Night exception", "2026-12-13", "23:00", "01:00",
                         overnight=True, meeting_link="")
        assert store.get_event(first)["meeting_link"] == link
        store.edit_series(first, "Night renamed", "2026-12-12", "23:00", "01:00",
                          overnight=True)
        assert store.get_event(second)["meeting_link"] == ""
        store.backup_to(backup)
        store.edit_series(first, "Night renamed", "2026-12-12", "23:00", "01:00",
                          overnight=True, meeting_link="https://example.invalid/new?pwd=2")
        assert all(event["meeting_link"].endswith("pwd=2")
                   for event in store.list_events_range("2026-12-12"))
        store.restore_from(backup)
        assert store.get_event(first)["meeting_link"] == link
        assert store.get_event(second)["meeting_link"] == ""
        assert len(store.list_reminders()) == 3
    finally:
        store.close()


def test_v3_calendar_and_backup_migrate_links_without_altering_source_backup(tmp_path):
    from perspective_meetings import calendar_store

    database = tmp_path / "meetings.sqlite3"
    calendar_path = calendar_database_path(database)
    old = CalendarStore.__new__(CalendarStore)
    old._db = sqlite3.connect(calendar_path)
    old._create_v3_schema()
    old._db.execute(
        """INSERT INTO events(id, title, event_date, start_time, end_time, overnight)
           VALUES ('night', 'Old night', '2026-12-12', '23:00', '01:00', 1)"""
    )
    old._db.execute(
        "INSERT INTO reminders(id, event_id, lead_minutes, state) "
        "VALUES ('keep-reminder', 'night', 15, 'dismissed')"
    )
    old._db.execute(f"PRAGMA application_id = {calendar_store._APPLICATION_ID}")
    old._db.execute("PRAGMA user_version = 3")
    old._db.commit()
    old_backup = tmp_path / "v3-backup.sqlite3"
    with sqlite3.connect(old_backup) as destination:
        old._db.backup(destination)
    old.close()
    original_backup = old_backup.read_bytes()
    store = CalendarStore(database)
    try:
        assert store.get_event("night")["meeting_link"] == ""
        assert store.get_event("night")["overnight"] is True
        assert store.list_reminders()[0]["state"] == "dismissed"
        store.edit_event("night", "Changed", "2026-12-12", "23:00", "01:00",
                         overnight=True, meeting_link="https://example.invalid/?pwd=private")
        store.restore_from(old_backup)
        assert store.get_event("night")["title"] == "Old night"
        assert store.get_event("night")["meeting_link"] == ""
        assert old_backup.read_bytes() == original_backup
    finally:
        store.close()


def test_calendar_link_form_prefill_is_unsaved_and_preserves_drafts(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    meeting = {"name": "Deb's meeting", "url": "https://example.invalid/?pwd=complete&room=2"}
    dialog = CalendarDialog(None, store, meeting=meeting)
    try:
        assert dialog.title_input.GetValue() == meeting["name"]
        assert dialog.link_input.GetValue() == meeting["url"]
        assert store.list_events_range("0001-01-01") == []
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.NO)
        assert dialog.prefill_meeting({"name": "Replace", "url": ""}) is False
        dialog.on_new(None)
        assert dialog.title_input.GetValue() == meeting["name"]
        dialog.start_input.SetValue("09:00")
        dialog.end_input.SetValue("10:00")
        dialog.reminder_enabled.SetValue(True)
        dialog.on_save(None)
        event = store.list_events(dialog.view_date.isoformat())[0]
        assert event["meeting_link"] == meeting["url"]
        assert len(store.list_reminders(event["id"])) == 1
        dialog.agenda.SetSelection(0)
        dialog.on_edit(None)
        assert dialog.link_input.GetValue() == meeting["url"]
        dialog.link_input.SetValue("")
        dialog.on_save(None)
        assert store.get_event(event["id"])["meeting_link"] == ""
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_join_is_explicit_and_revalidates_current_saved_link(tmp_path, monkeypatch):
    import wx

    from perspective_meetings import calendar_ui

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    opened = []
    monkeypatch.setattr(calendar_ui.os, "startfile", opened.append)
    messages = []
    monkeypatch.setattr(wx, "MessageBox", lambda message, *args, **kwargs: messages.append(message) or wx.OK)
    link = "https://example.invalid/?pwd=do-not-log"
    dialog = calendar_ui.CalendarDialog(None, store)
    try:
        dialog.title_input.SetValue("Join test")
        dialog.start_input.SetValue("09:00")
        dialog.end_input.SetValue("10:00")
        dialog.link_input.SetValue(link)
        dialog.on_save(None)
        dialog.agenda.SetSelection(0)
        dialog.on_edit(None)
        assert opened == []
        current = dialog.events[0]
        dialog.link_input.SetValue("https://example.invalid/draft?pwd=unsaved")
        dialog.on_join(None)
        assert opened == []
        assert "Save your event changes" in dialog.status.GetLabel()
        dialog.link_input.SetValue(link)
        replacement = "https://example.invalid/new?pwd=keep-query"
        store.edit_event(current["id"], current["title"], current["date"],
                         current["start"], current["end"], meeting_link=replacement)
        dialog.on_join(None)
        assert opened == [replacement]

        def fail_open(_link):
            raise OSError(f"Cannot open {replacement}")

        monkeypatch.setattr(calendar_ui.os, "startfile", fail_open)
        dialog.on_join(None)
        assert "keep-query" not in messages[-1]
        assert "registered application" in messages[-1]
        store._db.execute("UPDATE events SET meeting_link = ? WHERE id = ?",
                          ("file:///private-secret", current["id"]))
        store._db.commit()
        dialog.on_join(None)
        assert len(opened) == 1
        assert "unsupported" in messages[-1]
        assert "private-secret" not in messages[-1]
        store.edit_event(current["id"], current["title"], current["date"],
                         current["start"], current["end"], meeting_link="")
        dialog.on_join(None)
        assert "no meeting link" in messages[-1]
        assert len(opened) == 1
        store.delete_event(current["id"])
        dialog.on_join(None)
        assert "no longer exists" in messages[-1]
        assert len(opened) == 1
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_calendar_backup_discloses_private_links_before_writing(tmp_path, monkeypatch):
        import wx

        from perspective_meetings.calendar_ui import CalendarDialog

        app = wx.App.Get() or wx.App(False)
        store = CalendarStore(tmp_path / "meetings.sqlite3")
        dialog = CalendarDialog(None, store)
        messages = []
        monkeypatch.setattr(
            wx, "MessageBox",
            lambda message, *args, **kwargs: messages.append(message) or wx.NO,
        )
        monkeypatch.setattr(
            wx, "FileDialog", lambda *args, **kwargs: pytest.fail("A declined backup must not write"),
        )
        try:
            dialog.on_backup(None)
            assert "complete private meeting links and passcodes" in messages[0]
            assert "not encrypted" in messages[0]
        finally:
            dialog.Destroy()
            store.close()
            del app


def test_open_calendar_prefill_api_never_saves_or_opens(tmp_path, monkeypatch):
    import wx

    from perspective_meetings import calendar_ui

    app = wx.App.Get() or wx.App(False)
    meeting = {"name": "Prefilled", "url": "https://example.invalid/?pwd=keep"}
    monkeypatch.setattr(
        calendar_ui.os, "startfile",
        lambda _: pytest.fail("Prefilling must not open a link"),
    )

    def inspect_draft(dialog):
        assert dialog.title_input.GetValue() == meeting["name"]
        assert dialog.link_input.GetValue() == meeting["url"]
        assert dialog.editing_id is None
        assert dialog.store.list_events_range("0001-01-01") == []
        return wx.ID_CANCEL

    monkeypatch.setattr(calendar_ui.CalendarDialog, "ShowModal", inspect_draft)
    assert calendar_ui.open_calendar(None, tmp_path / "meetings.sqlite3", meeting) == wx.ID_CANCEL
    del app
