import sqlite3

import pytest

from perspective_meetings.google_calendar import SyncBatch, SyncCursor
from perspective_meetings.google_sync_store import GoogleSyncStateError, GoogleSyncStore

ACCOUNT = "synthetic-account"
CALENDAR = "synthetic-calendar"


def event(etag='"v1"', **fields):
    return {"id": "event1", "etag": etag, "summary": "Private",
            "start": {"date": "2026-03-01", "timeZone": "America/Denver"},
            "end": {"date": "2026-03-02"}, **fields}


def apply(store, items, token, account=ACCOUNT, calendar=CALENDAR):
    plan = store.plan(account, calendar)
    batch = SyncBatch(calendar, tuple(items), SyncCursor(calendar, token),
                      plan.cursor is None, plan.cursor)
    store.apply(plan, batch)


def test_full_and_delta_preserve_raw_events_and_calendar_separation(tmp_path):
    store = GoogleSyncStore(tmp_path / "sync.sqlite3")
    series = event(recurrence=["RRULE:FREQ=DAILY"], extendedProperties={"private": {"x": "y"}})
    exception = {"id": "exception", "etag": '"e"', "recurringEventId": "event1",
                 "originalStartTime": {"dateTime": "2026-03-02T09:00:00-07:00"}}
    tombstone = {"id": "deleted", "status": "cancelled"}
    apply(store, [series, exception, tombstone], "token1")
    apply(store, [event('"v2"', recurrence=["RRULE:FREQ=WEEKLY"])], "token2")
    values = {item["id"]: item for item in store.events(ACCOUNT, CALENDAR)}
    assert values["event1"]["recurrence"] == ["RRULE:FREQ=WEEKLY"]
    assert values["exception"] == exception
    assert values["deleted"] == tombstone
    assert store.plan(ACCOUNT, CALENDAR).cursor.token == "token2"
    assert store.plan("other-account", CALENDAR).cursor is None
    assert store.events("other-account", CALENDAR) == ()
    store.close()


def test_full_batch_and_cursor_rollback_together_on_database_error(tmp_path):
    store = GoogleSyncStore(tmp_path / "sync.sqlite3")
    apply(store, [event()], "old")
    plan = store.plan(ACCOUNT, CALENDAR)
    store._db.execute("""CREATE TRIGGER reject_event BEFORE INSERT ON google_sync_events
                          WHEN NEW.event_id='bad' BEGIN SELECT RAISE(ABORT, 'rejected'); END""")
    store._db.commit()
    batch = SyncBatch(CALENDAR, (event('"v2"'), {"id": "bad", "etag": '"v"'}),
                      SyncCursor(CALENDAR, "new"), False, plan.cursor)
    with pytest.raises(sqlite3.IntegrityError):
        store.apply(plan, batch)
    assert store.events(ACCOUNT, CALENDAR) == (event(),)
    assert store.plan(ACCOUNT, CALENDAR).cursor.token == "old"
    store.close()


def test_expired_cursor_full_resync_preserves_pending_and_conflicts(tmp_path):
    store = GoogleSyncStore(tmp_path / "sync.sqlite3")
    apply(store, [event()], "old")
    store.queue(ACCOUNT, CALENDAR, "update", event_id="event1", changes={"summary": "My edit"})
    plan = store.plan(ACCOUNT, CALENDAR)
    store.mark_sync_expired(plan)
    assert store.events(ACCOUNT, CALENDAR) == (event(),)
    assert store.plan(ACCOUNT, CALENDAR).cursor is None
    assert store.pending(ACCOUNT, CALENDAR)[0]["changes"] == {"summary": "My edit"}
    apply(store, [event('"v2"', summary="Their edit")], "new")
    pending = store.pending(ACCOUNT, CALENDAR)[0]
    assert pending["state"] == "conflict"
    assert pending["base_body"] == event()
    with pytest.raises(GoogleSyncStateError):
        store.resolve(ACCOUNT, CALENDAR, "event1", decision="rebase_local",
                      reviewed=True, remote_etag='"v1"')
    store.resolve(ACCOUNT, CALENDAR, "event1", decision="rebase_local",
                  reviewed=True, remote_etag='"v2"')
    pending = store.pending(ACCOUNT, CALENDAR)[0]
    assert pending["state"] == "queued" and pending["base_etag"] == '"v2"'
    assert pending["changes"] == {"summary": "My edit"}
    store.close()


def test_full_resync_missing_remote_preserves_unsent_edit(tmp_path):
    store = GoogleSyncStore(tmp_path / "sync.sqlite3")
    apply(store, [event()], "old")
    store.queue(ACCOUNT, CALENDAR, "update", event_id="event1", changes={"summary": "My edit"})
    store.mark_sync_expired(store.plan(ACCOUNT, CALENDAR))
    apply(store, [], "new")
    assert store.events(ACCOUNT, CALENDAR) == ()
    assert store.pending(ACCOUNT, CALENDAR)[0]["state"] == "conflict"
    with pytest.raises(GoogleSyncStateError):
        store.resolve(ACCOUNT, CALENDAR, "event1", decision="rebase_local", reviewed=True)
    store.close()


def test_pending_and_uncertain_survive_restart_and_require_review(tmp_path):
    path = tmp_path / "sync.sqlite3"
    store = GoogleSyncStore(path)
    apply(store, [event()], "old")
    store.queue(ACCOUNT, CALENDAR, "delete", event_id="event1")
    store.begin_write(ACCOUNT, CALENDAR, "event1")
    store.close()
    store = GoogleSyncStore(path)
    assert store.pending(ACCOUNT, CALENDAR)[0]["state"] == "uncertain"
    with pytest.raises(GoogleSyncStateError):
        store.begin_write(ACCOUNT, CALENDAR, "event1")
    with pytest.raises(GoogleSyncStateError):
        store.resolve(ACCOUNT, CALENDAR, "event1", decision="rebase_local",
                      reviewed=True, remote_etag='"v1"')
    with pytest.raises(ValueError):
        store.resolve(ACCOUNT, CALENDAR, "event1", decision="keep_remote", reviewed=False)
    with pytest.raises(GoogleSyncStateError):
        store.resolve(ACCOUNT, CALENDAR, "event1", decision="keep_remote", reviewed=True)
    apply(store, [], "new")
    store.resolve(ACCOUNT, CALENDAR, "event1", decision="keep_remote", reviewed=True)
    assert store.pending(ACCOUNT, CALENDAR) == ()
    store.close()


def test_stale_batch_is_rejected_if_pending_changes_during_fetch(tmp_path):
    store = GoogleSyncStore(tmp_path / "sync.sqlite3")
    apply(store, [event()], "old")
    plan = store.plan(ACCOUNT, CALENDAR)
    store.queue(ACCOUNT, CALENDAR, "update", event_id="event1", changes={"summary": "Edit"})
    batch = SyncBatch(CALENDAR, (event('"v2"'),), SyncCursor(CALENDAR, "new"), False, plan.cursor)
    with pytest.raises(GoogleSyncStateError, match="changed"):
        store.apply(plan, batch)
    assert store.plan(ACCOUNT, CALENDAR).cursor.token == "old"
    assert store.pending(ACCOUNT, CALENDAR)[0]["state"] == "queued"
    store.close()


def test_create_id_is_durable_before_send_and_complete_is_atomic(tmp_path):
    store = GoogleSyncStore(tmp_path / "sync.sqlite3")
    apply(store, [], "old")
    event_id = store.queue(ACCOUNT, CALENDAR, "create", changes={
        "summary": "New", "start": {"date": "2026-01-01"}, "end": {"date": "2026-01-02"}})
    store.begin_write(ACCOUNT, CALENDAR, event_id)
    with pytest.raises(GoogleSyncStateError):
        store.complete_write(ACCOUNT, CALENDAR, event_id, {"id": "wrong", "etag": '"v"'})
    assert store.pending(ACCOUNT, CALENDAR)[0]["state"] == "uncertain"
    store.complete_write(ACCOUNT, CALENDAR, event_id, {"id": event_id, "etag": '"v"'})
    assert store.pending(ACCOUNT, CALENDAR) == ()
    assert store.events(ACCOUNT, CALENDAR)[0]["id"] == event_id
    store.close()


def test_provider_conflict_forces_refresh_before_resolution(tmp_path):
    store = GoogleSyncStore(tmp_path / "sync.sqlite3")
    apply(store, [event()], "old")
    store.queue(ACCOUNT, CALENDAR, "update", event_id="event1", changes={"summary": "Edit"})
    store.begin_write(ACCOUNT, CALENDAR, "event1")
    store.mark_conflict(ACCOUNT, CALENDAR, "event1")
    with pytest.raises(GoogleSyncStateError):
        store.resolve(ACCOUNT, CALENDAR, "event1", decision="rebase_local",
                      reviewed=True, remote_etag='"v1"')
    apply(store, [event('"v2"')], "new")
    store.resolve(ACCOUNT, CALENDAR, "event1", decision="rebase_local",
                  reviewed=True, remote_etag='"v2"')
    assert store.pending(ACCOUNT, CALENDAR)[0]["base_etag"] == '"v2"'
    store.close()
