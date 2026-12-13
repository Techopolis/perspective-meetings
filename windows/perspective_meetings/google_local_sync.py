"""Explicit event creation and title synchronization for selected event pairs.

Call ``open_title_sync`` on a worker, with the enrolled GoogleAgenda, paths to
the meeting database and a dedicated sync-state database. Call ``refresh()``,
then ``pair(local_id, google_id, confirmed=True)`` for two one-off events
whose titles already match. ``preview(local_id)`` returns private snapshots and
one of: unchanged, push, pull, conflict, missing, or pending. To apply a push,
call ``push(local_id, local_title=..., remote_etag=..., confirmed=True,
notifications_confirmed=True, send_updates=...)`` with values from the
preview. To apply a pull use ``pull(..., local_title=..., remote_etag=...,
confirmed=True)``. ``pending_status(local_id)`` exposes private raw snapshots
for review even if an event becomes unsupported. After inspection,
``review_pending`` discards a queued, conflicting or uncertain outgoing intent,
never the local edit.
It never retries a write. Resolve remaining conflicts outside this workflow.

For a separate creation, call ``preview_create(local_id, start_offset=...,
end_offset=...)``, show the private result and obtain explicit consent to
upload the link and store it unencrypted. ``stage_create(local_id, preview=...,
confirmed=True, plaintext_confirmed=True)`` persists the intent and Google ID
without network I/O. ``send_create(local_id, remote_id=..., confirmed=True,
notifications_confirmed=True, send_updates=...)`` sends once. The ID, snapshot,
pending state and cached result remain available through ``creation_status``;
``inspect_creation`` fetches that exact ID. After refresh and manual review,
``review_creation`` records an uncertain outcome without retrying it. "sent"
means Google's response matched the submitted title, instants and link text;
it is not a guarantee of later remote state or notification delivery.

Offsets are explicit fixed RFC3339 offsets, not IANA zones: the user must
choose the correct offsets, including at DST transitions. Creation puts the
complete link as HTML-escaped text in the Google event description, creates
no attendees, and leaves Google's reminder defaults intact. It never modifies
the local event.
No events are automatically created, deleted or paired. This session's paired
updates are title-only; ``google_time_sync`` provides separate time operations.
Links, reminders and recurrence are not synchronized.
State and previews contain sensitive unencrypted event data. Before opening or
refreshing a session, callers must disclose this and obtain informed consent;
creation also requires ``plaintext_confirmed=True`` before staging.
Always reuse the same dedicated state file and serialize UI edits with the
worker; a Google change after a pull's final GET can only be discovered by a
later refresh. Never log snapshots or identifiers.
"""

import html
import json
import os
import re
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .calendar_store import (
    CalendarStore,
    calendar_database_path,
    validate_event,
    validate_meeting_link,
)
from .google_agenda import GoogleAgenda
from .google_calendar import GoogleConflict, GoogleUnsupportedEvent, _etag
from .google_sync import GoogleSync
from .google_sync_store import GoogleSyncStateError, GoogleSyncStore, _encoded

_STATE_APPLICATION_ID = 0x504D4754


def _offset(value):
    if not isinstance(value, str) or not re.fullmatch(r"[+-]\d{2}:\d{2}", value):
        raise ValueError("Choose an explicit UTC offset as +HH:MM or -HH:MM.")
    hours, minutes = int(value[1:3]), int(value[4:6])
    if minutes > 59 or hours > 14 or (hours == 14 and minutes) or value == "-00:00":
        raise ValueError("Choose a valid explicit UTC offset.")
    return timezone(timedelta(minutes=(hours * 60 + minutes) * (-1 if value[0] == "-" else 1)))


def _creation_matches(preview, response):
    try:
        _supported_remote(response)
        if response.get("endTimeUnspecified"):
            return False
        if response.get("summary") != preview["changes"]["summary"]:
            return False
        description = response.get("description", "")
        if (not isinstance(description, str)
                or html.unescape(description) != preview["local"]["meeting_link"]):
            return False
        for key in ("start", "end"):
            expected = datetime.fromisoformat(preview["changes"][key]["dateTime"])
            actual = datetime.fromisoformat(response[key]["dateTime"].replace("Z", "+00:00"))
            if actual.tzinfo is None or actual.utcoffset() is None or expected != actual:
                return False
        return True
    except (ValueError, KeyError, TypeError, AttributeError, GoogleUnsupportedEvent, OverflowError):
        return False


def _prepare_state_file(path):
    """Create exclusively, or verify our marker without modifying an existing file."""
    try:
        with path.open("xb"):
            pass
    except FileExistsError:
        with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
            if db.execute("PRAGMA application_id").fetchone()[0] != _STATE_APPLICATION_ID:
                raise GoogleSyncStateError("Choose a dedicated title-sync state database.")
    else:
        with sqlite3.connect(path) as db:
            db.execute(f"PRAGMA application_id={_STATE_APPLICATION_ID}")


def _supported_remote(event):
    if (not isinstance(event, dict) or event.get("status") == "cancelled"
            or event.get("recurrence") or event.get("recurringEventId")
            or event.get("originalStartTime") or event.get("eventType", "default") != "default"
            or not isinstance(event.get("summary"), str)
            or not event["summary"] or event["summary"] != event["summary"].strip()):
        raise GoogleUnsupportedEvent("Only non-recurring ordinary events with a valid title can be paired.")
    _etag(event.get("etag"))


class GoogleTitleSync:
    """Worker-scoped, explicitly selected event-pair operations; do not share threads."""

    def __init__(self, sync):
        self.sync = sync
        self.store = sync.store
        self.db = self.store._db
        self.account = sync.account
        self.calendar_id = sync.calendar_id

    def refresh(self):
        """Fetch a complete Google delta/snapshot; does not change local events."""
        return self.sync.sync()

    def _local(self, local_id):
        row = self.db.execute(
            "SELECT id,title,event_date,start_time,end_time,overnight,series_id,meeting_link "
            "FROM local_calendar.events WHERE id=?", (local_id,)
        ).fetchone()
        if row is not None:
            if row["series_id"] is not None:
                raise GoogleUnsupportedEvent("Recurring local events cannot be paired.")
            validate_event(row["title"], row["event_date"], row["start_time"],
                           row["end_time"], bool(row["overnight"]))
        return row

    def _remote(self, remote_id):
        row = self.store._event_row(self.account, self.calendar_id, remote_id)
        if row is None:
            return None
        event = json.loads(row["body"])
        if event.get("status") == "cancelled":
            return None
        _supported_remote(event)
        return event

    def _pair(self, local_id):
        row = self.db.execute(
            "SELECT * FROM google_title_pairs WHERE local_id=?", (local_id,)
        ).fetchone()
        if row is None:
            raise GoogleSyncStateError("Select and pair both events first.")
        return row

    def _ready(self):
        self.sync._check_account()
        row = self.store._row(self.account, self.calendar_id)
        if row is None or row["needs_full"]:
            raise GoogleSyncStateError("Refresh the selected calendar before continuing.")

    def pair(self, local_id, remote_id, *, confirmed, local_title=None, remote_etag=None):
        """Bind identical titles; optional preview title/ETag must still match."""
        if confirmed is not True:
            raise ValueError("Confirm the selected local and Google events.")
        with self.store._transaction():
            self._ready()
            local = self._local(local_id)
            remote = self._remote(remote_id)
            if local is None or remote is None:
                raise GoogleSyncStateError("An event is missing; refresh and review.")
            if ((local_title is not None and local_title != local["title"])
                    or (remote_etag is not None and remote_etag != remote["etag"])):
                raise GoogleSyncStateError("The event changed; refresh and review the current versions.")
            if local["title"] != remote["summary"]:
                raise GoogleSyncStateError("Event titles must match before pairing.")
            creation = self.db.execute(
                "SELECT remote_id, outcome FROM google_title_creations WHERE local_id=?", (local_id,)
            ).fetchone()
            if creation and (creation["remote_id"] != remote_id
                             or creation["outcome"] not in {"sent", "reviewed_applied"}):
                raise GoogleSyncStateError("Review the existing creation before pairing.")
            if self.db.execute(
                "SELECT 1 FROM google_title_pairs WHERE local_id=? OR remote_id=?",
                (local_id, remote_id),
            ).fetchone():
                raise GoogleSyncStateError("An event is already paired.")
            if self.db.execute(
                "SELECT 1 FROM google_sync_pending WHERE account=? AND calendar_id=? AND event_id=?",
                (self.account, self.calendar_id, remote_id),
            ).fetchone():
                raise GoogleSyncStateError("Review the pending Google change first.")
            self.db.execute(
                "INSERT INTO google_title_pairs VALUES(?,?,?,?)",
                (local_id, remote_id, local["title"], remote["etag"]),
            )

    def preview_create(self, local_id, *, start_offset, end_offset):
        """Preview an unpaired local one-off and explicit fixed start/end offsets."""
        self._ready()
        local = self._local(local_id)
        if local is None:
            raise GoogleSyncStateError("The local event no longer exists.")
        if self.db.execute("SELECT 1 FROM google_title_pairs WHERE local_id=?", (local_id,)).fetchone():
            raise GoogleSyncStateError("The local event is already paired.")
        if self.db.execute("SELECT 1 FROM google_title_creations WHERE local_id=?", (local_id,)).fetchone():
            raise GoogleSyncStateError("A creation for this local event already exists; review it.")
        link = local["meeting_link"]
        if validate_meeting_link(link) != link:
            raise GoogleUnsupportedEvent("The local meeting link must be reviewed before copying.")
        start = datetime.fromisoformat(local["event_date"] + "T" + local["start_time"])
        end = datetime.fromisoformat(local["event_date"] + "T" + local["end_time"])
        if local["overnight"]:
            end += timedelta(days=1)
        start = start.replace(tzinfo=_offset(start_offset))
        end = end.replace(tzinfo=_offset(end_offset))
        if end.astimezone(timezone.utc) <= start.astimezone(timezone.utc):
            raise ValueError("The chosen offsets must give an end instant after the start.")
        changes = {"summary": local["title"], "start": {"dateTime": start.isoformat(timespec="seconds")},
                   "end": {"dateTime": end.isoformat(timespec="seconds")}}
        if link:
            changes["description"] = html.escape(link, quote=False)
        self.sync.calendar._check_changes(changes, create=True)
        return {"local": dict(local), "start_offset": start_offset, "end_offset": end_offset,
                "changes": changes}

    def stage_create(self, local_id, *, preview, confirmed, plaintext_confirmed):
        """Atomically journal a selected creation and generated ID; do not send."""
        if confirmed is not True or plaintext_confirmed is not True:
            raise ValueError("Confirm upload and unencrypted local storage of the private event.")
        if not isinstance(preview, dict):
            raise TypeError("Review the creation preview first.")
        with self.store._transaction():
            current = self.preview_create(local_id, start_offset=preview.get("start_offset"),
                                          end_offset=preview.get("end_offset"))
            if current != preview:
                raise GoogleSyncStateError("The local event changed; preview it again.")
            remote_id = secrets.token_hex(16)
            if (self.store._event_row(self.account, self.calendar_id, remote_id) is not None
                    or self.db.execute(
                        "SELECT 1 FROM google_sync_pending WHERE account=? AND calendar_id=? AND event_id=?",
                        (self.account, self.calendar_id, remote_id),
                    ).fetchone()
                    or self.db.execute(
                        "SELECT 1 FROM google_title_pairs WHERE remote_id=?", (remote_id,)
                    ).fetchone()
                    or self.db.execute(
                        "SELECT 1 FROM google_title_creations WHERE remote_id=?", (remote_id,)
                    ).fetchone()):
                raise GoogleSyncStateError("The generated event ID is already in use; review before proceeding.")
            self.db.execute(
                "INSERT INTO google_title_creations VALUES(?,?,?,'staged')",
                (local_id, remote_id, _encoded(current)),
            )
            self.db.execute(
                "INSERT INTO google_sync_pending"
                "(account,calendar_id,event_id,operation,state,changes) VALUES(?,?,?,'create','queued',?)",
                (self.account, self.calendar_id, remote_id, _encoded(current["changes"])),
            )
            self.store._bump(self.account, self.calendar_id)
        return remote_id

    def creation_status(self, local_id):
        """Return the private durable creation snapshot, pending state and cached event."""
        self._ready()
        row = self.db.execute(
            "SELECT remote_id,preview,outcome FROM google_title_creations WHERE local_id=?", (local_id,)
        ).fetchone()
        if row is None:
            raise GoogleSyncStateError("No creation was staged for this local event.")
        pending = next((p for p in self.store.pending(self.account, self.calendar_id)
                        if p["event_id"] == row["remote_id"]), None)
        remote_row = self.store._event_row(self.account, self.calendar_id, row["remote_id"])
        return {"remote_id": row["remote_id"], "preview": json.loads(row["preview"]),
                "outcome": row["outcome"], "pending": pending,
                "remote": json.loads(remote_row["body"]) if remote_row else None}

    def send_create(self, local_id, *, remote_id, confirmed, notifications_confirmed, send_updates):
        """Send a still-queued creation exactly once after a separate confirmation."""
        self.sync.calendar._write_options(
            confirmed=confirmed, notifications_confirmed=notifications_confirmed, send_updates=send_updates)
        with self.store._transaction():
            status = self.creation_status(local_id)
            pending = status["pending"]
            local = self._local(local_id)
            if (status["remote_id"] != remote_id or status["outcome"] != "staged"
                    or not pending or pending["operation"] != "create" or pending["state"] != "queued"
                    or pending["changes"] != status["preview"]["changes"] or local is None
                    or dict(local) != status["preview"]["local"]):
                raise GoogleSyncStateError("The staged creation changed or needs review; do not retry.")
        result = self.sync.send(remote_id, confirmed=confirmed,
                                notifications_confirmed=notifications_confirmed, send_updates=send_updates)
        # A crash before this marker is saved remains reviewable, never retryable.
        outcome = "sent" if _creation_matches(status["preview"], result) else "needs_review"
        with self.store._transaction():
            self.db.execute(
                "UPDATE google_title_creations SET outcome=? WHERE local_id=? AND remote_id=? "
                "AND outcome='staged'", (outcome, local_id, remote_id),
            )
        return result

    def inspect_creation(self, local_id):
        """Fetch the exact generated Google event ID; errors may be ambiguous."""
        status = self.creation_status(local_id)
        return self.sync.calendar.get_event(status["remote_id"])

    def review_creation(self, local_id, *, remote_etag, outcome, reviewed):
        """Record a manually reviewed applied/not_applied/not_sent outcome, without retrying.

        Refresh first. ``remote_etag`` must match the cached event, or be None if
        absent/cancelled. Absence is not proof of failure. The permanent journal
        continues blocking another creation even after a not_applied/not_sent review.
        """
        if reviewed is not True or outcome not in {"applied", "not_applied", "not_sent"}:
            raise ValueError("Review the creation outcome before recording it.")
        with self.store._transaction():
            status = self.creation_status(local_id)
            pending, remote = status["pending"], status["remote"]
            version = None if not remote or remote.get("status") == "cancelled" else remote.get("etag")
            if (status["outcome"] not in {"staged", "needs_review"} or version != remote_etag
                    or (outcome == "applied" and version is None)
                    or (outcome in {"not_applied", "not_sent"} and version is not None)
                    or (outcome == "not_sent" and (not pending or pending["state"] != "queued"))
                    or (outcome == "not_applied" and not pending)
                    or (pending and (
                        pending["state"] not in {"queued", "uncertain", "conflict"}
                        or (pending["state"] == "queued" and outcome != "not_sent")
                        or (pending["state"] != "queued" and outcome == "not_sent")
                        or (pending["state"] == "uncertain" and not pending["observed_after_send"])
                    ))):
                raise GoogleSyncStateError("Refresh and review the current creation outcome.")
            if pending:
                self.db.execute(
                    "DELETE FROM google_sync_pending WHERE account=? AND calendar_id=? AND event_id=?",
                    (self.account, self.calendar_id, status["remote_id"]),
                )
                self.store._bump(self.account, self.calendar_id)
            self.db.execute("UPDATE google_title_creations SET outcome=? WHERE local_id=?",
                            ("reviewed_" + outcome, local_id))

    def preview(self, local_id):
        """Return private comparison data, without changing either event."""
        self._ready()
        pair = self._pair(local_id)
        local = self._local(local_id)
        remote = self._remote(pair["remote_id"])
        pending = next((p for p in self.store.pending(self.account, self.calendar_id)
                        if p["event_id"] == pair["remote_id"]), None)
        if pending:
            state = "pending"
        elif local is None or remote is None:
            state = "missing"
        else:
            lc = local["title"] != pair["base_title"]
            rc = remote["etag"] != pair["base_etag"]
            if lc and rc:
                state = "conflict"
            elif lc:
                state = "push"
            elif rc:
                state = "pull"
            else:
                state = "unchanged"
        return {"state": state, "local_title": local["title"] if local else None,
                "remote": remote, "base_title": pair["base_title"],
                "base_etag": pair["base_etag"], "pending": pending}

    def _check_preview(self, local_id, local_title, remote_etag, state):
        result = self.preview(local_id)
        if (result["state"] != state or result["local_title"] != local_title
                or not result["remote"] or result["remote"]["etag"] != remote_etag):
            raise GoogleSyncStateError("The event changed; refresh and review the current versions.")
        return result

    def pull(self, local_id, *, local_title, remote_etag, confirmed):
        """Apply the reviewed remote title only, preserving all other local data."""
        if confirmed is not True:
            raise ValueError("Confirm applying the Google title locally.")
        preview = self._check_preview(local_id, local_title, remote_etag, "pull")
        live = self.sync.calendar.get_event(preview["remote"]["id"])
        _supported_remote(live)
        if live.get("id") != preview["remote"]["id"] or live.get("etag") != remote_etag:
            raise GoogleConflict("The Google event changed. Refresh and review.")
        if live.get("summary") != preview["remote"]["summary"]:
            raise GoogleConflict("The Google event changed. Refresh and review.")
        with self.store._transaction():
            current = self._check_preview(local_id, local_title, remote_etag, "pull")
            local = self._local(local_id)
            title = validate_event(current["remote"]["summary"], local["event_date"],
                                   local["start_time"], local["end_time"],
                                   bool(local["overnight"]))[0]
            self.db.execute("UPDATE local_calendar.events SET title=? WHERE id=?", (title, local_id))
            self.db.execute("UPDATE google_title_pairs SET base_title=?,base_etag=? WHERE local_id=?",
                            (title, remote_etag, local_id))

    def push(self, local_id, *, local_title, remote_etag, confirmed,
             notifications_confirmed, send_updates):
        """Stage durably then conditionally patch a reviewed title, once only."""
        if confirmed is not True:
            raise ValueError("Confirm applying the local title to Google.")
        self.sync.calendar._write_options(
            confirmed=confirmed, notifications_confirmed=notifications_confirmed,
            send_updates=send_updates)
        with self.store._transaction():
            preview = self._check_preview(local_id, local_title, remote_etag, "push")
            remote = preview["remote"]
            self.sync.calendar._check_changes({"summary": local_title})
            self.db.execute(
                "INSERT INTO google_sync_pending"
                "(account,calendar_id,event_id,operation,state,base_etag,base_body,changes) "
                "VALUES(?,?,?,'update','queued',?,?,?)",
                (self.account, self.calendar_id, remote["id"], remote_etag,
                 _encoded(remote), _encoded({"summary": local_title})),
            )
            self.store._bump(self.account, self.calendar_id)
        result = self.sync.send(remote["id"], confirmed=True,
                                notifications_confirmed=notifications_confirmed,
                                send_updates=send_updates)
        # Completion is already durable. A crash here leaves a conflict for review.
        with self.store._transaction():
            self._ready()
            pair = self._pair(local_id)
            local = self._local(local_id)
            cached = self._remote(remote["id"])
            if (local and local["title"] == local_title and cached
                    and cached.get("etag") == result.get("etag")
                    and cached.get("summary") == local_title
                    and pair["base_etag"] == remote_etag):
                self.db.execute(
                    "UPDATE google_title_pairs SET base_title=?,base_etag=? WHERE local_id=?",
                    (local_title, cached["etag"], local_id),
                )
        return result

    def accept_matching(self, local_id, *, local_title, remote_etag, confirmed):
        """After explicit review, establish a new baseline only when titles match."""
        if confirmed is not True:
            raise ValueError("Confirm the matching titles after review.")
        with self.store._transaction():
            result = self.preview(local_id)
            if (result["state"] not in {"pull", "conflict"}
                    or result["local_title"] != local_title or not result["remote"]
                    or result["remote"]["etag"] != remote_etag
                    or result["remote"]["summary"] != local_title):
                raise GoogleSyncStateError("Titles or versions do not match; review again.")
            self.db.execute("UPDATE google_title_pairs SET base_title=?,base_etag=? WHERE local_id=?",
                            (local_title, remote_etag, local_id))

    def pending_status(self, local_id):
        """Return private raw versions for review, including unsupported or missing events."""
        self._ready()
        pair = self._pair(local_id)
        local = self.db.execute(
            "SELECT id,title,event_date,start_time,end_time,overnight,series_id,meeting_link "
            "FROM local_calendar.events WHERE id=?", (local_id,)
        ).fetchone()
        remote = self.store._event_row(self.account, self.calendar_id, pair["remote_id"])
        pending = next((p for p in self.store.pending(self.account, self.calendar_id)
                        if p["event_id"] == pair["remote_id"]), None)
        return {"local": dict(local) if local else None,
                "remote": json.loads(remote["body"]) if remote else None,
                "pending": pending}

    def review_pending(self, local_id, *, remote_etag, reviewed):
        """Discard a reviewed pending intent after refresh; never discard the local edit.

        ``remote_etag`` must be the current preview version, or None if missing.
        For an uncertain write a subsequent refresh is mandatory.
        """
        if reviewed is not True:
            raise ValueError("Review the pending change and current Google event first.")
        with self.store._transaction():
            result = self.pending_status(local_id)
            pending = result["pending"]
            remote = result["remote"]
            version = None if not remote or remote.get("status") == "cancelled" else remote.get("etag")
            if (not pending or pending["state"] not in {"queued", "uncertain", "conflict"}
                    or (pending["state"] == "uncertain" and not pending["observed_after_send"])
                    or version != remote_etag):
                raise GoogleSyncStateError("Refresh and review the current pending change.")
            self.db.execute(
                "DELETE FROM google_sync_pending WHERE account=? AND calendar_id=? AND event_id=?",
                (self.account, self.calendar_id, pending["event_id"]),
            )
            self.store._bump(self.account, self.calendar_id)


@contextmanager
def open_title_sync(agenda, meeting_database, state_database, *, enabled, calendar_confirmed):
    """Open one opt-in worker session, bound to the selected enrollment and local store."""
    if enabled is not True or calendar_confirmed is not True:
        raise ValueError("Enable title synchronization and confirm the Google calendar.")
    if not isinstance(agenda, GoogleAgenda) or not agenda.write_access:
        raise GoogleSyncStateError("Select an enrolled writable Google calendar.")
    state_path = Path(state_database).resolve()
    if str(state_database) == ":memory:":
        raise ValueError("A durable sync-state database is required.")
    with agenda._lock_factory(agenda._path):
        _, credentials = agenda._bound_data()
        if credentials.get("pending_write"):
            raise GoogleSyncStateError("Review the previous Google write before continuing.")
        expected_local = calendar_database_path(meeting_database).resolve()
        if not expected_local.is_file():
            raise GoogleSyncStateError("Open the existing local calendar before synchronizing.")
        meeting_path = Path(meeting_database).resolve()
        if state_path in (expected_local, meeting_path) or (
            state_path.exists() and
            (os.path.samefile(state_path, expected_local) or
             (meeting_path.exists() and os.path.samefile(state_path, meeting_path)))
        ):
            raise ValueError("Choose a separate sync-state database.")
        _prepare_state_file(state_path)
        local = CalendarStore(meeting_database)
        store = None
        try:
            local_path = local.path.resolve()
            store = GoogleSyncStore(state_path)
            db = store._db
            db.execute("ATTACH DATABASE ? AS local_calendar", (os.fspath(local_path),))
            for name in ("main", "local_calendar"):
                mode = db.execute(f"PRAGMA {name}.journal_mode").fetchone()[0].lower()
                if (mode not in {"delete", "truncate", "persist"}
                        or db.execute(f"PRAGMA {name}.synchronous").fetchone()[0] == 0):
                    raise GoogleSyncStateError("Atomic synchronization requires rollback journals.")
            with store._transaction():
                db.execute("CREATE TABLE IF NOT EXISTS google_title_binding "
                           "(account TEXT NOT NULL, calendar_id TEXT NOT NULL, binding TEXT NOT NULL, "
                           "local_path TEXT NOT NULL)")
                db.execute("CREATE TABLE IF NOT EXISTS google_title_pairs "
                           "(local_id TEXT PRIMARY KEY, remote_id TEXT NOT NULL UNIQUE, "
                           "base_title TEXT NOT NULL, base_etag TEXT NOT NULL)")
                db.execute("CREATE TABLE IF NOT EXISTS google_title_creations "
                           "(local_id TEXT PRIMARY KEY, remote_id TEXT NOT NULL UNIQUE, "
                           "preview TEXT NOT NULL, outcome TEXT NOT NULL)")
                rows = db.execute("SELECT * FROM google_title_binding").fetchall()
                binding = (agenda.account_subject, agenda.calendar_id, agenda._binding,
                           os.path.normcase(os.fspath(local_path)))
                if not rows:
                    db.execute("INSERT INTO google_title_binding VALUES(?,?,?,?)", binding)
                elif len(rows) != 1 or tuple(rows[0]) != binding:
                    raise GoogleSyncStateError("The account, calendar, enrollment or local store changed.")
            yield GoogleTitleSync(GoogleSync(agenda._client(), store))
        finally:
            if store is not None:
                store.close()
            local.close()
