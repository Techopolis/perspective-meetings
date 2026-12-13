import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows wx dialog")
wx = pytest.importorskip("wx")

from perspective_meetings.context_help import context_help_for
from perspective_meetings.google_agenda import GoogleAgendaError
from perspective_meetings import google_agenda_ui as ui


@pytest.fixture
def app():
    return wx.GetApp() or wx.App(False)


class Enrollment:
    calendars = (
        {"id": "reader", "summary": "Reader", "accessRole": "reader"},
        {"id": "writer", "summary": "Writer", "accessRole": "writer"},
    )

    def __init__(self):
        self.calls = []

    def select(self, calendar_id, **kwargs):
        self.calls.append((threading.get_ident(), calendar_id, kwargs))
        return object()


def finish(dialog):
    try:
        dialog._future.result(timeout=5)
    except Exception:
        pass
    dialog._on_timer(None)


def test_write_consent_selection_replacement_and_help(app, monkeypatch):
    enrollment = Enrollment()
    calls, prompts = [], []

    def authorize(path, client_id, secret, **kwargs):
        calls.append((threading.get_ident(), path, client_id, secret, kwargs))
        return enrollment

    monkeypatch.setattr(ui, "authorize_google", authorize)
    monkeypatch.setattr(wx, "MessageBox", lambda message, *args: prompts.append(message) or wx.YES)
    dialog = ui.GoogleAgendaDialog(None, Path("synthetic-data"))
    try:
        for control in (dialog.client_id, dialog.client_secret, dialog.mode,
                        dialog.connect_button, dialog.calendar_choice, dialog.save_button,
                        dialog.view_button, dialog.disconnect_button, dialog.cancel_button,
                        dialog.close_button):
            assert context_help_for(dialog, control)
        assert not calls
        dialog.client_id.SetValue("client")
        dialog.client_secret.SetValue("secret")
        dialog.mode.SetSelection(1)
        dialog.on_connect(None)
        finish(dialog)
        assert calls[0][0] != threading.get_ident()
        assert calls[0][1] == Path("synthetic-data") / "google-agenda-account.dat"
        assert calls[0][4]["consent"] is True
        assert calls[0][4]["write_access"] and calls[0][4]["write_consent"]
        assert "all calendars" in prompts[0]
        assert not dialog.client_secret.GetValue()
        assert dialog.calendar_choice.GetSelection() == wx.NOT_FOUND
        dialog.calendar_choice.SetSelection(0)
        dialog.on_save(None)
        assert not enrollment.calls
        assert "writable" in dialog.status.GetLabel()
        dialog.calendar_choice.SetSelection(1)
        dialog.on_save(None)
        finish(dialog)
        assert enrollment.calls[0][0] != threading.get_ident()
        assert enrollment.calls[0][1:] == ("writer", {"confirmed": True, "replace_existing": True})
        assert "account" in prompts[1].lower() and "replace" in prompts[2].lower()
        assert dialog._enrollment is None
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_read_only_no_replace_and_declined_consent(app, monkeypatch):
    enrollment = Enrollment()
    calls = []
    monkeypatch.setattr(ui, "authorize_google", lambda *args, **kwargs:
                        calls.append(kwargs) or enrollment)
    answers = iter([wx.NO, wx.YES, wx.YES, wx.NO])
    monkeypatch.setattr(wx, "MessageBox", lambda *args: next(answers))
    dialog = ui.GoogleAgendaDialog(None, "synthetic-data")
    try:
        dialog.client_id.SetValue("client")
        dialog.client_secret.SetValue("secret")
        dialog.on_connect(None)
        assert not calls and dialog._future is None
        dialog.on_connect(None)
        finish(dialog)
        assert calls[0]["write_access"] is False
        assert calls[0]["write_consent"] is False
        dialog.calendar_choice.SetSelection(0)
        dialog.on_save(None)
        finish(dialog)
        assert enrollment.calls[0][1:] == ("reader", {"confirmed": True, "replace_existing": False})
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_cancel_discards_sign_in_and_close_cancels_worker(app, monkeypatch):
    started, release = threading.Event(), threading.Event()
    observed = []

    def authorize(*args, cancel_event, **kwargs):
        started.set()
        release.wait(5)
        observed.append(cancel_event.is_set())
        return Enrollment()

    monkeypatch.setattr(ui, "authorize_google", authorize)
    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)
    dialog = ui.GoogleAgendaDialog(None, "synthetic-data")
    try:
        dialog.client_id.SetValue("client")
        dialog.client_secret.SetValue("secret")
        dialog.on_connect(None)
        assert started.wait(5)
        dialog.on_cancel(None)
        release.set()
        finish(dialog)
        assert observed == [True]
        assert dialog._enrollment is None
        assert "cancelled" in dialog.status.GetLabel()
    finally:
        release.set()
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_restore_disconnect_and_safe_errors(app, monkeypatch):
    calls = []
    path = Path("synthetic-data") / "google-agenda-account.dat"

    class Agenda:
        calendar_name = "Example"
        write_access = False

        def disconnect(self):
            calls.append(("disconnect", threading.get_ident()))
            raise GoogleAgendaError("Review the pending Google write before disconnecting.")

    def restore(actual_path):
        calls.append(("restore", threading.get_ident(), actual_path))
        return Agenda()

    monkeypatch.setattr(ui.GoogleAgenda, "restore", restore)
    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)
    dialog = ui.GoogleAgendaDialog(None, "synthetic-data")
    try:
        dialog.on_view(None)
        finish(dialog)
        assert "Example" in dialog.status.GetLabel()
        assert calls[0][1] != threading.get_ident() and calls[0][2] == path
        dialog.on_disconnect(None)
        finish(dialog)
        assert calls[1][2] == path and calls[2][0] == "disconnect"
        assert calls[2][1] != threading.get_ident()
        assert "pending" in dialog.status.GetLabel()
        monkeypatch.setattr(ui.GoogleAgenda, "restore", lambda path: (_ for _ in ()).throw(
            RuntimeError("private secret and calendar")))
        dialog.on_view(None)
        finish(dialog)
        assert "private" not in dialog.status.GetLabel()
        assert "failed" in dialog.status.GetLabel()
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_cannot_close_during_save(app, monkeypatch):
    started, release = threading.Event(), threading.Event()
    enrollment = Enrollment()

    def save(*args, **kwargs):
        started.set()
        release.wait(5)
        return SimpleNamespace()

    enrollment.select = save
    monkeypatch.setattr(ui, "authorize_google", lambda *args, **kwargs: enrollment)
    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)
    dialog = ui.GoogleAgendaDialog(None, "synthetic-data")
    try:
        dialog.client_id.SetValue("client")
        dialog.client_secret.SetValue("secret")
        dialog.on_connect(None)
        finish(dialog)
        dialog.calendar_choice.SetSelection(0)
        dialog.on_save(None)
        assert started.wait(5)
        event = SimpleNamespace(CanVeto=lambda: True, Veto=lambda: setattr(event, "vetoed", True))
        dialog.on_close(event)
        assert event.vetoed and not dialog._closed
        release.set()
        finish(dialog)
    finally:
        release.set()
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_close_requests_cancellation_and_drops_worker_result(app, monkeypatch):
    started, release = threading.Event(), threading.Event()
    observed = []

    def authorize(*args, cancel_event, **kwargs):
        started.set()
        release.wait(5)
        observed.append(cancel_event.is_set())
        return Enrollment()

    monkeypatch.setattr(ui, "authorize_google", authorize)
    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)
    dialog = ui.GoogleAgendaDialog(None, "synthetic-data")
    try:
        dialog.client_id.SetValue("client")
        dialog.client_secret.SetValue("secret")
        dialog.on_connect(None)
        assert started.wait(5)
        future = dialog._future
        dialog.on_close(None)
        release.set()
        future.result(timeout=5)
        assert observed == [True]
        assert dialog._future is None and dialog._closed
    finally:
        release.set()
        app.ProcessPendingEvents()


def test_disconnect_success_and_decline(app, monkeypatch):
    calls = []

    class Agenda:
        def disconnect(self):
            calls.append(("disconnect", threading.get_ident()))

    monkeypatch.setattr(ui.GoogleAgenda, "restore",
                        lambda path: calls.append(("restore", path)) or Agenda())
    answers = iter([wx.NO, wx.YES])
    monkeypatch.setattr(wx, "MessageBox", lambda *args: next(answers))
    dialog = ui.GoogleAgendaDialog(None, "synthetic-data")
    try:
        dialog.on_disconnect(None)
        assert not calls
        dialog.on_disconnect(None)
        finish(dialog)
        assert calls[0][1] == Path("synthetic-data") / "google-agenda-account.dat"
        assert calls[1][1] != threading.get_ident()
        assert "removed" in dialog.status.GetLabel()
        assert "permission remains" in dialog.status.GetLabel()
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()
