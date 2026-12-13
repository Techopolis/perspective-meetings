import sys
import threading

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows wx dialog")
wx = pytest.importorskip("wx")

from perspective_meetings.context_help import context_help_for
from perspective_meetings.google_auth import READ_ONLY_SCOPES, GoogleAuthorization
from perspective_meetings.google_calendar import (
    GoogleCalendar,
    GoogleCalendarError,
    SyncBatch,
    SyncCursor,
)
from perspective_meetings.google_sync_store import GoogleSyncStore
from perspective_meetings.google_ui import GoogleBrowserService, GoogleDialog, _range


@pytest.fixture
def app():
    return wx.GetApp() or wx.App(False)


class Service:
    def __init__(self):
        self.calls = []

    def connect(self, client_id, secret, cancel):
        self.calls.append(("connect", threading.get_ident(), client_id, secret))
        return object(), ({"id": "reader", "summary": "Read calendar", "accessRole": "reader"},
                          {"id": "writer", "summary": "Write calendar", "accessRole": "writer"})

    def events(self, auth, calendar_id, start, end, cancel):
        self.calls.append(("events", threading.get_ident(), calendar_id, start, end))
        return ({"summary": "Synthetic meeting",
                 "start": {"dateTime": "2026-03-01T10:00:00-07:00"},
                 "end": {"dateTime": "2026-03-01T11:00:00-07:00"},
                 "description": "Join https://zoom.us/j/123?pwd=private"},)

    def disconnect(self, cancel):
        self.calls.append(("disconnect", threading.get_ident()))


def _finish(dialog):
    dialog._future.result(timeout=5)
    dialog._on_timer(None)


def test_read_only_dialog_connects_and_browses_off_thread_with_help(app, monkeypatch, tmp_path):
    import perspective_meetings.google_ui as ui

    service = Service()
    logs = []
    prompts = []
    monkeypatch.setattr(ui, "log_event", lambda *args, **kwargs: logs.append((args, kwargs)))
    monkeypatch.setattr(wx, "MessageBox", lambda message, *args: prompts.append(message) or wx.YES)
    dialog = GoogleDialog(None, tmp_path, service=service)
    try:
        assert not service.calls
        assert "NOT available" in ui._NOTICE
        for control in (dialog.client_id, dialog.client_secret, dialog.connect_button,
                        dialog.disconnect_button, dialog.calendar_choice, dialog.start, dialog.end,
                        dialog.load_button, dialog.agenda, dialog.details, dialog.close_button):
            assert context_help_for(dialog, control)
        dialog.client_id.SetValue("synthetic-client")
        dialog.client_secret.SetValue("synthetic-secret")
        dialog.on_connect(None)
        _finish(dialog)
        assert "read-only" in prompts[0].lower()
        assert "read only" in dialog.calendar_choice.GetString(0)
        assert "writable" in dialog.calendar_choice.GetString(1)
        assert service.calls[0][1] != threading.get_ident()
        dialog.start.SetValue("2026-03-01")
        dialog.end.SetValue("2026-03-02")
        dialog.on_load(None)
        _finish(dialog)
        assert service.calls[1][1] != threading.get_ident()
        assert service.calls[1][2:] == ("reader", "2026-03-01T00:00:00Z", "2026-03-02T00:00:00Z")
        dialog.agenda.SetSelection(0)
        dialog.on_select(None)
        assert "Synthetic meeting" in dialog.details.GetValue()
        assert "https://zoom.us/" in dialog.details.GetValue()
        assert "https://zoom.us/" not in str(logs)
        assert "synthetic-secret" not in str(logs)
        dialog.on_disconnect(None)
        _finish(dialog)
        assert dialog.auth is None and not dialog.events
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_failure_does_not_expose_provider_error(app, monkeypatch, tmp_path):
    class Failed(Service):
        def connect(self, *args):
            raise RuntimeError("private secret https://zoom.us/private")

    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)
    dialog = GoogleDialog(None, tmp_path, service=Failed())
    try:
        dialog.client_id.SetValue("id")
        dialog.client_secret.SetValue("secret")
        dialog.on_connect(None)
        with pytest.raises(RuntimeError):
            dialog._future.result(timeout=5)
        dialog._on_timer(None)
        assert "failed" in dialog.status.GetLabel()
        assert "private" not in dialog.status.GetLabel()
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_close_cancels_worker_and_discards_result(app, monkeypatch, tmp_path):
    started, release = threading.Event(), threading.Event()

    class Slow(Service):
        def connect(self, client_id, secret, cancel):
            started.set()
            release.wait(5)
            assert cancel.is_set()
            return object(), ()

    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)
    dialog = GoogleDialog(None, tmp_path, service=Slow())
    try:
        dialog.client_id.SetValue("id")
        dialog.client_secret.SetValue("secret")
        dialog.on_connect(None)
        assert started.wait(5)
        future = dialog._future
        dialog.on_close(None)
        release.set()
        future.result(timeout=5)
        assert dialog._future is None
        assert not dialog._timer.IsRunning()
        dialog._on_timer(None)
    finally:
        release.set()
        app.ProcessPendingEvents()


def test_browser_fetches_only_requested_range_without_caching(monkeypatch, tmp_path):
    import perspective_meetings.google_ui as ui

    calls = []

    class Calendar:
        def __init__(self, auth, calendar_id, *, read_only, cancel_event):
            assert read_only

        def occurrences(self, start, end):
            calls.append("occurrences")
            return ({"summary": "Meeting"},)

    monkeypatch.setattr(ui, "GoogleCalendar", Calendar)
    result = GoogleBrowserService(tmp_path).events(
        object(), "calendar", "2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z", threading.Event())
    assert result == ({"summary": "Meeting"},)
    assert calls == ["occurrences"]
    assert not (tmp_path / "google-browser.sqlite3").exists()


def test_calendar_discovery_paginates_and_read_only_mode_blocks_writes():
    class Auth:
        def account_subject(self):
            return "synthetic-subject"

        def access_token(self, **kwargs):
            return "synthetic-token"

    responses = iter([
        {"items": [{"id": "r", "accessRole": "reader"}, {"id": "free", "accessRole": "freeBusyReader"}],
         "nextPageToken": "next"},
        {"items": [{"id": "w", "accessRole": "writer"}]},
    ])
    calls = []

    def request(method, path, query, token, body=None, headers=None):
        calls.append((method, dict(query)))
        return next(responses)

    calendar = GoogleCalendar(Auth(), "primary", read_only=True, request=request)
    assert [item["id"] for item in calendar.list_calendars()] == ["r", "w"]
    assert calls[1][1]["pageToken"] == "next"
    with pytest.raises(GoogleCalendarError, match="read-only"):
        calendar.create_event({"summary": "x"}, confirmed=True,
                              notifications_confirmed=True, send_updates="none")
    assert len(calls) == 2
    assert all(not scope.endswith("/calendar.events") for scope in READ_ONLY_SCOPES)


def test_read_only_sign_in_requests_and_persists_only_read_scopes(monkeypatch):
    import perspective_meetings.google_auth as auth_module

    class Cache:
        value = None

        def save(self, data):
            self.value = data

        def load(self):
            return self.value

    observed = []

    def receive(client, scopes, timeout, browser, nonce, cancel):
        observed.append(scopes)
        return "code", "verifier", "redirect"

    monkeypatch.setattr(auth_module, "_receive_authorization", receive)
    cache = Cache()
    auth = GoogleAuthorization(
        "id", "secret", cache, read_only=True,
        post=lambda *args: {"access_token": "access", "refresh_token": "refresh",
                            "expires_in": 3600, "scope": " ".join(READ_ONLY_SCOPES)},
        verify_identity=lambda *args: "subject",
    )
    assert auth.connect(consent=True) == "subject"
    assert observed == [READ_ONLY_SCOPES]
    assert tuple(cache.value["scopes"]) == READ_ONLY_SCOPES
    assert auth.access_token(expected_subject="subject") == "access"


def test_cancel_stops_pagination_before_next_request():
    class Auth:
        def account_subject(self):
            return "subject"

        def access_token(self, **kwargs):
            return "token"

    cancel = threading.Event()
    calls = []

    def request(method, path, query, token, body=None, headers=None):
        calls.append(method)
        cancel.set()
        return {"items": [], "nextPageToken": "next"}

    calendar = GoogleCalendar(Auth(), "primary", read_only=True, request=request, cancel_event=cancel)
    with pytest.raises(GoogleCalendarError, match="cancelled"):
        calendar.list_calendars()
    assert calls == ["GET"]


def test_event_occurrences_paginate_without_opening_links():
    class Auth:
        def account_subject(self):
            return "subject"

        def access_token(self, **kwargs):
            return "token"

    calls = []
    pages = iter([
        {"items": [{"id": "one"}], "nextPageToken": "next"},
        {"items": [{"id": "two", "description": "https://zoom.us/j/private"}]},
    ])

    def request(method, path, query, token, body=None, headers=None):
        calls.append((method, dict(query)))
        return next(pages)

    client = GoogleCalendar(Auth(), "calendar", read_only=True, request=request)
    events = client.occurrences("2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z")
    assert [event["id"] for event in events] == ["one", "two"]
    assert calls[1][1]["pageToken"] == "next"
    assert all(method == "GET" for method, _ in calls)
    assert calls[0][1]["orderBy"] == "startTime"


def test_disconnect_removes_only_current_browser_account(tmp_path):
    class Cache:
        cleared = False

        def load(self):
            return {"subject": "account-a"}

        def clear(self):
            self.cleared = True

    service = GoogleBrowserService(tmp_path)
    service.cache = Cache()
    store = GoogleSyncStore(service.database)
    for account in ("account-a", "account-b"):
        plan = store.plan(account, "calendar")
        store.apply(plan, SyncBatch("calendar", ({"id": "event", "etag": '"v"'},),
                                    SyncCursor("calendar", "cursor"), True))
    store.close()
    service.disconnect(threading.Event())
    store = GoogleSyncStore(service.database)
    assert store.events("account-a", "calendar") == ()
    assert len(store.events("account-b", "calendar")) == 1
    assert service.cache.cleared
    store.close()


@pytest.mark.parametrize(("start", "end"), [
    ("2026-01-01", "2026-01-01"), ("2026-01-01", "2027-01-01"),
    ("20260101", "2026-01-02"), ("bad", "2026-01-02"),
])
def test_invalid_ranges_fail_closed(start, end):
    with pytest.raises(ValueError):
        _range(start, end)
