from datetime import date, datetime

import pytest

from perspective_meetings.calendar_store import CalendarStore
from perspective_meetings.reminders import (
    dismiss_reminder,
    due_reminders,
    snooze_reminder,
)


def epoch(value):
    return datetime.fromisoformat(value).timestamp()


def test_reminders_are_opt_in_persistent_and_reconciled(tmp_path):
    path = tmp_path / "meetings.sqlite3"
    store = CalendarStore(path)
    event = store.add_event("Planning", "2026-12-12", "09:00", "10:00")
    assert store.list_reminders() == []
    first = store.add_reminder(event, 15)
    second = store.add_reminder(event, 5)
    store.close()
    store = CalendarStore(path)
    try:
        assert due_reminders(store, epoch("2026-12-12T08:44")) == []
        assert [r["id"] for r in due_reminders(store, epoch("2026-12-12T08:45"))] == [first]
        snooze_reminder(store, first, 10, epoch("2026-12-12T08:45"))
        assert {r["id"] for r in due_reminders(store, epoch("2026-12-12T08:55"))} == {first, second}
        dismiss_reminder(store, first)
        assert [r["id"] for r in due_reminders(store, epoch("2026-12-12T09:30"))] == [second]
        assert due_reminders(store, epoch("2026-12-12T10:00")) == []
        assert [r["state"] for r in store.list_reminders()] == ["dismissed", "expired"]
    finally:
        store.close()


def test_event_changes_reschedule_and_delete_reminders(tmp_path):
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    try:
        event = store.add_event("Event", "2026-12-12", "09:00", "10:00", 15)
        reminder = store.list_reminders(event)[0]
        dismiss_reminder(store, reminder["id"])
        store.edit_event(event, "Renamed", "2026-12-12", "09:00", "10:00")
        assert store.list_reminders(event)[0]["state"] == "dismissed"
        store.edit_event(event, "Renamed", "2026-12-13", "09:00", "10:00")
        assert store.list_reminders(event)[0]["state"] == "pending"
        store.delete_event(event)
        assert store.list_reminders() == []
    finally:
        store.close()


def test_invalid_reminder_does_not_save_event(tmp_path):
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    try:
        with pytest.raises(ValueError):
            store.add_event("Event", "2026-12-12", "09:00", "10:00", -1)
        assert store.list_events("2026-12-12") == []
        with pytest.raises(ValueError):
            snooze_reminder(store, "missing", 0, 0)
    finally:
        store.close()


def test_reminders_can_be_edited_and_deleted_independently(tmp_path):
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    try:
        event = store.add_event("Event", "2026-12-12", "09:00", "10:00", 10)
        first = store.list_reminders(event)[0]["id"]
        second = store.add_reminder(event, 5)
        dismiss_reminder(store, first)
        store.edit_reminder(first, 20)
        assert [(r["id"], r["lead_minutes"], r["state"]) for r in store.list_reminders()] == [
            (first, 20, "pending"), (second, 5, "pending")
        ]
        store.delete_reminder(first)
        assert [r["id"] for r in store.list_reminders()] == [second]
    finally:
        store.close()


def test_overnight_reminder_remains_active_until_following_local_day_end(tmp_path):
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    try:
        event = store.add_event(
            "Overnight", "2026-12-12", "23:00", "01:00", 30, overnight=True
        )
        reminder = store.list_reminders(event)[0]["id"]
        assert [row["id"] for row in due_reminders(
            store, epoch("2026-12-12T22:30")
        )] == [reminder]
        assert [row["id"] for row in due_reminders(
            store, epoch("2026-12-13T00:30")
        )] == [reminder]
        assert due_reminders(store, epoch("2026-12-13T01:00")) == []
        assert store.list_reminders(event)[0]["state"] == "expired"
    finally:
        store.close()


def test_due_event_is_identified_without_its_private_link(tmp_path, caplog):
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    try:
        event = store.add_event(
            "Deb's meeting", "2026-12-12", "09:00", "10:00", 15,
            meeting_link="https://example.invalid/?pwd=never-log&secret=complete",
        )
        due = due_reminders(store, epoch("2026-12-12T08:45"))
        assert len(due) == 1
        assert due[0]["event_id"] == event
        assert due[0]["title"] == "Deb's meeting"
        assert "meeting_link" not in due[0]
        assert "never-log" not in repr(due)
        assert "never-log" not in caplog.text
    finally:
        store.close()


def test_scheduler_snoozes_then_dismisses_without_duplicate_alert(tmp_path, monkeypatch):
    import wx

    from perspective_meetings import reminders
    from perspective_meetings.reminder_ui import ReminderScheduler

    app = wx.App.Get() or wx.App(False)
    path = tmp_path / "meetings.sqlite3"
    store = CalendarStore(path)
    event = store.add_event(
        "Private planning", "2026-12-12", "09:00", "10:00", 15,
        meeting_link="https://example.invalid/?pwd=never-in-reminder",
    )
    now = [epoch("2026-12-12T08:45")]
    monkeypatch.setattr(reminders.time, "time", lambda: now[0])
    results = iter([wx.ID_YES, wx.ID_NO])
    messages = []

    class FakeDialog:
        def __init__(self, _parent, message, *_args):
            messages.append(message)

        def SetYesNoCancelLabels(self, *_args):
            pass

        def ShowModal(self):
            return next(results)

        def Destroy(self):
            pass

    monkeypatch.setattr(wx, "MessageDialog", FakeDialog)
    frame = wx.Frame(None)
    callbacks = []
    scheduler = ReminderScheduler(frame, path, on_due=lambda: callbacks.append(True))
    try:
        scheduler.start()
        scheduler.check_now()
        assert len(messages) == 1
        assert "Private planning" in messages[0]
        assert "https://" not in messages[0]
        assert "never-in-reminder" not in messages[0]
        from perspective_meetings.date_format import for_window
        assert for_window(frame).format(date(2026, 12, 12)) in messages[0]
        assert "09:00" in messages[0] and "10:00" in messages[0]
        now[0] += 300
        scheduler.check_now()
        scheduler.check_now()
        assert len(messages) == 2
        assert callbacks == [True, True]
        assert store.list_reminders(event)[0]["state"] == "dismissed"
    finally:
        scheduler.stop()
        frame.Destroy()
        store.close()
        del app


def test_reminders_dialog_f1_covers_controls_and_preserves_input(tmp_path, monkeypatch):
    import wx

    from perspective_meetings import context_help
    from perspective_meetings.reminder_ui import RemindersDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    store.add_event("Private event", "2026-12-12", "09:00", "10:00", 15)
    dialog = RemindersDialog(None, store)
    dialog.Show()
    dialog.reminders.SetSelection(0)
    dialog.lead.SetValue("42")
    app.Yield()
    messages = []
    monkeypatch.setattr(
        context_help.ContextHelpDialog, "ShowModal",
        lambda help_dialog: messages.append(
            help_dialog.GetSizer().GetItem(0).GetWindow().GetLabel()
        ) or wx.ID_OK,
    )
    try:
        controls = [
            dialog.reminders, dialog.lead, dialog.add, dialog.edit, dialog.delete,
            dialog.snooze, dialog.dismiss, dialog.FindWindow(wx.ID_CLOSE),
        ]
        for control in controls:
            context_help.show_context_help(dialog, control)
            assert wx.Window.FindFocus() == control
        assert len(set(messages)) == len(controls)
        assert all("Private event" not in message for message in messages)
        assert dialog.lead.GetValue() == "42"
        assert dialog.reminders.GetSelection() == 0
        assert store.list_reminders()[0]["lead_minutes"] == 15
        assert "delivery is not guaranteed" in context_help.context_help_for(dialog, dialog)

        seen = []
        monkeypatch.setattr(context_help, "show_context_help", lambda window: seen.append(window))
        event = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
        event.SetKeyCode(wx.WXK_F1)
        dialog.GetEventHandler().ProcessEvent(event)
        assert seen == [dialog]
    finally:
        dialog.Destroy()
        store.close()
        del app
