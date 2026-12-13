import json
from datetime import date, datetime, timedelta

import pytest

from perspective_meetings.calendar_sources import AgendaItem, local_item
from perspective_meetings.calendar_view import (
    COLUMNS,
    defaults,
    read_preferences,
    sort_agenda,
    validate,
    write_preferences,
)


def items():
    return [
        local_item({"id": "l", "title": "Zulu", "date": "2026-04-03",
                    "start": "09:00", "end": "10:00"}),
        AgendaItem("iCloud", "c", "Alpha", date(2026, 3, 4), date(2026, 3, 5), {}),
        AgendaItem("iCloud", "d", "Beta", datetime(2026, 4, 3, 8),
                   datetime(2026, 4, 3, 11), {}),
    ]


@pytest.mark.parametrize("column", list(COLUMNS))
def test_sort_every_column_both_directions(column):
    rows = items()
    ascending = sort_agenda(rows, column)
    descending = sort_agenda(rows, column, True)
    assert {item.event_id for item in ascending} == {"l", "c", "d"}
    assert {item.event_id for item in descending} == {"l", "c", "d"}
    # Equal values preserve the same deterministic chronological tie order.
    if column == "source":
        assert [item.event_id for item in ascending] == ["c", "d", "l"]
        assert [item.event_id for item in descending] == ["l", "c", "d"]
    if column == "start":
        assert [item.event_id for item in ascending] == ["c", "d", "l"]
        assert [item.event_id for item in descending] == ["l", "d", "c"]
    if column == "title":
        assert [item.event_id for item in ascending] == ["c", "d", "l"]
        assert [item.event_id for item in descending] == ["l", "d", "c"]


def test_preferences_roundtrip_and_reject_invalid(tmp_path):
    prefs = {"order": ["title", "source", "start", "end", "recurrence"],
             "visible": ["title", "start"], "sort": "title", "descending": True}
    assert write_preferences(tmp_path, prefs)
    assert read_preferences(tmp_path)[0] == prefs
    data = json.loads((tmp_path / "calendar-view.json").read_text())
    assert data == prefs
    data["visible"] = ["title", "title"]
    (tmp_path / "calendar-view.json").write_text(json.dumps(data))
    restored, message = read_preferences(tmp_path)
    assert restored == defaults()
    assert "Could not read" in message
    with pytest.raises(ValueError):
        validate(data)
    assert not write_preferences(None, prefs)


def test_preferences_reject_hidden_sort_and_unknown_keys():
    prefs = defaults()
    prefs["visible"].remove("start")
    with pytest.raises(ValueError):
        validate(prefs)
    prefs = defaults()
    prefs["password"] = "not accepted"
    with pytest.raises(ValueError):
        validate(prefs)


def test_column_dialog_reorders_checked_and_hidden_columns(tmp_path):
    import wx

    from perspective_meetings.calendar_ui import CalendarColumnsDialog, CalendarDialog
    from perspective_meetings.calendar_store import CalendarStore

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "calendar.sqlite3")
    parent = CalendarDialog(None, store, data_dir=tmp_path)
    dialog = CalendarColumnsDialog(parent, defaults())
    try:
        dialog.columns.Check(1, False)
        dialog.columns.SetSelection(1)
        dialog._move(1)
        assert dialog.keys[:3] == ["source", "end", "start"]
        assert "start" not in dialog.selected_columns()
        assert dialog.columns.GetSelection() == 2
    finally:
        dialog.Destroy()
        parent.Destroy()
        store.close()
        del app


def test_gui_columns_sort_selection_persistence_and_reopen(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_store import CalendarStore
    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "calendar.sqlite3")
    today = date.today().isoformat()
    store.add_event("Zulu", today, "09:00", "10:00")
    store.add_event("Alpha", today, "10:00", "11:00")
    dialog = CalendarDialog(None, store, data_dir=tmp_path)
    try:
        assert dialog.agenda.GetColumnCount() == len(COLUMNS)
        dialog.agenda.SetSelection(0)
        selected_id = dialog.events[0]["id"]
        dialog._sort_by("title", False)
        assert [event["title"] for event in dialog.events] == ["Alpha", "Zulu"]
        assert dialog.events[dialog.agenda.GetSelection()]["id"] == selected_id
        dialog.sort_direction.SetSelection(1)
        dialog.on_sort_choice(None)
        assert [event["title"] for event in dialog.events] == ["Zulu", "Alpha"]
        assert dialog.events[dialog.agenda.GetSelection()]["id"] == selected_id

        class ChooseColumns:
            keys = ["title", "source", "start", "end", "recurrence"]
            def __init__(self, _parent, _preferences):
                pass
            def __enter__(self):
                return self
            def __exit__(self, *_args):
                pass
            def ShowModal(self):
                return wx.ID_OK
            def selected_columns(self):
                return ["source", "start"]

        monkeypatch.setattr("perspective_meetings.calendar_ui.CalendarColumnsDialog", ChooseColumns)
        dialog.on_columns(None)
        assert dialog.view_preferences["visible"] == ["source", "start"]
        assert dialog.view_preferences["sort"] == "source"
        assert not dialog.view_preferences["descending"]
        assert dialog.agenda.GetColumnCount() == 2
        assert dialog.events[dialog.agenda.GetSelection()]["id"] == selected_id
    finally:
        dialog.Destroy()
    reopened = CalendarDialog(None, store, data_dir=tmp_path)
    try:
        assert reopened.view_preferences["order"] == ["title", "source", "start", "end", "recurrence"]
        assert reopened.view_preferences["visible"] == ["source", "start"]
        assert reopened.sort_choice.GetStringSelection() == "Source"
        assert reopened.agenda.GetColumnCount() == 2
    finally:
        reopened.Destroy()
        store.close()
        del app


def test_event_navigation_remains_chronological_when_sorted_by_title(tmp_path):
    import wx

    from perspective_meetings.calendar_store import CalendarStore
    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "calendar.sqlite3")
    today = date.today()
    store.add_event("Zulu", today.isoformat(), "09:00", "10:00")
    store.add_event("Alpha", today.isoformat(), "10:00", "11:00")
    store.add_event("Tomorrow", (today + timedelta(days=1)).isoformat(), "09:00", "10:00")
    dialog = CalendarDialog(None, store, data_dir=tmp_path)
    try:
        dialog._sort_by("title", False)
        assert [event["title"] for event in dialog.events] == ["Alpha", "Zulu"]
        dialog.agenda.SetSelection(0)
        dialog.on_next_event(None)
        assert dialog.view_date == today + timedelta(days=1)
        assert dialog.events[dialog.agenda.GetSelection()]["title"] == "Tomorrow"
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_search_result_navigates_to_local_event_without_losing_cancelled_draft(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_search import SearchHit
    from perspective_meetings.calendar_sources import local_item
    from perspective_meetings.calendar_store import CalendarStore
    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "calendar.sqlite3")
    day = date.today() + timedelta(days=3)
    store.add_event("Search target", day.isoformat(), "09:00", "10:00")
    item = local_item(store.list_events_range(day.isoformat(), day.isoformat())[0])
    hit = SearchHit(item, frozenset({"title"}), frozenset())
    monkeypatch.setattr("perspective_meetings.calendar_search_ui.open_search",
                        lambda *_args: hit)
    dialog = CalendarDialog(None, store, data_dir=tmp_path)
    try:
        dialog.title_input.SetValue("Unsaved draft")
        monkeypatch.setattr(dialog, "_confirm_discard", lambda: False)
        dialog.on_search_events(None)
        assert dialog.title_input.GetValue() == "Unsaved draft"
        assert dialog.view_date != day
        monkeypatch.setattr(dialog, "_confirm_discard", lambda: True)
        dialog.on_search_events(None)
        assert dialog.view_date == day
        assert dialog.events[dialog.agenda.GetSelection()]["id"] == item.event_id
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_recurring_icloud_search_result_is_read_only(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_search import SearchHit
    from perspective_meetings.calendar_sources import AgendaItem
    from perspective_meetings.calendar_store import CalendarStore
    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "calendar.sqlite3")
    item = AgendaItem("iCloud", "occurrence", "Recurring target", date.today(),
                      date.today() + timedelta(days=1), {"read_only": True})
    hit = SearchHit(item, frozenset({"title"}), frozenset())
    monkeypatch.setattr("perspective_meetings.calendar_search_ui.open_search",
                        lambda *_args: hit)
    messages = []

    class Details:
        def __init__(self, _parent, text):
            messages.append(text)
        def __enter__(self):
            return self
        def __exit__(self, *_args):
            pass
        def ShowModal(self):
            return wx.ID_CLOSE

    monkeypatch.setattr("perspective_meetings.calendar_ui.EventDetailsDialog", Details)
    dialog = CalendarDialog(None, store, data_dir=tmp_path)
    try:
        dialog.on_search_events(None)
        assert "Recurring target" in messages[0]
        assert "read-only" in messages[0]
        assert dialog.source_choice.GetStringSelection() == "Local"
        assert dialog._pending_selection is None
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_refresh_feedback_only_moves_focus_from_refresh_button(monkeypatch):
    from types import SimpleNamespace

    import wx

    from perspective_meetings.calendar_ui import CalendarDialog

    refresh = object()
    focused = []
    status = SimpleNamespace(SetFocus=lambda: focused.append("status"),
                             SetInsertionPoint=lambda position: focused.append(position))
    dialog = SimpleNamespace(refresh_button=refresh, source_status=status)
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: refresh))
    CalendarDialog._focus_refresh_status(dialog)
    assert focused == ["status", 0]
    focused.clear()
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: object()))
    CalendarDialog._focus_refresh_status(dialog)
    assert focused == []
