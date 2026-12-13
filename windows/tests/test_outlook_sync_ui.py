from datetime import datetime
import threading
import time

import wx

from perspective_meetings.calendar_sources import AgendaItem
from perspective_meetings.context_help import context_help_for
from perspective_meetings.outlook import EventSnapshot
from perspective_meetings.outlook_sync import (
    BindPreview, PullPreview, PullSetupPreview, RemoteDetails, ResolutionPreview, UpdatePreview,
)
from perspective_meetings.outlook_sync_ui import OutlookSyncDialog


def _dialog(tmp_path):
    local = {"id": "local", "date": "2026-02-01", "start": "09:00",
             "end": "10:00", "title": "Weekly"}
    remote = AgendaItem("Outlook", "remote", "Weekly", datetime(2026, 2, 1, 9),
                        datetime(2026, 2, 1, 10), {})
    return OutlookSyncDialog(None, tmp_path, tmp_path / "meeting.db", [local], [remote]), local


def test_pair_confirmation_is_required_and_f1_explains_zone(tmp_path, monkeypatch):
    app = wx.App.Get() or wx.App(False)
    dialog, local = _dialog(tmp_path)
    remote = EventSnapshot("remote", '"v"', "account", "Weekly", "2026-02-01T09:00:00",
                           "2026-02-01T10:00:00", "UTC", "UTC", 0, False)
    preview = BindPreview(("account", "client"), "local", "remote", "UTC", local, remote)
    calls = []

    class Sync:
        def bind(self, *args, **kwargs):
            calls.append((args, kwargs))

    try:
        monkeypatch.setattr(dialog, "_start", lambda operation, callback: operation(Sync()))
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.NO)
        dialog._pair_preview(preview, "test@example.invalid")
        assert not calls
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
        dialog._pair_preview(preview, "test@example.invalid")
        assert calls == [((preview,), {"confirmed": True})]
        assert "IANA" in context_help_for(dialog, dialog.zone)
    finally:
        dialog.executor.shutdown(wait=False, cancel_futures=True)
        dialog.Destroy()
        del app


def test_update_cancellation_never_writes_to_outlook(tmp_path, monkeypatch):
    app = wx.App.Get() or wx.App(False)
    dialog, _ = _dialog(tmp_path)
    preview = UpdatePreview("token", ("account", "client"), "local", "remote", "Old", "New",
                            "UTC", datetime(2026, 2, 1, 9), datetime(2026, 2, 1, 10),
                            datetime(2026, 2, 2, 9), datetime(2026, 2, 2, 10))
    calls = []

    class Sync:
        def apply(self, *args, **kwargs):
            calls.append(("apply", args, kwargs))

        def cancel(self, *args):
            calls.append(("cancel", args))

    try:
        monkeypatch.setattr(dialog, "_start", lambda operation, callback: operation(Sync()))
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.NO)
        dialog._update_preview(preview, "test@example.invalid", "UTC")
        assert calls == [("cancel", (preview,))]
        calls.clear()
        answers = iter([wx.YES, wx.NO])
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: next(answers))
        dialog._update_preview(preview, "test@example.invalid", "UTC")
        assert calls == [("cancel", (preview,))]
        calls.clear()
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
        dialog._update_preview(preview, "test@example.invalid", "UTC")
        assert calls == [("apply", (preview,), {"zone": "UTC", "confirmed": True})]
    finally:
        dialog.executor.shutdown(wait=False, cancel_futures=True)
        dialog.Destroy()
        del app


def test_uncertain_update_resolution_requires_outlook_review(tmp_path, monkeypatch):
    app = wx.App.Get() or wx.App(False)
    dialog, _ = _dialog(tmp_path)
    remote = EventSnapshot("remote", '"v"', "account", "Weekly", "2026-02-01T09:00:00",
                           "2026-02-01T10:00:00", "UTC", "UTC", 0, False)
    preview = ResolutionPreview("token", ("account", "client"), "local", "remote", "UTC",
                                "applied", "Weekly", datetime(2026, 2, 1, 9),
                                datetime(2026, 2, 1, 10), remote)
    calls = []

    class Sync:
        def resolve(self, *args, **kwargs):
            calls.append((args, kwargs))

    try:
        monkeypatch.setattr(dialog, "_start", lambda operation, callback: operation(Sync()))
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.NO)
        dialog._resolution_preview(preview, "test@example.invalid")
        assert not calls
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
        dialog._resolution_preview(preview, "test@example.invalid")
        assert calls == [((preview,), {"checked_outlook": True, "confirmed": True})]
    finally:
        dialog.executor.shutdown(wait=False, cancel_futures=True)
        dialog.Destroy()
        del app


def test_outlook_sync_requests_consent_before_background_authorization(tmp_path, monkeypatch):
    app = wx.App.Get() or wx.App(False)
    dialog, _ = _dialog(tmp_path)
    calls = []

    class Client:
        account = {"username": "test@example.invalid"}

        def __init__(self, _directory):
            calls.append("client")

        def restore(self):
            calls.append("restore")
            return "connected"

        def authorize_write(self):
            calls.append("authorize")

    class Store:
        def __init__(self, _path):
            pass

        def close(self):
            pass

    class Sync:
        def __init__(self, *_args, **_kwargs):
            pass

        def close(self):
            pass

    try:
        monkeypatch.setattr("perspective_meetings.outlook_sync_ui.OutlookClient", Client)
        monkeypatch.setattr("perspective_meetings.outlook_sync_ui.CalendarStore", Store)
        monkeypatch.setattr("perspective_meetings.outlook_sync_ui.OutlookSync", Sync)
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.NO)
        dialog._start(lambda _: None, lambda *_: None)
        assert not calls
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
        results = []
        dialog._start(lambda _: threading.current_thread() is threading.main_thread(),
                      lambda result, account: results.append((result, account)))
        deadline = time.monotonic() + 5
        while dialog.future is not None:
            dialog._on_timer(None)
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert calls == ["client", "restore", "authorize"]
        assert results == [(False, "test@example.invalid")]
    finally:
        dialog.timer.Stop()
        dialog.executor.shutdown(wait=True, cancel_futures=True)
        dialog.Destroy()
        del app


def test_outlook_pull_setup_and_changes_require_confirmation(tmp_path, monkeypatch):
    app = wx.App.Get() or wx.App(False)
    dialog, local = _dialog(tmp_path)
    remote = EventSnapshot("remote", '"v"', "account", "Weekly", "2026-02-01T09:00:00",
                           "2026-02-01T10:00:00", "UTC", "UTC", 0, False)
    setup = PullSetupPreview(("account", "client"), "local", "remote", "UTC", local, remote,
                             RemoteDetails(("account", "client"), "remote", '"v"', {}))
    preview = PullPreview("token", ("account", "client"), "local", "remote", "UTC", "Old", "New",
                          datetime(2026, 2, 1, 9), datetime(2026, 2, 1, 10),
                          datetime(2026, 2, 2, 9), datetime(2026, 2, 2, 10))
    calls = []

    class Sync:
        def enable_pull(self, *args, **kwargs):
            calls.append(("enable", args, kwargs))

        def apply_pull(self, *args, **kwargs):
            calls.append(("apply", args, kwargs))

        def discard_pull_ready(self, *args, **kwargs):
            calls.append(("discard", args, kwargs))

    try:
        monkeypatch.setattr(dialog, "_start", lambda operation, callback: operation(Sync()))
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.NO)
        dialog._pull_setup_preview(setup, "test@example.invalid")
        assert not calls
        dialog._pull_preview(preview, "test@example.invalid")
        assert calls == [("discard", ("local", "remote"), {"zone": "UTC", "confirmed": True})]
        calls.clear()
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
        dialog._pull_setup_preview(setup, "test@example.invalid")
        dialog._pull_preview(preview, "test@example.invalid")
        assert calls == [("enable", (setup,), {"confirmed": True}),
                         ("apply", (preview,), {"confirmed": True})]
        assert "before applying" in context_help_for(dialog, dialog.pull_button)
    finally:
        dialog.executor.shutdown(wait=False, cancel_futures=True)
        dialog.Destroy()
        del app


def test_pull_preview_recovery_discards_only_after_confirmation(tmp_path, monkeypatch):
    app = wx.App.Get() or wx.App(False)
    dialog, _ = _dialog(tmp_path)
    calls = []

    class Sync:
        def discard_pull_ready(self, *args, **kwargs):
            calls.append((args, kwargs))

    try:
        monkeypatch.setattr(dialog, "_start", lambda operation, callback: operation(Sync()))
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.NO)
        dialog._recovery_status("local", "remote", "UTC", "pull_ready", "account")
        assert not calls
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
        dialog._recovery_status("local", "remote", "UTC", "pull_ready", "account")
        assert calls == [(("local", "remote"), {"zone": "UTC", "confirmed": True})]
    finally:
        dialog.executor.shutdown(wait=False, cancel_futures=True)
        dialog.Destroy()
        del app
