import os
import time

import pytest

from perspective_meetings import google_auth
from perspective_meetings.google_agenda import (
    GoogleAgenda,
    GoogleAgendaError,
    authorize_google,
)
from perspective_meetings.google_auth import READ_ONLY_SCOPES, SCOPES, WindowsTokenCache
from perspective_meetings.google_calendar import (
    GoogleConflict,
    GoogleUnsupportedEvent,
    GoogleWriteUncertain,
    _HttpError,
)

pytestmark = pytest.mark.skipif(os.name != "nt", reason="DPAPI-backed Google account")


class MockGoogle:
    def __init__(self):
        self.calls = []
        self.refreshes = 0
        self.current = {"id": "event1", "etag": '"version1"', "summary": "Old"}
        self.write_result = {"id": "event1", "etag": '"version2"', "summary": "New"}

    def post(self, url, data):
        if data.get("grant_type") == "refresh_token":
            self.refreshes += 1
            return {"access_token": "refreshed-token", "expires_in": 3600}
        scopes = SCOPES if self.write_access else READ_ONLY_SCOPES
        return {"access_token": "access-token", "refresh_token": "refresh-token",
                "id_token": "synthetic-id-token", "expires_in": 3600, "scope": " ".join(scopes)}

    def request(self, method, path, query, token, body=None, headers=None):
        self.calls.append((method, path, dict(query), body, headers))
        if path.endswith("/calendarList"):
            return {"items": [{"id": "reader", "summary": "Read only", "accessRole": "reader"},
                              {"id": "calendar", "summary": "My calendar", "accessRole": "writer"}]}
        if path.endswith("/events") and method == "GET":
            if query.get("pageToken"):
                return {"items": [{"id": "recurring-instance", "recurringEventId": "master",
                                   "originalStartTime": {"date": "2026-03-02"},
                                   "start": {"date": "2026-03-02"}, "end": {"date": "2026-03-03"}}]}
            return {"items": [{"id": "all-day", "start": {"date": "2026-03-01"},
                               "end": {"date": "2026-03-02"}}], "nextPageToken": "next"}
        if method == "GET":
            return self.current
        if isinstance(self.write_result, Exception):
            raise self.write_result
        return self.write_result


@pytest.fixture
def enrolled(monkeypatch, tmp_path):
    observed = []
    monkeypatch.setattr(google_auth, "_receive_authorization",
                        lambda client, scopes, timeout, browser, nonce, cancel: (
                            observed.append((client, tuple(scopes), nonce)) or
                            ("synthetic-code", "verifier", "redirect")))

    def make(write_access=False, selected="calendar", path=None):
        server = MockGoogle()
        server.write_access = write_access
        path = path or tmp_path / "agenda.dat"
        verified = []

        def verify(token, client, nonce):
            verified.append((token, client, nonce))
            return "verified-subject"

        enrollment = authorize_google(
            path, "desktop-id", "desktop-secret", consent=True, write_access=write_access,
            write_consent=write_access,
            post=server.post, verify_identity=verify, request=server.request)
        assert verified and observed[-1][2] == verified[-1][2]
        assert observed[-1][1] == (SCOPES if write_access else READ_ONLY_SCOPES)
        return enrollment.select(selected, confirmed=True), server, path

    return make


def test_silent_restore_and_raw_paginated_occurrences(enrolled):
    _, server, path = enrolled()
    assert b"desktop-secret" not in path.read_bytes()
    assert b"refresh-token" not in path.read_bytes()
    server.calls.clear()
    restored = GoogleAgenda.restore(path, request=server.request, post=server.post)
    assert server.calls == []
    assert restored.account_subject == "verified-subject"
    assert restored.calendar_id == "calendar"
    assert not restored.write_access
    result = restored.list_events("2026-03-01T00:00:00Z", "2026-03-03T00:00:00Z")
    assert result[0]["start"] == {"date": "2026-03-01"}
    assert result[1]["recurringEventId"] == "master"
    assert result[1]["originalStartTime"] == {"date": "2026-03-02"}
    assert server.calls[-1][2]["pageToken"] == "next"
    assert all(call[0] == "GET" for call in server.calls)
    master = {"id": "master", "etag": '"v"', "recurrence": ["RRULE:FREQ=WEEKLY"],
              "start": {"dateTime": "2026-03-01T10:00:00-07:00", "timeZone": "America/Denver"}}
    server.current = master
    assert restored.get_event("master") == master
    with pytest.raises(GoogleAgendaError, match="read-only"):
        restored.delete_event("event1", '"v"', calendar_confirmed=True, delete_confirmed=True,
                              notifications_confirmed=True, send_updates="all")


def test_silent_refresh_and_verified_subject_are_preserved(enrolled):
    _, server, path = enrolled()
    cache = WindowsTokenCache(path)
    data = cache.load()
    data["expires_at"] = time.time() - 1
    cache.save(data)
    restored = GoogleAgenda.restore(path, request=server.request, post=server.post)
    assert server.refreshes == 0
    restored.list_events("2026-03-01T00:00:00Z", "2026-03-02T00:00:00Z")
    assert server.refreshes == 1
    persisted = cache.load()
    assert persisted["subject"] == "verified-subject"
    assert persisted["client_secret"] == "desktop-secret"
    assert persisted["calendar_id"] == "calendar"


def test_edit_and_delete_use_etags_and_independent_confirmations(enrolled):
    agenda, server, _ = enrolled(write_access=True)
    server.calls.clear()
    with pytest.raises(ValueError):
        agenda.update_event("event1", '"version1"', {"summary": "New"},
                            calendar_confirmed=True, notifications_confirmed=False, send_updates="all")
    assert not server.calls
    agenda.update_event("event1", '"version1"', {"summary": "New"},
                        calendar_confirmed=True, notifications_confirmed=True, send_updates="all")
    assert [call[0] for call in server.calls] == ["GET", "PATCH"]
    assert server.calls[-1][-1] == {"If-Match": '"version1"'}
    assert server.calls[-1][2]["sendUpdates"] == "all"
    server.calls.clear()
    with pytest.raises(ValueError):
        agenda.delete_event("event1", '"version1"', calendar_confirmed=True, delete_confirmed=False,
                            notifications_confirmed=True, send_updates="all")
    assert not server.calls
    agenda.delete_event("event1", '"version1"', calendar_confirmed=True, delete_confirmed=True,
                        notifications_confirmed=True, send_updates="externalOnly")
    assert server.calls[-1][-1] == {"If-Match": '"version1"'}


def test_conflicts_uncertainty_and_recurrence_fail_closed(enrolled):
    agenda, server, _ = enrolled(write_access=True)
    server.calls.clear()
    with pytest.raises(GoogleConflict):
        agenda.update_event("event1", '"stale"', {"summary": "New"},
                            calendar_confirmed=True, notifications_confirmed=True, send_updates="none")
    assert [call[0] for call in server.calls] == ["GET"]
    server.current["recurrence"] = ["RRULE:FREQ=WEEKLY"]
    server.calls.clear()
    with pytest.raises(GoogleUnsupportedEvent):
        agenda.delete_event("event1", '"version1"', calendar_confirmed=True, delete_confirmed=True,
                            notifications_confirmed=True, send_updates="all")
    assert [call[0] for call in server.calls] == ["GET"]
    del server.current["recurrence"]
    server.write_result = _HttpError(503)
    server.calls.clear()
    with pytest.raises(GoogleWriteUncertain):
        agenda.update_event("event1", '"version1"', {"summary": "New"},
                            calendar_confirmed=True, notifications_confirmed=True, send_updates="all")
    assert [call[0] for call in server.calls] == ["GET", "PATCH"]
    assert agenda.pending_write()["event_id"] == "event1"
    restored = GoogleAgenda.restore(agenda._path, request=server.request, post=server.post)
    server.calls.clear()
    with pytest.raises(GoogleAgendaError, match="uncertain"):
        restored.update_event("event1", '"version1"', {"summary": "New"},
                              calendar_confirmed=True, notifications_confirmed=True, send_updates="all")
    assert server.calls == []
    with pytest.raises(GoogleAgendaError, match="pending"):
        restored.disconnect()
    with pytest.raises(ValueError):
        restored.review_pending_write("event1", reviewed=False, outcome="not_applied")
    restored.review_pending_write("event1", reviewed=True, outcome="not_applied")
    assert restored.pending_write() is None


def test_access_selection_and_bounded_ranges(enrolled):
    agenda, server, _ = enrolled()
    server.calls.clear()
    for start, end in (("bad", "2026-01-01T00:00:00Z"),
                       ("2026-01-01T00:00:00Z", "2028-01-01T00:00:00Z"),
                       ("2026-01-01T00:00:00", "2026-01-02T00:00:00")):
        with pytest.raises(ValueError):
            agenda.list_events(start, end)
    assert not server.calls
    with pytest.raises(GoogleAgendaError, match="writable"):
        enrolled(write_access=True, selected="reader")


def test_replaced_connection_invalidates_old_instance(enrolled):
    agenda, server, path = enrolled()
    replacement, _, _ = enrolled(write_access=True, path=path.with_name("replacement.dat"))
    other = WindowsTokenCache(replacement._path).load()
    WindowsTokenCache(path).save(other)
    server.calls.clear()
    with pytest.raises(GoogleAgendaError, match="changed"):
        agenda.list_events("2026-03-01T00:00:00Z", "2026-03-02T00:00:00Z")
    assert not server.calls


def test_disconnect_removes_credentials_without_network(enrolled):
    agenda, server, path = enrolled()
    server.calls.clear()
    agenda.disconnect()
    assert not path.exists()
    assert not server.calls
    with pytest.raises(GoogleAgendaError):
        GoogleAgenda.restore(path)


def test_write_scope_requires_separate_consent_before_any_network(monkeypatch, tmp_path):
    monkeypatch.setattr(google_auth, "_receive_authorization",
                        lambda *args: pytest.fail("No OAuth request should be made"))
    path = tmp_path / "agenda.dat"
    with pytest.raises(ValueError, match="write scope"):
        authorize_google(path, "client", "secret", consent=True, write_access=True)
    with pytest.raises(ValueError, match="permission"):
        authorize_google(path, "client", "secret", consent=False)
    assert not path.exists()


def test_enrollment_requires_selection_and_replacement_confirmation(monkeypatch, tmp_path):
    monkeypatch.setattr(google_auth, "_receive_authorization",
                        lambda *args: ("code", "verifier", "redirect"))
    server = MockGoogle()
    server.write_access = False
    path = tmp_path / "agenda.dat"

    def make_enrollment():
        return authorize_google(
            path, "client", "secret", consent=True, post=server.post,
            verify_identity=lambda *args: "subject", request=server.request)

    first = make_enrollment()
    assert not path.exists()
    with pytest.raises(ValueError):
        first.select("calendar", confirmed=False)
    first_agenda = first.select("calendar", confirmed=True)
    second = make_enrollment()
    with pytest.raises(GoogleAgendaError, match="replacing"):
        second.select("reader", confirmed=True)
    next_agenda = second.select("reader", confirmed=True, replace_existing=True)
    assert next_agenda.calendar_id == "reader"
    server.calls.clear()
    with pytest.raises(GoogleAgendaError, match="changed"):
        first_agenda.get_event("event1")
    assert not server.calls
