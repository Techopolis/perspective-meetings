import threading
import time
from concurrent.futures import Future
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from perspective_meetings import icloud_agenda
from perspective_meetings.calendar_recurrence import ical_rows, local_rows, validate_range
from perspective_meetings.calendar_store import CalendarStore


def ics(body):
    return ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n" + body + "END:VCALENDAR\r\n")


def vevent(uid="one", rule="RRULE:FREQ=DAILY;COUNT=3\r\n",
           start="DTSTART:20260301T090000Z\r\n",
           end="DTEND:20260301T100000Z\r\n", extra=""):
    return ("BEGIN:VEVENT\r\n" + f"UID:{uid}\r\nSUMMARY:Meeting {uid}\r\n"
            + start + end + rule + extra + "END:VEVENT\r\n")


def test_local_series_and_real_bounded_occurrences_respect_edits_and_deletes(tmp_path):
    store = CalendarStore(tmp_path / "calendar.sqlite3")
    try:
        store.add_event("Daily", "2026-03-01", "09:00", "10:00",
                        recurrence_frequency="daily", occurrence_count=3)
        store.add_event("One-off", "2026-03-02", "09:00", "10:00")
        original = store.list_events_range("0001-01-01")
        second = next(item for item in original if item.get("occurrence_index") == 2)
        third = next(item for item in original if item.get("occurrence_index") == 3)
        store.edit_event(second["id"], "Moved", "2026-03-05", "11:00", "12:00")
        store.delete_event(third["id"])
        events = store.list_events_range("0001-01-01")
        series = local_rows(events, "Series")
        assert len(series) == 1
        assert "2 remaining of 3" in series[0].recurrence
        rows = local_rows(events, "Occurrences", date(2026, 3, 5), date(2026, 3, 5))
        assert [row.title for row in rows] == ["Moved"]
        assert "occurrence 2 of 3" in rows[0].recurrence
        assert not local_rows(events, "Occurrences", date(2026, 3, 3), date(2026, 3, 3))
    finally:
        store.close()


def test_ranges_are_explicit_and_unlimited():
    assert validate_range(date(2026, 1, 1), date(2027, 1, 1) - timedelta(days=1))
    assert validate_range(date.min, date.max) == (date.min, date.max)
    with pytest.raises(ValueError, match="precede"):
        validate_range(date(2026, 2, 1), date(2026, 1, 1))


def test_utc_weekly_occurrences_and_all_day_exclusive_end():
    data = ics(vevent(rule="RRULE:FREQ=WEEKLY;INTERVAL=2;COUNT=3\r\n"))
    rows = ical_rows(data, "Work", "Occurrences", date(2026, 3, 1), date(2026, 3, 31))
    expected = [datetime(2026, 3, 1, 9, tzinfo=timezone.utc) + timedelta(days=14 * i)
                for i in range(3)]
    assert [row.start for row in rows] == [value.astimezone() for value in expected]
    all_day = ics(vevent(start="DTSTART;VALUE=DATE:20260301\r\n",
                         end="DTEND;VALUE=DATE:20260303\r\n"))
    rows = ical_rows(all_day, "Home", "Occurrences", date(2026, 3, 2), date(2026, 3, 2))
    assert len(rows) == 1
    assert rows[0].start == date(2026, 3, 2)
    assert rows[0].end == date(2026, 3, 4)


def test_iana_tzid_expansion_tracks_dst_and_exact_duration():
    from zoneinfo import ZoneInfo

    data = ics(vevent(start="DTSTART;TZID=America/New_York:20260307T013000\r\n",
                      end="DTEND;TZID=America/New_York:20260307T033000\r\n"))
    rows = ical_rows(data, "Work", "Occurrences", date(2026, 3, 6), date(2026, 3, 10))
    assert len(rows) == 3
    expected = [datetime(2026, 3, day, 1, 30, tzinfo=ZoneInfo("America/New_York"))
                for day in (7, 8, 9)]
    assert [row.start.astimezone(timezone.utc) for row in rows] == [
        value.astimezone(timezone.utc) for value in expected
    ]
    assert all(row.end.astimezone(timezone.utc) - row.start.astimezone(timezone.utc)
               == timedelta(hours=2) for row in rows)


def test_nonexistent_occurrence_skipped_and_ambiguous_time_reported():
    gap = ics(vevent(start="DTSTART;TZID=America/New_York:20260307T023000\r\n",
                     end="DTEND;TZID=America/New_York:20260307T033000\r\n"))
    rows = ical_rows(gap, "Work", "Occurrences", date(2026, 3, 6), date(2026, 3, 12))
    utc_days = [row.start.astimezone(timezone.utc).day for row in rows]
    assert utc_days == [7, 9, 10]
    fold = ics(vevent(start="DTSTART;TZID=America/New_York:20261031T013000\r\n",
                      end="DTEND;TZID=America/New_York:20261031T023000\r\n"))
    rows = ical_rows(fold, "Work", "Occurrences", date(2026, 10, 30), date(2026, 11, 5))
    assert len(rows) == 1 and "ambiguous" in rows[0].recurrence


def test_monthly_yearly_until_and_open_ended():
    monthly = ics(vevent(start="DTSTART:20260131T090000Z\r\n",
                         end="DTEND:20260131T100000Z\r\n",
                         rule="RRULE:FREQ=MONTHLY;COUNT=4\r\n"))
    rows = ical_rows(monthly, "Work", "Occurrences", date(2026, 1, 1), date(2026, 8, 1))
    assert [(row.start.astimezone(timezone.utc).month, row.start.astimezone(timezone.utc).day)
            for row in rows] == [(1, 31), (3, 31), (5, 31), (7, 31)]
    yearly = ics(vevent(start="DTSTART;VALUE=DATE:20240229\r\n",
                        end="DTEND;VALUE=DATE:20240301\r\n",
                        rule="RRULE:FREQ=YEARLY;COUNT=3\r\n"))
    rows = ical_rows(yearly, "Work", "Occurrences", date(2024, 1, 1), date(2033, 1, 1))
    assert [row.start.year for row in rows] == [2024, 2028, 2032]
    until = ics(vevent(rule="RRULE:FREQ=DAILY;UNTIL=20260303T090000Z\r\n"))
    rows = ical_rows(until, "Work", "Occurrences", date(2026, 3, 1), date(2026, 3, 10))
    assert len(rows) == 3
    endless = ics(vevent(start="DTSTART:19000101T090000Z\r\n",
                         end="DTEND:19000101T100000Z\r\n", rule="RRULE:FREQ=DAILY\r\n"))
    rows = ical_rows(endless, "Work", "Occurrences", date(2050, 1, 1), date(2050, 1, 3))
    assert len(rows) == 3
    rows = ical_rows(endless, "Work", "Occurrences", date.min, date.max)
    assert len(rows) == 1 and "limit" in rows[0].recurrence


def test_exdate_rdate_and_embedded_override_are_applied():
    master = vevent(extra="EXDATE:20260302T090000Z\r\nRDATE:20260306T090000Z\r\n")
    moved = vevent(start="DTSTART:20260308T120000Z\r\n", end="DTEND:20260308T130000Z\r\n",
                   rule="", extra="RECURRENCE-ID:20260303T090000Z\r\n").replace(
                       "SUMMARY:Meeting one", "SUMMARY:Moved")
    rows = ical_rows(ics(master + moved), "Work", "Occurrences", date(2026, 3, 1), date(2026, 3, 10))
    assert [row.start.astimezone(timezone.utc).day for row in rows] == [1, 6, 8]
    assert [row.title for row in rows] == ["Meeting one", "Meeting one", "Moved"]
    orphan = moved.replace("20260303T090000Z", "20260304T090000Z")
    rows = ical_rows(ics(master + orphan), "Work", "Occurrences", date(2026, 3, 1), date(2026, 3, 10))
    assert len(rows) == 1 and "could not be matched" in rows[0].recurrence


def test_cancelled_override_and_all_day_exclusions():
    master = vevent(start="DTSTART;VALUE=DATE:20260301\r\n",
                    end="DTEND;VALUE=DATE:20260302\r\n",
                    extra="EXDATE;VALUE=DATE:20260302\r\nRDATE;VALUE=DATE:20260306\r\n")
    cancelled = ("BEGIN:VEVENT\r\nUID:one\r\n"
                 "RECURRENCE-ID;VALUE=DATE:20260303\r\nSTATUS:CANCELLED\r\nEND:VEVENT\r\n")
    rows = ical_rows(ics(master + cancelled), "Work", "Occurrences",
                     date(2026, 3, 1), date(2026, 3, 10))
    assert [row.start for row in rows] == [date(2026, 3, 1), date(2026, 3, 6)]
    assert [row.end for row in rows] == [date(2026, 3, 2), date(2026, 3, 7)]


def test_iana_embedded_timezone_is_verified():
    from perspective_meetings.icloud_calendar import create_ical

    data = create_ical("DST", "2026-03-07 09:00", "2026-03-07 10:00",
                       "America/New_York", "Daily", 1, 3)
    rows = ical_rows(data, "Work", "Occurrences", date(2026, 3, 6), date(2026, 3, 11))
    assert len(rows) == 3
    assert [row.start.astimezone(timezone.utc).hour for row in rows] == [14, 13, 13]
    changed = data.replace("TZOFFSETTO:-0400", "TZOFFSETTO:-0500").replace(
        "TZOFFSETFROM:-0400", "TZOFFSETFROM:-0500")
    rows = ical_rows(changed, "Work", "Occurrences", date(2026, 3, 6), date(2026, 3, 11))
    assert len(rows) == 1 and "time zone differs" in rows[0].recurrence


def test_long_local_range_and_strict_result_limit(tmp_path, monkeypatch):
    from perspective_meetings import calendar_recurrence

    store = CalendarStore(tmp_path / "calendar.sqlite3")
    try:
        store.add_event("Weekly", "2020-01-01", "09:00", "10:00",
                        recurrence_frequency="weekly", occurrence_count=100)
        rows = local_rows(store.iter_recurring_events("2020-01-01", "2025-01-01"),
                          "Occurrences", date(2020, 1, 1), date(2025, 1, 1))
        assert len(rows) == 100
        monkeypatch.setattr(calendar_recurrence, "MAX_RESULTS", 2)
        with pytest.raises(ValueError, match="More than 2"):
            local_rows(store.iter_recurring_events(), "Occurrences", date.min, date.max)
    finally:
        store.close()


def test_resource_inspection_limit_never_returns_partial_calendar(monkeypatch):
    from perspective_meetings import calendar_recurrence

    client = SimpleNamespace(close=lambda: None)
    calendar = SimpleNamespace(url="https://caldav.icloud.com/cal/", name="Work")
    events = [SimpleNamespace(data=ics(vevent(uid=str(index)))) for index in range(3)]
    monkeypatch.setattr(calendar_recurrence, "MAX_WORK", 2)
    monkeypatch.setattr(icloud_agenda, "_connect", lambda _: (client, None, [calendar]))
    monkeypatch.setattr(icloud_agenda.cloud, "list_events", lambda _: events)
    rows, status = icloud_agenda.browse_recurrences(None, "Occurrences", date.min, date.max)
    assert rows == []
    assert "resource inspection limit" in status


@pytest.mark.parametrize("event", [
    vevent(rule="RRULE:FREQ=MONTHLY;BYDAY=MO;COUNT=3\r\n"),
    vevent(extra="EXRULE:FREQ=WEEKLY\r\n"),
    vevent(start="DTSTART:20260301T090000\r\n", end="DTEND:20260301T100000\r\n"),
    vevent(extra="STATUS:CANCELLED\r\n"),
    vevent() + vevent(extra="RECURRENCE-ID;RANGE=THISANDFUTURE:20260302T090000Z\r\n", rule=""),
])
def test_unsupported_icloud_series_are_visible_and_never_partially_expanded(event):
    for mode in ("Series", "Occurrences"):
        result = ical_rows(ics(event), "Work", mode, date(2026, 3, 1), date(2026, 3, 31))
        assert len(result) == 1
        assert result[0].start is None
        assert result[0].recurrence.startswith("Unsupported:")
        assert "No occurrences were expanded" in result[0].details


def test_nonrecurring_event_not_misclassified():
    assert ical_rows(ics(vevent(rule="")), "Work", "Series") is None


def test_detached_resource_and_parse_failure_prevent_unsafe_expansion(monkeypatch):
    client = SimpleNamespace(closed=False)
    client.close = lambda: setattr(client, "closed", True)
    calendar = SimpleNamespace(url="https://caldav.icloud.com/cal/", name="Work")
    master = SimpleNamespace(data=ics(vevent()))
    detached = SimpleNamespace(data=ics(vevent(extra="RECURRENCE-ID:20260302T090000Z\r\n", rule="")))
    monkeypatch.setattr(icloud_agenda, "_connect", lambda _: (client, None, [calendar]))
    monkeypatch.setattr(icloud_agenda.cloud, "list_events", lambda _: [master, detached])
    rows, status = icloud_agenda.browse_recurrences(None, "Occurrences",
                                                     date(2026, 3, 1), date(2026, 3, 31))
    assert len(rows) == 2 and all(row.start is None for row in rows)
    assert "unsupported" in status
    assert client.closed


def test_uninspectable_resource_quarantines_expansion_and_reports_error(monkeypatch):
    client = SimpleNamespace(close=lambda: None)
    calendar = SimpleNamespace(url="https://caldav.icloud.com/cal/", name="Work")
    events = [SimpleNamespace(data=ics(vevent())), SimpleNamespace(data="not icalendar")]
    monkeypatch.setattr(icloud_agenda, "_connect", lambda _: (client, None, [calendar]))
    monkeypatch.setattr(icloud_agenda.cloud, "list_events", lambda _: events)
    rows, status = icloud_agenda.browse_recurrences(None, "Occurrences",
                                                     date(2026, 3, 1), date(2026, 3, 31))
    assert len(rows) == 1 and rows[0].start is None
    assert "could not be inspected" in rows[0].recurrence
    assert "1 resources could not be inspected" in status


def test_recurring_dialog_readonly_local_and_choice_changes_do_not_prompt(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_recurrence_ui import RecurringEventsDialog
    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "calendar.sqlite3")
    today = date.today()
    store.add_event("Daily", today.isoformat(), "09:00", "10:00",
                    recurrence_frequency="daily", occurrence_count=3)
    parent = CalendarDialog(None, store, data_dir=tmp_path)
    dialog = RecurringEventsDialog(parent, store, tmp_path)
    dialog.Show()
    try:
        dialog.on_refresh(None)
        assert len(dialog.rows) == 1
        assert dialog.rows[0].title == "Daily"
        dialog.mode.SetStringSelection("Occurrences")
        dialog.on_change(None)
        assert dialog.first.IsEnabled() and dialog.last.IsEnabled()
        dialog.on_refresh(None)
        assert len(dialog.rows) == 3
        assert not hasattr(dialog, "delete_button")
        assert not hasattr(dialog, "edit_button")
        prompts = []
        monkeypatch.setattr(parent, "_prompt_icloud_password", lambda *a, **k: prompts.append(a))
        dialog.source.SetStringSelection("iCloud")
        dialog.source.SetFocus()
        app.Yield()
        dialog.on_change(None)
        assert not prompts and dialog.results.GetItemCount() == 0
        assert wx.Window.FindFocus() == dialog.source
    finally:
        dialog.Destroy()
        parent.Destroy()
        store.close()
        del app


def test_recurring_dialog_accepts_long_range_and_rejects_reversed(tmp_path, monkeypatch):
    import wx
    from perspective_meetings.calendar_recurrence_ui import RecurringEventsDialog
    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "calendar.sqlite3")
    parent = CalendarDialog(None, store, data_dir=tmp_path)
    dialog = RecurringEventsDialog(parent, store, tmp_path)
    calls = []
    monkeypatch.setattr(dialog, "_start_icloud", lambda *_args: calls.append(True))
    try:
        dialog.source.SetStringSelection("iCloud")
        dialog.mode.SetStringSelection("Occurrences")
        dialog.on_change(None)
        dialog.first.SetValue(dialog.date_format.format(date(2026, 1, 1)))
        dialog.last.SetValue(dialog.date_format.format(date(2028, 1, 1)))
        dialog.on_refresh(None)
        assert calls == [True]
        dialog.last.SetValue(dialog.date_format.format(date(2025, 1, 1)))
        dialog.on_refresh(None)
        assert "precede" in dialog.status.GetValue()
        assert calls == [True]
    finally:
        dialog.Destroy()
        parent.Destroy()
        store.close()
        del app


def test_recurring_icloud_load_is_async_and_session_prompt_is_explicit(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_recurrence_ui import RecurringEventsDialog
    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "calendar.sqlite3")
    parent = CalendarDialog(None, store, data_dir=tmp_path)
    dialog = RecurringEventsDialog(parent, store, tmp_path)
    calls, prompts = [], []

    def browse(_data_dir, mode, first, last, session):
        calls.append((threading.current_thread() is threading.main_thread(), session))
        if session is None:
            raise icloud_agenda.ICloudPasswordRequired("user@example.com")
        return ical_rows(ics(vevent()), "Work", mode, first, last), "connected"

    def prompt(email, owner=None):
        prompts.append((threading.current_thread() is threading.main_thread(), email, owner))
        parent._icloud_session = (email, "temporary")
        return True

    monkeypatch.setattr(icloud_agenda, "browse_recurrences", browse)
    monkeypatch.setattr(parent, "_prompt_icloud_password", prompt)
    try:
        dialog.source.SetStringSelection("iCloud")
        dialog.on_change(None)
        assert not calls and not prompts
        dialog.on_refresh(None)
        deadline = time.monotonic() + 5
        while not dialog.rows:
            app.Yield()
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert calls == [(False, None), (False, ("user@example.com", "temporary"))]
        assert prompts == [(True, "user@example.com", dialog)]
        assert dialog.rows[0].title == "Meeting one"
        assert "read-only" in dialog.rows[0].details
    finally:
        dialog.Destroy()
        parent.Destroy()
        store.close()


def test_stale_recurrence_password_request_never_prompts(tmp_path, monkeypatch):
    import wx
    from perspective_meetings.calendar_recurrence_ui import RecurringEventsDialog
    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "calendar.sqlite3")
    parent = CalendarDialog(None, store, data_dir=tmp_path)
    dialog = RecurringEventsDialog(parent, store, tmp_path)
    prompts = []
    monkeypatch.setattr(parent, "_prompt_icloud_password", lambda *args, **kwargs: prompts.append(True))
    try:
        stale = Future()
        stale.set_exception(icloud_agenda.ICloudPasswordRequired("user@example.com"))
        generation = dialog._generation
        dialog.on_change(None)
        dialog._loaded(generation, "Series", None, None, stale)
        assert not prompts
    finally:
        dialog.Destroy()
        parent.Destroy()
        store.close()
        del app


@pytest.mark.parametrize("outcome,moved", [
    ("success", False), ("success", True), ("error", False), ("warning", False),
])
def test_refresh_completion_focus_respects_user_navigation(tmp_path, monkeypatch, outcome, moved):
    import wx

    from perspective_meetings.calendar_recurrence import RecurringRow
    from perspective_meetings.calendar_recurrence_ui import RecurringEventsDialog
    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "calendar.sqlite3")
    parent = CalendarDialog(None, store, data_dir=tmp_path)
    dialog = RecurringEventsDialog(parent, store, tmp_path)
    dialog.Show()
    monkeypatch.setattr(dialog, "_start_icloud", lambda *_args: None)
    try:
        dialog.source.SetStringSelection("iCloud")
        dialog.on_change(None)
        dialog.refresh.SetFocus()
        app.Yield()
        assert wx.Window.FindFocus() == dialog.refresh
        dialog.on_refresh(None)
        generation = dialog._generation
        if moved:
            dialog.source.SetFocus()
            app.Yield()
        future = Future()
        if outcome == "error":
            future.set_exception(RuntimeError("private provider response"))
        else:
            row = RecurringRow("iCloud", "Series", date.today(),
                               date.today() + timedelta(days=1), "Daily", "read-only")
            future.set_result(([row], "connected" if outcome == "success"
                               else "connected; unsupported events"))
        dialog._loaded(generation, "Series", None, None, future)
        app.Yield()
        expected = dialog.source if moved else dialog.results if outcome == "success" else dialog.status
        assert wx.Window.FindFocus() == expected
        if outcome == "error":
            assert "private provider response" not in dialog.status.GetValue()
    finally:
        dialog.Destroy()
        parent.Destroy()
        store.close()


def test_status_accessibility_notification_and_unsupported_port(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_recurrence_ui import RecurringEventsDialog
    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "calendar.sqlite3")
    parent = CalendarDialog(None, store, data_dir=tmp_path)
    dialog = RecurringEventsDialog(parent, store, tmp_path)
    calls = []
    try:
        monkeypatch.setattr(wx, "Accessible", SimpleNamespace(
            NotifyEvent=lambda *args: calls.append(args)))
        dialog._set_status("Loaded.")
        assert dialog.status.GetValue() == "Loaded."
        assert calls == [(wx.ACC_EVENT_OBJECT_VALUECHANGE, dialog.status, wx.OBJID_CLIENT, wx.ACC_SELF)]
        monkeypatch.setattr(wx, "Accessible", SimpleNamespace(
            NotifyEvent=lambda *_args: (_ for _ in ()).throw(NotImplementedError())))
        dialog._set_status("Unavailable.")
        assert dialog.status.GetValue() == "Unavailable."
    finally:
        dialog.Destroy()
        parent.Destroy()
        store.close()
        del app
