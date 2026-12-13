import urllib.error

import pytest

from perspective_meetings import google_calendar as google


class Auth:
    def account_subject(self):
        return "verified-subject"

    def access_token(self, *, expected_subject=None):
        assert expected_subject == "verified-subject"
        return "synthetic-token"


class Transport:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    def __call__(self, method, path, query, token, body=None, headers=None):
        self.calls.append((method, path, dict(query), body, headers))
        value = next(self.responses)
        if isinstance(value, Exception):
            raise value
        return value


def client(responses, calendar_id="selected@example.invalid"):
    transport = Transport(responses)
    return google.GoogleCalendar(Auth(), calendar_id, two_way_enabled=True, request=transport), transport


def test_import_and_construction_do_not_connect():
    with pytest.raises(ValueError, match="consent"):
        google.GoogleCalendar(Auth(), "primary", two_way_enabled=False)
    instance, transport = client([])
    assert instance.calendar_id
    assert transport.calls == []


def test_calendar_discovery_filters_read_only_and_deleted():
    api, transport = client([{"items": [
        {"id": "a", "accessRole": "writer"}, {"id": "b", "accessRole": "reader"},
        {"id": "c", "accessRole": "owner", "deleted": True},
        {"id": "d", "accessRole": "writerWithoutPrivateAccess"},
    ]}])
    assert [entry["id"] for entry in api.list_writable_calendars()] == ["a", "d"]
    assert transport.calls[0][2]["minAccessRole"] == "writerWithoutPrivateAccess"


def test_sync_paginates_retains_raw_series_exceptions_tombstones_and_token():
    events = [
        {"id": "series", "recurrence": ["RRULE:FREQ=WEEKLY"]},
        {"id": "exception", "recurringEventId": "series", "originalStartTime": {"date": "2026-01-01"}},
        {"id": "deleted", "status": "cancelled"},
    ]
    api, transport = client([
        {"items": events[:1], "nextPageToken": "next"},
        {"items": events[1:], "nextSyncToken": "sensitive-sync"},
        {"items": [], "nextSyncToken": "new-sync"},
    ])
    batch = api.sync()
    assert batch.items == tuple(events)
    assert batch.full and batch.cursor.calendar_id == api.calendar_id
    assert "sensitive-sync" not in repr(batch.cursor)
    assert "RRULE" not in repr(batch)
    assert transport.calls[0][2]["singleEvents"] == "false"
    assert transport.calls[1][2]["pageToken"] == "next"
    assert api.sync(batch.cursor).full is False
    assert transport.calls[2][2]["syncToken"] == "sensitive-sync"


def test_sync_rejects_mismatched_cursors_incomplete_and_cyclic_pagination():
    api, transport = client([])
    with pytest.raises(ValueError):
        api.sync(google.SyncCursor("other", "x"))
    assert not transport.calls
    api, _ = client([{"items": []}])
    with pytest.raises(google.GoogleCalendarError):
        api.sync()
    api, _ = client([{"nextPageToken": "same"}, {"nextPageToken": "same"}])
    with pytest.raises(google.GoogleCalendarError, match="pagination"):
        api.sync()
    api, _ = client([google._HttpError(410)])
    with pytest.raises(google.GoogleSyncExpired):
        api.sync(google.SyncCursor(api.calendar_id, "old"))


def test_occurrences_are_separate_from_sync_and_do_not_fetch_links():
    event = {"id": "instance", "description": "https://zoom.us/j/123?pwd=private"}
    api, transport = client([{"items": [event]}])
    assert api.occurrences("2026-01-01T00:00:00Z", "2026-02-01T00:00:00Z") == (event,)
    assert transport.calls[0][2]["singleEvents"] == "true"
    assert len(transport.calls) == 1
    with pytest.raises(ValueError):
        api.occurrences("2026-01-01", "2026-02-01")


def test_conditional_patch_requires_explicit_choice_and_preserves_other_fields():
    event = {"id": "x", "etag": '"v1"', "attendees": [{"email": "private"}],
             "conferenceData": {"entryPoints": []}}
    api, transport = client([event, {"id": "x", "etag": '"v2"'}])
    with pytest.raises(ValueError):
        api.update_event("x", '"v1"', {"summary": "New"}, confirmed=False, notifications_confirmed=True, send_updates="all")
    assert not transport.calls
    api.update_event("x", '"v1"', {"summary": "New"}, confirmed=True, notifications_confirmed=True, send_updates="all")
    _, _, query, body, headers = transport.calls[-1]
    assert headers == {"If-Match": '"v1"'}
    assert body == {"summary": "New"}
    assert query["sendUpdates"] == "all"
    assert query["conferenceDataVersion"] == 1


@pytest.mark.parametrize("event", [
    {"etag": '"v1"', "recurrence": ["RRULE:FREQ=DAILY"]},
    {"etag": '"v1"', "recurringEventId": "parent"},
    {"etag": '"v1"', "originalStartTime": {"date": "2026-01-01"}},
    {"etag": '"v1"', "status": "cancelled"},
    {"etag": '"v1"', "eventType": "focusTime"},
])
def test_unsupported_recurrence_and_special_events_are_never_written(event):
    api, transport = client([event])
    with pytest.raises(google.GoogleUnsupportedEvent):
        api.delete_event("id", '"v1"', confirmed=True, delete_confirmed=True, notifications_confirmed=True, send_updates="none")
    assert [call[0] for call in transport.calls] == ["GET"]


def test_conflicts_never_retry_and_deletion_requires_confirmation():
    api, transport = client([{"etag": '"new"'}])
    with pytest.raises(google.GoogleConflict):
        api.delete_event("id", '"old"', confirmed=True, delete_confirmed=True, notifications_confirmed=True, send_updates="all")
    assert len(transport.calls) == 1
    api, transport = client([{"etag": '"old"'}, google._HttpError(412)])
    with pytest.raises(google.GoogleConflict):
        api.delete_event("id", '"old"', confirmed=True, delete_confirmed=True, notifications_confirmed=True, send_updates="all")
    assert [c[0] for c in transport.calls] == ["GET", "DELETE"]
    assert transport.calls[-1][-1] == {"If-Match": '"old"'}
    api, transport = client([])
    with pytest.raises(ValueError):
        api.delete_event("id", '"old"', confirmed=False, delete_confirmed=True, notifications_confirmed=True, send_updates="none")
    assert not transport.calls


def test_delete_and_notification_confirmation_are_independent():
    api, transport = client([])
    with pytest.raises(ValueError, match="deletion"):
        api.delete_event("id", '"v"', confirmed=True, delete_confirmed=False,
                         notifications_confirmed=True, send_updates="all")
    with pytest.raises(ValueError, match="notification"):
        api.delete_event("id", '"v"', confirmed=True, delete_confirmed=True,
                         notifications_confirmed=False, send_updates="none")
    assert not transport.calls


def test_no_blind_retry_for_ambiguous_create_and_id_is_available():
    api, transport = client([google._HttpError(503)])
    with pytest.raises(google.GoogleWriteUncertain) as exc:
        api.create_event({"summary": "Meeting", "start": {"date": "2026-01-01"},
                          "end": {"date": "2026-01-02"}}, confirmed=True, notifications_confirmed=True, send_updates="none")
    assert exc.value.event_id == transport.calls[0][3]["id"]
    assert len(transport.calls) == 1
    assert exc.value.event_id not in str(exc.value)


def test_bad_event_changes_and_versions_are_rejected():
    api, transport = client([])
    with pytest.raises(google.GoogleUnsupportedEvent):
        api.update_event("id", '"v1"', {"recurrence": []}, confirmed=True, notifications_confirmed=True, send_updates="none")
    with pytest.raises(ValueError):
        api.update_event("id", "*", {"summary": "a"}, confirmed=True, notifications_confirmed=True, send_updates="none")
    with pytest.raises(ValueError):
        api.create_event({"summary": "a", "start": {"date": "x", "dateTime": "x"},
                          "end": {"date": "x"}}, confirmed=True, notifications_confirmed=True, send_updates="none")
    assert not transport.calls


def test_http_layer_redacts_server_errors_and_never_redirects(monkeypatch):
    class Opener:
        def open(self, request, timeout):
            raise urllib.error.HTTPError(request.full_url, 400, "sensitive-body", {}, None)
    monkeypatch.setattr(google.urllib.request, "build_opener", lambda *args: Opener())
    with pytest.raises(google._HttpError) as exc:
        google._request("GET", "/calendars/primary/events", {}, "secret")
    assert exc.value.status == 400
    assert "secret" not in str(exc.value) and "sensitive-body" not in str(exc.value)
