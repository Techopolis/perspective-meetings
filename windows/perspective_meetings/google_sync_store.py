"""Durable, opt-in Google sync state; event content here is NOT encrypted.

The UI must warn users about sensitive local calendar data. This store does not
touch local-only events. Serialize each calendar's network operations, and use
the plan/apply and begin/complete protocols below on a background worker.
"""

import json
import re
import secrets
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field

from .google_calendar import GoogleCalendar, SyncBatch, SyncCursor, _etag, _identifier

_MAX_JSON = 4 * 1024 * 1024


class GoogleSyncStateError(Exception):
    """The operation needs a new fetch or explicit user review."""


def _encoded(value):
    try:
        text = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    except (ValueError, TypeError, RecursionError):
        raise GoogleSyncStateError("Calendar data could not be stored safely.") from None
    if len(text.encode("utf-8")) > _MAX_JSON:
        raise GoogleSyncStateError("Calendar data is too large to store safely.")
    return text


@dataclass(frozen=True)
class SyncPlan:
    account: str = field(repr=False)
    calendar_id: str = field(repr=False)
    cursor: SyncCursor | None = field(repr=False)
    revision: int


class GoogleSyncStore:
    """SQLite state keyed by a caller-controlled, stable account and calendar ID."""

    def __init__(self, path):
        self._db = sqlite3.connect(path)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.executescript("""
            CREATE TABLE IF NOT EXISTS google_sync_calendars (
                account TEXT NOT NULL, calendar_id TEXT NOT NULL, cursor TEXT,
                needs_full INTEGER NOT NULL DEFAULT 1, revision INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY(account, calendar_id)
            );
            CREATE TABLE IF NOT EXISTS google_sync_events (
                account TEXT NOT NULL, calendar_id TEXT NOT NULL, event_id TEXT NOT NULL,
                etag TEXT, body TEXT NOT NULL,
                PRIMARY KEY(account, calendar_id, event_id),
                FOREIGN KEY(account, calendar_id) REFERENCES google_sync_calendars
                    ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS google_sync_pending (
                account TEXT NOT NULL, calendar_id TEXT NOT NULL, event_id TEXT NOT NULL,
                operation TEXT NOT NULL, state TEXT NOT NULL, base_etag TEXT,
                base_body TEXT, changes TEXT, observed_after_send INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY(account, calendar_id, event_id),
                FOREIGN KEY(account, calendar_id) REFERENCES google_sync_calendars
                    ON DELETE CASCADE
            );
        """)

    def close(self):
        self._db.close()

    def remove_account(self, account):
        """Remove cached calendars for one account, but never discard pending writes."""
        _identifier(account)
        with self._transaction():
            if self._db.execute(
                "SELECT 1 FROM google_sync_pending WHERE account=? LIMIT 1", (account,)
            ).fetchone():
                raise GoogleSyncStateError("Resolve pending changes before removing this account's cache.")
            self._db.execute("DELETE FROM google_sync_calendars WHERE account=?", (account,))

    @contextmanager
    def _transaction(self):
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self._db.commit()
        except BaseException:
            self._db.rollback()
            raise

    def _ensure(self, account, calendar_id):
        _identifier(account)
        _identifier(calendar_id)
        self._db.execute(
            "INSERT OR IGNORE INTO google_sync_calendars(account, calendar_id) VALUES (?, ?)",
            (account, calendar_id),
        )

    def _row(self, account, calendar_id):
        return self._db.execute(
            "SELECT cursor, needs_full, revision FROM google_sync_calendars "
            "WHERE account=? AND calendar_id=?", (account, calendar_id),
        ).fetchone()

    def _bump(self, account, calendar_id):
        self._db.execute(
            "UPDATE google_sync_calendars SET revision=revision+1 WHERE account=? AND calendar_id=?",
            (account, calendar_id),
        )

    def plan(self, account, calendar_id):
        """Capture a cursor and revision before calling GoogleCalendar.sync(plan.cursor)."""
        with self._transaction():
            self._ensure(account, calendar_id)
            row = self._row(account, calendar_id)
            cursor = None if row["needs_full"] else SyncCursor(calendar_id, row["cursor"])
            return SyncPlan(account, calendar_id, cursor, row["revision"])

    def _check_plan(self, plan):
        if not isinstance(plan, SyncPlan):
            raise GoogleSyncStateError("A valid sync plan is required.")
        row = self._row(plan.account, plan.calendar_id)
        cursor = None if row is None or row["needs_full"] else row["cursor"]
        expected = None if plan.cursor is None else plan.cursor.token
        if not row or row["revision"] != plan.revision or cursor != expected:
            raise GoogleSyncStateError("Calendar state changed during sync; fetch again.")

    def mark_sync_expired(self, plan):
        """On GoogleSyncExpired, request a full fetch without discarding any data."""
        with self._transaction():
            self._check_plan(plan)
            self._db.execute(
                "UPDATE google_sync_calendars SET needs_full=1, revision=revision+1 "
                "WHERE account=? AND calendar_id=?", (plan.account, plan.calendar_id),
            )

    def apply(self, plan, batch):
        """Atomically apply a complete provider batch and advance its cursor."""
        if (not isinstance(batch, SyncBatch) or batch.calendar_id != plan.calendar_id
                or batch.cursor.calendar_id != plan.calendar_id or batch.previous_cursor != plan.cursor
                or batch.full != (plan.cursor is None)
                or not isinstance(batch.cursor.token, str) or not batch.cursor.token
                or len(batch.cursor.token) > 8192):
            raise GoogleSyncStateError("The completed sync batch does not match the plan.")
        prepared = []
        seen = set()
        for event in batch.items:
            if not isinstance(event, dict):
                raise GoogleSyncStateError("Google returned an invalid event.")
            event_id = event.get("id")
            try:
                _identifier(event_id)
            except ValueError:
                raise GoogleSyncStateError("Google returned an event without a valid ID.") from None
            if event_id in seen:
                raise GoogleSyncStateError("Google returned duplicate event IDs.")
            seen.add(event_id)
            etag = event.get("etag")
            if event.get("status") != "cancelled":
                try:
                    _etag(etag)
                except ValueError:
                    raise GoogleSyncStateError("Google returned an event without a version.") from None
            prepared.append((plan.account, plan.calendar_id, event_id, etag, _encoded(event)))

        with self._transaction():
            self._check_plan(plan)
            if batch.full:
                self._db.execute("DELETE FROM google_sync_events WHERE account=? AND calendar_id=?",
                                 (plan.account, plan.calendar_id))
            self._db.executemany(
                "INSERT INTO google_sync_events(account,calendar_id,event_id,etag,body) VALUES(?,?,?,?,?) "
                "ON CONFLICT(account,calendar_id,event_id) DO UPDATE SET etag=excluded.etag,body=excluded.body",
                prepared,
            )
            pending = self._db.execute(
                "SELECT event_id, operation, base_etag FROM google_sync_pending "
                "WHERE account=? AND calendar_id=? AND state='queued'",
                (plan.account, plan.calendar_id),
            ).fetchall()
            for item in pending:
                remote = self._event_row(plan.account, plan.calendar_id, item["event_id"])
                if item["operation"] == "create":
                    conflict = remote is not None
                else:
                    conflict = (remote is None or remote["etag"] != item["base_etag"]
                                or json.loads(remote["body"]).get("status") == "cancelled")
                if conflict:
                    self._db.execute(
                        "UPDATE google_sync_pending SET state='conflict' "
                        "WHERE account=? AND calendar_id=? AND event_id=?",
                        (plan.account, plan.calendar_id, item["event_id"]),
                    )
            self._db.execute(
                "UPDATE google_sync_pending SET observed_after_send=1 "
                "WHERE account=? AND calendar_id=? AND state='uncertain'",
                (plan.account, plan.calendar_id),
            )
            self._db.execute(
                "UPDATE google_sync_calendars SET cursor=?,needs_full=0,revision=revision+1 "
                "WHERE account=? AND calendar_id=?",
                (batch.cursor.token, plan.account, plan.calendar_id),
            )

    def _event_row(self, account, calendar_id, event_id):
        return self._db.execute(
            "SELECT etag,body FROM google_sync_events WHERE account=? AND calendar_id=? AND event_id=?",
            (account, calendar_id, event_id),
        ).fetchone()

    def events(self, account, calendar_id):
        rows = self._db.execute(
            "SELECT body FROM google_sync_events WHERE account=? AND calendar_id=?",
            (account, calendar_id),
        )
        return tuple(json.loads(row["body"]) for row in rows)

    def pending(self, account, calendar_id):
        rows = self._db.execute(
            "SELECT event_id,operation,state,base_etag,base_body,changes,observed_after_send "
            "FROM google_sync_pending "
            "WHERE account=? AND calendar_id=?", (account, calendar_id),
        )
        result = []
        for row in rows:
            item = dict(row)
            for key in ("base_body", "changes"):
                if item[key] is not None:
                    item[key] = json.loads(item[key])
            result.append(item)
        return tuple(result)

    def queue(self, account, calendar_id, operation, *, event_id=None, changes=None):
        """Stage a change without network I/O; create IDs are durable before POST."""
        if operation not in {"create", "update", "delete"}:
            raise ValueError("Choose create, update, or delete.")
        if operation == "create":
            event_id = event_id or secrets.token_hex(16)
            if not isinstance(event_id, str) or not re.fullmatch(r"[0-9a-v]{5,1024}", event_id):
                raise ValueError("Invalid Google event ID.")
        _identifier(event_id)
        if operation != "delete":
            GoogleCalendar._check_changes(changes, create=operation == "create")
        elif changes is not None:
            raise ValueError("Deletion cannot contain event changes.")
        encoded = None if changes is None else _encoded(changes)
        with self._transaction():
            self._ensure(account, calendar_id)
            calendar = self._row(account, calendar_id)
            if calendar["needs_full"]:
                raise GoogleSyncStateError("Complete a full Google sync before staging changes.")
            if self._db.execute(
                "SELECT 1 FROM google_sync_pending WHERE account=? AND calendar_id=? AND event_id=?",
                (account, calendar_id, event_id),
            ).fetchone():
                raise GoogleSyncStateError("Resolve the existing pending change first.")
            remote = self._event_row(account, calendar_id, event_id)
            if operation == "create":
                if remote is not None:
                    raise GoogleSyncStateError("That Google event ID is already in use.")
                base_etag, base_body = None, None
            else:
                if not remote or json.loads(remote["body"]).get("status") == "cancelled":
                    raise GoogleSyncStateError("Reload the event before changing it.")
                base_etag, base_body = _etag(remote["etag"]), remote["body"]
            self._db.execute(
                "INSERT INTO google_sync_pending"
                "(account,calendar_id,event_id,operation,state,base_etag,base_body,changes) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (account, calendar_id, event_id, operation, "queued", base_etag, base_body, encoded),
            )
            self._bump(account, calendar_id)
        return event_id

    def begin_write(self, account, calendar_id, event_id):
        """Mark uncertain BEFORE network I/O; a crash can never trigger an automatic retry."""
        with self._transaction():
            row = self._db.execute(
                "SELECT state FROM google_sync_pending WHERE account=? AND calendar_id=? AND event_id=?",
                (account, calendar_id, event_id),
            ).fetchone()
            if not row or row["state"] != "queued" or self._row(account, calendar_id)["needs_full"]:
                raise GoogleSyncStateError("This change needs sync or review before sending.")
            self._db.execute(
                "UPDATE google_sync_pending SET state='uncertain' WHERE account=? AND calendar_id=? AND event_id=?",
                (account, calendar_id, event_id),
            )
            self._bump(account, calendar_id)

    def mark_conflict(self, account, calendar_id, event_id):
        """Record a definitive precondition failure after begin_write."""
        with self._transaction():
            updated = self._db.execute(
                "UPDATE google_sync_pending SET state='conflict' "
                "WHERE account=? AND calendar_id=? AND event_id=? AND state='uncertain'",
                (account, calendar_id, event_id),
            )
            if updated.rowcount != 1:
                raise GoogleSyncStateError("No in-flight change to mark as conflicting.")
            self._db.execute(
                "UPDATE google_sync_calendars SET needs_full=1,revision=revision+1 "
                "WHERE account=? AND calendar_id=?", (account, calendar_id),
            )

    def complete_write(self, account, calendar_id, event_id, response=None):
        """Record a confirmed server response atomically; deletion uses response=None."""
        with self._transaction():
            row = self._db.execute(
                "SELECT operation,state FROM google_sync_pending WHERE account=? AND calendar_id=? AND event_id=?",
                (account, calendar_id, event_id),
            ).fetchone()
            if not row or row["state"] != "uncertain":
                raise GoogleSyncStateError("No in-flight change to complete.")
            if row["operation"] == "delete":
                if response not in (None, {}):
                    raise GoogleSyncStateError("Invalid deletion response.")
                response = {"id": event_id, "status": "cancelled"}
            if not isinstance(response, dict) or response.get("id") != event_id:
                raise GoogleSyncStateError("The server response did not identify the changed event.")
            etag = response.get("etag")
            if row["operation"] != "delete":
                try:
                    _etag(etag)
                except ValueError:
                    raise GoogleSyncStateError("The server response has no event version.") from None
            self._db.execute(
                "INSERT INTO google_sync_events VALUES(?,?,?,?,?) "
                "ON CONFLICT(account,calendar_id,event_id) DO UPDATE SET etag=excluded.etag,body=excluded.body",
                (account, calendar_id, event_id, etag, _encoded(response)),
            )
            self._db.execute(
                "DELETE FROM google_sync_pending WHERE account=? AND calendar_id=? AND event_id=?",
                (account, calendar_id, event_id),
            )
            self._bump(account, calendar_id)

    def resolve(self, account, calendar_id, event_id, *, decision, reviewed, remote_etag=None):
        """After reviewing base/local/current versions, keep remote or rebase a conflict.

        An uncertain write cannot be retried here: inspect Google and explicitly
        accept the remote result first. New edits require a fresh user action.
        """
        if reviewed is not True or decision not in {"keep_remote", "rebase_local"}:
            raise ValueError("Review the event versions and choose a resolution.")
        with self._transaction():
            row = self._db.execute(
                "SELECT operation,state,observed_after_send FROM google_sync_pending "
                "WHERE account=? AND calendar_id=? AND event_id=?",
                (account, calendar_id, event_id),
            ).fetchone()
            if not row or row["state"] not in {"conflict", "uncertain"}:
                raise GoogleSyncStateError("There is no conflicting or uncertain change to resolve.")
            if row["state"] == "uncertain" and not row["observed_after_send"]:
                raise GoogleSyncStateError("Sync and review Google data before resolving an uncertain write.")
            if self._row(account, calendar_id)["needs_full"]:
                raise GoogleSyncStateError("Complete a full Google sync before resolving this change.")
            remote = self._event_row(account, calendar_id, event_id)
            if decision == "rebase_local":
                if (row["state"] != "conflict" or row["operation"] == "create" or not remote
                        or json.loads(remote["body"]).get("status") == "cancelled"
                        or remote["etag"] != remote_etag):
                    raise GoogleSyncStateError("Reload the current event; this change cannot be rebased.")
                _etag(remote_etag)
                self._db.execute(
                    "UPDATE google_sync_pending SET state='queued',base_etag=?,base_body=? "
                    "WHERE account=? AND calendar_id=? AND event_id=?",
                    (remote_etag, remote["body"], account, calendar_id, event_id),
                )
            else:
                self._db.execute(
                    "DELETE FROM google_sync_pending WHERE account=? AND calendar_id=? AND event_id=?",
                    (account, calendar_id, event_id),
                )
            self._bump(account, calendar_id)
