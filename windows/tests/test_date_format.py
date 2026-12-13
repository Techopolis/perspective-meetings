import json
from datetime import date, datetime

import pytest

from perspective_meetings import date_format
from perspective_meetings.settings import (
    Preferences,
    load_preferences,
    save_preferences,
)


@pytest.mark.parametrize(("selection", "expected"), [
    ("iso", "2026-03-04"),
    ("mdy", "03/04/2026"),
    ("dmy", "04/03/2026"),
])
def test_selected_format_round_trip(selection, expected):
    formatter = date_format.DateFormat(selection)
    assert formatter.format(date(2026, 3, 4)) == expected
    assert formatter.parse(expected) == date(2026, 3, 4)
    with pytest.raises(ValueError):
        formatter.parse(expected.replace("2026", "2025") + "x")


def test_windows_pattern_and_unavailable_fallback(monkeypatch):
    monkeypatch.setattr(date_format, "windows_short_date", lambda: "d.M.yyyy")
    formatter = date_format.DateFormat()
    assert formatter.format(date(2026, 3, 4)) == "4.3.2026"
    assert formatter.parse("4.3.2026") == date(2026, 3, 4)
    monkeypatch.setattr(date_format, "windows_short_date", lambda: None)
    fallback = date_format.DateFormat()
    assert fallback.unavailable
    assert "unavailable" in fallback.label
    assert fallback.parse("2026-03-04") == date(2026, 3, 4)


@pytest.mark.parametrize("pattern", ["dd/MM/yy", "dddd, d MMMM yyyy", "yyyyMMdd", "'day' d/M/yyyy"])
def test_unsupported_windows_patterns_are_not_misinterpreted(pattern):
    with pytest.raises(ValueError):
        date_format._compile(pattern)


def test_dates_and_provider_precision_are_separate():
    formatter = date_format.DateFormat("dmy")
    assert formatter.parse("2026-03-04") == date(2026, 3, 4)
    assert formatter.parse_datetime("04/03/2026 09:30") == datetime(2026, 3, 4, 9, 30)
    assert formatter.input_iso("04/03/2026T09:30:45.123456-07:00") == "2026-03-04T09:30:45.123456-07:00"
    assert formatter.display_iso("2026-03-04T09:30:45.123456-07:00") == "04/03/2026T09:30:45.123456-07:00"
    with pytest.raises(ValueError):
        formatter.parse_datetime("31/02/2026 09:30")


def test_old_current_preferences_and_new_choice(tmp_path):
    path = tmp_path / "preferences.json"
    data = {"tray_enabled": False, "close_to_tray": False, "minimize_to_tray": False,
            "start_at_sign_in": False, "reminder_notifications": True}
    path.write_text(json.dumps(data), encoding="utf-8")
    assert load_preferences(path) == Preferences(reminder_notifications=True)
    assert json.loads(path.read_text(encoding="utf-8")) == data
    saved = Preferences(reminder_notifications=True, date_format="dmy")
    save_preferences(path, saved)
    assert load_preferences(path) == saved
    with pytest.raises(ValueError):
        Preferences(date_format="unknown")


def test_local_calendar_saves_iso_for_selected_display(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_store import CalendarStore
    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.GetApp() or wx.App(False)
    frame = wx.Frame(None)
    frame.preferences = Preferences(date_format="dmy")
    store = CalendarStore(tmp_path / "calendar.sqlite3")
    dialog = CalendarDialog(frame, store)
    monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
    try:
        dialog.title_input.SetValue("Example")
        dialog.date_input.SetValue("04/03/2026")
        dialog.start_input.SetValue("09:00")
        dialog.end_input.SetValue("10:00")
        dialog.on_save(None)
        assert store.list_events("2026-03-04")[0]["date"] == "2026-03-04"
        assert "04/03/2026" in dialog.agenda.GetString(0)
        dialog.agenda.SetSelection(0)
        dialog.on_edit(None)
        assert dialog.date_input.GetValue() == "04/03/2026"
    finally:
        dialog.Destroy()
        frame.Destroy()
        store.close()
        del app


def test_remote_google_edit_converts_dates_without_changing_provider_offsets(monkeypatch):
    import wx

    from perspective_meetings.calendar_ui import RemoteEditDialog

    app = wx.GetApp() or wx.App(False)
    frame = wx.Frame(None)
    frame.preferences = Preferences(date_format="dmy")
    snapshot = {"start": {"dateTime": "2026-03-04T09:00:00-07:00"},
                "end": {"dateTime": "2026-03-04T10:00:00-07:00"}}
    dialog = RemoteEditDialog(frame, "Google", "Example", snapshot)
    monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
    try:
        assert dialog.start_input.GetValue() == "04/03/2026T09:00:00-07:00"
        dialog.change_time.SetValue(True)
        dialog.start_input.SetValue("05/03/2026T09:00:00-07:00")
        dialog.end_input.SetValue("05/03/2026T10:00:00-07:00")
        monkeypatch.setattr(dialog, "EndModal", lambda result: None)
        dialog.on_preview(None)
        assert dialog.changes["start"]["dateTime"] == "2026-03-05T09:00:00-07:00"
        assert dialog.changes["end"]["dateTime"] == "2026-03-05T10:00:00-07:00"
    finally:
        dialog.Destroy()
        frame.Destroy()
        del app


def test_ics_export_receives_utc_datetimes_from_selected_format(monkeypatch):
    import wx

    from perspective_meetings import ics_ui

    app = wx.GetApp() or wx.App(False)
    frame = wx.Frame(None)
    frame.preferences = Preferences(date_format="dmy")
    dialog = ics_ui.EventExportDialog(frame, {"name": "Example", "url": "https://example.test"})
    calls = []
    monkeypatch.setattr(ics_ui, "calendar_event", lambda *args: calls.append(args))
    monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.NO)
    try:
        dialog.inputs["start"].SetValue("04/03/2026 09:00")
        dialog.inputs["end"].SetValue("04/03/2026 10:00")
        dialog.on_export(None)
        assert calls[0][2].isoformat() == "2026-03-04T09:00:00+00:00"
        assert calls[0][3].isoformat() == "2026-03-04T10:00:00+00:00"
    finally:
        dialog.Destroy()
        frame.Destroy()
        del app


def test_icloud_loaded_event_and_input_convert_at_boundary():
    import wx

    from perspective_meetings.icloud_ui import ICloudDialog

    app = wx.GetApp() or wx.App(False)
    frame = wx.Frame(None)
    frame.preferences = Preferences(date_format="dmy")
    dialog = ICloudDialog(frame)
    try:
        dialog._fill({"title": "Example", "start": "2026-03-04 09:00",
                      "end": "2026-03-04 10:00", "zone": "UTC",
                      "interval": "1", "count": "1", "repeat": "None"})
        assert dialog.inputs["start"].GetValue() == "04/03/2026 09:00"
        assert dialog._input_time("start") == "2026-03-04 09:00"
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        frame.Destroy()
        del app
