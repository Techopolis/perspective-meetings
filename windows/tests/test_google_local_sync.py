import html
import sqlite3
from contextlib import nullcontext
from copy import deepcopy

import pytest

from perspective_meetings.calendar_store import CalendarStore
from perspective_meetings.google_agenda import GoogleAgenda
from perspective_meetings.google_calendar import (
    GoogleCalendar,
    GoogleConflict,
    GoogleUnsupportedEvent,
    GoogleWriteUncertain,
)
from perspective_meetings.google_local_sync import open_title_sync
from perspective_meetings.google_sync_store import GoogleSyncStateError
from perspective_meetings.google_time_sync import GoogleTimeSync


class Authorization:
    def account_subject(self):
        return "subject"

    def access_token(self, expected_subject):
        assert expected_subject == "subject"
        return "token"


class Server:
    def __init__(self):
        self.event = {"id": "remote", "etag": '"1"', "summary": "Original",
                      "description": "retain", "start": {"date": "2026-01-01"},
                      "end": {"date": "2026-01-02"}}
        self.calls = []
        self.queries = []
        self.created = None
        self.post_transform = None
        self.fail = None

    def __call__(self, method, path, query, token, body=None, headers=None):
        self.calls.append((method, deepcopy(body), deepcopy(headers)))
        self.queries.append(deepcopy(query))
        if method == "GET" and path.endswith("/events"):
            items = [deepcopy(self.event)]
            if self.created:
                items.append(deepcopy(self.created))
            return {"items": items, "nextSyncToken": "token"}
        if method == "GET":
            if self.created and path.endswith("/" + self.created["id"]):
                return deepcopy(self.created)
            return deepcopy(self.event)
        if self.fail:
            raise self.fail
        if method == "POST":
            self.created = dict(body, etag='"created"')
            if self.post_transform:
                self.post_transform(self.created)
            return deepcopy(self.created)
        assert method == "PATCH" and headers == {"If-Match": self.event["etag"]}
        self.event.update(body)
        self.event["etag"] = '"2"'
        return deepcopy(self.event)


@pytest.fixture
def setup(tmp_path):
    meeting = tmp_path / "meeting.db"
    local = CalendarStore(meeting)
    event_id = local.add_event("Original", "2026-01-01", "09:00", "10:00", 15,
                               meeting_link="https://example.invalid/?pwd=private")
    local.close()
    server = Server()
    calendar = GoogleCalendar(Authorization(), "calendar", two_way_enabled=True, request=server)
    agenda = GoogleAgenda(tmp_path / "auth", "binding", "subject", "calendar",
                          "Calendar", True, server, None, lambda path: nullcontext())
    agenda._bound_data = lambda: (None, {})
    agenda._client = lambda: calendar
    return meeting, tmp_path / "state.db", agenda, server, event_id


def session(args, **kw):
    meeting, state, agenda, _, _ = args
    return open_title_sync(agenda, meeting, state, enabled=kw.get("enabled", True),
                           calendar_confirmed=kw.get("confirmed", True))


def edit(meeting, event_id, title):
    store = CalendarStore(meeting)
    try:
        store.edit_event(event_id, title, "2026-01-01", "09:00", "10:00")
    finally:
        store.close()


def test_explicit_pair_push_and_pull_preserve_local_data(setup):
    meeting, _, _, server, event_id = setup
    with session(setup) as sync:
        sync.refresh()
        with pytest.raises(ValueError):
            sync.pair(event_id, "remote", confirmed=False)
        sync.pair(event_id, "remote", confirmed=True)
        with pytest.raises(GoogleSyncStateError, match="already paired"):
            sync.pair(event_id, "remote", confirmed=True)
        edit(meeting, event_id, "Local")
        assert sync.preview(event_id)["state"] == "push"
        sync.push(event_id, local_title="Local", remote_etag='"1"', confirmed=True,
                  notifications_confirmed=True, send_updates="none")
        assert server.calls[-1] == ("PATCH", {"summary": "Local"}, {"If-Match": '"1"'})
        assert server.event["description"] == "retain"
        assert sync.preview(event_id)["state"] == "unchanged"
        server.event.update(summary="Remote", etag='"3"')
        sync.refresh()
        assert sync.preview(event_id)["state"] == "pull"
        sync.pull(event_id, local_title="Local", remote_etag='"3"', confirmed=True)
        assert sync.preview(event_id)["state"] == "unchanged"
    local = CalendarStore(meeting)
    try:
        event = local.get_event(event_id)
        assert event["title"] == "Remote" and event["id"] == event_id
        assert event["meeting_link"] == "https://example.invalid/?pwd=private"
        assert event["date"] == "2026-01-01"
        assert local.list_reminders(event_id)[0]["lead_minutes"] == 15
    finally:
        local.close()


def test_binding_opt_in_and_conflicting_changes_fail_closed(setup):
    meeting, _, agenda, server, event_id = setup
    with pytest.raises(ValueError), session(setup, enabled=False):
        pass
    assert not server.calls
    with session(setup) as sync:
        sync.refresh()
        sync.pair(event_id, "remote", confirmed=True)
        edit(meeting, event_id, "Mine")
        server.event.update(summary="Theirs", etag='"other"')
        sync.refresh()
        assert sync.preview(event_id)["state"] == "conflict"
        with pytest.raises(GoogleSyncStateError):
            sync.push(event_id, local_title="Mine", remote_etag='"other"', confirmed=True,
                      notifications_confirmed=True, send_updates="none")
        with pytest.raises(GoogleSyncStateError):
            sync.pull(event_id, local_title="Mine", remote_etag='"other"', confirmed=True)
    agenda._binding = "replacement"
    with pytest.raises(GoogleSyncStateError, match="changed"), session(setup):
        pass
    assert all(call[0] == "GET" for call in server.calls)


def test_pull_live_version_check_and_atomic_rollback(setup):
    meeting, _, _, server, event_id = setup
    with session(setup) as sync:
        sync.refresh()
        sync.pair(event_id, "remote", confirmed=True)
        server.event.update(summary="New", etag='"new"')
        sync.refresh()
        server.event["etag"] = '"later"'
        with pytest.raises(GoogleConflict):
            sync.pull(event_id, local_title="Original", remote_etag='"new"', confirmed=True)
        server.event["etag"] = '"new"'
        sync.db.execute("CREATE TRIGGER reject_baseline BEFORE UPDATE ON google_title_pairs "
                        "BEGIN SELECT RAISE(ABORT, 'failure'); END")
        sync.db.commit()
        with pytest.raises(Exception, match="failure"):
            sync.pull(event_id, local_title="Original", remote_etag='"new"', confirmed=True)
        assert sync.preview(event_id)["local_title"] == "Original"
    local = CalendarStore(meeting)
    try:
        assert local.get_event(event_id)["title"] == "Original"
    finally:
        local.close()


def test_uncertain_push_survives_restart_without_retry(setup):
    meeting, _, _, server, event_id = setup
    with session(setup) as sync:
        sync.refresh()
        sync.pair(event_id, "remote", confirmed=True)
        edit(meeting, event_id, "Mine")
        server.fail = GoogleWriteUncertain("unknown")
        with pytest.raises(GoogleWriteUncertain):
            sync.push(event_id, local_title="Mine", remote_etag='"1"', confirmed=True,
                      notifications_confirmed=True, send_updates="none")
    count = len(server.calls)
    with session(setup) as sync:
        assert sync.preview(event_id)["pending"]["state"] == "uncertain"
        with pytest.raises(GoogleSyncStateError):
            sync.push(event_id, local_title="Mine", remote_etag='"1"', confirmed=True,
                      notifications_confirmed=True, send_updates="none")
        with pytest.raises(GoogleSyncStateError):
            sync.review_pending(event_id, remote_etag='"1"', reviewed=True)
    assert len(server.calls) == count
    with session(setup) as sync:
        sync.refresh()
        with pytest.raises(GoogleSyncStateError):
            sync.review_pending(event_id, remote_etag='"stale"', reviewed=True)
        sync.review_pending(event_id, remote_etag='"1"', reviewed=True)
        assert sync.preview(event_id)["local_title"] == "Mine"
        assert sync.preview(event_id)["state"] == "push"
    assert all(call[0] != "POST" for call in server.calls)


def test_review_matching_versions_after_interrupted_completion(setup):
    meeting, _, _, server, event_id = setup
    with session(setup) as sync:
        sync.refresh()
        sync.pair(event_id, "remote", confirmed=True)
        edit(meeting, event_id, "Same")
        server.event.update(summary="Same", etag='"2"')
        sync.refresh()
        assert sync.preview(event_id)["state"] == "conflict"
        with pytest.raises(GoogleSyncStateError):
            sync.accept_matching(event_id, local_title="Same", remote_etag='"old"', confirmed=True)
        sync.accept_matching(event_id, local_title="Same", remote_etag='"2"', confirmed=True)
        assert sync.preview(event_id)["state"] == "unchanged"


def test_recurring_and_missing_events_are_never_modified(setup):
    meeting, _, _, server, event_id = setup
    store = CalendarStore(meeting)
    recurring = store.add_event("Original", "2026-01-02", "09:00", "10:00",
                                recurrence_frequency="daily", occurrence_count=2)
    store.close()
    with session(setup) as sync:
        sync.refresh()
        with pytest.raises(GoogleUnsupportedEvent):
            sync.pair(recurring, "remote", confirmed=True)
        server.event["recurrence"] = ["RRULE:FREQ=DAILY"]
        server.event["etag"] = '"2"'
        sync.refresh()
        with pytest.raises(GoogleUnsupportedEvent):
            sync.pair(event_id, "remote", confirmed=True)
        server.event.pop("recurrence")
        server.event["etag"] = '"3"'
        sync.refresh()
        sync.pair(event_id, "remote", confirmed=True)
        server.event = {"id": "remote", "status": "cancelled"}
        sync.refresh()
        assert sync.preview(event_id)["state"] == "missing"
        with pytest.raises(GoogleSyncStateError):
            sync.pull(event_id, local_title="Original", remote_etag='"3"', confirmed=True)
    assert all(call[0] == "GET" for call in server.calls)


def test_stale_preview_and_unconfirmed_notifications_never_stage(setup):
    meeting, _, _, server, event_id = setup
    with session(setup) as sync:
        sync.refresh()
        sync.pair(event_id, "remote", confirmed=True)
        edit(meeting, event_id, "Mine")
        with pytest.raises(ValueError):
            sync.push(event_id, local_title="Mine", remote_etag='"1"', confirmed=True,
                      notifications_confirmed=False, send_updates="none")
        with pytest.raises(GoogleSyncStateError):
            sync.push(event_id, local_title="stale", remote_etag='"1"', confirmed=True,
                      notifications_confirmed=True, send_updates="none")
        assert sync.preview(event_id)["state"] == "push"
        assert len(server.calls) == 1
        server.event.update(summary="Remote", etag='"changed"')
        with pytest.raises(GoogleConflict):
            sync.push(event_id, local_title="Mine", remote_etag='"1"', confirmed=True,
                      notifications_confirmed=True, send_updates="none")
        assert sync.store.pending(sync.account, sync.calendar_id)[0]["state"] == "conflict"
        assert all(call[0] == "GET" for call in server.calls)


def test_existing_unrelated_database_and_calendar_are_never_used_as_state(setup, tmp_path):
    meeting, _, agenda, _, _ = setup
    unrelated = tmp_path / "unrelated.db"
    with sqlite3.connect(unrelated) as db:
        db.execute("CREATE TABLE important (value TEXT)")
        db.execute("INSERT INTO important VALUES ('keep')")
    original = unrelated.read_bytes()
    with (pytest.raises(GoogleSyncStateError, match="dedicated"),
          open_title_sync(agenda, meeting, unrelated, enabled=True, calendar_confirmed=True)):
        pass
    assert unrelated.read_bytes() == original
    local_path = meeting.with_name("meeting.calendar.sqlite3")
    with (pytest.raises(ValueError, match="separate"),
          open_title_sync(agenda, meeting, local_path, enabled=True, calendar_confirmed=True)):
        pass


def test_pair_rejects_stale_confirmed_preview_even_when_titles_still_match(setup):
    meeting, _, _, server, event_id = setup
    with session(setup) as sync:
        sync.refresh()
        edit(meeting, event_id, "New")
        server.event.update(summary="New", etag='"2"')
        sync.refresh()
        with pytest.raises(GoogleSyncStateError, match="changed"):
            sync.pair(event_id, "remote", confirmed=True, local_title="Original", remote_etag='"1"')
        with pytest.raises(GoogleSyncStateError, match="changed"):
            sync.pair(event_id, "remote", confirmed=True, local_title="New", remote_etag='"1"')
        sync.pair(event_id, "remote", confirmed=True, local_title="New", remote_etag='"2"')
        assert sync.preview(event_id)["state"] == "unchanged"


def test_explicit_creation_is_durable_and_preserves_link_and_google_defaults(setup):
    meeting, _, _, server, event_id = setup
    local = CalendarStore(meeting)
    link = "https://example.invalid/?pwd=private&room=2&amp=literal"
    local.edit_event(event_id, "Original", "2026-01-01", "09:00", "10:00", meeting_link=link)
    local.close()
    with session(setup) as sync:
        sync.refresh()
        preview = sync.preview_create(event_id, start_offset="-07:00", end_offset="-07:00")
        with pytest.raises(ValueError, match="unencrypted"):
            sync.stage_create(event_id, preview=preview, confirmed=True, plaintext_confirmed=False)
        remote_id = sync.stage_create(event_id, preview=preview, confirmed=True, plaintext_confirmed=True)
        assert sync.creation_status(event_id)["pending"]["state"] == "queued"
        assert all(call[0] == "GET" for call in server.calls)
    with session(setup) as sync:
        with pytest.raises(ValueError):
            sync.send_create(event_id, remote_id=remote_id, confirmed=True,
                             notifications_confirmed=False, send_updates="all")
        result = sync.send_create(event_id, remote_id=remote_id, confirmed=True,
                                  notifications_confirmed=True, send_updates="all")
        assert result["id"] == remote_id
        method, body, _ = server.calls[-1]
        assert method == "POST"
        assert body == {"id": remote_id, "summary": "Original",
                        "start": {"dateTime": "2026-01-01T09:00:00-07:00"},
                        "end": {"dateTime": "2026-01-01T10:00:00-07:00"},
                        "description": "https://example.invalid/?pwd=private&amp;room=2&amp;amp=literal"}
        assert html.unescape(body["description"]) == link
        assert server.queries[-1]["sendUpdates"] == "all"
        assert "reminders" not in body and "attendees" not in body
        assert sync.creation_status(event_id)["outcome"] == "sent"
        with pytest.raises(GoogleSyncStateError):
            sync.send_create(event_id, remote_id=remote_id, confirmed=True,
                             notifications_confirmed=True, send_updates="all")
        assert sync.inspect_creation(event_id)["id"] == remote_id
        sync.pair(event_id, remote_id, confirmed=True,
                  local_title="Original", remote_etag='"created"')
    local = CalendarStore(meeting)
    try:
        assert local.get_event(event_id)["meeting_link"] == link
        assert len(local.list_reminders(event_id)) == 1
    finally:
        local.close()


@pytest.mark.parametrize("start,end", [
    ("", "+00:00"), ("-00:00", "+00:00"), ("+14:01", "+00:00"),
    ("+01:60", "+00:00"), ("+00:00", "+15:00"),
    ("-07:00", "-05:00"),
])
def test_creation_rejects_invalid_offsets_and_inverted_instants(setup, start, end):
    _, _, _, server, event_id = setup
    with session(setup) as sync:
        sync.refresh()
        with pytest.raises(ValueError):
            sync.preview_create(event_id, start_offset=start, end_offset=end)
    assert all(call[0] == "GET" for call in server.calls)


def test_overnight_creation_supports_explicit_dst_offset_change(setup):
    meeting, _, _, _, _ = setup
    local = CalendarStore(meeting)
    event_id = local.add_event("Overnight", "2026-11-01", "23:00", "01:00",
                               overnight=True)
    local.close()
    with session(setup) as sync:
        sync.refresh()
        preview = sync.preview_create(event_id, start_offset="-06:00", end_offset="-07:00")
        assert preview["changes"]["start"]["dateTime"] == "2026-11-01T23:00:00-06:00"
        assert preview["changes"]["end"]["dateTime"] == "2026-11-02T01:00:00-07:00"


def test_creation_rechecks_local_data_and_rejects_recurrence(setup):
    meeting, _, _, _, event_id = setup
    local = CalendarStore(meeting)
    series = local.add_event("Recurring", "2026-01-01", "09:00", "10:00",
                             recurrence_frequency="daily", occurrence_count=2)
    local.close()
    with session(setup) as sync:
        sync.refresh()
        with pytest.raises(GoogleUnsupportedEvent):
            sync.preview_create(series, start_offset="+00:00", end_offset="+00:00")
        preview = sync.preview_create(event_id, start_offset="+00:00", end_offset="+00:00")
        edit(meeting, event_id, "Edited")
        with pytest.raises(GoogleSyncStateError, match="changed"):
            sync.stage_create(event_id, preview=preview, confirmed=True, plaintext_confirmed=True)
        assert sync.db.execute("SELECT COUNT(*) FROM google_title_creations").fetchone()[0] == 0


def test_creation_atomic_staging_and_changed_event_before_send(setup):
    meeting, _, _, server, event_id = setup
    with session(setup) as sync:
        sync.refresh()
        preview = sync.preview_create(event_id, start_offset="+00:00", end_offset="+00:00")
        sync.db.execute("CREATE TRIGGER reject_create BEFORE INSERT ON google_sync_pending "
                        "BEGIN SELECT RAISE(ABORT, 'failure'); END")
        sync.db.commit()
        with pytest.raises(sqlite3.IntegrityError):
            sync.stage_create(event_id, preview=preview, confirmed=True, plaintext_confirmed=True)
        assert sync.db.execute("SELECT COUNT(*) FROM google_title_creations").fetchone()[0] == 0
        sync.db.execute("DROP TRIGGER reject_create")
        sync.db.commit()
        remote_id = sync.stage_create(event_id, preview=preview, confirmed=True, plaintext_confirmed=True)
        edit(meeting, event_id, "Edited")
        with pytest.raises(GoogleSyncStateError, match="review"):
            sync.send_create(event_id, remote_id=remote_id, confirmed=True,
                             notifications_confirmed=True, send_updates="none")
        sync.review_creation(event_id, remote_etag=None, outcome="not_sent", reviewed=True)
        assert sync.creation_status(event_id)["outcome"] == "reviewed_not_sent"
        with pytest.raises(GoogleSyncStateError):
            sync.preview_create(event_id, start_offset="+00:00", end_offset="+00:00")
    assert all(call[0] == "GET" for call in server.calls)


def test_uncertain_creation_survives_restart_and_requires_manual_review(setup):
    _, _, _, server, event_id = setup
    with session(setup) as sync:
        sync.refresh()
        preview = sync.preview_create(event_id, start_offset="-07:00", end_offset="-07:00")
        remote_id = sync.stage_create(event_id, preview=preview, confirmed=True, plaintext_confirmed=True)
        server.fail = GoogleWriteUncertain("unknown")
        with pytest.raises(GoogleWriteUncertain):
            sync.send_create(event_id, remote_id=remote_id, confirmed=True,
                             notifications_confirmed=True, send_updates="none")
    count = len(server.calls)
    with session(setup) as sync:
        status = sync.creation_status(event_id)
        assert status["remote_id"] == remote_id and status["pending"]["state"] == "uncertain"
        with pytest.raises(GoogleSyncStateError):
            sync.send_create(event_id, remote_id=remote_id, confirmed=True,
                             notifications_confirmed=True, send_updates="none")
        with pytest.raises(GoogleSyncStateError):
            sync.review_creation(event_id, remote_etag=None, outcome="not_applied", reviewed=True)
        assert len(server.calls) == count
        server.fail = None
        sync.refresh()
        sync.review_creation(event_id, remote_etag=None, outcome="not_applied", reviewed=True)
        assert sync.creation_status(event_id)["outcome"] == "reviewed_not_applied"
        with pytest.raises(GoogleSyncStateError):
            sync.preview_create(event_id, start_offset="-07:00", end_offset="-07:00")
    assert sum(call[0] == "POST" for call in server.calls) == 1


def test_creation_after_successful_post_but_journal_update_failure_never_reposts(setup):
    _, _, _, server, event_id = setup
    with session(setup) as sync:
        sync.refresh()
        preview = sync.preview_create(event_id, start_offset="+00:00", end_offset="+00:00")
        remote_id = sync.stage_create(event_id, preview=preview, confirmed=True, plaintext_confirmed=True)
        sync.db.execute("CREATE TRIGGER reject_outcome BEFORE UPDATE ON google_title_creations "
                        "BEGIN SELECT RAISE(ABORT, 'failure'); END")
        sync.db.commit()
        with pytest.raises(sqlite3.IntegrityError):
            sync.send_create(event_id, remote_id=remote_id, confirmed=True,
                             notifications_confirmed=True, send_updates="none")
        assert sync.creation_status(event_id)["pending"] is None
        sync.db.execute("DROP TRIGGER reject_outcome")
        sync.db.commit()
    with session(setup) as sync:
        assert sync.creation_status(event_id)["outcome"] == "staged"
        with pytest.raises(GoogleSyncStateError):
            sync.send_create(event_id, remote_id=remote_id, confirmed=True,
                             notifications_confirmed=True, send_updates="none")
        sync.refresh()
        sync.review_creation(event_id, remote_etag='"created"', outcome="applied", reviewed=True)
        assert sync.creation_status(event_id)["outcome"] == "reviewed_applied"
    assert sum(call[0] == "POST" for call in server.calls) == 1


def test_creation_response_with_altered_link_requires_review(setup):
    _, _, _, server, event_id = setup
    server.post_transform = lambda event: event.update(description="not the selected link")
    with session(setup) as sync:
        sync.refresh()
        preview = sync.preview_create(event_id, start_offset="+00:00", end_offset="+00:00")
        remote_id = sync.stage_create(event_id, preview=preview, confirmed=True, plaintext_confirmed=True)
        sync.send_create(event_id, remote_id=remote_id, confirmed=True,
                         notifications_confirmed=True, send_updates="none")
        assert sync.creation_status(event_id)["outcome"] == "needs_review"
        with pytest.raises(GoogleSyncStateError):
            sync.pair(event_id, remote_id, confirmed=True)
        with pytest.raises(GoogleSyncStateError):
            sync.send_create(event_id, remote_id=remote_id, confirmed=True,
                             notifications_confirmed=True, send_updates="none")
        sync.refresh()
        sync.review_creation(event_id, remote_etag='"created"', outcome="applied", reviewed=True)
        assert sync.creation_status(event_id)["outcome"] == "reviewed_applied"
    assert sum(call[0] == "POST" for call in server.calls) == 1


def test_review_queued_title_write_discards_intent_without_sending(setup, monkeypatch):
    meeting, _, _, server, event_id = setup
    with session(setup) as sync:
        sync.refresh()
        sync.pair(event_id, "remote", confirmed=True)
        edit(meeting, event_id, "Changed")
        monkeypatch.setattr(sync.sync, "send", lambda *args, **kwargs: (_ for _ in ()).throw(
            RuntimeError("interrupted before send")))
        with pytest.raises(RuntimeError):
            sync.push(event_id, local_title="Changed", remote_etag='"1"', confirmed=True,
                      notifications_confirmed=True, send_updates="none")
    count = len(server.calls)
    with session(setup) as sync:
        assert sync.preview(event_id)["pending"]["state"] == "queued"
        with pytest.raises(GoogleSyncStateError):
            sync.review_pending(event_id, remote_etag='"stale"', reviewed=True)
        sync.review_pending(event_id, remote_etag='"1"', reviewed=True)
        assert sync.preview(event_id)["state"] == "push"
    assert len(server.calls) == count
    local = CalendarStore(meeting)
    try:
        assert local.get_event(event_id)["title"] == "Changed"
        assert local.get_event(event_id)["meeting_link"] == "https://example.invalid/?pwd=private"
    finally:
        local.close()


def test_review_pending_when_remote_becomes_unsupported(setup, monkeypatch):
    meeting, _, _, server, event_id = setup
    with session(setup) as sync:
        sync.refresh()
        sync.pair(event_id, "remote", confirmed=True)
        edit(meeting, event_id, "Changed")
        monkeypatch.setattr(sync.sync, "send", lambda *args, **kwargs: (_ for _ in ()).throw(
            RuntimeError("interrupted")))
        with pytest.raises(RuntimeError):
            sync.push(event_id, local_title="Changed", remote_etag='"1"', confirmed=True,
                      notifications_confirmed=True, send_updates="none")
        server.event.update(recurrence=["RRULE:FREQ=DAILY"], etag='"2"')
        sync.refresh()
        status = sync.pending_status(event_id)
        assert status["pending"]["state"] == "conflict"
        assert status["remote"]["recurrence"] == ["RRULE:FREQ=DAILY"]
        sync.review_pending(event_id, remote_etag='"2"', reviewed=True)
        assert sync.pending_status(event_id)["pending"] is None
        assert sync.pending_status(event_id)["local"]["title"] == "Changed"


def paired_times(sync, server, event_id, zone="UTC", offset="+00:00"):
    server.event["start"] = {"dateTime": f"2026-01-01T09:00:00{offset}", "timeZone": zone}
    server.event["end"] = {"dateTime": f"2026-01-01T10:00:00{offset}", "timeZone": zone}
    sync.refresh()
    sync.pair(event_id, "remote", confirmed=True)
    times = GoogleTimeSync(sync)
    preview = times.preview_pair(event_id, zone=zone, start_offset=offset, end_offset=offset)
    times.pair(event_id, preview=preview, confirmed=True, local_zone_confirmed=True)
    return times


def edit_times(meeting, event_id, day, start, end, overnight=False):
    local = CalendarStore(meeting)
    try:
        local.edit_event(event_id, "Original", day, start, end, overnight=overnight)
    finally:
        local.close()


def test_time_push_pull_preserves_links_metadata_and_reminders(setup):
    meeting, _, _, server, event_id = setup
    with session(setup) as sync:
        times = paired_times(sync, server, event_id)
        edit_times(meeting, event_id, "2026-01-02", "11:00", "12:00")
        preview = times.preview(event_id, start_offset="+00:00", end_offset="+00:00")
        assert preview["state"] == "push"
        with pytest.raises(ValueError):
            times.push(event_id, preview=preview, confirmed=True, local_zone_confirmed=False,
                       notifications_confirmed=True, send_updates="all")
        times.push(event_id, preview=preview, confirmed=True, local_zone_confirmed=True,
                   notifications_confirmed=True, send_updates="all")
        assert server.calls[-1] == ("PATCH", {
            "start": {"dateTime": "2026-01-02T11:00:00+00:00", "timeZone": "UTC"},
            "end": {"dateTime": "2026-01-02T12:00:00+00:00", "timeZone": "UTC"},
        }, {"If-Match": '"1"'})
        assert server.event["description"] == "retain"
        assert server.queries[-1]["sendUpdates"] == "all"
        assert times.preview(event_id, start_offset="+00:00", end_offset="+00:00")["state"] == "unchanged"
        local = CalendarStore(meeting)
        reminder = local.list_reminders(event_id)[0]
        local.set_reminder_state(reminder["id"], "dismissed")
        local.close()
        server.event.update(
            start={"dateTime": "2026-01-04T20:00:00Z", "timeZone": "UTC"},
            end={"dateTime": "2026-01-05T01:00:00Z", "timeZone": "UTC"}, etag='"3"')
        sync.refresh()
        preview = times.preview(event_id, start_offset="+00:00", end_offset="+00:00")
        assert preview["state"] == "pull"
        times.pull(event_id, preview=preview, confirmed=True, local_zone_confirmed=True)
        assert times.preview(event_id, start_offset="+00:00", end_offset="+00:00")["state"] == "unchanged"
    local = CalendarStore(meeting)
    try:
        event = local.get_event(event_id)
        assert (event["date"], event["start"], event["end"], event["overnight"]) == (
            "2026-01-04", "20:00", "01:00", True)
        assert event["title"] == "Original"
        assert event["meeting_link"] == "https://example.invalid/?pwd=private"
        reminders = local.list_reminders(event_id)
        assert len(reminders) == 1 and reminders[0]["state"] == "pending"
    finally:
        local.close()


def test_time_pair_and_actions_reject_stale_previews_and_conflicts(setup):
    meeting, _, _, server, event_id = setup
    server.event.update(start={"dateTime": "2026-01-01T09:00:00Z"},
                        end={"dateTime": "2026-01-01T10:00:00Z"})
    with session(setup) as sync:
        sync.refresh()
        sync.pair(event_id, "remote", confirmed=True)
        times = GoogleTimeSync(sync)
        initial = times.preview_pair(event_id, zone="UTC", start_offset="+00:00", end_offset="+00:00")
        with pytest.raises(ValueError):
            times.pair(event_id, preview=initial, confirmed=True, local_zone_confirmed=False)
        server.event["etag"] = '"different"'
        sync.refresh()
        with pytest.raises(GoogleSyncStateError):
            times.pair(event_id, preview=initial, confirmed=True, local_zone_confirmed=True)
        current = times.preview_pair(event_id, zone="UTC", start_offset="+00:00", end_offset="+00:00")
        times.pair(event_id, preview=current, confirmed=True, local_zone_confirmed=True)
        edit_times(meeting, event_id, "2026-01-02", "11:00", "12:00")
        current = times.preview(event_id, start_offset="+00:00", end_offset="+00:00")
        edit_times(meeting, event_id, "2026-01-03", "11:00", "12:00")
        with pytest.raises(GoogleSyncStateError):
            times.push(event_id, preview=current, confirmed=True, local_zone_confirmed=True,
                       notifications_confirmed=True, send_updates="none")
        server.event["etag"] = '"remote"'
        sync.refresh()
        conflict = times.preview(event_id, start_offset="+00:00", end_offset="+00:00")
        assert conflict["state"] == "conflict"
        with pytest.raises(GoogleSyncStateError):
            times.pull(event_id, preview=conflict, confirmed=True, local_zone_confirmed=True)
        assert all(call[0] == "GET" for call in server.calls)


def test_dst_gap_fold_and_explicit_offset_checks(setup):
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    try:
        ZoneInfo("America/Denver")
    except ZoneInfoNotFoundError:
        pytest.skip("IANA zone data is not installed")
    meeting, _, _, server, event_id = setup
    with session(setup) as sync:
        times = paired_times(sync, server, event_id, zone="America/Denver", offset="-07:00")
        edit_times(meeting, event_id, "2026-03-08", "02:15", "03:30")
        for offset in ("-07:00", "-06:00"):
            with pytest.raises(GoogleUnsupportedEvent):
                times.preview(event_id, start_offset=offset, end_offset="-06:00")
        edit_times(meeting, event_id, "2026-11-01", "01:30", "02:30")
        for offset in ("-06:00", "-07:00"):
            with pytest.raises(GoogleUnsupportedEvent):
                times.preview(event_id, start_offset=offset, end_offset="-07:00")
        edit_times(meeting, event_id, "2026-11-01", "03:30", "04:30")
        with pytest.raises(GoogleUnsupportedEvent):
            times.preview(event_id, start_offset="-05:00", end_offset="-07:00")
        preview = times.preview(event_id, start_offset="-07:00", end_offset="-07:00")
        times.push(event_id, preview=preview, confirmed=True, local_zone_confirmed=True,
                   notifications_confirmed=True, send_updates="none")
        assert server.calls[-1][1]["start"]["dateTime"] == "2026-11-01T03:30:00-07:00"
        assert server.calls[-1][1]["start"]["timeZone"] == "America/Denver"
        server.event.update(
            start={"dateTime": "2026-11-01T01:30:00-07:00", "timeZone": "America/Denver"},
            end={"dateTime": "2026-11-01T02:30:00-07:00", "timeZone": "America/Denver"},
            etag='"3"',
        )
        sync.refresh()
        with pytest.raises(GoogleUnsupportedEvent):
            times.preview(event_id, start_offset="-07:00", end_offset="-07:00")


@pytest.mark.parametrize("start,end", [
    ({"date": "2026-01-01"}, {"date": "2026-01-02"}),
    ({"dateTime": "2026-01-01T09:00:30Z"}, {"dateTime": "2026-01-01T10:00:00Z"}),
    ({"dateTime": "2026-01-01T09:00:00"}, {"dateTime": "2026-01-01T10:00:00Z"}),
    ({"dateTime": "2026-01-01T09:00:00Z", "timeZone": "America/Denver"},
     {"dateTime": "2026-01-01T10:00:00Z"}),
    ({"dateTime": "2026-01-01T09:00:00Z"}, {"dateTime": "2026-01-03T10:00:00Z"}),
])
def test_time_pair_rejects_unrepresentable_google_events(setup, start, end):
    _, _, _, server, event_id = setup
    server.event.update(start=start, end=end)
    with session(setup) as sync:
        sync.refresh()
        sync.pair(event_id, "remote", confirmed=True)
        times = GoogleTimeSync(sync)
        with pytest.raises(GoogleUnsupportedEvent):
            times.preview_pair(event_id, zone="UTC", start_offset="+00:00", end_offset="+00:00")
    assert all(call[0] == "GET" for call in server.calls)


def test_time_uncertain_write_and_review_never_retries(setup):
    meeting, _, _, server, event_id = setup
    with session(setup) as sync:
        times = paired_times(sync, server, event_id)
        edit_times(meeting, event_id, "2026-01-02", "11:00", "12:00")
        preview = times.preview(event_id, start_offset="+00:00", end_offset="+00:00")
        server.fail = GoogleWriteUncertain("unknown")
        with pytest.raises(GoogleWriteUncertain):
            times.push(event_id, preview=preview, confirmed=True, local_zone_confirmed=True,
                       notifications_confirmed=True, send_updates="none")
    count = len(server.calls)
    with session(setup) as sync:
        times = GoogleTimeSync(sync)
        assert times.preview(event_id, start_offset="+00:00", end_offset="+00:00")["state"] == "pending"
        with pytest.raises(GoogleSyncStateError):
            times.push(event_id, preview=preview, confirmed=True, local_zone_confirmed=True,
                       notifications_confirmed=True, send_updates="none")
        assert len(server.calls) == count
        server.fail = None
        sync.refresh()
        sync.review_pending(event_id, remote_etag='"1"', reviewed=True)
        assert times.preview(event_id, start_offset="+00:00", end_offset="+00:00")["state"] == "push"
    assert sum(call[0] == "PATCH" for call in server.calls) == 1


def test_time_pull_detects_live_change_and_rolls_back_atomically(setup):
    meeting, _, _, server, event_id = setup
    local = CalendarStore(meeting)
    reminder = local.list_reminders(event_id)[0]
    local.set_reminder_state(reminder["id"], "dismissed")
    snoozed = local.add_reminder(event_id, 30)
    local.set_reminder_state(snoozed, "pending", snooze_until=1234567890)
    original_reminders = local.list_reminders(event_id)
    local.close()
    with session(setup) as sync:
        times = paired_times(sync, server, event_id)
        server.event.update(
            start={"dateTime": "2026-01-03T11:00:00Z", "timeZone": "UTC"},
            end={"dateTime": "2026-01-03T12:00:00Z", "timeZone": "UTC"}, etag='"3"')
        sync.refresh()
        preview = times.preview(event_id, start_offset="+00:00", end_offset="+00:00")
        server.event["etag"] = '"4"'
        with pytest.raises(GoogleConflict):
            times.pull(event_id, preview=preview, confirmed=True, local_zone_confirmed=True)
        server.event["etag"] = '"3"'
        sync.db.execute("CREATE TRIGGER reject_time BEFORE UPDATE ON google_time_pairs "
                        "BEGIN SELECT RAISE(ABORT, 'failure'); END")
        sync.db.commit()
        with pytest.raises(sqlite3.IntegrityError):
            times.pull(event_id, preview=preview, confirmed=True, local_zone_confirmed=True)
        after = times.preview(event_id, start_offset="+00:00", end_offset="+00:00")
        assert after["local"]["date"] == "2026-01-01"
        assert after["base_etag"] == '"1"'
    local = CalendarStore(meeting)
    try:
        assert local.get_event(event_id)["date"] == "2026-01-01"
        assert local.list_reminders(event_id) == original_reminders
    finally:
        local.close()


@pytest.mark.parametrize(("start", "end", "reset"), [
    ("2026-01-02T09:00:00Z", "2026-01-02T10:00:00Z", True),
    ("2026-01-01T09:30:00Z", "2026-01-01T10:00:00Z", True),
    ("2026-01-01T09:00:00Z", "2026-01-01T11:00:00Z", False),
])
def test_time_pull_resets_reminders_only_when_start_or_date_changes(setup, start, end, reset):
    meeting, _, _, server, event_id = setup
    local = CalendarStore(meeting)
    first = local.list_reminders(event_id)[0]["id"]
    local.set_reminder_state(first, "dismissed")
    second = local.add_reminder(event_id, 30)
    local.set_reminder_state(second, "pending", snooze_until=1234567890)
    other_event = local.add_event("Other", "2026-01-01", "09:00", "10:00", 10)
    other = local.list_reminders(other_event)[0]["id"]
    local.set_reminder_state(other, "dismissed")
    local.close()
    with session(setup) as sync:
        times = paired_times(sync, server, event_id)
        server.event.update(start={"dateTime": start, "timeZone": "UTC"},
                            end={"dateTime": end, "timeZone": "UTC"}, etag='"3"')
        sync.refresh()
        preview = times.preview(event_id, start_offset="+00:00", end_offset="+00:00")
        times.pull(event_id, preview=preview, confirmed=True, local_zone_confirmed=True)
    local = CalendarStore(meeting)
    try:
        reminders = {item["id"]: item for item in local.list_reminders(event_id)}
        assert set(reminders) == {first, second}
        assert reminders[first]["lead_minutes"] == 15
        assert reminders[second]["lead_minutes"] == 30
        assert reminders[first]["state"] == ("pending" if reset else "dismissed")
        assert reminders[second]["snooze_until"] == (None if reset else 1234567890)
        assert local.list_reminders(other_event)[0]["state"] == "dismissed"
    finally:
        local.close()


def test_time_conflict_matching_versions_requires_explicit_review(setup):
    meeting, _, _, server, event_id = setup
    with session(setup) as sync:
        times = paired_times(sync, server, event_id)
        edit_times(meeting, event_id, "2026-01-03", "11:00", "12:00")
        server.event.update(start={"dateTime": "2026-01-03T11:00:00Z", "timeZone": "UTC"},
                            end={"dateTime": "2026-01-03T12:00:00Z", "timeZone": "UTC"}, etag='"3"')
        sync.refresh()
        preview = times.preview(event_id, start_offset="+00:00", end_offset="+00:00")
        assert preview["state"] == "conflict"
        with pytest.raises(ValueError):
            times.accept_matching(event_id, preview=preview, confirmed=True, local_zone_confirmed=False)
        times.accept_matching(event_id, preview=preview, confirmed=True, local_zone_confirmed=True)
        assert times.preview(event_id, start_offset="+00:00", end_offset="+00:00")["state"] == "unchanged"
