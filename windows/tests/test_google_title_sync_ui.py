from datetime import date
from contextlib import nullcontext
import threading
import time

import wx

from perspective_meetings.calendar_sources import AgendaItem
from perspective_meetings.context_help import context_help_for
from perspective_meetings.google_title_sync_ui import GoogleTitleSyncDialog, open_google_title_sync


def _dialog(tmp_path):
    local = {"id": "local", "date": "2026-02-01", "start": "09:00",
             "end": "10:00", "title": "Weekly"}
    remote = AgendaItem("Google", "remote", "Weekly", date(2026, 2, 1),
                        date(2026, 2, 2), {"etag": '"version"'})
    return GoogleTitleSyncDialog(None, tmp_path, tmp_path / "meeting.db", [local], [remote])


def test_pair_requires_confirmation_and_preserves_reviewed_versions(tmp_path, monkeypatch):
    app = wx.App.Get() or wx.App(False)
    dialog = _dialog(tmp_path)
    calls = []

    class Sync:
        def refresh(self):
            calls.append("refresh")

        def pair(self, *args, **kwargs):
            calls.append((args, kwargs))

    try:
        dialog.local_choice.SetSelection(0)
        dialog.google_choice.SetSelection(0)
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.NO)
        monkeypatch.setattr(dialog, "_start", lambda operation, callback: operation(Sync()))
        dialog.on_pair(None)
        assert not calls
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
        dialog.on_pair(None)
        assert calls == ["refresh", (("local", "remote"), {
            "confirmed": True, "local_title": "Weekly", "remote_etag": '"version"'
        })]
        assert "paired" in context_help_for(dialog, dialog.review_button).lower()
    finally:
        dialog.executor.shutdown(wait=False, cancel_futures=True)
        dialog.Destroy()
        del app


def test_title_push_requires_guest_choice(tmp_path, monkeypatch):
    app = wx.App.Get() or wx.App(False)
    dialog = _dialog(tmp_path)
    calls = []

    class Sync:
        def push(self, *args, **kwargs):
            calls.append((args, kwargs))

    result = {"state": "push", "local_title": "New", "remote": {
        "id": "remote", "summary": "Old", "etag": '"version"'
    }}
    try:
        monkeypatch.setattr(dialog, "_start", lambda operation, callback: operation(Sync()))
        answers = iter([wx.YES, wx.CANCEL])
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: next(answers))
        dialog._reviewed("local", result)
        assert not calls
        answers = iter([wx.YES, wx.NO])
        dialog._reviewed("local", result)
        assert calls == [(("local",), {
            "local_title": "New", "remote_etag": '"version"', "confirmed": True,
            "notifications_confirmed": True, "send_updates": "none"
        })]
    finally:
        dialog.executor.shutdown(wait=False, cancel_futures=True)
        dialog.Destroy()
        del app


def test_open_title_sync_can_be_declined_without_creating_dialog(tmp_path, monkeypatch):
    app = wx.App.Get() or wx.App(False)
    try:
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.NO)
        monkeypatch.setattr("perspective_meetings.google_title_sync_ui.GoogleTitleSyncDialog",
                            lambda *args: (_ for _ in ()).throw(AssertionError("unexpected dialog")))
        open_google_title_sync(None, tmp_path, tmp_path / "meeting.db", [], [])
    finally:
        del app


def test_uncertain_write_requires_explicit_review_without_retry(tmp_path, monkeypatch):
    app = wx.App.Get() or wx.App(False)
    dialog = _dialog(tmp_path)
    calls = []

    class Sync:
        def review_pending(self, *args, **kwargs):
            calls.append((args, kwargs))

    result = {"state": "pending", "local_title": "New", "remote": {
        "id": "remote", "summary": "Old", "etag": '"version"'
    }}
    try:
        monkeypatch.setattr(dialog, "_start", lambda operation, callback: operation(Sync()))
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.NO)
        dialog._reviewed("local", result)
        assert not calls
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
        dialog._reviewed("local", result)
        assert calls == [(("local",), {"remote_etag": '"version"', "reviewed": True})]
    finally:
        dialog.executor.shutdown(wait=False, cancel_futures=True)
        dialog.Destroy()
        del app


def test_copy_event_requires_preview_and_notification_confirmation(tmp_path, monkeypatch):
    app = wx.App.Get() or wx.App(False)
    dialog = _dialog(tmp_path)
    dialog.calendar_name = "Work"
    calls = []

    class Sync:
        def stage_create(self, *args, **kwargs):
            calls.append(("stage", args, kwargs))
            return "generated"

        def send_create(self, *args, **kwargs):
            calls.append(("send", args, kwargs))

        def creation_status(self, *args):
            return {"outcome": "sent"}

    preview = {"local": {"title": "Weekly", "meeting_link": "https://example.invalid/?p=1"},
               "changes": {"start": {"dateTime": "2026-02-01T09:00:00-07:00"},
                           "end": {"dateTime": "2026-02-01T10:00:00-07:00"}}}
    try:
        monkeypatch.setattr(dialog, "_start", lambda operation, callback: operation(Sync()))
        answers = iter([wx.YES, wx.CANCEL])
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: next(answers))
        dialog._creation_preview("local", preview)
        assert not calls
        answers = iter([wx.YES, wx.NO])
        dialog._creation_preview("local", preview)
        assert calls == [
            ("stage", ("local",), {"preview": preview, "confirmed": True, "plaintext_confirmed": True}),
            ("send", ("local",), {"remote_id": "generated", "confirmed": True,
                                   "notifications_confirmed": True, "send_updates": "none"}),
        ]
    finally:
        dialog.executor.shutdown(wait=False, cancel_futures=True)
        dialog.Destroy()
        del app


def test_creation_review_never_retries(tmp_path, monkeypatch):
    app = wx.App.Get() or wx.App(False)
    dialog = _dialog(tmp_path)
    calls = []

    class Sync:
        def review_creation(self, *args, **kwargs):
            calls.append((args, kwargs))

    result = {"outcome": "staged", "pending": {"state": "uncertain"},
              "remote": None, "remote_id": "generated"}
    try:
        monkeypatch.setattr(dialog, "_start", lambda operation, callback: operation(Sync()))
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.NO)
        dialog._creation_status("local", result)
        assert not calls
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
        dialog._creation_status("local", result)
        assert calls == [(("local",), {"remote_etag": None, "outcome": "not_applied", "reviewed": True})]
    finally:
        dialog.executor.shutdown(wait=False, cancel_futures=True)
        dialog.Destroy()
        del app


def test_google_sync_worker_runs_off_ui_thread_and_preserves_calendar_name(tmp_path, monkeypatch):
    app = wx.App.Get() or wx.App(False)
    dialog = _dialog(tmp_path)
    results = []

    class Agenda:
        calendar_name = "Work"

    try:
        monkeypatch.setattr("perspective_meetings.google_title_sync_ui.GoogleAgenda.restore",
                            lambda *_: Agenda())
        monkeypatch.setattr("perspective_meetings.google_title_sync_ui.open_title_sync",
                            lambda *args, **kwargs: nullcontext(object()))
        dialog._start(lambda _: threading.current_thread() is threading.main_thread(), results.append)
        deadline = time.monotonic() + 5
        while dialog.future is not None:
            dialog._on_timer(None)
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert results == [False]
        assert dialog.calendar_name == "Work"
        assert dialog.close_button.IsEnabled()
    finally:
        dialog.timer.Stop()
        dialog.executor.shutdown(wait=True, cancel_futures=True)
        dialog.Destroy()
        del app


def test_time_sync_requires_matching_zone_preview_and_guest_confirmation(tmp_path, monkeypatch):
    app = wx.App.Get() or wx.App(False)
    dialog = _dialog(tmp_path)
    calls = []

    class TimeSync:
        def __init__(self, _session):
            pass

        def push(self, *args, **kwargs):
            calls.append((args, kwargs))

    local = {"date": "2026-02-01", "start": "09:00", "end": "10:00",
             "overnight": False, "start_offset": "-07:00", "end_offset": "-07:00"}
    remote = dict(local, start="08:00", end="09:00")
    preview = {"state": "push", "zone": "America/Denver", "local": local,
               "remote_times": remote}
    try:
        monkeypatch.setattr("perspective_meetings.google_title_sync_ui.GoogleTimeSync", TimeSync)
        monkeypatch.setattr(dialog, "_start", lambda operation, callback: operation(object()))
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
        dialog._time_reviewed("local", "UTC", preview)
        assert not calls
        answers = iter([wx.YES, wx.CANCEL])
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: next(answers))
        dialog._time_reviewed("local", "America/Denver", preview)
        assert not calls
        answers = iter([wx.YES, wx.NO])
        dialog._time_reviewed("local", "America/Denver", preview)
        assert calls == [(("local",), {
            "preview": preview, "confirmed": True, "local_zone_confirmed": True,
            "notifications_confirmed": True, "send_updates": "none"
        })]
    finally:
        dialog.executor.shutdown(wait=False, cancel_futures=True)
        dialog.Destroy()
        del app
