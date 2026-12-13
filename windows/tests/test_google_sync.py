import time

import pytest

from perspective_meetings.google_auth import GoogleAuthError, GoogleAuthorization
from perspective_meetings.google_calendar import (
    GoogleCalendar,
    GoogleConflict,
    GoogleSyncExpired,
    GoogleWriteUncertain,
    _HttpError,
)
from perspective_meetings.google_sync import GoogleSync
from perspective_meetings.google_sync_store import GoogleSyncStateError, GoogleSyncStore


class Cache:
    def __init__(self):
        self.value = {"client_id": "client", "subject": "account-a", "access_token": "token",
                      "refresh_token": "refresh", "expires_at": time.time() + 3600}

    def load(self):
        return self.value.copy()

    def save(self, data):
        self.value = data.copy()


class Server:
    def __init__(self, results):
        self.results = iter(results)
        self.calls = []

    def __call__(self, method, path, query, token, body=None, headers=None):
        self.calls.append((method, path, query, body, headers))
        value = next(self.results)
        if isinstance(value, Exception):
            raise value
        return value


def setup(store, results):
    cache = Cache()
    auth = GoogleAuthorization("client", "client-secret", cache)
    server = Server(results)
    calendar = GoogleCalendar(auth, "calendar-a", two_way_enabled=True, request=server)
    return GoogleSync(calendar, store), server, cache


def test_sync_and_conditional_update_end_to_end(tmp_path):
    old = {"id": "event1", "etag": '"old"', "summary": "Old"}
    new = {"id": "event1", "etag": '"new"', "summary": "New"}
    store = GoogleSyncStore(tmp_path / "google.sqlite3")
    sync, server, _ = setup(store, [
        {"items": [old], "nextSyncToken": "first"}, old, new,
    ])
    sync.sync()
    sync.queue("update", event_id="event1", changes={"summary": "New"})
    with pytest.raises(ValueError):
        sync.send("event1", confirmed=True, notifications_confirmed=False, send_updates="all")
    assert store.pending("account-a", "calendar-a")[0]["state"] == "queued"
    sync.send("event1", confirmed=True, notifications_confirmed=True, send_updates="all")
    assert [call[0] for call in server.calls] == ["GET", "GET", "PATCH"]
    assert server.calls[-1][-1] == {"If-Match": '"old"'}
    assert store.pending("account-a", "calendar-a") == ()
    assert store.events("account-a", "calendar-a") == (new,)
    store.close()


def test_changed_account_cannot_use_an_old_calendar_client(tmp_path):
    store = GoogleSyncStore(tmp_path / "google.sqlite3")
    sync, server, cache = setup(store, [])
    cache.value["subject"] = "account-b"
    with pytest.raises(GoogleSyncStateError, match="account changed"):
        sync.sync()
    with pytest.raises(GoogleAuthError, match="account changed"):
        sync.calendar.get_event("event1")
    assert not server.calls
    store.close()


def test_conflict_requires_full_refresh_and_preserves_local_intent(tmp_path):
    old = {"id": "event1", "etag": '"old"', "summary": "Old"}
    newer = {"id": "event1", "etag": '"new"', "summary": "Remote"}
    store = GoogleSyncStore(tmp_path / "google.sqlite3")
    sync, server, _ = setup(store, [
        {"items": [old], "nextSyncToken": "first"}, old, _HttpError(412),
        {"items": [newer], "nextSyncToken": "second"},
    ])
    sync.sync()
    sync.queue("update", event_id="event1", changes={"summary": "Local"})
    with pytest.raises(GoogleConflict):
        sync.send("event1", confirmed=True, notifications_confirmed=True, send_updates="none")
    assert store.pending("account-a", "calendar-a")[0]["state"] == "conflict"
    assert store.plan("account-a", "calendar-a").cursor is None
    sync.sync()
    item = store.pending("account-a", "calendar-a")[0]
    assert item["changes"] == {"summary": "Local"}
    assert store.events("account-a", "calendar-a") == (newer,)
    assert len(server.calls) == 4
    store.close()


def test_ambiguous_write_is_durable_and_not_retried(tmp_path):
    path = tmp_path / "google.sqlite3"
    old = {"id": "event1", "etag": '"old"', "summary": "Old"}
    store = GoogleSyncStore(path)
    sync, server, _ = setup(store, [
        {"items": [old], "nextSyncToken": "first"}, old,
        GoogleWriteUncertain("The result is unknown."),
    ])
    sync.sync()
    sync.queue("delete", event_id="event1")
    with pytest.raises(GoogleWriteUncertain):
        sync.send("event1", confirmed=True, notifications_confirmed=True,
                  delete_confirmed=True, send_updates="all")
    assert len(server.calls) == 3
    store.close()
    store = GoogleSyncStore(path)
    sync, server, _ = setup(store, [])
    assert store.pending("account-a", "calendar-a")[0]["state"] == "uncertain"
    with pytest.raises(GoogleSyncStateError):
        sync.send("event1", confirmed=True, notifications_confirmed=True,
                  delete_confirmed=True, send_updates="all")
    assert not server.calls
    store.close()


def test_expired_cursor_retains_pending_until_complete_full_sync(tmp_path):
    old = {"id": "event1", "etag": '"old"', "summary": "Old"}
    store = GoogleSyncStore(tmp_path / "google.sqlite3")
    sync, server, _ = setup(store, [
        {"items": [old], "nextSyncToken": "first"}, _HttpError(410),
        {"items": [], "nextSyncToken": "second"},
    ])
    sync.sync()
    sync.queue("update", event_id="event1", changes={"summary": "Local"})
    with pytest.raises(GoogleSyncExpired):
        sync.sync()
    assert store.pending("account-a", "calendar-a")[0]["state"] == "queued"
    assert store.events("account-a", "calendar-a") == (old,)
    sync.sync()
    assert store.pending("account-a", "calendar-a")[0]["state"] == "conflict"
    assert store.pending("account-a", "calendar-a")[0]["changes"] == {"summary": "Local"}
    assert len(server.calls) == 3
    store.close()


def test_create_persists_id_before_ambiguous_request(tmp_path):
    store = GoogleSyncStore(tmp_path / "google.sqlite3")
    sync, server, _ = setup(store, [
        {"items": [], "nextSyncToken": "first"},
        GoogleWriteUncertain("The result is unknown."),
    ])
    sync.sync()
    event_id = sync.queue("create", changes={"summary": "New", "start": {"date": "2026-01-01"},
                                             "end": {"date": "2026-01-02"}})
    with pytest.raises(GoogleWriteUncertain):
        sync.send(event_id, confirmed=True, notifications_confirmed=True, send_updates="none")
    assert server.calls[-1][3]["id"] == event_id
    pending = store.pending("account-a", "calendar-a")
    assert pending[0]["event_id"] == event_id and pending[0]["state"] == "uncertain"
    store.close()
