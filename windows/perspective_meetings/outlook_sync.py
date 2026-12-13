"""Explicit subject and time synchronization between paired calendar events.

The caller owns the CalendarStore and OutlookClient exclusively during each operation.
Binding and each update require a separate reviewed preview. No links, reminders,
or other event properties are sent. There is deliberately no create, delete,
import, automatic retry, or automatic recovery from an uncertain write.
The journal contains identifiers and keyed fingerprints, not event contents.
Keep it with the local calendar and protect it as private application data.

Pull additionally requires a trusted, complete Outlook details reader. Its
``read(account_id, event_id)`` returns RemoteDetails from one authoritative
version of the primary-calendar event. ``fields`` must include every stable
property other than ID, ETag, subject, start, end and volatile server metadata,
including complete attachment and extension collections. Omitted properties,
pagination, partial permissions, or incomplete expansions must raise rather
than return a result. The reader must not log event contents.
"""

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .calendar_store import validate_event
from .outlook import EventSnapshot


class SyncError(Exception):
    """A sanitized sync failure; do not retry an uncertain operation."""


@dataclass(frozen=True, repr=False)
class BindPreview:
    account_id: tuple
    local_id: str
    remote_id: str
    zone: str
    local: dict = field(repr=False)
    remote: EventSnapshot = field(repr=False)


@dataclass(frozen=True, repr=False)
class UpdatePreview:
    token: str
    account_id: tuple
    local_id: str
    remote_id: str
    old_subject: str
    new_subject: str
    zone: str
    old_start: datetime
    old_end: datetime
    new_start: datetime
    new_end: datetime


@dataclass(frozen=True, repr=False)
class ResolutionPreview:
    token: str
    account_id: tuple
    local_id: str
    remote_id: str
    zone: str
    outcome: str
    local_subject: str
    local_start: datetime
    local_end: datetime
    remote: EventSnapshot


@dataclass(frozen=True, repr=False)
class RemoteDetails:
    account_id: tuple
    event_id: str
    etag: str
    fields: dict = field(repr=False)


@dataclass(frozen=True, repr=False)
class PullSetupPreview:
    account_id: tuple
    local_id: str
    remote_id: str
    zone: str
    local: dict
    remote: EventSnapshot
    details: RemoteDetails


@dataclass(frozen=True, repr=False)
class PullPreview:
    token: str
    account_id: tuple
    local_id: str
    remote_id: str
    zone: str
    old_subject: str
    new_subject: str
    old_start: datetime
    old_end: datetime
    new_start: datetime
    new_end: datetime


class OutlookSync:
    """Journaled, manually initiated synchronization for already-matching events.

    ``store`` is CalendarStore and ``client`` is an authorized OutlookClient.
    The journal must be durable and retained across restarts. The supplied IANA
    zone must describe the local event's intended wall times; ambiguous or
    nonexistent times are rejected. A caller must display the entire returned
    preview and obtain explicit consent before calling bind/apply.
    """

    _APP_ID = 0x504D5359

    _DETAIL_FIELDS = frozenset({
        "body", "bodyPreview", "location", "locations", "categories", "sensitivity",
        "showAs", "isReminderOn", "reminderMinutesBeforeStart", "responseRequested",
        "allowNewTimeProposals", "hideAttendees", "isOnlineMeeting", "onlineMeeting",
        "onlineMeetingProvider", "organizer", "attendees", "attachments", "extensions",
        "recurrence", "type", "isAllDay", "isOrganizer", "isCancelled",
        "originalStartTimeZone", "originalEndTimeZone",
    })

    def __init__(self, store, client, journal_path, *, details_reader=None):
        self.store, self.client = store, client
        self.details_reader = details_reader
        path = Path(journal_path)
        if str(journal_path) == ":memory:" or path.resolve() == Path(store.path).resolve():
            raise SyncError("A separate file-backed sync journal is required.")
        self._store_path = str(Path(store.path).resolve())
        self._journal_path = str(path.resolve())
        self._db = None
        try:
            # Do not silently adopt or overwrite an unrelated SQLite file.
            created = False
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                pass
            else:
                os.close(fd)
                created = True
            self._db = sqlite3.connect(path, isolation_level=None, timeout=5)
            self._db.execute("PRAGMA synchronous=FULL")
            self._db.execute("PRAGMA foreign_keys=ON")
            if created:
                with self._transaction():
                    self._db.execute(f"PRAGMA application_id={self._APP_ID}")
                    self._db.execute("PRAGMA user_version=3")
                    self._db.execute("CREATE TABLE meta (key BLOB NOT NULL)")
                    self._db.execute("INSERT INTO meta VALUES (?)", (secrets.token_bytes(32),))
                    self._db.execute(
                        """CREATE TABLE binding (
                            id INTEGER PRIMARY KEY, account BLOB NOT NULL, local_id BLOB NOT NULL UNIQUE,
                            remote_id BLOB NOT NULL, zone BLOB NOT NULL, local_other BLOB NOT NULL,
                            subject BLOB NOT NULL, remote BLOB NOT NULL,
                            UNIQUE(account, remote_id))"""
                    )
                    self._db.execute(
                        """CREATE TABLE operation (
                            token TEXT PRIMARY KEY, binding_id INTEGER NOT NULL REFERENCES binding(id),
                            state TEXT NOT NULL CHECK(state IN ('ready','inflight','done','cancelled')),
                            local BLOB NOT NULL, remote BLOB NOT NULL, new_subject BLOB NOT NULL,
                            remote_fixed BLOB, old_etag BLOB)"""
                    )
                    self._db.execute(
                        "CREATE UNIQUE INDEX one_active ON operation(binding_id) "
                        "WHERE state IN ('ready','inflight')"
                    )
                    self._create_pull_schema()
            if (self._db.execute("PRAGMA application_id").fetchone()[0] != self._APP_ID
                    or self._db.execute("PRAGMA user_version").fetchone()[0] not in (1, 2, 3)
                    or self._db.execute("PRAGMA quick_check").fetchall() != [("ok",)]):
                raise SyncError("The sync journal is invalid or unsupported.")
            if self._db.execute("PRAGMA user_version").fetchone()[0] == 1:
                with self._transaction():
                    self._db.execute("ALTER TABLE operation ADD COLUMN remote_fixed BLOB")
                    self._db.execute("ALTER TABLE operation ADD COLUMN old_etag BLOB")
                    self._db.execute("PRAGMA user_version=2")
            if self._db.execute("PRAGMA user_version").fetchone()[0] == 2:
                with self._transaction():
                    self._create_pull_schema()
                    self._db.execute("PRAGMA user_version=3")
            keys = self._db.execute("SELECT key FROM meta").fetchall()
            if len(keys) != 1 or not isinstance(keys[0][0], bytes) or len(keys[0][0]) != 32:
                raise SyncError("The sync journal is invalid or unsupported.")
            self._key = keys[0][0]
            self._db.execute("SELECT id, account, local_id, remote_id, zone, local_other, "
                             "subject, remote FROM binding LIMIT 0")
            self._db.execute("SELECT token, binding_id, state, local, remote, new_subject, "
                             "remote_fixed, old_etag "
                             "FROM operation LIMIT 0")
            self._db.execute("SELECT binding_id, fields FROM pull_guard LIMIT 0")
            self._db.execute("SELECT token,binding_id,state,local,remote,desired,fields "
                             "FROM pull_operation LIMIT 0")
        except SyncError:
            self.close()
            raise
        except (OSError, sqlite3.Error, ValueError):
            self.close()
            raise SyncError("The sync journal could not be opened safely.") from None

    def _create_pull_schema(self):
        self._db.execute(
            "CREATE TABLE pull_guard (binding_id INTEGER PRIMARY KEY REFERENCES binding(id), "
            "fields BLOB NOT NULL)"
        )
        self._db.execute(
            "CREATE TABLE pull_operation (token TEXT PRIMARY KEY, binding_id INTEGER NOT NULL "
            "REFERENCES binding(id), state TEXT NOT NULL CHECK(state IN ('ready','done','cancelled')), "
            "local BLOB NOT NULL, remote BLOB NOT NULL, desired BLOB NOT NULL, fields BLOB NOT NULL)"
        )
        self._db.execute(
            "CREATE UNIQUE INDEX one_ready_pull ON pull_operation(binding_id) WHERE state='ready'"
        )

    def close(self):
        if self._db is not None:
            self._db.close()
            self._db = None

    def _transaction(self):
        from contextlib import contextmanager

        @contextmanager
        def transaction():
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield
                self._db.commit()
            except BaseException:
                self._db.rollback()
                raise
        return transaction()

    def _digest(self, value):
        data = json.dumps(value, sort_keys=True, ensure_ascii=True,
                          separators=(",", ":")).encode("utf-8")
        return hmac.digest(self._key, data, hashlib.sha256)

    def _account(self):
        account = getattr(self.client, "account", None)
        value = account.get("home_account_id") if isinstance(account, dict) else None
        client_id = getattr(self.client, "client_id", None)
        if (getattr(self.client, "app", None) is None
                or getattr(self.client, "write_authorized", None) is not True
                or not isinstance(value, str) or not value
                or not isinstance(client_id, str) or not client_id):
            raise SyncError("Connect the account and explicitly authorize Outlook writes first.")
        return value, client_id

    def _local(self, local_id):
        try:
            event = self.store.get_event(local_id)
            if (not isinstance(local_id, str) or not local_id or event["id"] != local_id
                    or event["series_id"] is not None or event["occurrence_index"] is not None
                    or event["recurrence_frequency"] is not None
                    or event["recurrence_interval"] is not None
                    or event["occurrence_count"] is not None):
                raise ValueError
            title = event["title"]
            if (validate_event(title, event["date"], event["start"], event["end"],
                               event["overnight"])[0] != title
                    or len(title) > 255 or any(ord(c) < 32 or ord(c) == 127 for c in title)):
                raise ValueError
            return event
        except (ValueError, KeyError, TypeError):
            raise SyncError("The local event is missing or unsupported.") from None

    def _remote(self, remote_id, account):
        try:
            event = self.client.get_event_for_edit(remote_id)
        except Exception:  # noqa: BLE001 - prevent provider errors exposing private data
            raise SyncError("The Outlook event could not be safely read.") from None
        if (not isinstance(event, EventSnapshot) or event.event_id != remote_id
                or event.account_id != account[0] or self._account() != account
                or not isinstance(event.etag, str)
                or not re.fullmatch(r'(?:W/)?"[\x21\x23-\x7e]*"', event.etag)
                or len(event.etag) > 1024
                or type(event.attendee_count) is not int or event.attendee_count != 0
                or event.is_online_meeting is not False
                or event.original_start_timezone != "UTC"
                or event.original_end_timezone != "UTC"
                or not isinstance(event.subject, str)):
            raise SyncError("The Outlook event is unsupported or the account changed.")
        return event

    @staticmethod
    def _remote_data(event):
        return list(vars(event).values())

    @staticmethod
    def _other(event):
        return {key: value for key, value in event.items() if key != "title"}

    @staticmethod
    def _times(event, zone):
        try:
            if not isinstance(zone, str) or not zone:
                raise ValueError
            tz = ZoneInfo(zone)
            start = datetime.fromisoformat(event["date"] + "T" + event["start"])
            end = datetime.fromisoformat(event["date"] + "T" + event["end"])
            if event["overnight"]:
                end += timedelta(days=1)
            instants = []
            for value in (start, end):
                first, second = (value.replace(tzinfo=tz, fold=fold) for fold in (0, 1))
                if (first.utcoffset() != second.utcoffset()
                        or first.astimezone(timezone.utc).astimezone(tz).replace(tzinfo=None) != value):
                    raise ValueError
                instants.append(first.astimezone(timezone.utc))
            if instants[0] >= instants[1]:
                raise ValueError
            return tuple(instants)
        except (ValueError, TypeError, OverflowError, ZoneInfoNotFoundError, KeyError):
            raise SyncError("Local event times or time zone are unsupported.") from None

    @staticmethod
    def _remote_times(remote):
        try:
            values = tuple(datetime.fromisoformat(value) for value in (remote.start, remote.end))
            if any(value.tzinfo is not None for value in values) or values[0] >= values[1]:
                raise ValueError
            return tuple(value.replace(tzinfo=timezone.utc) for value in values)
        except (ValueError, TypeError, OverflowError):
            raise SyncError("Outlook event times are unsupported.") from None

    def _times_match(self, event, remote, zone):
        try:
            return self._times(event, zone) == self._remote_times(remote)
        except SyncError:
            return False

    def _baseline_other(self, event, remote, zone):
        """Reconstruct the original local wall times from the bound UTC event."""
        try:
            start, end = (item.astimezone(ZoneInfo(zone)) for item in self._remote_times(remote))
            if any(value.second or value.microsecond for value in (start, end)):
                raise ValueError
            days = (end.date() - start.date()).days
            if days not in (0, 1):
                raise ValueError
            baseline = dict(event, date=start.date().isoformat(),
                            start=start.strftime("%H:%M"), end=end.strftime("%H:%M"),
                            overnight=bool(days))
            validate_event(baseline["title"], baseline["date"], baseline["start"],
                           baseline["end"], baseline["overnight"])
            if not self._times_match(baseline, remote, zone):
                raise ValueError
            return self._other(baseline)
        except (ValueError, TypeError, OverflowError, ZoneInfoNotFoundError):
            raise SyncError("The bound event times cannot be safely reconstructed.") from None

    @staticmethod
    def _remote_fixed(remote):
        return {key: value for key, value in vars(remote).items()
                if key not in ("etag", "subject", "start", "end")}

    def _details(self, account, remote):
        if self.details_reader is None:
            raise SyncError("A complete Outlook details reader is required for pull.")
        try:
            details = self.details_reader.read(account, remote.event_id)
            if (not isinstance(details, RemoteDetails) or details.account_id != account
                    or details.event_id != remote.event_id or details.etag != remote.etag
                    or self._account() != account or not isinstance(details.fields, dict)
                    or not self._DETAIL_FIELDS <= details.fields.keys()
                    or any(key in details.fields for key in
                           ("id", "@odata.etag", "subject", "start", "end"))
                    or details.fields["type"] != "singleInstance"
                    or details.fields["recurrence"] is not None
                    or details.fields["isAllDay"] is not False
                    or details.fields["isOrganizer"] is not True
                    or details.fields["isCancelled"] is not False
                    or details.fields["isOnlineMeeting"] is not False
                    or details.fields["attendees"] != []
                    or details.fields["originalStartTimeZone"] != "UTC"
                    or details.fields["originalEndTimeZone"] != "UTC"
                    or not isinstance(details.fields["attachments"], list)
                    or not isinstance(details.fields["extensions"], list)
                    or not isinstance(details.fields["body"], dict)
                    or details.fields["body"].get("contentType") not in ("text", "html")
                    or not isinstance(details.fields["body"].get("content"), str)
                    or not isinstance(details.fields["bodyPreview"], str)
                    or not isinstance(details.fields["location"], dict)
                    or not isinstance(details.fields["locations"], list)
                    or not all(isinstance(item, dict) for item in details.fields["locations"])
                    or not isinstance(details.fields["categories"], list)
                    or not all(isinstance(item, str) for item in details.fields["categories"])
                    or details.fields["sensitivity"] not in ("normal", "personal", "private", "confidential")
                    or details.fields["showAs"] not in
                    ("free", "tentative", "busy", "oof", "workingElsewhere", "unknown")
                    or type(details.fields["isReminderOn"]) is not bool
                    or type(details.fields["reminderMinutesBeforeStart"]) is not int
                    or details.fields["reminderMinutesBeforeStart"] < 0
                    or type(details.fields["responseRequested"]) is not bool
                    or type(details.fields["allowNewTimeProposals"]) is not bool
                    or type(details.fields["hideAttendees"]) is not bool
                    or not isinstance(details.fields["onlineMeetingProvider"], str)
                    or not isinstance(details.fields["organizer"], dict)
                    or not all(isinstance(item, dict) for item in details.fields["attachments"])
                    or not all(isinstance(item, dict) for item in details.fields["extensions"])):
                raise ValueError
            encoded = json.dumps(details.fields, sort_keys=True, ensure_ascii=True,
                                 separators=(",", ":"), allow_nan=False).encode("utf-8")
            if len(encoded) > 2 * 1024 * 1024 or b"@odata.nextLink" in encoded:
                raise ValueError
            # Freeze provider-owned mutable dictionaries for a reliable preview.
            return RemoteDetails(account, remote.event_id, remote.etag, json.loads(encoded))
        except Exception:  # noqa: BLE001 - provider errors may contain private event data
            raise SyncError("Outlook event details are incomplete, changed, or unsupported.") from None

    def _pull_local(self, local, remote, zone):
        try:
            start, end = (instant.astimezone(ZoneInfo(zone)) for instant in self._remote_times(remote))
            if any(value.second or value.microsecond for value in (start, end)):
                raise ValueError
            days = (end.date() - start.date()).days
            if days not in (0, 1):
                raise ValueError
            result = dict(local, title=remote.subject, date=start.date().isoformat(),
                          start=start.strftime("%H:%M"), end=end.strftime("%H:%M"),
                          overnight=bool(days))
            if (validate_event(result["title"], result["date"], result["start"], result["end"],
                               result["overnight"])[0] != result["title"]
                    or len(result["title"]) > 255
                    or any(ord(char) < 32 or ord(char) == 127 for char in result["title"])
                    or self._times(result, zone) != self._remote_times(remote)):
                raise ValueError
            return result
        except (ValueError, TypeError, OverflowError, ZoneInfoNotFoundError):
            raise SyncError("Outlook title or times cannot be represented safely locally.") from None

    def _no_active(self, db, binding_id, *, prefix=""):
        if (db.execute(f"SELECT 1 FROM {prefix}operation WHERE binding_id=? "
                       "AND state IN ('ready','inflight')", (binding_id,)).fetchone()
                or db.execute(f"SELECT 1 FROM {prefix}pull_operation WHERE binding_id=? "
                              "AND state='ready'", (binding_id,)).fetchone()):
            raise SyncError("A preview or uncertain operation already exists for this binding.")

    def preview_pull_setup(self, local_id, remote_id, *, zone):
        """Preview enabling pull only while the original binding remains unchanged."""
        try:
            account = self._account()
            binding_id, other, subject, remote_hash = self._binding(account, local_id, remote_id, zone)
            self._no_active(self._db, binding_id)
            local = self._local(local_id)
            remote = self._remote(remote_id, account)
            details = self._details(account, remote)
            if (self._digest(self._other(local)) != other or self._digest(local["title"]) != subject
                    or self._digest(self._remote_data(remote)) != remote_hash
                    or not self._times_match(local, remote, zone)):
                raise SyncError("The binding changed; pull cannot be enabled safely.")
            return PullSetupPreview(account, local_id, remote_id, zone, local, remote, details)
        except sqlite3.Error:
            raise SyncError("Pull setup could not be reviewed.") from None

    def enable_pull(self, preview, *, confirmed=False):
        """Save the reviewed unsupported-field baseline; no calendar is changed."""
        if not isinstance(preview, PullSetupPreview) or confirmed is not True:
            raise SyncError("Review and confirm pull setup first.")
        current = self.preview_pull_setup(preview.local_id, preview.remote_id, zone=preview.zone)
        if current != preview:
            raise SyncError("Pull setup changed; review it again.")
        try:
            binding_id, _, _, baseline = self._binding(
                current.account_id, current.local_id, current.remote_id, current.zone)
            with self._transaction():
                self._no_active(self._db, binding_id)
                if self._db.execute("SELECT remote FROM binding WHERE id=?", (binding_id,)).fetchone() != (
                        baseline,):
                    raise SyncError("The binding changed; review pull setup again.")
                fields = self._digest(current.details.fields)
                existing = self._db.execute(
                    "SELECT fields FROM pull_guard WHERE binding_id=?", (binding_id,),
                ).fetchone()
                if existing is None:
                    self._db.execute("INSERT INTO pull_guard VALUES (?,?)", (binding_id, fields))
                elif existing[0] != fields:
                    raise SyncError("The unsupported-field baseline differs; pull remains disabled.")
        except sqlite3.Error:
            raise SyncError("Pull setup could not be saved.") from None

    def preview_bind(self, local_id, remote_id, *, zone):
        """Read both events for an explicit, no-write binding preview."""
        account = self._account()
        local = self._local(local_id)
        remote = self._remote(remote_id, account)
        if (not isinstance(zone, str) or not zone or local["title"] != remote.subject
                or not self._times_match(local, remote, zone)):
            raise SyncError("Events must have matching subjects and unambiguous times.")
        return BindPreview(account, local_id, remote_id, zone, local, remote)

    def bind(self, preview, *, confirmed=False):
        """Bind matching events after explicit review; never modify either event."""
        if not isinstance(preview, BindPreview) or confirmed is not True:
            raise SyncError("Review and confirm the binding preview first.")
        current = self.preview_bind(preview.local_id, preview.remote_id, zone=preview.zone)
        if current != preview:
            raise SyncError("The events or account changed; review a new preview.")
        try:
            with self._transaction():
                self._db.execute(
                    "INSERT INTO binding(account,local_id,remote_id,zone,local_other,subject,remote) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (self._digest(current.account_id),
                     self._digest([self._store_path, current.local_id]),
                     self._digest(current.remote_id), self._digest(current.zone),
                     self._digest(self._other(current.local)), self._digest(current.local["title"]),
                     self._digest(self._remote_data(current.remote))),
                )
        except sqlite3.IntegrityError:
            raise SyncError("An event is already bound; no binding was changed.") from None
        except sqlite3.Error:
            raise SyncError("The binding could not be saved.") from None

    def _binding(self, account, local_id, remote_id, zone):
        row = self._db.execute(
            "SELECT id,local_other,subject,remote FROM binding "
            "WHERE account=? AND local_id=? AND remote_id=? AND zone=?",
            tuple(self._digest(value) for value in
                  (account, [self._store_path, local_id], remote_id, zone)),
        ).fetchone()
        if row is None:
            raise SyncError("No matching account, event, and time-zone binding exists.")
        return row

    def _pull_values(self, account, local_id, remote_id, zone):
        binding_id, other, subject, baseline_remote = self._binding(account, local_id, remote_id, zone)
        guard = self._db.execute("SELECT fields FROM pull_guard WHERE binding_id=?",
                                 (binding_id,)).fetchone()
        if guard is None:
            raise SyncError("Review and enable pull while the binding is unchanged first.")
        local = self._local(local_id)
        remote = self._remote(remote_id, account)
        details = self._details(account, remote)
        if (self._digest(self._other(local)) != other or self._digest(local["title"]) != subject
                or self._digest(details.fields) != guard[0]):
            raise SyncError("Local event or unsupported Outlook properties changed; pull is blocked.")
        desired = self._pull_local(local, remote, zone)
        if (self._digest(self._remote_data(remote)) == baseline_remote or desired == local):
            raise SyncError("There is no supported Outlook title or time change to pull.")
        return binding_id, local, remote, details, desired

    def preview_pull(self, local_id, remote_id, *, zone):
        """Preview a paired Outlook title/time change without modifying either calendar."""
        try:
            account = self._account()
            binding_id, local, remote, details, desired = self._pull_values(
                account, local_id, remote_id, zone)
            token = secrets.token_urlsafe(32)
            with self._transaction():
                self._no_active(self._db, binding_id)
                self._db.execute(
                    "INSERT INTO pull_operation VALUES (?,?, 'ready',?,?,?,?)",
                    (token, binding_id, self._digest(local), self._digest(self._remote_data(remote)),
                     self._digest(desired), self._digest(details.fields)),
                )
            return PullPreview(token, account, local_id, remote_id, zone, local["title"],
                               desired["title"], *self._times(local, zone),
                               *self._remote_times(remote))
        except sqlite3.IntegrityError:
            raise SyncError("A pull preview already exists for this binding.") from None
        except sqlite3.Error:
            raise SyncError("The pull preview could not be saved.") from None

    def discard_pull_ready(self, local_id, remote_id, *, zone, confirmed=False):
        """Discard an unexecuted pull preview, including after a restart."""
        if confirmed is not True:
            raise SyncError("Confirm discarding the pull preview first.")
        try:
            binding_id, *_ = self._binding(self._account(), local_id, remote_id, zone)
            with self._transaction():
                if self._db.execute(
                    "UPDATE pull_operation SET state='cancelled' WHERE binding_id=? AND state='ready'",
                    (binding_id,),
                ).rowcount != 1:
                    raise SyncError("There is no pull preview to discard.")
        except sqlite3.Error:
            raise SyncError("The pull preview could not be discarded.") from None

    def apply_pull(self, preview, *, confirmed=False):
        """Atomically update the local event and journal after explicit confirmation.

        Both SQLite files must use DELETE rollback journals and FULL synchronous
        mode; multi-database atomic commit requires a supporting local filesystem.
        Reminder rows and lead times are preserved. A date or start-time
        change resets reminder state and snooze, as CalendarStore.edit_event does.
        """
        if not isinstance(preview, PullPreview) or confirmed is not True:
            raise SyncError("Review and confirm the pull preview first.")
        db = self.store._db
        attached = False
        begun = False
        try:
            if db.in_transaction:
                raise SyncError("The local calendar is busy.")
            main_path = db.execute("PRAGMA database_list").fetchone()[2]
            if (not main_path or Path(main_path).resolve() != Path(self._store_path)
                    or db.execute("PRAGMA main.journal_mode").fetchone()[0].lower() != "delete"
                    or db.execute("PRAGMA main.synchronous").fetchone()[0] < 2):
                raise SyncError("Pull requires durable rollback-journal SQLite databases.")
            db.execute("ATTACH DATABASE ? AS sync_pull", (self._journal_path,))
            attached = True
            if (db.execute("PRAGMA sync_pull.journal_mode").fetchone()[0].lower() != "delete"
                    or db.execute("PRAGMA sync_pull.synchronous").fetchone()[0] < 2
                    or db.execute("PRAGMA sync_pull.application_id").fetchone()[0] != self._APP_ID
                    or db.execute("PRAGMA sync_pull.user_version").fetchone()[0] != 3
                    or [row[0] for row in db.execute("SELECT key FROM sync_pull.meta")] != [self._key]):
                raise SyncError("The attached sync journal is not safe or does not match.")
            db.execute("BEGIN IMMEDIATE")
            begun = True
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='trigger' "
                "AND tbl_name IN ('events','reminders') LIMIT 1"
            ).fetchone():
                raise SyncError("Local calendar triggers are unsupported for pull.")
            account = self._account()
            if account != preview.account_id:
                raise SyncError("The preview belongs to another account.")
            binding_id, local, remote, details, desired = self._pull_values(
                account, preview.local_id, preview.remote_id, preview.zone)
            expected = PullPreview(preview.token, account, preview.local_id, preview.remote_id,
                                   preview.zone, local["title"], desired["title"],
                                   *self._times(local, preview.zone), *self._remote_times(remote))
            if preview != expected:
                raise SyncError("The pull preview is stale; no local update was made.")
            row = db.execute(
                "SELECT local,remote,desired,fields FROM sync_pull.pull_operation "
                "WHERE token=? AND binding_id=? AND state='ready'",
                (preview.token, binding_id),
            ).fetchone()
            hashes = (self._digest(local), self._digest(self._remote_data(remote)),
                      self._digest(desired), self._digest(details.fields))
            if row is None or tuple(row) != hashes:
                raise SyncError("The pull preview is unavailable or stale.")
            reminders = [tuple(row) for row in db.execute(
                "SELECT id,event_id,lead_minutes,state,snooze_until,time_zone "
                "FROM reminders WHERE event_id=? ORDER BY id", (preview.local_id,),
            )]
            if db.execute(
                "UPDATE events SET title=?, event_date=?, start_time=?, end_time=?, overnight=? "
                "WHERE id=? AND title=? AND event_date=? AND start_time=? AND end_time=? "
                "AND overnight=? AND series_id IS NULL AND occurrence_index IS NULL AND meeting_link=?",
                (desired["title"], desired["date"], desired["start"], desired["end"],
                 int(desired["overnight"]), preview.local_id, local["title"], local["date"],
                 local["start"], local["end"], int(local["overnight"]), local["meeting_link"]),
            ).rowcount != 1:
                raise SyncError("The local event changed; no pull was committed.")
            if local["date"] != desired["date"] or local["start"] != desired["start"]:
                db.execute(
                    "UPDATE reminders SET state='pending', snooze_until=NULL WHERE event_id=?",
                    (preview.local_id,),
                )
                reminders = [(rid, eid, lead, "pending", None, zone)
                             for rid, eid, lead, _state, _snooze, zone in reminders]
            after_reminders = [tuple(row) for row in db.execute(
                "SELECT id,event_id,lead_minutes,state,snooze_until,time_zone "
                "FROM reminders WHERE event_id=? ORDER BY id", (preview.local_id,),
            )]
            if self._local(preview.local_id) != desired or after_reminders != reminders:
                raise SyncError("Local event or reminders changed; no pull was committed.")
            latest = self._remote(preview.remote_id, account)
            if latest != remote or self._details(account, latest) != details:
                raise SyncError("The Outlook event changed; no pull was committed.")
            baseline = self._binding(account, preview.local_id, preview.remote_id, preview.zone)[3]
            if db.execute(
                "UPDATE sync_pull.binding SET subject=?,local_other=?,remote=? "
                "WHERE id=? AND remote=?",
                (self._digest(desired["title"]), self._digest(self._other(desired)),
                 hashes[1], binding_id, baseline),
            ).rowcount != 1 or db.execute(
                "UPDATE sync_pull.pull_operation SET state='done' WHERE token=? AND state='ready'",
                (preview.token,),
            ).rowcount != 1:
                raise SyncError("The journal changed; no pull was committed.")
            db.commit()
        except sqlite3.Error:
            raise SyncError("Pull could not be safely committed; inspect the local event and "
                            "journal before retrying.") from None
        finally:
            try:
                if begun and db.in_transaction:
                    db.rollback()
                if attached:
                    db.execute("DETACH DATABASE sync_pull")
            except sqlite3.Error:
                raise SyncError("Pull cleanup failed; inspect the local event and journal "
                                "before retrying.") from None

    def preview_update(self, local_id, remote_id, *, zone):
        """Preview a local subject and/or time change; other changes conflict."""
        account = self._account()
        try:
            binding_id, other, subject, remote_hash = self._binding(account, local_id, remote_id, zone)
            local = self._local(local_id)
            remote = self._remote(remote_id, account)
            old_start, old_end = self._remote_times(remote)
            new_start, new_end = self._times(local, zone)
            if (self._digest(self._baseline_other(local, remote, zone)) != other
                    or self._digest(self._remote_data(remote)) != remote_hash
                    or self._digest(remote.subject) != subject):
                raise SyncError("An event changed outside the supported update.")
            if self._digest(local["title"]) == subject and (new_start, new_end) == (old_start, old_end):
                raise SyncError("There is no local subject or time change to synchronize.")
            token = secrets.token_urlsafe(32)
            with self._transaction():
                self._no_active(self._db, binding_id)
                self._db.execute(
                    "INSERT INTO operation(token,binding_id,state,local,remote,new_subject,"
                    "remote_fixed,old_etag) VALUES (?,?, 'ready',?,?,?,?,?)",
                    (token, binding_id, self._digest(local), remote_hash,
                     self._digest(local["title"]), self._digest(self._remote_fixed(remote)),
                     self._digest(remote.etag)),
                )
            return UpdatePreview(token, account, local_id, remote_id, remote.subject, local["title"],
                                 zone, old_start, old_end, new_start, new_end)
        except sqlite3.IntegrityError:
            raise SyncError("A preview or uncertain operation already exists for this binding.") from None
        except sqlite3.Error:
            raise SyncError("The update preview could not be saved.") from None

    def cancel(self, preview):
        """Discard an unexecuted preview, never an uncertain operation."""
        if not isinstance(preview, UpdatePreview):
            raise SyncError("Invalid preview.")
        try:
            with self._transaction():
                changed = self._db.execute(
                    "UPDATE operation SET state='cancelled' WHERE token=? AND state='ready'",
                    (preview.token,),
                ).rowcount
                if changed != 1:
                    raise SyncError("The preview is not cancellable.")
        except sqlite3.Error:
            raise SyncError("The preview could not be cancelled.") from None

    def status(self, local_id, remote_id, *, zone):
        """Return idle, ready, inflight, or pull_ready without accessing Outlook."""
        try:
            binding_id, *_ = self._binding(self._account(), local_id, remote_id, zone)
            row = self._db.execute(
                "SELECT state FROM operation WHERE binding_id=? AND state IN ('ready','inflight')",
                (binding_id,),
            ).fetchone()
            if row:
                return row[0]
            row = self._db.execute(
                "SELECT 1 FROM pull_operation WHERE binding_id=? AND state='ready'", (binding_id,),
            ).fetchone()
            return "pull_ready" if row else "idle"
        except sqlite3.Error:
            raise SyncError("The sync journal could not be read.") from None

    def discard_ready(self, local_id, remote_id, *, zone, confirmed=False):
        """Discard a never-dispatched preview after restart; inflight is immutable."""
        if confirmed is not True:
            raise SyncError("Confirm discarding the pending preview first.")
        try:
            binding_id, *_ = self._binding(self._account(), local_id, remote_id, zone)
            with self._transaction():
                changed = self._db.execute(
                    "UPDATE operation SET state='cancelled' WHERE binding_id=? AND state='ready'",
                    (binding_id,),
                ).rowcount
                if changed != 1:
                    raise SyncError("There is no safely discardable preview.")
        except sqlite3.Error:
            raise SyncError("The preview could not be discarded.") from None

    def preview_resolution(self, local_id, remote_id, *, zone):
        """Review an uncertain update without writing to either calendar.

        ``unchanged`` means Outlook currently matches the prior version;
        ``applied`` means its tracked fields match the attempted local version.
        Other outcomes remain blocked. Reviewers must also inspect Outlook for
        changes to fields not present in the Outlook event snapshot.
        """
        account = self._account()
        try:
            binding_id, _, _, baseline_remote = self._binding(account, local_id, remote_id, zone)
            row = self._db.execute(
                "SELECT token,local,remote,new_subject,remote_fixed,old_etag FROM operation "
                "WHERE binding_id=? AND state='inflight'", (binding_id,),
            ).fetchone()
            if row is None:
                raise SyncError("There is no uncertain operation to review.")
            token, local_hash, old_remote, new_subject, fixed, old_etag = row
            local = self._local(local_id)
            remote = self._remote(remote_id, account)
            starts = self._times(local, zone)
            if (self._digest(local) != local_hash or self._digest(local["title"]) != new_subject
                    or baseline_remote != old_remote):
                raise SyncError("Local event or journal changed; manual repair is required.")
            current = self._digest(self._remote_data(remote))
            if current == old_remote:
                outcome = "unchanged"
            elif (fixed is not None and old_etag is not None
                  and self._digest(self._remote_fixed(remote)) == fixed
                  and self._digest(remote.etag) != old_etag
                  and remote.subject == local["title"]
                  and self._remote_times(remote) == starts):
                outcome = "applied"
            else:
                raise SyncError("The Outlook state does not safely match either reviewed outcome.")
            return ResolutionPreview(token, account, local_id, remote_id, zone, outcome,
                                     local["title"], *starts, remote)
        except sqlite3.Error:
            raise SyncError("The uncertain operation could not be read.") from None

    def resolve(self, preview, *, checked_outlook=False, confirmed=False):
        """Record a reviewed outcome, never retrying or writing to either calendar.

        The user must inspect Outlook independently, including properties not
        shown in the snapshot, and explicitly confirm the displayed outcome.
        A later update still requires its own new preview and confirmation.
        """
        if (not isinstance(preview, ResolutionPreview) or checked_outlook is not True
                or confirmed is not True):
            raise SyncError("Check Outlook and confirm the resolution preview first.")
        try:
            self.store._db.execute("BEGIN IMMEDIATE")
        except sqlite3.Error:
            raise SyncError("The local calendar could not be locked safely.") from None
        try:
            current = self.preview_resolution(preview.local_id, preview.remote_id, zone=preview.zone)
            if current != preview:
                raise SyncError("The resolution preview is stale; review it again.")
            binding_id, _, _, old_remote = self._binding(
                current.account_id, current.local_id, current.remote_id, current.zone)
            local = self._local(current.local_id)
            try:
                with self._transaction():
                    state = "done" if current.outcome == "applied" else "cancelled"
                    changed = self._db.execute(
                        "UPDATE operation SET state=? WHERE token=? AND binding_id=? "
                        "AND state='inflight' AND local=? AND remote=?",
                        (state, current.token, binding_id, self._digest(local), old_remote),
                    ).rowcount
                    if changed != 1:
                        raise SyncError("The uncertain operation changed; review it again.")
                    if current.outcome == "applied":
                        changed = self._db.execute(
                            "UPDATE binding SET subject=?, remote=?, local_other=? "
                            "WHERE id=? AND remote=?",
                            (self._digest(local["title"]), self._digest(self._remote_data(current.remote)),
                             self._digest(self._other(local)), binding_id, old_remote),
                        ).rowcount
                        if changed != 1:
                            raise SyncError("The binding changed; review it again.")
            except sqlite3.Error:
                raise SyncError("The resolution could not be saved.") from None
        finally:
            self.store._db.rollback()

    def apply(self, preview, *, zone, confirmed=False):
        """Apply one confirmed conditional subject/time update; never automatically retry."""
        if not isinstance(preview, UpdatePreview) or confirmed is not True:
            raise SyncError("Review and confirm the update preview first.")
        # Lock the same SQLite connection used by CalendarStore before the
        # final read, so other connections cannot edit the local event mid-write.
        try:
            self.store._db.execute("BEGIN IMMEDIATE")
        except sqlite3.Error:
            raise SyncError("The local calendar could not be locked safely.") from None
        try:
            return self._apply_locked(preview, zone=zone)
        finally:
            self.store._db.rollback()

    def _apply_locked(self, preview, *, zone):
        try:
            account = self._account()
            binding_id, other, subject, remote_hash = self._binding(
                account, preview.local_id, preview.remote_id, zone)
            if account != preview.account_id:
                raise SyncError("The preview belongs to another account.")
            local = self._local(preview.local_id)
            remote = self._remote(preview.remote_id, account)
            old_start, old_end = self._remote_times(remote)
            new_start, new_end = self._times(local, zone)
            if (self._digest(self._baseline_other(local, remote, zone)) != other
                    or self._digest(remote.subject) != subject
                    or self._digest(self._remote_data(remote)) != remote_hash
                    or local["title"] != preview.new_subject or remote.subject != preview.old_subject
                    or zone != preview.zone
                    or (old_start, old_end, new_start, new_end) !=
                    (preview.old_start, preview.old_end, preview.new_start, preview.new_end)
                    or (local["title"] == remote.subject
                        and (old_start, old_end) == (new_start, new_end))):
                raise SyncError("The preview is stale; no update was sent.")
            with self._transaction():
                changed = self._db.execute(
                    "UPDATE operation SET state='inflight' WHERE token=? AND binding_id=? "
                    "AND state='ready' AND local=? AND remote=? AND new_subject=?",
                    (preview.token, binding_id, self._digest(local), remote_hash,
                     self._digest(preview.new_subject)),
                ).rowcount
                if changed != 1:
                    raise SyncError("The preview is unavailable or already used.")
            # From this durable point onward, every failure is treated as uncertain.
            try:
                changes = {}
                if preview.new_subject != remote.subject:
                    changes["subject"] = preview.new_subject
                if (new_start, new_end) != (old_start, old_end):
                    changes.update(start=new_start, end=new_end)
                self.client.update_event(remote, **changes, confirmed_preview=True,
                                         confirmed_invitations=True)
                after = self._remote(preview.remote_id, account)
                if (self._account() != account or self._local(preview.local_id) != local
                        or after.subject != preview.new_subject
                        or self._remote_times(after) != (new_start, new_end)
                        or self._remote_fixed(after) != self._remote_fixed(remote)
                        or after.etag == remote.etag):
                    raise SyncError("The update could not be verified.")
                with self._transaction():
                    self._db.execute("UPDATE binding SET subject=?, remote=?, local_other=? WHERE id=?",
                                     (self._digest(after.subject),
                                      self._digest(self._remote_data(after)),
                                      self._digest(self._other(local)), binding_id))
                    if self._db.execute(
                        "UPDATE operation SET state='done' WHERE token=? AND state='inflight'",
                        (preview.token,),
                    ).rowcount != 1:
                        raise SyncError("The journal operation changed.")
            except Exception:  # noqa: BLE001 - every post-dispatch failure is uncertain
                raise SyncError("The update may have succeeded; manual investigation is required. "
                                "This binding is blocked and must not be retried.") from None
        except sqlite3.Error:
            raise SyncError("The sync journal failed; no automatic retry is safe.") from None
