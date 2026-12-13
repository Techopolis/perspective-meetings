import json
import logging
import shutil
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from perspective_meetings.outlook import (
    EVENTS_URL,
    GRAPH_URL,
    EventDraft,
    OutlookClient,
    OutlookError,
    ProtectedCache,
    make_event_draft,
    meeting_join_url,
)


@pytest.fixture
def local_dir():
    path = Path(__file__).parent / (".outlook-test-" + uuid.uuid4().hex)
    path.mkdir()
    try:
        yield path
    finally:
        shutil.rmtree(path)


class FakeCache:
    has_state_changed = False

    def deserialize(self, value):
        self.value = value

    def serialize(self):
        return "synthetic-token-cache"


class FakeApp:
    def __init__(self, *args, **kwargs):
        self.kwargs = kwargs
        self.silent_result = {"access_token": "synthetic"}
        self.interactive_calls = []

    def acquire_token_interactive(self, **kwargs):
        self.interactive_calls.append(kwargs)
        return {"access_token": "synthetic"}

    def get_accounts(self):
        return [{"username": "sample@example.invalid", "home_account_id": "account-id"}]

    def acquire_token_silent(self, scopes, account):
        return self.silent_result


class FakeMsal:
    SerializableTokenCache = FakeCache
    PublicClientApplication = FakeApp


class Response:
    def __init__(self, body=None, status=200):
        self.body, self.status_code = body, status

    def iter_content(self, chunk_size):
        yield json.dumps(self.body).encode()

    def close(self):
        pass


class Http:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        value = next(self.responses)
        if isinstance(value, Exception):
            raise value
        return value

    def post(self, url, **kwargs):
        return self.get(url, **kwargs)

    def patch(self, url, **kwargs):
        return self.get(url, **kwargs)

    def delete(self, url, **kwargs):
        return self.get(url, **kwargs)


@pytest.fixture
def cache(local_dir):
    return ProtectedCache(
        local_dir, protect=lambda b: b"encrypted:" + b[::-1],
        unprotect=lambda b: b[len(b"encrypted:"):][::-1],
    )


@pytest.fixture
def connected(cache):
    def make(responses):
        http = Http(responses)
        client = OutlookClient(".", cache=cache, http=http, msal_module=FakeMsal)
        client.connect("6cba3d55-1360-429e-8335-8ac5879d9721")
        return client, http
    return make


def event(event_id, start):
    return {"id": event_id, "subject": "Synthetic", "start": {"dateTime": start}}


def test_outlook_calendar_navigation_updates_range_without_network(local_dir):
    wx = pytest.importorskip("wx")
    from perspective_meetings.outlook_ui import OutlookDialog

    app = wx.GetApp() or wx.App(False)
    dialog = OutlookDialog(None, local_dir, client=object())
    try:
        def shown_range():
            return tuple(dialog.date_format.parse(value).isoformat()
                         for value in (dialog.start.GetValue(), dialog.end.GetValue()))

        dialog.start.SetValue("2024-02-29")
        dialog.view_choice.SetStringSelection("Week")
        dialog.on_view(None)
        assert shown_range() == ("2024-02-26", "2024-03-04")
        dialog.on_next(None)
        assert shown_range() == ("2024-03-04", "2024-03-11")
        dialog.view_choice.SetStringSelection("Month")
        dialog.on_view(None)
        dialog.on_previous(None)
        assert shown_range() == ("2024-02-01", "2024-03-01")
        dialog.start.SetValue("2024-12-01")
        dialog.on_next(None)
        assert shown_range() == ("2025-01-01", "2025-02-01")
        dialog.view_choice.SetStringSelection("Day")
        dialog.on_view(None)
        assert shown_range() == ("2025-01-01", "2025-01-02")
        dialog.events = [{"id": "stale"}]
        dialog.agenda.Set(["stale"])
        dialog.start.SetValue("invalid")
        assert dialog.events == []
        assert dialog.agenda.GetCount() == 0
        dialog.on_next(None)
        assert "valid date" in dialog.status.GetLabel()
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


START = datetime(2026, 3, 7, tzinfo=timezone.utc)
END = START + timedelta(days=3)


def draft(attendees="", reminder="15"):
    return make_event_draft(
        {"id": "saved-id", "name": "Saved", "url": "https://example.invalid/?password=secret"},
        "Private subject", "2026-03-08 09:00", "2026-03-08 10:30", "-07:00",
        attendees, reminder,
    )


@pytest.mark.parametrize(("changes", "message"), [
    ({"zone": "America/Denver"}, "UTC offset"),
    ({"zone": "+14:30"}, "UTC offset"),
    ({"end": "2026-03-07 10:00"}, "dates"),
    ({"attendees": "person@example.invalid,person@example.invalid"}, "attendee"),
    ({"attendees": "not-an-email"}, "attendee"),
    ({"reminder": "-1"}, "reminder"),
    ({"reminder": "20161"}, "reminder"),
])
def test_creation_validation_rejects_bad_fields(changes, message):
    kwargs = {
        "meeting": {"id": "id", "url": "https://example.invalid/"}, "title": "Meeting",
        "start": "2026-03-08 09:00", "end": "2026-03-08 10:30", "zone": "UTC",
        "attendees": "", "reminder": "",
    }
    kwargs.update(changes)
    with pytest.raises(OutlookError, match=message):
        make_event_draft(**kwargs)


def test_create_requires_separate_confirmations_and_write_consent(connected):
    client, http = connected([Response(status=201)])
    value = draft("attendee@example.invalid")
    with pytest.raises(OutlookError, match="write consent"):
        client.create_event(value, confirmed_preview=True, confirmed_invitations=True)
    client.authorize_write()
    assert client.app.interactive_calls[-1] == {
        "scopes": ["Calendars.ReadWrite"], "timeout": 180, "login_hint": "sample@example.invalid",
    }
    with pytest.raises(OutlookError, match="Preview"):
        client.create_event(value, confirmed_invitations=True)
    with pytest.raises(OutlookError, match="invitations separately"):
        client.create_event(value, confirmed_preview=True)
    assert not http.calls
    client.create_event(value, confirmed_preview=True, confirmed_invitations=True)
    assert len(http.calls) == 1
    url, options = http.calls[0]
    assert url == EVENTS_URL
    assert options["allow_redirects"] is False
    assert options["json"]["start"] == {"dateTime": "2026-03-08T16:00:00", "timeZone": "UTC"}
    assert options["json"]["end"]["dateTime"] == "2026-03-08T17:30:00"
    assert options["json"]["reminderMinutesBeforeStart"] == 15
    assert options["json"]["attendees"][0]["emailAddress"]["address"] == "attendee@example.invalid"
    assert options["json"]["body"]["content"].endswith("password=secret")


def test_create_without_attendees_never_sends_invitations(connected):
    client, http = connected([Response(status=201)])
    client.authorize_write()
    client.create_event(draft(reminder=""), confirmed_preview=True)
    assert "attendees" not in http.calls[0][1]["json"]
    assert http.calls[0][1]["json"]["isReminderOn"] is False


def test_invalid_constructed_draft_is_rejected_without_network(connected):
    client, http = connected([])
    client.authorize_write()
    invalid = EventDraft("id", "Meeting", "file:///private", START, END, (), None)
    with pytest.raises(OutlookError, match="Check|invalid"):
        client.create_event(invalid, confirmed_preview=True)
    assert not http.calls


def test_write_consent_rejects_other_account_and_denial(connected):
    client, http = connected([])
    client.app.get_accounts = lambda: [
        {"home_account_id": "account-id"}, {"home_account_id": "another-account"},
    ]
    with pytest.raises(OutlookError, match="connected account"):
        client.authorize_write()
    assert not client.write_authorized and not http.calls
    client.app.acquire_token_interactive = lambda **kwargs: {"error": "private-token"}
    with pytest.raises(OutlookError, match="consent") as exc:
        client.authorize_write()
    assert "private-token" not in str(exc.value)
    assert not client.write_authorized and not http.calls


@pytest.mark.parametrize("response", [
    TimeoutError("private-url"),
    Response(status=500),
    Response(status=429),
    Response(status=302),
])
def test_create_ambiguous_failures_never_retry_or_leak(connected, response, monkeypatch, caplog):
    from perspective_meetings import diagnostics

    client, http = connected([response])
    client.authorize_write()
    monkeypatch.setattr(diagnostics._LOGGER, "propagate", True)
    with (caplog.at_level(logging.INFO, logger="perspective_meetings.diagnostics"),
          pytest.raises(OutlookError, match="may have been created") as exc):
        client.create_event(draft("attendee@example.invalid"), confirmed_preview=True,
                            confirmed_invitations=True)
    assert len(http.calls) == 1
    assert "private-url" not in str(exc.value)
    assert "secret" not in caplog.text and "attendee" not in caplog.text
    assert "Private subject" not in caplog.text
    assert "outlook_create status=failed reason=" in caplog.text
    if isinstance(response, TimeoutError):
        assert "reason=timeout" in caplog.text
    elif response.status_code == 429:
        assert "reason=throttled" in caplog.text


def test_cache_persists_only_encrypted_and_disconnect_clears(cache):
    client = OutlookClient(".", cache=cache, http=Http([]), msal_module=FakeMsal)
    assert not cache.path.exists()
    assert client.connect("6cba3d55-1360-429e-8335-8ac5879d9721") == "sample@example.invalid"
    assert b"synthetic-token-cache" not in cache.path.read_bytes()
    assert cache.load()["cache"] == "synthetic-token-cache"
    assert client.app.interactive_calls == [{"scopes": ["Calendars.ReadBasic"], "timeout": 180}]
    assert client.app.kwargs["enable_broker_on_windows"] is False
    client.disconnect()
    assert not cache.path.exists()
    assert client.app is None


def test_restore_is_silent_read_only_and_does_not_restore_write_consent(cache):
    client_id = "6cba3d55-1360-429e-8335-8ac5879d9721"
    cache.save(client_id, "synthetic-token-cache")
    client = OutlookClient(".", cache=cache, http=Http([]), msal_module=FakeMsal)
    calls = []

    class RestoreApp(FakeApp):
        def acquire_token_silent(self, scopes, account):
            calls.append((scopes, account))
            return super().acquire_token_silent(scopes, account)

    class RestoreMsal(FakeMsal):
        PublicClientApplication = RestoreApp

    client.msal = RestoreMsal
    assert client.restore() == "sample@example.invalid"
    assert calls == [(["Calendars.ReadBasic"], client.account)]
    assert client.app.interactive_calls == []
    assert not client.write_authorized
    with pytest.raises(OutlookError, match="write consent"):
        client.get_event_for_edit("event")
    client.authorize_write()
    assert client.app.interactive_calls[-1]["scopes"] == ["Calendars.ReadWrite"]


def test_restore_no_cache_or_expired_cache_never_opens_browser(cache):
    client = OutlookClient(".", cache=cache, http=Http([]), msal_module=FakeMsal)
    assert client.restore() is None
    cache.save("6cba3d55-1360-429e-8335-8ac5879d9721", "saved")
    instances = []

    class ExpiredApp(FakeApp):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            instances.append(self)
            self.silent_result = None

    class ExpiredMsal(FakeMsal):
        PublicClientApplication = ExpiredApp

    client.msal = ExpiredMsal
    with pytest.raises(OutlookError) as exc:
        client.restore()
    assert exc.value.reason == "unauthorized"
    assert client.app is None and not client.write_authorized
    assert instances[0].interactive_calls == []
    assert cache.load()["cache"] == "saved"


def test_restored_account_can_refresh_calendar_without_interactive_sign_in(cache):
    cache.save("6cba3d55-1360-429e-8335-8ac5879d9721", "saved")
    http = Http([Response({"value": [event("id", "2026-03-08T16:00:00")]})])
    client = OutlookClient(".", cache=cache, http=http, msal_module=FakeMsal)
    client.restore()
    assert len(client.list_events(START, END)) == 1
    assert client.app.interactive_calls == []


@pytest.mark.parametrize("accounts", [
    [], [{"home_account_id": "one"}, {"home_account_id": "two"}], [{}],
])
def test_restore_rejects_unidentifiable_accounts_without_interaction(cache, accounts):
    cache.save("6cba3d55-1360-429e-8335-8ac5879d9721", "saved")
    instances = []

    class AccountApp(FakeApp):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            instances.append(self)

        def get_accounts(self):
            return accounts

    class AccountMsal(FakeMsal):
        PublicClientApplication = AccountApp

    client = OutlookClient(".", cache=cache, http=Http([]), msal_module=AccountMsal)
    with pytest.raises(OutlookError) as exc:
        client.restore()
    assert exc.value.reason == "authentication_failed"
    assert client.app is None
    assert instances[0].interactive_calls == []


def editable_event(**changes):
    value = {
        "id": "event/id", "@odata.etag": 'W/"version-1"', "subject": "Private subject",
        "start": {"dateTime": "2026-03-08T16:00:00", "timeZone": "UTC"},
        "end": {"dateTime": "2026-03-08T17:00:00", "timeZone": "UTC"},
        "type": "singleInstance", "recurrence": None, "isOrganizer": True,
        "isCancelled": False, "isAllDay": False, "attendees": [{"type": "required"}],
        "isOnlineMeeting": True, "originalStartTimeZone": "UTC", "originalEndTimeZone": "UTC",
    }
    value.update(changes)
    return value


def test_edit_requires_consent_and_both_confirmations_then_conditional_patch(connected):
    body = editable_event()
    client, http = connected([Response(body), Response(body), Response(status=200)])
    with pytest.raises(OutlookError, match="write consent"):
        client.get_event_for_edit("event/id")
    assert not http.calls
    client.authorize_write()
    snapshot = client.get_event_for_edit("event/id")
    with pytest.raises(OutlookError, match="Preview"):
        client.update_event(snapshot, subject="Changed", confirmed_invitations=True)
    with pytest.raises(OutlookError, match="consequences"):
        client.update_event(snapshot, subject="Changed", confirmed_preview=True)
    assert len(http.calls) == 1
    client.update_event(snapshot, subject="Changed", start=START, end=END,
                        confirmed_preview=True, confirmed_invitations=True)
    assert len(http.calls) == 3
    url, options = http.calls[-1]
    assert url == EVENTS_URL + "/event%2Fid"
    assert options["headers"]["If-Match"] == 'W/"version-1"'
    assert options["allow_redirects"] is False
    assert set(options["json"]) == {"subject", "start", "end"}
    assert options["json"]["start"]["timeZone"] == "UTC"


def test_delete_requires_cancellation_confirmation_and_conditional_delete(connected):
    body = editable_event()
    client, http = connected([Response(body), Response(body), Response(status=204)])
    client.authorize_write()
    snapshot = client.get_event_for_edit("event/id")
    with pytest.raises(OutlookError, match="consequences"):
        client.delete_event(snapshot, confirmed_preview=True)
    assert len(http.calls) == 1
    client.delete_event(snapshot, confirmed_preview=True, confirmed_cancellation=True)
    assert http.calls[-1][1]["headers"]["If-Match"] == 'W/"version-1"'
    assert "json" not in http.calls[-1][1]


def test_non_utc_original_timezone_can_be_renamed_but_not_rescheduled(connected):
    body = editable_event(originalStartTimeZone="Pacific Standard Time",
                          originalEndTimeZone="Pacific Standard Time")
    client, http = connected([Response(body), Response(body), Response(status=200)])
    client.authorize_write()
    snapshot = client.get_event_for_edit("event/id")
    with pytest.raises(OutlookError, match="start or end"):
        client.update_event(snapshot, start=START, end=END, confirmed_preview=True,
                            confirmed_invitations=True)
    assert len(http.calls) == 1
    client.update_event(snapshot, subject="Changed", confirmed_preview=True,
                        confirmed_invitations=True)
    assert http.calls[-1][1]["json"] == {"subject": "Changed"}


@pytest.mark.parametrize("changes", [
    {"type": "occurrence"}, {"type": "exception"}, {"type": "seriesMaster"},
    {"recurrence": {}}, {"isOrganizer": False}, {"isAllDay": True},
    {"isCancelled": True}, {"attendees": None}, {"@odata.etag": None},
    {"@odata.etag": '*'}, {"start": {"dateTime": "2026-03-08T16:00:00", "timeZone": "PST"}},
])
def test_unsupported_or_incomplete_events_cannot_be_changed(connected, changes):
    client, http = connected([Response(editable_event(**changes))])
    client.authorize_write()
    with pytest.raises(OutlookError):
        client.get_event_for_edit("event/id")
    assert len(http.calls) == 1


@pytest.mark.parametrize("second", [
    Response(editable_event(**{"@odata.etag": 'W/"version-2"'})),
    Response(status=404),
])
def test_stale_or_deleted_event_is_never_written(connected, second):
    client, http = connected([Response(editable_event()), second])
    client.authorize_write()
    snapshot = client.get_event_for_edit("event/id")
    with pytest.raises(OutlookError) as exc:
        client.delete_event(snapshot, confirmed_preview=True, confirmed_cancellation=True)
    assert exc.value.reason == "conflict"
    assert len(http.calls) == 2


@pytest.mark.parametrize("status", [404, 409, 412])
def test_write_race_reports_conflict_without_retry(connected, status):
    body = editable_event()
    client, http = connected([Response(body), Response(body), Response(status=status)])
    client.authorize_write()
    snapshot = client.get_event_for_edit("event/id")
    with pytest.raises(OutlookError) as exc:
        client.update_event(snapshot, subject="Changed", confirmed_preview=True,
                            confirmed_invitations=True)
    assert exc.value.reason == "conflict"
    assert len(http.calls) == 3


@pytest.mark.parametrize("response", [TimeoutError("secret-url"), Response(status=500)])
@pytest.mark.parametrize("action", ["update", "delete"])
def test_ambiguous_write_never_retries_or_leaks(connected, response, action, caplog):
    body = editable_event()
    client, http = connected([Response(body), Response(body), response])
    client.authorize_write()
    snapshot = client.get_event_for_edit("event/id")
    with caplog.at_level(logging.DEBUG), pytest.raises(OutlookError) as exc:
        if action == "update":
            client.update_event(snapshot, subject="Private new subject", confirmed_preview=True,
                                confirmed_invitations=True)
        else:
            client.delete_event(snapshot, confirmed_preview=True, confirmed_cancellation=True)
    assert exc.value.reason == "uncertain"
    assert "may have succeeded" in str(exc.value)
    assert len(http.calls) == 3
    assert "secret-url" not in str(exc.value) + caplog.text
    assert "Private" not in str(exc.value) + caplog.text


def test_dpapi_real_user_bound_roundtrip(local_dir):
    pytest.importorskip("win32crypt")
    cache = ProtectedCache(local_dir)
    cache.save("sample-id", "secret-synthetic")
    assert b"secret-synthetic" not in cache.path.read_bytes()
    assert cache.load()["cache"] == "secret-synthetic"
    cache.clear()


def test_pagination_dedup_order_and_boundaries(connected):
    next_link = GRAPH_URL + "?$skiptoken=synthetic"
    client, http = connected([
        Response({"value": [event("b", "2026-03-08T10:00:00")], "@odata.nextLink": next_link}),
        Response({"value": [event("a", "2026-03-07T09:00:00"), event("b", "2026-03-08T10:00:00")]}),
    ])
    assert [item["id"] for item in client.list_events(START, END)] == ["a", "b"]
    assert http.calls[0][1]["params"]["startDateTime"] == START.isoformat()
    assert http.calls[1][0] == next_link and http.calls[1][1]["params"] is None
    assert all(call[1]["allow_redirects"] is False for call in http.calls)
    assert http.calls[0][1]["headers"]["Prefer"] == 'outlook.timezone="UTC"'
    assert "isOnlineMeeting,onlineMeeting" in http.calls[0][1]["params"]["$select"]


@pytest.mark.parametrize("changes", [
    {"isOnlineMeeting": False},
    {"isOnlineMeeting": None},
    {"isCancelled": True},
    {"isCancelled": None},
    {"onlineMeeting": None},
    {"onlineMeeting": {"joinUrl": "file:///private"}},
    {"onlineMeeting": {"joinUrl": "https://"}},
    {"onlineMeeting": {"joinUrl": "https://example.invalid/\nsecret"}},
    {"onlineMeeting": {"joinUrl": 42}},
])
def test_join_requires_supported_structured_non_cancelled_online_meeting(changes):
    meeting = {
        "isOnlineMeeting": True, "isCancelled": False,
        "onlineMeeting": {"joinUrl": "https://example.invalid/join?secret=synthetic"},
        "body": {"content": "https://example.invalid/not-a-meeting"},
    }
    meeting.update(changes)
    assert meeting_join_url(meeting) is None


def test_join_is_explicit_and_open_failures_are_safe(monkeypatch, caplog):
    from perspective_meetings import diagnostics, outlook_ui

    url = "https://example.invalid/join?secret=synthetic"
    event = {"isOnlineMeeting": True, "isCancelled": False,
             "onlineMeeting": {"joinUrl": url}}
    opened = []
    monkeypatch.setattr(outlook_ui.os, "startfile", opened.append)
    monkeypatch.setattr(diagnostics._LOGGER, "propagate", True)
    with caplog.at_level(logging.INFO, logger="perspective_meetings.diagnostics"):
        assert meeting_join_url(event) == url
        assert not opened
        outlook_ui._open_meeting(event)
        assert opened == [url]

        def fail(_url):
            raise OSError(url)

        monkeypatch.setattr(outlook_ui.os, "startfile", fail)
        with pytest.raises(OutlookError) as exc:
            outlook_ui._open_meeting(event)
        assert url not in str(exc.value)
    assert url not in caplog.text and "synthetic" not in caplog.text
    assert "outlook_join status=success" in caplog.text
    assert "outlook_join status=failed" in caplog.text


def test_outlook_diagnostics_do_not_log_private_data(connected, monkeypatch, caplog):
    from perspective_meetings import diagnostics

    secret = "private-subject-token-url-account"
    next_link = GRAPH_URL + "?$skiptoken=" + secret
    client, _ = connected([
        Response({"value": [event("id", "2026-03-08T10:00:00")],
                  "@odata.nextLink": next_link}),
        Response(status=403),
    ])
    client.account["username"] = secret
    client.app.silent_result = {"access_token": secret}
    monkeypatch.setattr(diagnostics._LOGGER, "propagate", True)
    with caplog.at_level(logging.INFO, logger="perspective_meetings.diagnostics"):
        with pytest.raises(OutlookError, match="permission"):
            client.list_events(START, END)
        client.disconnect()
    assert secret not in caplog.text
    assert "outlook_list status=started http_status=200" in caplog.text
    assert "outlook_list status=started http_status=403" in caplog.text
    assert "outlook_list status=failed" in caplog.text
    assert "outlook_disconnect status=success" in caplog.text


def test_outlook_diagnostics_log_success_counts_without_event_text(cache, monkeypatch, caplog):
    from perspective_meetings import diagnostics

    secret = "private-subject"
    item = event("event-id", "2026-03-08T10:00:00")
    item["subject"] = secret
    client = OutlookClient(".", cache=cache, http=Http([Response({"value": [item]})]),
                           msal_module=FakeMsal)
    monkeypatch.setattr(diagnostics._LOGGER, "propagate", True)
    with caplog.at_level(logging.INFO, logger="perspective_meetings.diagnostics"):
        client.connect("6cba3d55-1360-429e-8335-8ac5879d9721")
        client.list_events(START, END)
    assert "outlook_connect status=success" in caplog.text
    assert "outlook_list status=success count=1" in caplog.text
    assert secret not in caplog.text and "sample@example.invalid" not in caplog.text


@pytest.mark.skipif(sys.platform != "win32", reason="Windows wx shell")
def test_join_ui_requires_selection_and_confirmation_and_clears_stale_events(local_dir, monkeypatch):
    wx = pytest.importorskip("wx")
    from perspective_meetings import outlook_ui

    app = wx.GetApp() or wx.App(False)
    dialog = outlook_ui.OutlookDialog(None, local_dir, client=object())
    url = "https://example.invalid/join?secret=synthetic"
    meeting = {"isOnlineMeeting": True, "isCancelled": False,
               "onlineMeeting": {"joinUrl": url}}
    opened, answers = [], [wx.NO, wx.YES]
    monkeypatch.setattr(outlook_ui.os, "startfile", opened.append)
    monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: answers.pop(0))
    try:
        assert not dialog.join_button.IsEnabled()
        dialog.events = [meeting, {"isCancelled": False}]
        dialog.agenda.Set(["Online", "No link"])
        dialog.agenda.SetSelection(1)
        dialog.on_select(None)
        assert not dialog.join_button.IsEnabled()
        assert "unavailable" in dialog.join_info.GetLabel()
        dialog.agenda.SetSelection(0)
        dialog.on_select(None)
        assert dialog.join_button.IsEnabled()
        dialog.on_join(None)
        assert not opened
        dialog.on_join(None)
        assert opened == [url]
        monkeypatch.setattr(dialog, "_run", lambda action, done: None)
        dialog.on_load(None)
        assert not dialog.events and not dialog.join_button.IsEnabled()
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows wx shell")
@pytest.mark.parametrize(("answers", "expected"), [
    ([False], []),
    ([True, False], []),
    ([True, True, False], []),
    ([True, True, True], ["authorize", "create"]),
])
def test_creation_ui_requires_preview_invitation_and_write_consent(
        local_dir, monkeypatch, answers, expected):
    wx = pytest.importorskip("wx")
    from perspective_meetings import outlook_ui

    calls = []

    class Client:
        def authorize_write(self):
            calls.append("authorize")

        def create_event(self, value, **kwargs):
            calls.append("create")
            assert value.attendees == ("attendee@example.invalid",)
            assert kwargs == {"confirmed_preview": True, "confirmed_invitations": True}

    class Form:
        def __init__(self, *args):
            self.draft = draft("attendee@example.invalid")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def ShowModal(self):
            return wx.ID_OK

    app = wx.GetApp() or wx.App(False)
    dialog = outlook_ui.OutlookDialog(
        None, local_dir, client=Client(),
        meetings_provider=lambda: [{"id": "id", "name": "saved", "url": "https://x.invalid"}],
    )
    dialog.account = "sample"
    monkeypatch.setattr(outlook_ui, "EventDraftDialog", Form)
    prompts = []

    def confirm(text, title, *args):
        prompts.append((text, title))
        return wx.YES if answers.pop(0) else wx.NO

    monkeypatch.setattr(wx, "MessageBox", confirm)
    monkeypatch.setattr(dialog, "_run", lambda action, done, **kwargs: done(action()))
    try:
        dialog.on_create(None)
        assert calls == expected
        assert prompts[0][1] == "Preview event — Send invitations"
        assert "Private subject" in prompts[0][0]
        assert "password=secret" in prompts[0][0]
        if len(prompts) > 1:
            assert prompts[1][1] == "Confirm sending invitations"
        if len(prompts) > 2:
            assert "Calendars.ReadWrite" in prompts[2][0]
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows wx shell")
def test_creation_form_collects_and_previews_valid_draft(monkeypatch):
    wx = pytest.importorskip("wx")
    from perspective_meetings.outlook_ui import EventDraftDialog, _draft_preview

    app = wx.GetApp() or wx.App(False)
    meeting = {"id": "saved-id", "name": "Saved",
               "url": "https://example.invalid/?password=secret"}
    dialog = EventDraftDialog(None, [meeting], "sample")
    errors = []

    def fill():
        try:
            dialog.meeting.SetSelection(0)
            dialog.on_meeting(None)
            dialog.start.SetValue("2026-03-08 09:00")
            dialog.end.SetValue("2026-03-08 10:00")
            dialog.zone.SetValue("+05:30")
            dialog.reminder.SetValue("5")
            dialog.on_preview(None)
        except (RuntimeError, ValueError, AssertionError) as exc:
            errors.append(exc)
            dialog.EndModal(wx.ID_CANCEL)

    wx.CallAfter(fill)
    try:
        assert dialog.ShowModal() == wx.ID_OK
        assert not errors
        assert dialog.draft.title == "Saved"
        preview = _draft_preview(dialog.draft, "sample")
        assert "+05:30" in preview and "5 minutes" in preview
        assert "Add to my calendar" in preview and "Attendees: none" in preview
        assert "password=secret" in preview
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows wx shell")
def test_creation_context_help_covers_fields_without_reading_or_changing_values():
    wx = pytest.importorskip("wx")
    from perspective_meetings import context_help
    from perspective_meetings.outlook_ui import EventDraftDialog

    app = wx.GetApp() or wx.App(False)
    dialog = EventDraftDialog(
        None, [{"id": "id", "name": "Private meeting",
                "url": "https://example.invalid/?password=secret"}], "private account",
    )
    try:
        dialog.meeting.SetSelection(0)
        dialog.title.SetValue("Private title")
        dialog.attendees.SetValue("private@example.invalid")
        controls = [
            dialog.meeting, dialog.calendar, dialog.title, dialog.start, dialog.end,
            dialog.zone, dialog.attendees, dialog.reminder, dialog.preview_button,
            dialog.cancel_button,
        ]
        topics = [context_help.context_help_for(dialog, control) for control in controls]
        assert len(set(topics)) == len(controls)
        assert "saved meeting" in topics[0]
        assert "primary calendar" in topics[1]
        assert "255 characters" in topics[2]
        assert "start date" in topics[3] and "after the start" in topics[4]
        assert "daylight saving" in topics[5]
        assert "separate confirmation" in topics[6]
        assert "20160" in topics[7]
        assert "does not create" in topics[8]
        assert "without creating" in topics[9]
        fallback = context_help.context_help_for(dialog, dialog)
        assert "F1 does not change fields" in fallback
        assert all(secret not in " ".join(topics) + fallback for secret in (
            "Private meeting", "Private title", "private@example.invalid", "password=secret",
            "private account",
        ))
        assert dialog.meeting.GetSelection() == 0
        assert dialog.title.GetValue() == "Private title"
        assert dialog.attendees.GetValue() == "private@example.invalid"
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows wx shell")
def test_creation_f1_preserves_modal_focus_and_values(monkeypatch):
    wx = pytest.importorskip("wx")
    from perspective_meetings import context_help
    from perspective_meetings.outlook_ui import EventDraftDialog

    app = wx.GetApp() or wx.App(False)
    dialog = EventDraftDialog(
        None, [{"id": "id", "name": "Meeting", "url": "https://example.invalid"}], "account",
    )
    dialog.attendees.SetValue("private@example.invalid")
    observations, messages, errors = [], [], []

    def show_help(help_dialog):
        messages.append(help_dialog.GetSizer().GetItem(0).GetWindow().GetLabel())
        observations.append(dialog.IsModal())
        return wx.ID_OK

    monkeypatch.setattr(context_help.ContextHelpDialog, "ShowModal", show_help)

    def press_f1():
        try:
            dialog.attendees.SetFocus()
            app.Yield()
            event = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
            event.SetKeyCode(wx.WXK_F1)
            dialog.GetEventHandler().ProcessEvent(event)
            observations.append(wx.Window.FindFocus() == dialog.attendees)
            observations.append(dialog.attendees.GetValue() == "private@example.invalid")
        except (AssertionError, RuntimeError, TypeError, ValueError) as exc:
            errors.append(exc)
        finally:
            dialog.EndModal(wx.ID_CANCEL)

    wx.CallAfter(press_f1)
    try:
        assert dialog.ShowModal() == wx.ID_CANCEL
        assert not errors
        assert observations == [True, True, True]
        assert len(messages) == 1 and "separate confirmation" in messages[0]
        assert "private@example.invalid" not in messages[0]
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


@pytest.mark.parametrize("next_link", [
    "https://evil.invalid/v1.0/me/calendar/calendarView",
    "https://graph.microsoft.com@evil.invalid/v1.0/me/calendar/calendarView",
    "https://graph.microsoft.com/v1.0/me/messages",
    "http://graph.microsoft.com/v1.0/me/calendar/calendarView",
])
def test_next_link_never_sends_token_to_other_origin(connected, next_link):
    client, http = connected([Response({"value": [], "@odata.nextLink": next_link})])
    with pytest.raises(OutlookError, match="pagination"):
        client.list_events(START, END)
    assert len(http.calls) == 1


@pytest.mark.parametrize(("response", "message"), [
    (Response(status=401), "expired"),
    (Response(status=403), "permission"),
    (Response(status=429), "throttling"),
    (TimeoutError("secret URL"), "timed out"),
    (Response({"value": "invalid"}), "invalid"),
])
def test_network_and_permission_errors_are_safe(connected, response, message):
    client, _ = connected([response])
    with pytest.raises(OutlookError, match=message) as exc:
        client.list_events(START, END)
    assert "secret URL" not in str(exc.value)


def test_invalid_ranges_and_expired_auth_never_call_graph(connected):
    client, http = connected([])
    for start, end in [(START, START), (START, START + timedelta(days=94)),
                       (START.replace(tzinfo=None), END)]:
        with pytest.raises(OutlookError):
            client.list_events(start, end)
    client.app.silent_result = None
    with pytest.raises(OutlookError, match="expired"):
        client.list_events(START, END)
    assert not http.calls


def test_bad_cache_does_not_fall_back_to_plaintext(cache):
    cache.path.write_bytes(b"bad")
    with pytest.raises(OutlookError, match="cannot be opened"):
        cache.load()
    cache.clear()


def test_different_client_id_requires_disconnect(cache):
    cache.save("different", json.dumps({"fake": "cache"}))
    client = OutlookClient(".", cache=cache, http=Http([]), msal_module=FakeMsal)
    with pytest.raises(OutlookError, match="Disconnect"):
        client.connect("6cba3d55-1360-429e-8335-8ac5879d9721")


def test_denied_consent_does_not_save_credentials(cache):
    class DeniedApp(FakeApp):
        def acquire_token_interactive(self, **kwargs):
            return {"error": "access_denied", "error_description": "private"}

    class DeniedMsal(FakeMsal):
        PublicClientApplication = DeniedApp

    client = OutlookClient(".", cache=cache, http=Http([]), msal_module=DeniedMsal)
    with pytest.raises(OutlookError, match="consent") as exc:
        client.connect("6cba3d55-1360-429e-8335-8ac5879d9721")
    assert "private" not in str(exc.value)
    assert client.app is None and not cache.path.exists()


def test_library_logs_suppressed_including_browser_callback_thread(cache, caplog):
    logger = logging.getLogger("msal.oauth2cli.authcode")

    class LoggingApp(FakeApp):
        def acquire_token_interactive(self, **kwargs):
            thread = threading.Thread(target=lambda: logger.warning("synthetic-secret-url"))
            thread.start()
            thread.join()
            return super().acquire_token_interactive(**kwargs)

    class LoggingMsal(FakeMsal):
        PublicClientApplication = LoggingApp

    client = OutlookClient(".", cache=cache, http=Http([]), msal_module=LoggingMsal)
    with caplog.at_level(logging.WARNING):
        client.connect("6cba3d55-1360-429e-8335-8ac5879d9721")
        logger.warning("normal-message")
    assert "synthetic-secret-url" not in caplog.text
    assert "normal-message" in caplog.text


def test_response_limits_and_invalid_event_are_reported(connected):
    client, _ = connected([Response({"value": [{"id": "a", "start": "invalid"}]})])
    with pytest.raises(OutlookError, match="invalid"):
        client.list_events(START, END)
    client, _ = connected([Response({"value": [], "junk": "x" * (2 * 1024 * 1024)})])
    with pytest.raises(OutlookError, match="invalid"):
        client.list_events(START, END)


def test_event_display_identifies_all_day_canceled_and_timezone():
    from perspective_meetings.outlook_ui import _event_text

    value = _event_text({
        "subject": "Synthetic\nmeeting", "isAllDay": True, "isCancelled": True,
        "start": {"dateTime": "2026-03-08T00:00:00", "timeZone": "UTC"},
        "end": {"dateTime": "2026-03-09T00:00:00", "timeZone": "UTC"},
    })
    assert "all-day, canceled" in value and "UTC" in value
    assert "Synthetic meeting" in value


@pytest.mark.skipif(sys.platform != "win32", reason="Windows wx shell")
def test_outlook_context_help_topics_do_not_read_or_change_data(local_dir):
    wx = pytest.importorskip("wx")
    from perspective_meetings import context_help
    from perspective_meetings.outlook_ui import OutlookDialog

    app = wx.GetApp() or wx.App(False)
    dialog = OutlookDialog(None, local_dir, client=object())
    try:
        dialog.client_id.SetValue("private-client-id")
        dialog.start.SetValue("2027-01-02")
        dialog.end.SetValue("2027-01-09")
        dialog.agenda.Set(["Private event"])
        controls = [
            dialog.client_id, dialog.connect_button, dialog.disconnect_button,
            dialog.start, dialog.end, dialog.load_button, dialog.agenda, dialog.close_button,
        ]
        topics = [context_help.context_help_for(dialog, control) for control in controls]
        assert len(set(topics)) == len(controls)
        assert "public-client" in topics[0]
        assert "browser" in topics[1]
        assert "does not revoke" in topics[2]
        assert "inclusive" in topics[3] and "exclusive" in topics[4]
        assert "network" in topics[5] and "arrow keys" in topics[6]
        assert "without disconnecting" in topics[7]
        assert "F1 does not connect" in context_help.context_help_for(dialog, dialog.connection)
        assert "private-client-id" not in " ".join(topics)
        assert "Private event" not in " ".join(topics)
        assert dialog.client_id.GetValue() == "private-client-id"
        assert dialog.start.GetValue() == "2027-01-02"
        assert dialog.end.GetValue() == "2027-01-09"
        assert dialog.agenda.GetStrings() == ["Private event"]
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows wx shell")
def test_outlook_f1_event_preserves_modal_and_focus_without_network(local_dir, monkeypatch):
    wx = pytest.importorskip("wx")
    from perspective_meetings import context_help
    from perspective_meetings.outlook_ui import OutlookDialog

    app = wx.GetApp() or wx.App(False)
    dialog = OutlookDialog(None, local_dir, client=object())
    dialog.client_id.SetValue("private-client-id")
    messages, observations, errors = [], [], []

    def show_help(help_dialog):
        messages.append(help_dialog.GetSizer().GetItem(0).GetWindow().GetLabel())
        observations.append(dialog.IsModal())
        return wx.ID_OK

    monkeypatch.setattr(context_help.ContextHelpDialog, "ShowModal", show_help)

    def press_f1():
        try:
            dialog.client_id.SetFocus()
            app.Yield()
            event = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
            event.SetKeyCode(wx.WXK_F1)
            dialog.GetEventHandler().ProcessEvent(event)
            observations.append(wx.Window.FindFocus() == dialog.client_id)
            observations.append(dialog.client_id.GetValue() == "private-client-id")
        except (AssertionError, RuntimeError, TypeError, ValueError) as exc:
            errors.append(exc)
        finally:
            dialog.EndModal(wx.ID_CANCEL)

    wx.CallAfter(press_f1)
    try:
        assert dialog.ShowModal() == wx.ID_CANCEL
        assert not errors
        assert observations == [True, True, True]
        assert len(messages) == 1 and "public-client" in messages[0]
        assert "private-client-id" not in messages[0]
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_dpapi_failures_are_sanitized(local_dir, monkeypatch):
    win32crypt = pytest.importorskip("win32crypt")
    pywintypes = pytest.importorskip("pywintypes")
    cache = ProtectedCache(local_dir)

    def failed_protect(*args):
        raise pywintypes.error(1, "CryptProtectData", "sensitive-detail")

    monkeypatch.setattr(win32crypt, "CryptProtectData", failed_protect)
    with pytest.raises(OutlookError, match="securely save") as exc:
        cache.save("sample", "secret")
    assert "sensitive-detail" not in str(exc.value)
    cache.path.write_bytes(b"not-a-dpapi-blob")
    with pytest.raises(OutlookError, match="cannot be opened"):
        cache.load()


@pytest.mark.parametrize("kind", ["transport", "browser", "validation"])
def test_sign_in_dependency_failures_are_sanitized(cache, kind):
    requests = pytest.importorskip("requests")

    class BrowserTimeout(RuntimeError):
        pass

    errors = {
        "transport": requests.exceptions.Timeout("secret-url"),
        "browser": BrowserTimeout("secret-url"),
        "validation": ValueError("secret-url"),
    }

    class FailedApp(FakeApp):
        def acquire_token_interactive(self, **kwargs):
            raise errors[kind]

    class FailedMsal(FakeMsal):
        PublicClientApplication = FailedApp
        BrowserInteractionTimeoutError = BrowserTimeout

    client = OutlookClient(".", cache=cache, http=Http([]), msal_module=FailedMsal)
    with pytest.raises(OutlookError, match="Sign-in failed") as exc:
        client.connect("6cba3d55-1360-429e-8335-8ac5879d9721")
    assert "secret-url" not in str(exc.value)
    assert client.app is None and not cache.path.exists()


def test_stream_transport_failure_is_sanitized_and_response_closed(connected):
    requests = pytest.importorskip("requests")

    class FailedResponse(Response):
        closed = False

        def iter_content(self, chunk_size):
            raise requests.exceptions.ConnectionError("secret-url")
            yield b""

        def close(self):
            self.closed = True

    response = FailedResponse()
    client, _ = connected([response])
    with pytest.raises(OutlookError, match="Calendar request failed") as exc:
        client.list_events(START, END)
    assert "secret-url" not in str(exc.value)
    assert response.closed


def test_token_refresh_transport_failure_is_sanitized(connected):
    requests = pytest.importorskip("requests")
    client, http = connected([])

    def failed_refresh(*args, **kwargs):
        raise requests.exceptions.Timeout("secret-url")

    client.app.acquire_token_silent = failed_refresh
    with pytest.raises(OutlookError, match="Token refresh failed") as exc:
        client.list_events(START, END)
    assert "secret-url" not in str(exc.value)
    assert not http.calls


def test_unexpected_network_failure_logs_only_safe_reason(connected, caplog, monkeypatch):
    from perspective_meetings import diagnostics

    client, _ = connected([RuntimeError("https://private.invalid/?token=secret")])
    monkeypatch.setattr(diagnostics._LOGGER, "propagate", True)
    with (caplog.at_level(logging.INFO),
          pytest.raises(RuntimeError)):
        client.list_events(START, END)
    assert "secret" not in caplog.text
    assert "reason=unexpected" in caplog.text


@pytest.mark.skipif(sys.platform != "win32", reason="Windows wx shell")
@pytest.mark.parametrize("expected", [True, False])
def test_worker_errors_remain_sanitized_and_reenable_controls(local_dir, expected):
    wx = pytest.importorskip("wx")
    from perspective_meetings.outlook_ui import OutlookDialog

    app = wx.GetApp() or wx.App(False)
    dialog = OutlookDialog(None, local_dir, client=object())

    def fail():
        if expected:
            raise OutlookError("Safe failure.")
        raise RuntimeError("secret-url")

    try:
        dialog._run(fail, lambda result: pytest.fail("Should not succeed"))
        deadline = time.monotonic() + 5
        while dialog.busy and time.monotonic() < deadline:
            app.Yield()
            time.sleep(0.01)
        assert not dialog.busy and dialog.close_button.IsEnabled()
        assert dialog.status.GetLabel() == (
            "Safe failure." if expected else "The operation failed unexpectedly."
        )
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()
