import sys
from concurrent.futures import Future
from datetime import datetime

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows wx shell")
wx = pytest.importorskip("wx")
pytest.importorskip("caldav")

from perspective_meetings import context_help
from perspective_meetings.icloud_ui import ICloudDialog


def test_icloud_dialog_starts_disconnected_and_explains_credentials():
    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        assert dialog.connect_button.IsEnabled()
        assert not dialog.refresh_button.IsEnabled()
        assert not dialog.add_button.IsEnabled()
        assert not dialog.save_button.IsEnabled()
        assert not dialog.delete_button.IsEnabled()
        assert dialog.inputs["password"].HasFlag(wx.TE_PASSWORD)
        assert "app-specific" in context_help.context_help_for(
            dialog, dialog.inputs["password"]
        )
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


def test_calendar_change_clears_event_without_starting_refresh(monkeypatch):
    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        refreshed = []
        monkeypatch.setattr(dialog, "on_refresh", lambda _event: refreshed.append(dialog.calendar))
        dialog.calendars = [object(), object()]
        dialog.calendar_choice.Set(["First", "Second"])
        dialog.calendar_choice.SetSelection(0)
        dialog.on_calendar(None)
        dialog.loaded_event = object()
        dialog.loaded_version = '"version"'
        dialog.loaded_details = {"title": "Original"}
        dialog.calendar_choice.SetSelection(1)
        dialog.on_calendar(None)
        assert dialog.calendar is dialog.calendars[1]
        assert dialog.loaded_event is None
        assert not dialog.delete_button.IsEnabled()
        assert not refreshed
        assert "Refresh events" in dialog.status.GetValue()
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


def test_uncertain_operation_requires_event_to_be_reloaded():
    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        dialog.loaded_event = object()
        dialog.loaded_version = '"version"'
        dialog.loaded_details = {"title": "Original"}
        dialog.future = Future()
        dialog.future.set_exception(OSError("connection lost"))
        dialog._finish(None)
        assert dialog.loaded_event is None
        assert not dialog.save_button.IsEnabled()
        assert "outcome is uncertain" in dialog.status.GetValue()
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


def test_async_operation_preserves_navigable_focus_and_focuses_results(monkeypatch):
    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        dialog.calendar = object()
        focus = [dialog.refresh_button]
        monkeypatch.setattr(wx.Window, "FindFocus", lambda: focus[0])
        monkeypatch.setattr(dialog.status, "SetFocus", lambda: focus.__setitem__(0, dialog.status))
        monkeypatch.setattr(dialog.event_list, "SetFocus",
                            lambda: focus.__setitem__(0, dialog.event_list))
        future = Future()
        monkeypatch.setattr(dialog.executor, "submit", lambda _function: future)
        dialog._start(lambda: None, dialog._refreshed)
        assert focus[0] == dialog.status
        assert dialog.status.IsEnabled()
        assert dialog.close_button.IsEnabled()
        assert not dialog.refresh_button.IsEnabled()
        future.set_result(([object()], ["Event"]))
        dialog._finish(None)
        assert focus[0] == dialog.event_list
        assert dialog.event_list.IsEnabled()
        assert "Loaded 1" in dialog.status.GetValue()
    finally:
        dialog.timer.Stop()
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


def test_async_failure_keeps_status_focused_for_reading(monkeypatch):
    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        focus = [dialog.connect_button]
        monkeypatch.setattr(wx.Window, "FindFocus", lambda: focus[0])
        monkeypatch.setattr(dialog.status, "SetFocus", lambda: focus.__setitem__(0, dialog.status))
        future = Future()
        monkeypatch.setattr(dialog.executor, "submit", lambda _function: future)
        dialog._start(lambda: None, lambda _result: None)
        future.set_exception(OSError("connection lost"))
        dialog._finish(None)
        assert focus[0] == dialog.status
        assert "outcome is uncertain" in dialog.status.GetValue()
        assert dialog.connect_button.IsEnabled()
    finally:
        dialog.timer.Stop()
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


def test_invitations_need_two_confirmations_and_preserve_draft(monkeypatch):
    from perspective_meetings import icloud_calendar

    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        start = dialog.date_format.format_datetime(datetime(2027, 1, 4, 9), timespec="minutes")
        end = dialog.date_format.format_datetime(datetime(2027, 1, 4, 10), timespec="minutes")
        for key, value in (("title", "Meeting"), ("start", start),
                           ("end", end),
                           ("meeting_url", "https://example.test/room")):
            dialog.inputs[key].SetValue(value)
        dialog.participants = [("Alex", "alex@example.test")]
        dialog.invite_check.SetValue(True)
        dialog.calendar = object()
        dialog.principal = object()
        started = []
        monkeypatch.setattr(dialog, "_start", lambda function, callback: started.append(function))
        answers = iter([wx.YES, wx.NO])
        monkeypatch.setattr(wx, "MessageBox", lambda *_args, **_kwargs: next(answers))
        dialog.on_add(None)
        assert not started
        assert dialog.participants == [("Alex", "alex@example.test")]
        answers = iter([wx.YES, wx.YES])
        calls = []
        monkeypatch.setattr(icloud_calendar, "create_meeting_event",
                            lambda *args, **kwargs: calls.append((args, kwargs)))
        dialog.on_add(None)
        started[0]()
        assert calls[0][0][3] == (("Alex", "alex@example.test"),)
        assert calls[0][0][4] == "https://example.test/room"
        assert calls[0][1] == {"send_invitations": True, "confirmed_invitations": True}
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app
