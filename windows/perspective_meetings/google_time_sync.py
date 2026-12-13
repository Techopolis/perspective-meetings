"""Explicit two-way time synchronization for already-paired one-off events.

On the worker holding an ``open_title_sync`` session, construct
``GoogleTimeSync(session)``. After ``session.refresh()``, call
``preview_pair(local_id, zone=..., start_offset=..., end_offset=...)``.
Show the private result and call ``pair(local_id, preview=..., confirmed=True,
local_zone_confirmed=True)`` only when the chosen IANA zone is the local
calendar's system-local zone. Existing dates/times must represent identical
instants. Pairing never writes either event.

For later changes call ``preview(local_id, start_offset=..., end_offset=...)``
and explicitly confirm the returned snapshot with ``push`` or ``pull``,
each with ``local_zone_confirmed=True``.
``push(..., notifications_confirmed=True, send_updates=...)`` conditionally
patches only start/end. ``pull`` changes only local date/time fields.
``accept_matching`` explicitly resolves matching versions after review.
Use the parent session's ``pending_status`` and ``review_pending`` for
queued, conflicting or uncertain writes; no operation retries automatically.

IANA zone data must be installed. Offsets are required for each local endpoint
and checked against zone rules; nonexistent and ambiguous times fail because
the local calendar cannot retain a DST fold. Local events store no zone or fold,
so callers must confirm that the selected
zone remains the Windows system-local zone and explicitly choose offsets on
every preview. Changing the system zone or zone rules requires review.
Only timed, minute-precision one-off events whose local representation fits
the local calendar are supported. Links, reminder lead times, descriptions,
attendees and recurrence are not modified. A pull that changes the local date
or start time resets reminders to pending and clears snoozes. Title and time
baselines are independent, so a change to either may require review in the other.

All data and previews are private; the parent state database is unencrypted.
Serialize local UI edits with the worker. Google can change after the final GET
of a pull; a later refresh is needed to detect that race. No links are opened.
"""

import json
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .calendar_store import validate_event
from .google_calendar import GoogleConflict, GoogleUnsupportedEvent
from .google_local_sync import GoogleTitleSync, _offset
from .google_sync_store import GoogleSyncStateError, _encoded

_RFC3339 = re.compile(
    r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)\Z"
)


def _zone(name):
    if not isinstance(name, str) or not name or len(name) > 255:
        raise ValueError("Choose an IANA time zone.")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise GoogleUnsupportedEvent("The chosen IANA time zone data is unavailable.") from None


def _valid_offsets(naive, zone):
    offsets = set()
    for fold in (0, 1):
        candidate = naive.replace(tzinfo=zone, fold=fold)
        back = candidate.astimezone(timezone.utc).astimezone(zone)
        if back.replace(tzinfo=None) == naive and back.utcoffset() == candidate.utcoffset():
            offsets.add(candidate.utcoffset())
    return offsets


def _local_times(row, zone, start_offset, end_offset):
    start = datetime.fromisoformat(row["event_date"] + "T" + row["start_time"])
    end = datetime.fromisoformat(row["event_date"] + "T" + row["end_time"])
    if row["overnight"]:
        end += timedelta(days=1)

    def endpoint(naive, offset):
        expected = _offset(offset).utcoffset(None)
        offsets = _valid_offsets(naive, zone)
        if len(offsets) != 1 or expected not in offsets:
            raise GoogleUnsupportedEvent("The selected time or offset is invalid in that time zone.")
        return naive.replace(tzinfo=zone)

    start = endpoint(start, start_offset)
    end = endpoint(end, end_offset)
    if end.astimezone(timezone.utc) <= start.astimezone(timezone.utc):
        raise GoogleUnsupportedEvent("The selected end instant must follow the start instant.")
    return {"date": row["event_date"], "start": row["start_time"], "end": row["end_time"],
            "overnight": bool(row["overnight"]), "start_offset": start_offset,
            "end_offset": end_offset}


def _remote_times(event, zone):
    if event.get("endTimeUnspecified"):
        raise GoogleUnsupportedEvent("Events without a definite end cannot be synchronized.")
    converted = []
    for key in ("start", "end"):
        part = event.get(key)
        if (not isinstance(part, dict) or set(part) - {"dateTime", "timeZone"}
                or not isinstance(part.get("dateTime"), str)
                or not _RFC3339.fullmatch(part["dateTime"])
                or ("timeZone" in part and part["timeZone"] != zone.key)):
            raise GoogleUnsupportedEvent("These Google times or time zones are not supported.")
        try:
            original = datetime.fromisoformat(part["dateTime"].replace("Z", "+00:00"))
            in_zone = original.astimezone(zone)
        except (ValueError, OverflowError):
            raise GoogleUnsupportedEvent("These Google times are not supported.") from None
        if (in_zone.second or in_zone.microsecond
                or len(_valid_offsets(in_zone.replace(tzinfo=None), zone)) != 1
                or ("timeZone" in part and
                    (original.replace(tzinfo=None) != in_zone.replace(tzinfo=None)
                     or original.utcoffset() != in_zone.utcoffset()))):
            raise GoogleUnsupportedEvent("Google time precision or zone cannot be preserved locally.")
        converted.append(in_zone)
    start, end = converted
    if end.astimezone(timezone.utc) <= start.astimezone(timezone.utc):
        raise GoogleUnsupportedEvent("The Google end instant must follow its start instant.")
    days = (end.date() - start.date()).days
    if days not in (0, 1):
        raise GoogleUnsupportedEvent("This event spans more than one local overnight.")
    date, start_time, end_time = start.date().isoformat(), start.strftime("%H:%M"), end.strftime("%H:%M")
    try:
        validate_event("event", date, start_time, end_time, bool(days))
    except ValueError:
        raise GoogleUnsupportedEvent("The Google event cannot be represented in the local calendar.") from None
    offsets = []
    for instant in converted:
        offset = instant.strftime("%z")
        if len(offset) != 5:
            raise GoogleUnsupportedEvent("Sub-minute time-zone offsets are not supported.")
        offsets.append(offset[:3] + ":" + offset[3:])
    return {"date": date, "start": start_time, "end": end_time,
            "overnight": bool(days), "start_offset": offsets[0], "end_offset": offsets[1]}


def _changes(local, remote):
    result = {}
    end_date = (datetime.fromisoformat(local["date"]) + timedelta(days=int(local["overnight"]))).date()
    for key, day, value, offset in (
        ("start", local["date"], local["start"], local["start_offset"]),
        ("end", end_date.isoformat(), local["end"], local["end_offset"]),
    ):
        part = {"dateTime": f"{day}T{value}:00{offset}"}
        if "timeZone" in remote[key]:
            part["timeZone"] = remote[key]["timeZone"]
        result[key] = part
    return result


class GoogleTimeSync:
    """Worker-scoped, explicitly enabled time synchronization."""

    def __init__(self, session):
        if not isinstance(session, GoogleTitleSync):
            raise TypeError("An open Google title-sync session is required.")
        self.session = session
        self.store = session.store
        self.db = session.db
        with self.store._transaction():
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS google_time_pairs "
                "(local_id TEXT PRIMARY KEY, remote_id TEXT NOT NULL UNIQUE, zone TEXT NOT NULL, "
                "base_local TEXT NOT NULL, base_etag TEXT NOT NULL)"
            )

    def _values(self, local_id, zone_name, start_offset, end_offset):
        self.session._ready()
        pair = self.session._pair(local_id)
        local = self.session._local(local_id)
        remote = self.session._remote(pair["remote_id"])
        if local is None or remote is None:
            raise GoogleSyncStateError("An event is missing; refresh and review.")
        zone = _zone(zone_name)
        local_times = _local_times(local, zone, start_offset, end_offset)
        remote_times = _remote_times(remote, zone)
        pending = next((p for p in self.store.pending(self.session.account, self.session.calendar_id)
                        if p["event_id"] == pair["remote_id"]), None)
        return {"zone": zone_name, "local": local_times, "remote_times": remote_times,
                "remote_id": pair["remote_id"], "remote_etag": remote["etag"],
                "remote": remote, "pending": pending}

    def preview_pair(self, local_id, *, zone, start_offset, end_offset):
        """Preview a matching-time baseline for an existing explicit event pair."""
        if self.db.execute("SELECT 1 FROM google_time_pairs WHERE local_id=?", (local_id,)).fetchone():
            raise GoogleSyncStateError("Times are already paired.")
        return self._values(local_id, zone, start_offset, end_offset)

    def pair(self, local_id, *, preview, confirmed, local_zone_confirmed):
        """Confirm the chosen local zone and equal event instants without changing them."""
        if confirmed is not True or local_zone_confirmed is not True:
            raise ValueError("Confirm the events and the local calendar's system time zone.")
        if not isinstance(preview, dict) or not isinstance(preview.get("local"), dict):
            raise TypeError("Review the time-pair preview first.")
        with self.store._transaction():
            current = self.preview_pair(local_id, zone=preview.get("zone"),
                                        start_offset=preview["local"].get("start_offset"),
                                        end_offset=preview["local"].get("end_offset"))
            if current != preview or current["pending"] or current["local"] != current["remote_times"]:
                raise GoogleSyncStateError("The events changed or their times do not match; review again.")
            self.db.execute(
                "INSERT INTO google_time_pairs VALUES(?,?,?,?,?)",
                (local_id, current["remote_id"], current["zone"], _encoded(current["local"]),
                 current["remote_etag"]),
            )

    def preview(self, local_id, *, start_offset, end_offset):
        """Compare times against their durable baseline; return sensitive snapshots."""
        row = self.db.execute("SELECT * FROM google_time_pairs WHERE local_id=?", (local_id,)).fetchone()
        if not row:
            raise GoogleSyncStateError("Pair the event times first.")
        values = self._values(local_id, row["zone"], start_offset, end_offset)
        if values["remote_id"] != row["remote_id"]:
            raise GoogleSyncStateError("The paired Google event changed.")
        base = json.loads(row["base_local"])
        lc = values["local"] != base
        rc = values["remote_etag"] != row["base_etag"]
        values["base_local"], values["base_etag"] = base, row["base_etag"]
        values["state"] = ("pending" if values["pending"] else "conflict" if lc and rc
                           else "push" if lc else "pull" if rc else "unchanged")
        return values

    def _check(self, local_id, preview, required):
        if not isinstance(preview, dict) or not isinstance(preview.get("local"), dict):
            raise TypeError("Review the current time preview first.")
        current = self.preview(local_id, start_offset=preview["local"].get("start_offset"),
                               end_offset=preview["local"].get("end_offset"))
        if current != preview or current["state"] != required:
            raise GoogleSyncStateError("The event changed; refresh and review the current versions.")
        return current

    def push(self, local_id, *, preview, confirmed, local_zone_confirmed,
             notifications_confirmed, send_updates):
        """Conditionally patch reviewed start/end only, once, after durable staging."""
        if local_zone_confirmed is not True:
            raise ValueError("Confirm the local calendar's current system time zone.")
        self.session.sync.calendar._write_options(
            confirmed=confirmed, notifications_confirmed=notifications_confirmed, send_updates=send_updates)
        with self.store._transaction():
            current = self._check(local_id, preview, "push")
            changes = _changes(current["local"], current["remote"])
            self.session.sync.calendar._check_changes(changes)
            self.db.execute(
                "INSERT INTO google_sync_pending"
                "(account,calendar_id,event_id,operation,state,base_etag,base_body,changes) "
                "VALUES(?,?,?,'update','queued',?,?,?)",
                (self.session.account, self.session.calendar_id, current["remote_id"],
                 current["remote_etag"], _encoded(current["remote"]), _encoded(changes)),
            )
            self.store._bump(self.session.account, self.session.calendar_id)
        result = self.session.sync.send(current["remote_id"], confirmed=True,
                                        notifications_confirmed=notifications_confirmed,
                                        send_updates=send_updates)
        with self.store._transaction():
            try:
                after = self.preview(local_id, start_offset=current["local"]["start_offset"],
                                     end_offset=current["local"]["end_offset"])
            except (ValueError, GoogleUnsupportedEvent, GoogleSyncStateError):
                return result
            if (after["remote_etag"] == result.get("etag") and after["local"] == current["local"]
                    and after["remote_times"] == current["local"]
                    and after["base_etag"] == current["base_etag"] and not after["pending"]):
                self.db.execute(
                    "UPDATE google_time_pairs SET base_local=?,base_etag=? WHERE local_id=?",
                    (_encoded(after["local"]), after["remote_etag"], local_id),
                )
        return result

    def pull(self, local_id, *, preview, confirmed, local_zone_confirmed):
        """Apply times, reset affected reminders and advance the baseline atomically."""
        if confirmed is not True or local_zone_confirmed is not True:
            raise ValueError("Confirm the Google times and local calendar's current system time zone.")
        current = self._check(local_id, preview, "pull")
        live = self.session.sync.calendar.get_event(current["remote_id"])
        if (not isinstance(live, dict) or live.get("id") != current["remote_id"]
                or live.get("etag") != current["remote_etag"]):
            raise GoogleConflict("The Google event changed. Refresh and review.")
        from .google_local_sync import _supported_remote
        _supported_remote(live)
        if _remote_times(live, _zone(current["zone"])) != current["remote_times"]:
            raise GoogleConflict("The Google event changed. Refresh and review.")
        with self.store._transaction():
            current = self._check(local_id, preview, "pull")
            times = current["remote_times"]
            self.db.execute(
                "UPDATE local_calendar.events SET event_date=?,start_time=?,end_time=?,overnight=? WHERE id=?",
                (times["date"], times["start"], times["end"], int(times["overnight"]), local_id),
            )
            if (times["date"] != current["local"]["date"]
                    or times["start"] != current["local"]["start"]):
                self.db.execute(
                    "UPDATE local_calendar.reminders SET state='pending',snooze_until=NULL WHERE event_id=?",
                    (local_id,),
                )
            self.db.execute(
                "UPDATE google_time_pairs SET base_local=?,base_etag=? WHERE local_id=?",
                (_encoded(times), current["remote_etag"], local_id),
            )

    def accept_matching(self, local_id, *, preview, confirmed, local_zone_confirmed):
        """After explicit review, establish a baseline only for identical times."""
        if confirmed is not True or local_zone_confirmed is not True:
            raise ValueError("Confirm the matching times and local calendar's system time zone.")
        with self.store._transaction():
            if not isinstance(preview, dict) or not isinstance(preview.get("local"), dict):
                raise TypeError("Review the current time preview first.")
            current = self.preview(local_id, start_offset=preview["local"].get("start_offset"),
                                   end_offset=preview["local"].get("end_offset"))
            if (current != preview or current["state"] not in {"pull", "conflict"}
                    or current["local"] != current["remote_times"]):
                raise GoogleSyncStateError("The times or versions changed; review again.")
            self.db.execute(
                "UPDATE google_time_pairs SET base_local=?,base_etag=? WHERE local_id=?",
                (_encoded(current["local"]), current["remote_etag"], local_id),
            )
