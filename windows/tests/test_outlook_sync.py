import json
import shutil
import sqlite3
import uuid
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pytest

from perspective_meetings.calendar_store import CalendarStore, calendar_database_path
from perspective_meetings.outlook import EventSnapshot, OutlookClient
from perspective_meetings.outlook_sync import OutlookSync, RemoteDetails, SyncError


@pytest.fixture
def workspace():
    path = Path(__file__).parent / (".sync-test-" + uuid.uuid4().hex)
    path.mkdir()
    store = CalendarStore(path / "meetings.sqlite3")
    try:
        yield path, store
    finally:
        store.close()
        shutil.rmtree(path)


class Client:
    app = object()
    client_id = "client"
    write_authorized = True

    def __init__(self):
        self.account = {"home_account_id": "account"}
        self.event = EventSnapshot(
            "remote-secret-id", '"v1"', "account", "Private subject",
            "2026-03-09T09:00:00", "2026-03-09T10:00:00", "UTC", "UTC", 0, False,
        )
        self.writes = []
        self.fail_after_write = False
        self.fail_before_write = False

    def get_event_for_edit(self, remote_id):
        assert remote_id == self.event.event_id
        return self.event

    def update_event(self, snapshot, **kwargs):
        assert snapshot == self.event
        self.writes.append(kwargs)
        if self.fail_before_write:
            raise TimeoutError("private secret")
        changes = {"subject": kwargs.get("subject", self.event.subject),
                   "etag": f'"v{len(self.writes) + 1}"'}
        for name in ("start", "end"):
            if name in kwargs:
                changes[name] = kwargs[name].astimezone(timezone.utc).replace(tzinfo=None).isoformat()
        self.event = replace(self.event, **changes)
        if self.fail_after_write:
            raise TimeoutError("private secret")


class DetailsReader:
    def __init__(self, client):
        self.client = client
        self.fields = dict.fromkeys(OutlookSync._DETAIL_FIELDS)
        self.fields.update({
            "type": "singleInstance", "recurrence": None, "isAllDay": False,
            "isOrganizer": True, "isCancelled": False, "isOnlineMeeting": False,
            "attendees": [], "attachments": [], "extensions": [],
            "originalStartTimeZone": "UTC", "originalEndTimeZone": "UTC",
            "body": {"contentType": "text", "content": "private body"},
            "bodyPreview": "private body", "location": {"displayName": "private location"},
            "locations": [], "categories": [], "sensitivity": "normal", "showAs": "busy",
            "isReminderOn": True, "reminderMinutesBeforeStart": 15, "responseRequested": True,
            "allowNewTimeProposals": True, "hideAttendees": False, "onlineMeetingProvider": "unknown",
            "organizer": {"emailAddress": {"address": "private@example.invalid"}},
        })
        self.mutate_remote = False

    def read(self, account, event_id):
        result = RemoteDetails(account, event_id, self.client.event.etag, self.fields)
        if self.mutate_remote:
            self.mutate_remote = False
            self.client.event = replace(self.client.event, etag='"v3"', subject="Racing change")
        return result


def setup_sync(workspace):
    path, store = workspace
    event_id = store.add_event(
        "Private subject", "2026-03-09", "09:00", "10:00",
        meeting_link="https://example.invalid/?password=secret",
    )
    client = Client()
    sync = OutlookSync(store, client, path / "sync.sqlite3")
    return store, client, sync, event_id


def bind(sync, event_id):
    preview = sync.preview_bind(event_id, "remote-secret-id", zone="UTC")
    sync.bind(preview, confirmed=True)


def enable_pull(sync, client, event_id, *, zone="UTC"):
    reader = DetailsReader(client)
    sync.details_reader = reader
    preview = sync.preview_pull_setup(event_id, "remote-secret-id", zone=zone)
    sync.enable_pull(preview, confirmed=True)
    return reader


def edit(store, event_id, title):
    store.edit_event(event_id, title, "2026-03-09", "09:00", "10:00")


def test_confirmed_subject_update_is_conditional_and_journaled(workspace):
    store, client, sync, event_id = setup_sync(workspace)
    try:
        binding = sync.preview_bind(event_id, "remote-secret-id", zone="UTC")
        with pytest.raises(SyncError):
            sync.bind(binding)
        sync.bind(binding, confirmed=True)
        edit(store, event_id, "Changed private subject")
        preview = sync.preview_update(event_id, "remote-secret-id", zone="UTC")
        assert (preview.old_subject, preview.new_subject) == ("Private subject", "Changed private subject")
        with pytest.raises(SyncError):
            sync.apply(preview, zone="UTC")
        assert not client.writes
        sync.apply(preview, zone="UTC", confirmed=True)
        assert client.writes == [{"subject": "Changed private subject", "confirmed_preview": True,
                                  "confirmed_invitations": True}]
        with pytest.raises(SyncError):
            sync.apply(preview, zone="UTC", confirmed=True)
        assert len(client.writes) == 1
        assert sync._db.execute("SELECT state FROM operation").fetchone() == ("done",)
    finally:
        sync.close()
    journal = (workspace[0] / "sync.sqlite3").read_bytes()
    for secret in (b"Private subject", b"Changed private subject", b"password=secret",
                   event_id.encode(), b"remote-secret-id"):
        assert secret not in journal


def test_uncertain_write_stays_blocked_after_restart(workspace):
    store, client, sync, event_id = setup_sync(workspace)
    bind(sync, event_id)
    edit(store, event_id, "Updated")
    preview = sync.preview_update(event_id, "remote-secret-id", zone="UTC")
    client.fail_after_write = True
    with pytest.raises(SyncError, match="may have succeeded") as exc:
        sync.apply(preview, zone="UTC", confirmed=True)
    assert "private secret" not in str(exc.value)
    sync.close()
    # Even if the service appears unchanged later, an uncertain request is not retried.
    client.event = replace(client.event, subject="Private subject", etag='"v1"')
    sync = OutlookSync(store, client, workspace[0] / "sync.sqlite3")
    try:
        assert sync.status(event_id, "remote-secret-id", zone="UTC") == "inflight"
        with pytest.raises(SyncError):
            sync.apply(preview, zone="UTC", confirmed=True)
        with pytest.raises(SyncError, match="uncertain operation"):
            sync.preview_update(event_id, "remote-secret-id", zone="UTC")
        with pytest.raises(SyncError, match="not cancellable"):
            sync.cancel(preview)
        with pytest.raises(SyncError, match="no safely discardable"):
            sync.discard_ready(event_id, "remote-secret-id", zone="UTC", confirmed=True)
        assert len(client.writes) == 1
    finally:
        sync.close()


@pytest.mark.parametrize("change", ["account", "client", "remote", "local", "zone"])
def test_stale_preview_and_wrong_binding_never_write(workspace, change):
    store, client, sync, event_id = setup_sync(workspace)
    try:
        bind(sync, event_id)
        edit(store, event_id, "Updated")
        preview = sync.preview_update(event_id, "remote-secret-id", zone="UTC")
        zone = "UTC"
        if change == "account":
            client.account["home_account_id"] = "other"
        elif change == "client":
            client.client_id = "other"
        elif change == "remote":
            client.event = replace(client.event, etag='"v-other"')
        elif change == "local":
            edit(store, event_id, "Newer")
        else:
            zone = "Etc/UTC"
        with pytest.raises(SyncError):
            sync.apply(preview, zone=zone, confirmed=True)
        assert not client.writes
    finally:
        sync.close()


@pytest.mark.parametrize("changes", [
    {"attendee_count": 1}, {"is_online_meeting": True}, {"etag": "*"},
    {"original_start_timezone": "Pacific Standard Time"}, {"account_id": "other"},
])
def test_unsupported_outlook_events_rejected(workspace, changes):
    _, client, sync, event_id = setup_sync(workspace)
    try:
        client.event = replace(client.event, **changes)
        with pytest.raises(SyncError):
            sync.preview_bind(event_id, "remote-secret-id", zone="UTC")
        assert not client.writes
    finally:
        sync.close()


def test_recurrence_and_non_subject_changes_are_rejected(workspace):
    store, client, sync, event_id = setup_sync(workspace)
    try:
        recurring = store.add_event("Private subject", "2026-03-09", "09:00", "10:00",
                                    recurrence_frequency="daily", occurrence_count=2)
        with pytest.raises(SyncError):
            sync.preview_bind(recurring, "remote-secret-id", zone="UTC")
        bind(sync, event_id)
        store.edit_event(event_id, "Updated", "2026-03-09", "09:00", "10:00",
                         meeting_link="https://example.invalid/another")
        with pytest.raises(SyncError, match="outside"):
            sync.preview_update(event_id, "remote-secret-id", zone="UTC")
        assert not client.writes
    finally:
        sync.close()


def test_dst_ambiguity_fails_closed(workspace):
    store, client, sync, event_id = setup_sync(workspace)
    try:
        store.edit_event(event_id, "Private subject", "2026-11-01", "01:30", "02:30")
        client.event = replace(client.event, start="2026-11-01T05:30:00",
                               end="2026-11-01T07:30:00")
        with pytest.raises(SyncError):
            sync.preview_bind(event_id, "remote-secret-id", zone="America/New_York")
    finally:
        sync.close()


def test_cancel_preview_allows_fresh_review_and_never_touches_calendar(workspace):
    store, client, sync, event_id = setup_sync(workspace)
    try:
        bind(sync, event_id)
        edit(store, event_id, "Updated")
        first = sync.preview_update(event_id, "remote-secret-id", zone="UTC")
        sync.cancel(first)
        second = sync.preview_update(event_id, "remote-secret-id", zone="UTC")
        with pytest.raises(SyncError):
            sync.apply(first, zone="UTC", confirmed=True)
        sync.apply(second, zone="UTC", confirmed=True)
        assert len(client.writes) == 1
    finally:
        sync.close()


def test_ready_preview_can_be_discarded_after_restart(workspace):
    store, client, sync, event_id = setup_sync(workspace)
    bind(sync, event_id)
    edit(store, event_id, "Updated")
    sync.preview_update(event_id, "remote-secret-id", zone="UTC")
    sync.close()
    sync = OutlookSync(store, client, workspace[0] / "sync.sqlite3")
    try:
        assert sync.status(event_id, "remote-secret-id", zone="UTC") == "ready"
        with pytest.raises(SyncError):
            sync.discard_ready(event_id, "remote-secret-id", zone="UTC")
        sync.discard_ready(event_id, "remote-secret-id", zone="UTC", confirmed=True)
        assert sync.status(event_id, "remote-secret-id", zone="UTC") == "idle"
        assert not client.writes
    finally:
        sync.close()


def test_local_event_is_locked_while_outlook_write_is_in_flight(workspace):
    store, client, sync, event_id = setup_sync(workspace)
    try:
        bind(sync, event_id)
        edit(store, event_id, "Updated")
        preview = sync.preview_update(event_id, "remote-secret-id", zone="UTC")
        original = client.update_event

        def update(snapshot, **kwargs):
            connection = sqlite3.connect(store.path, timeout=0)
            try:
                with pytest.raises(sqlite3.OperationalError, match="locked"):
                    connection.execute("UPDATE events SET title='concurrent' WHERE id=?", (event_id,))
            finally:
                connection.close()
            return original(snapshot, **kwargs)

        client.update_event = update
        sync.apply(preview, zone="UTC", confirmed=True)
        assert store.get_event(event_id)["title"] == "Updated"
    finally:
        sync.close()


def test_binding_does_not_follow_copied_calendar_to_another_path(workspace):
    store, client, sync, event_id = setup_sync(workspace)
    bind(sync, event_id)
    sync.close()
    other_path = workspace[0] / "other.sqlite3"
    shutil.copyfile(store.path, calendar_database_path(other_path))
    other = CalendarStore(other_path)
    sync = OutlookSync(other, client, workspace[0] / "sync.sqlite3")
    try:
        edit(other, event_id, "Updated")
        with pytest.raises(SyncError, match="No matching"):
            sync.preview_update(event_id, "remote-secret-id", zone="UTC")
        assert not client.writes
    finally:
        sync.close()
        other.close()


def test_time_only_and_combined_changes_update_once_and_preserve_local_fields(workspace):
    store, client, sync, event_id = setup_sync(workspace)
    try:
        bind(sync, event_id)
        store.edit_event(event_id, "Private subject", "2026-03-10", "23:00", "01:00",
                         overnight=True)
        preview = sync.preview_update(event_id, "remote-secret-id", zone="UTC")
        assert preview.zone == "UTC"
        assert (preview.old_start, preview.old_end) == (
            datetime(2026, 3, 9, 9, tzinfo=timezone.utc),
            datetime(2026, 3, 9, 10, tzinfo=timezone.utc),
        )
        assert (preview.new_start, preview.new_end) == (
            datetime(2026, 3, 10, 23, tzinfo=timezone.utc),
            datetime(2026, 3, 11, 1, tzinfo=timezone.utc),
        )
        with pytest.raises(SyncError):
            sync.apply(replace(preview, new_start=preview.old_start), zone="UTC", confirmed=True)
        assert not client.writes
        sync.apply(preview, zone="UTC", confirmed=True)
        assert set(client.writes[0]) == {
            "start", "end", "confirmed_preview", "confirmed_invitations",
        }
        assert store.get_event(event_id)["meeting_link"].endswith("password=secret")
        store.edit_event(event_id, "New title", "2026-03-12", "10:00", "11:00")
        preview = sync.preview_update(event_id, "remote-secret-id", zone="UTC")
        sync.apply(preview, zone="UTC", confirmed=True)
        assert set(client.writes[1]) == {
            "subject", "start", "end", "confirmed_preview", "confirmed_invitations",
        }
    finally:
        sync.close()


def test_time_preview_becomes_stale_if_local_time_changes(workspace):
    store, client, sync, event_id = setup_sync(workspace)
    try:
        bind(sync, event_id)
        store.edit_event(event_id, "Private subject", "2026-03-10", "11:00", "12:00")
        preview = sync.preview_update(event_id, "remote-secret-id", zone="UTC")
        store.edit_event(event_id, "Private subject", "2026-03-10", "12:00", "13:00")
        with pytest.raises(SyncError, match="stale"):
            sync.apply(preview, zone="UTC", confirmed=True)
        assert not client.writes
    finally:
        sync.close()


@pytest.mark.parametrize(("day", "start", "end"), [
    ("2026-03-08", "02:30", "03:30"),
    ("2026-11-01", "01:30", "02:30"),
])
def test_time_update_rejects_nonexistent_and_ambiguous_wall_times(workspace, day, start, end):
    try:
        ZoneInfo("America/New_York")
    except ZoneInfoNotFoundError:
        pytest.skip("IANA zone data unavailable")
    store, client, sync, event_id = setup_sync(workspace)
    try:
        client.event = replace(client.event, start="2026-03-09T13:00:00",
                               end="2026-03-09T14:00:00")
        preview = sync.preview_bind(event_id, "remote-secret-id", zone="America/New_York")
        sync.bind(preview, confirmed=True)
        store.edit_event(event_id, "Private subject", day, start, end)
        with pytest.raises(SyncError, match="unsupported"):
            sync.preview_update(event_id, "remote-secret-id", zone="America/New_York")
        assert not client.writes
    finally:
        sync.close()


def test_zone_conversion_across_daylight_saving_change(workspace):
    try:
        ZoneInfo("America/New_York")
    except ZoneInfoNotFoundError:
        pytest.skip("IANA zone data unavailable")
    store, client, sync, event_id = setup_sync(workspace)
    try:
        client.event = replace(client.event, start="2026-03-09T13:00:00",
                               end="2026-03-09T14:00:00")
        sync.bind(sync.preview_bind(event_id, "remote-secret-id", zone="America/New_York"),
                  confirmed=True)
        store.edit_event(event_id, "Private subject", "2026-03-07", "09:00", "10:00")
        preview = sync.preview_update(event_id, "remote-secret-id", zone="America/New_York")
        assert preview.new_start == datetime(2026, 3, 7, 14, tzinfo=timezone.utc)
        sync.apply(preview, zone="America/New_York", confirmed=True)
        assert client.event.start == "2026-03-07T14:00:00"
    finally:
        sync.close()


@pytest.mark.parametrize("applied", [True, False])
def test_resolution_after_restart_never_retries_and_requires_review(workspace, applied):
    store, client, sync, event_id = setup_sync(workspace)
    bind(sync, event_id)
    store.edit_event(event_id, "Updated", "2026-03-10", "11:00", "12:00")
    pending = sync.preview_update(event_id, "remote-secret-id", zone="UTC")
    client.fail_after_write = applied
    client.fail_before_write = not applied
    with pytest.raises(SyncError, match="may have succeeded"):
        sync.apply(pending, zone="UTC", confirmed=True)
    sync.close()
    sync = OutlookSync(store, client, workspace[0] / "sync.sqlite3")
    try:
        review = sync.preview_resolution(event_id, "remote-secret-id", zone="UTC")
        assert review.outcome == ("applied" if applied else "unchanged")
        assert review.local_subject == "Updated"
        assert review.local_start == datetime(2026, 3, 10, 11, tzinfo=timezone.utc)
        for checked, confirmed in [(False, False), (True, False), (False, True)]:
            with pytest.raises(SyncError, match="Check Outlook"):
                sync.resolve(review, checked_outlook=checked, confirmed=confirmed)
        with pytest.raises(SyncError, match="stale"):
            sync.resolve(replace(review, outcome="other"), checked_outlook=True, confirmed=True)
        assert len(client.writes) == 1
        assert sync.status(event_id, "remote-secret-id", zone="UTC") == "inflight"
        sync.resolve(review, checked_outlook=True, confirmed=True)
        assert sync.status(event_id, "remote-secret-id", zone="UTC") == "idle"
        assert len(client.writes) == 1
        with pytest.raises(SyncError):
            sync.resolve(review, checked_outlook=True, confirmed=True)
        if applied:
            with pytest.raises(SyncError, match="no local"):
                sync.preview_update(event_id, "remote-secret-id", zone="UTC")
        else:
            client.fail_before_write = False
            new_preview = sync.preview_update(event_id, "remote-secret-id", zone="UTC")
            assert len(client.writes) == 1
            sync.apply(new_preview, zone="UTC", confirmed=True)
            assert len(client.writes) == 2
    finally:
        sync.close()


@pytest.mark.parametrize("change", ["local", "remote", "etag", "account", "attendees"])
def test_uncertain_resolution_fails_closed_on_new_changes(workspace, change):
    store, client, sync, event_id = setup_sync(workspace)
    try:
        bind(sync, event_id)
        edit(store, event_id, "Updated")
        pending = sync.preview_update(event_id, "remote-secret-id", zone="UTC")
        client.fail_after_write = True
        with pytest.raises(SyncError):
            sync.apply(pending, zone="UTC", confirmed=True)
        review = sync.preview_resolution(event_id, "remote-secret-id", zone="UTC")
        if change == "local":
            edit(store, event_id, "Changed again")
        elif change == "remote":
            client.event = replace(client.event, subject="Someone else's edit", etag='"v3"')
        elif change == "etag":
            client.event = replace(client.event, etag='"v3"')
        elif change == "account":
            client.account["home_account_id"] = "other"
        else:
            client.event = replace(client.event, attendee_count=1)
        with pytest.raises(SyncError):
            sync.resolve(review, checked_outlook=True, confirmed=True)
        assert len(client.writes) == 1
        assert sync._db.execute("SELECT state FROM operation").fetchone() == ("inflight",)
    finally:
        sync.close()


@pytest.mark.parametrize("applied", [True, False])
def test_old_journal_uncertainty_migration_is_conservative(workspace, applied):
    store, client, sync, event_id = setup_sync(workspace)
    bind(sync, event_id)
    edit(store, event_id, "Updated")
    pending = sync.preview_update(event_id, "remote-secret-id", zone="UTC")
    client.fail_after_write = applied
    client.fail_before_write = not applied
    with pytest.raises(SyncError):
        sync.apply(pending, zone="UTC", confirmed=True)
    sync._db.execute("DROP TABLE pull_operation")
    sync._db.execute("DROP TABLE pull_guard")
    sync._db.execute("ALTER TABLE operation DROP COLUMN remote_fixed")
    sync._db.execute("ALTER TABLE operation DROP COLUMN old_etag")
    sync._db.execute("PRAGMA user_version=1")
    sync.close()
    sync = OutlookSync(store, client, workspace[0] / "sync.sqlite3")
    try:
        if applied:
            with pytest.raises(SyncError, match="does not safely match"):
                sync.preview_resolution(event_id, "remote-secret-id", zone="UTC")
        else:
            preview = sync.preview_resolution(event_id, "remote-secret-id", zone="UTC")
            assert preview.outcome == "unchanged"
            sync.resolve(preview, checked_outlook=True, confirmed=True)
            assert sync.status(event_id, "remote-secret-id", zone="UTC") == "idle"
        assert len(client.writes) == 1
    finally:
        sync.close()


def test_legacy_bound_event_can_sync_time_after_migration(workspace):
    store, client, sync, event_id = setup_sync(workspace)
    bind(sync, event_id)
    sync._db.execute("DROP TABLE pull_operation")
    sync._db.execute("DROP TABLE pull_guard")
    sync._db.execute("ALTER TABLE operation DROP COLUMN remote_fixed")
    sync._db.execute("ALTER TABLE operation DROP COLUMN old_etag")
    sync._db.execute("PRAGMA user_version=1")
    sync.close()
    sync = OutlookSync(store, client, workspace[0] / "sync.sqlite3")
    try:
        store.edit_event(event_id, "Private subject", "2026-03-10", "11:00", "12:00")
        preview = sync.preview_update(event_id, "remote-secret-id", zone="UTC")
        sync.apply(preview, zone="UTC", confirmed=True)
        assert client.event.start == "2026-03-10T11:00:00"
    finally:
        sync.close()


def test_pull_requires_complete_opt_in_and_unchanged_initial_binding(workspace):
    store, client, sync, event_id = setup_sync(workspace)
    try:
        bind(sync, event_id)
        with pytest.raises(SyncError, match="details reader"):
            sync.preview_pull_setup(event_id, "remote-secret-id", zone="UTC")
        reader = DetailsReader(client)
        sync.details_reader = reader
        setup = sync.preview_pull_setup(event_id, "remote-secret-id", zone="UTC")
        with pytest.raises(SyncError, match="confirm"):
            sync.enable_pull(setup)
        client.event = replace(client.event, subject="Changed", etag='"v2"')
        with pytest.raises(SyncError, match="binding changed"):
            sync.enable_pull(setup, confirmed=True)
        assert store.get_event(event_id)["title"] == "Private subject"
    finally:
        sync.close()


def test_pull_updates_local_title_time_and_preserves_reminders_and_link(workspace):
    store, client, sync, event_id = setup_sync(workspace)
    try:
        reminder = store.add_reminder(event_id, 30)
        store.set_reminder_state(reminder, "dismissed")
        before = store.list_reminders(event_id)
        bind(sync, event_id)
        enable_pull(sync, client, event_id)
        client.event = replace(client.event, subject="Remote title",
                               start="2026-03-10T23:00:00", end="2026-03-11T01:00:00",
                               etag='"v2"')
        preview = sync.preview_pull(event_id, "remote-secret-id", zone="UTC")
        assert (preview.old_subject, preview.new_subject) == ("Private subject", "Remote title")
        assert (preview.old_start, preview.new_start, preview.new_end) == (
            datetime(2026, 3, 9, 9, tzinfo=timezone.utc),
            datetime(2026, 3, 10, 23, tzinfo=timezone.utc),
            datetime(2026, 3, 11, 1, tzinfo=timezone.utc),
        )
        with pytest.raises(SyncError):
            sync.apply_pull(preview)
        assert sync.status(event_id, "remote-secret-id", zone="UTC") == "pull_ready"
        sync.apply_pull(preview, confirmed=True)
        event = store.get_event(event_id)
        assert (event["title"], event["date"], event["start"], event["end"], event["overnight"]) == (
            "Remote title", "2026-03-10", "23:00", "01:00", True,
        )
        assert event["meeting_link"].endswith("password=secret")
        after = store.list_reminders(event_id)
        assert [(r["id"], r["lead_minutes"], r["state"], r["snooze_until"], r["time_zone"])
                for r in after] == [
                    (r["id"], r["lead_minutes"], "pending", None, r["time_zone"])
                    for r in before
                ]
        assert not client.writes
        assert sync.status(event_id, "remote-secret-id", zone="UTC") == "idle"
        with pytest.raises(SyncError):
            sync.apply_pull(preview, confirmed=True)
        edit(store, event_id, "Local title")
        push = sync.preview_update(event_id, "remote-secret-id", zone="UTC")
        assert push.old_subject == "Remote title"
    finally:
        sync.close()
    journal = (workspace[0] / "sync.sqlite3").read_bytes()
    for private in (b"private body", b"private location", b"Remote title", b"password=secret"):
        assert private not in journal


@pytest.mark.parametrize(("start", "end", "reset"), [
    ("2026-03-10T09:00:00", "2026-03-10T10:00:00", True),
    ("2026-03-09T09:30:00", "2026-03-09T10:30:00", True),
    ("2026-03-09T09:00:00", "2026-03-09T11:00:00", False),
])
def test_pull_resets_all_reminders_only_on_date_or_start_change(workspace, start, end, reset):
    store, client, sync, event_id = setup_sync(workspace)
    try:
        first = store.add_reminder(event_id, 5)
        second = store.add_reminder(event_id, 30)
        store.set_reminder_state(first, "dismissed")
        store.set_reminder_state(second, "pending", snooze_until=123456.0)
        bind(sync, event_id)
        enable_pull(sync, client, event_id)
        client.event = replace(client.event, start=start, end=end, etag='"v2"')
        preview = sync.preview_pull(event_id, "remote-secret-id", zone="UTC")
        sync.apply_pull(preview, confirmed=True)
        reminders = {item["id"]: item for item in store.list_reminders(event_id)}
        assert reminders[first]["lead_minutes"] == 5
        assert reminders[second]["lead_minutes"] == 30
        assert (reminders[first]["state"], reminders[first]["snooze_until"]) == (
            ("pending", None) if reset else ("dismissed", None))
        assert (reminders[second]["state"], reminders[second]["snooze_until"]) == (
            ("pending", None) if reset else ("pending", 123456.0))
    finally:
        sync.close()


def test_pull_reminder_reset_is_rolled_back_with_event_on_journal_failure(workspace):
    store, client, sync, event_id = setup_sync(workspace)
    try:
        reminder = store.add_reminder(event_id, 15)
        store.set_reminder_state(reminder, "pending", snooze_until=123456.0)
        bind(sync, event_id)
        enable_pull(sync, client, event_id)
        client.event = replace(client.event, start="2026-03-10T09:00:00",
                               end="2026-03-10T10:00:00", etag='"v2"')
        preview = sync.preview_pull(event_id, "remote-secret-id", zone="UTC")
        sync._db.execute("CREATE TRIGGER reject_binding BEFORE UPDATE ON binding "
                         "BEGIN SELECT RAISE(ABORT, 'failure'); END")
        with pytest.raises(SyncError):
            sync.apply_pull(preview, confirmed=True)
        assert store.get_event(event_id)["date"] == "2026-03-09"
        row = store.list_reminders(event_id)[0]
        assert (row["state"], row["snooze_until"]) == ("pending", 123456.0)
        assert sync.status(event_id, "remote-secret-id", zone="UTC") == "pull_ready"
    finally:
        sync.close()


@pytest.mark.parametrize("change", ["body", "location", "attendees", "attachments", "missing", "etag"])
def test_pull_rejects_changed_or_incomplete_unsupported_details(workspace, change):
    store, client, sync, event_id = setup_sync(workspace)
    try:
        bind(sync, event_id)
        reader = enable_pull(sync, client, event_id)
        client.event = replace(client.event, subject="Remote title", etag='"v2"')
        if change == "missing":
            del reader.fields["body"]
        elif change == "etag":
            reader.read = lambda account, event_id: RemoteDetails(account, event_id, '"old"', reader.fields)
        elif change in ("attendees", "attachments"):
            reader.fields[change] = [{"id": "changed"}]
        else:
            reader.fields[change] = {"content": "changed private content"}
        with pytest.raises(SyncError):
            sync.preview_pull(event_id, "remote-secret-id", zone="UTC")
        assert store.get_event(event_id)["title"] == "Private subject"
    finally:
        sync.close()


def test_pull_setup_rejects_placeholder_and_paginated_details(workspace):
    _, client, sync, event_id = setup_sync(workspace)
    try:
        bind(sync, event_id)
        reader = DetailsReader(client)
        sync.details_reader = reader
        reader.fields["body"] = None
        with pytest.raises(SyncError, match="incomplete"):
            sync.preview_pull_setup(event_id, "remote-secret-id", zone="UTC")
        reader.fields["body"] = {"contentType": "text", "content": "private"}
        reader.fields["attachments"] = [{"@odata.nextLink": "private"}]
        with pytest.raises(SyncError, match="incomplete"):
            sync.preview_pull_setup(event_id, "remote-secret-id", zone="UTC")
    finally:
        sync.close()


def test_previous_v2_binding_migrates_and_can_enable_pull(workspace):
    store, client, sync, event_id = setup_sync(workspace)
    bind(sync, event_id)
    sync._db.execute("DROP TABLE pull_operation")
    sync._db.execute("DROP TABLE pull_guard")
    sync._db.execute("PRAGMA user_version=2")
    sync.close()
    sync = OutlookSync(store, client, workspace[0] / "sync.sqlite3")
    try:
        enable_pull(sync, client, event_id)
        client.event = replace(client.event, subject="Remote title", etag='"v2"')
        preview = sync.preview_pull(event_id, "remote-secret-id", zone="UTC")
        sync.apply_pull(preview, confirmed=True)
        assert store.get_event(event_id)["title"] == "Remote title"
    finally:
        sync.close()


def test_pull_rolls_back_if_outlook_changes_during_local_transaction(workspace):
    store, client, sync, event_id = setup_sync(workspace)
    try:
        bind(sync, event_id)
        reader = enable_pull(sync, client, event_id)
        client.event = replace(client.event, subject="Remote title", etag='"v2"')
        preview = sync.preview_pull(event_id, "remote-secret-id", zone="UTC")
        reader.mutate_remote = True
        with pytest.raises(SyncError, match="Outlook event changed"):
            sync.apply_pull(preview, confirmed=True)
        assert store.get_event(event_id)["title"] == "Private subject"
        assert sync.status(event_id, "remote-secret-id", zone="UTC") == "pull_ready"
        assert not client.writes
    finally:
        sync.close()


def test_pull_sql_failure_rolls_back_event_and_journal_together(workspace):
    store, client, sync, event_id = setup_sync(workspace)
    try:
        bind(sync, event_id)
        enable_pull(sync, client, event_id)
        client.event = replace(client.event, subject="Remote title", etag='"v2"')
        preview = sync.preview_pull(event_id, "remote-secret-id", zone="UTC")
        sync._db.execute(
            "CREATE TRIGGER reject_sync BEFORE UPDATE ON binding "
            "BEGIN SELECT RAISE(ABORT, 'private database message'); END"
        )
        with pytest.raises(SyncError, match="could not be safely committed") as exc:
            sync.apply_pull(preview, confirmed=True)
        assert "private database message" not in str(exc.value)
        assert store.get_event(event_id)["title"] == "Private subject"
        assert sync.status(event_id, "remote-secret-id", zone="UTC") == "pull_ready"
        assert not client.writes
    finally:
        sync.close()


def test_pull_rejects_unsafe_journal_mode_and_does_not_rollback_caller_transaction(workspace):
    store, client, sync, event_id = setup_sync(workspace)
    try:
        bind(sync, event_id)
        enable_pull(sync, client, event_id)
        client.event = replace(client.event, subject="Remote title", etag='"v2"')
        preview = sync.preview_pull(event_id, "remote-secret-id", zone="UTC")
        store._db.execute("BEGIN IMMEDIATE")
        with pytest.raises(SyncError, match="busy"):
            sync.apply_pull(preview, confirmed=True)
        assert store._db.in_transaction
        store._db.rollback()
        store._db.execute("PRAGMA journal_mode=WAL")
        with pytest.raises(SyncError, match="rollback-journal"):
            sync.apply_pull(preview, confirmed=True)
        assert sync.status(event_id, "remote-secret-id", zone="UTC") == "pull_ready"
        assert store.get_event(event_id)["title"] == "Private subject"
    finally:
        if store._db.in_transaction:
            store._db.rollback()
        sync.close()


def test_pull_converts_unambiguous_outlook_utc_to_local_zone(workspace):
    try:
        ZoneInfo("America/New_York")
    except ZoneInfoNotFoundError:
        pytest.skip("IANA zone data unavailable")
    store, client, sync, event_id = setup_sync(workspace)
    try:
        client.event = replace(client.event, start="2026-03-09T13:00:00",
                               end="2026-03-09T14:00:00")
        zone = "America/New_York"
        sync.bind(sync.preview_bind(event_id, "remote-secret-id", zone=zone), confirmed=True)
        enable_pull(sync, client, event_id, zone=zone)
        client.event = replace(client.event, start="2026-03-07T14:00:00",
                               end="2026-03-07T15:00:00", etag='"v2"')
        preview = sync.preview_pull(event_id, "remote-secret-id", zone=zone)
        sync.apply_pull(preview, confirmed=True)
        local = store.get_event(event_id)
        assert (local["date"], local["start"], local["end"]) == ("2026-03-07", "09:00", "10:00")
    finally:
        sync.close()


def test_pull_conflicts_and_preview_exclusion(workspace):
    store, client, sync, event_id = setup_sync(workspace)
    try:
        bind(sync, event_id)
        enable_pull(sync, client, event_id)
        client.event = replace(client.event, subject="Remote title", etag='"v2"')
        preview = sync.preview_pull(event_id, "remote-secret-id", zone="UTC")
        with pytest.raises(SyncError):
            sync.preview_pull(event_id, "remote-secret-id", zone="UTC")
        edit(store, event_id, "Local title")
        with pytest.raises(SyncError):
            sync.apply_pull(preview, confirmed=True)
        assert store.get_event(event_id)["title"] == "Local title"
        with pytest.raises(SyncError):
            sync.discard_pull_ready(event_id, "remote-secret-id", zone="UTC")
        sync.discard_pull_ready(event_id, "remote-secret-id", zone="UTC", confirmed=True)
        assert sync.status(event_id, "remote-secret-id", zone="UTC") == "idle"
    finally:
        sync.close()


@pytest.mark.parametrize(("start", "end"), [
    ("2026-11-01T05:30:00", "2026-11-01T07:30:00"),
    ("2026-03-09T13:00:30", "2026-03-09T14:00:00"),
    ("2026-03-09T13:00:00", "2026-03-11T14:00:00"),
])
def test_pull_rejects_ambiguous_or_unrepresentable_times(workspace, start, end):
    try:
        ZoneInfo("America/New_York")
    except ZoneInfoNotFoundError:
        pytest.skip("IANA zone data unavailable")
    store, client, sync, event_id = setup_sync(workspace)
    try:
        client.event = replace(client.event, start="2026-03-09T13:00:00",
                               end="2026-03-09T14:00:00")
        sync.bind(sync.preview_bind(event_id, "remote-secret-id", zone="America/New_York"),
                  confirmed=True)
        enable_pull(sync, client, event_id, zone="America/New_York")
        client.event = replace(client.event, start=start, end=end, etag='"v2"')
        with pytest.raises(SyncError):
            sync.preview_pull(event_id, "remote-secret-id", zone="America/New_York")
        assert store.get_event(event_id)["date"] == "2026-03-09"
    finally:
        sync.close()


def test_real_outlook_client_uses_if_match_without_invitations(workspace):
    class Response:
        def __init__(self, status, body=None):
            self.status_code, self.body = status, body

        def iter_content(self, chunk_size):
            yield json.dumps(self.body).encode()

        def close(self):
            pass

    class Http:
        def __init__(self):
            self.etag, self.subject, self.writes = '"v1"', "Private subject", []
            self.start, self.end = "2026-03-09T09:00:00", "2026-03-09T10:00:00"
            self.conflict = False

        def get(self, url, **kwargs):
            return Response(200, {
                "id": "remote-secret-id", "@odata.etag": self.etag, "subject": self.subject,
                "start": {"dateTime": self.start, "timeZone": "UTC"},
                "end": {"dateTime": self.end, "timeZone": "UTC"},
                "type": "singleInstance", "recurrence": None, "isOrganizer": True,
                "isCancelled": False, "isAllDay": False, "attendees": [],
                "isOnlineMeeting": False, "originalStartTimeZone": "UTC",
                "originalEndTimeZone": "UTC",
            })

        def patch(self, url, **kwargs):
            self.writes.append(kwargs)
            assert kwargs["headers"]["If-Match"] == self.etag
            if self.conflict:
                return Response(412)
            self.subject = kwargs["json"].get("subject", self.subject)
            self.etag = f'"v{len(self.writes) + 1}"'
            if "start" in kwargs["json"]:
                self.start = kwargs["json"]["start"]["dateTime"]
                self.end = kwargs["json"]["end"]["dateTime"]
            return Response(200)

    path, store = workspace
    local_id = store.add_event("Private subject", "2026-03-09", "09:00", "10:00")
    http = Http()
    client = OutlookClient(path, http=http)
    client.app, client.client_id = object(), "client"
    client.account, client.write_authorized = {"home_account_id": "account"}, True
    client._write_token = lambda: "fake-token"
    sync = OutlookSync(store, client, path / "sync.sqlite3")
    try:
        bind(sync, local_id)
        edit(store, local_id, "Updated")
        preview = sync.preview_update(local_id, "remote-secret-id", zone="UTC")
        sync.apply(preview, zone="UTC", confirmed=True)
        assert len(http.writes) == 1
        assert http.writes[0]["json"] == {"subject": "Updated"}
        store.edit_event(local_id, "Updated", "2026-03-10", "11:00", "12:00")
        preview = sync.preview_update(local_id, "remote-secret-id", zone="UTC")
        sync.apply(preview, zone="UTC", confirmed=True)
        assert len(http.writes) == 2
        assert http.writes[1]["json"] == {
            "start": {"dateTime": "2026-03-10T11:00:00", "timeZone": "UTC"},
            "end": {"dateTime": "2026-03-10T12:00:00", "timeZone": "UTC"},
        }
        store.edit_event(local_id, "Updated", "2026-03-11", "11:00", "12:00")
        preview = sync.preview_update(local_id, "remote-secret-id", zone="UTC")
        http.conflict = True
        with pytest.raises(SyncError, match="may have succeeded"):
            sync.apply(preview, zone="UTC", confirmed=True)
        assert len(http.writes) == 3
        review = sync.preview_resolution(local_id, "remote-secret-id", zone="UTC")
        assert review.outcome == "unchanged"
        sync.resolve(review, checked_outlook=True, confirmed=True)
        assert len(http.writes) == 3
    finally:
        sync.close()
