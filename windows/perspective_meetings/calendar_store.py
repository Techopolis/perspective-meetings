"""Local-only SQLite storage for calendar events."""

import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from .library import validate_url

_APPLICATION_ID = 0x504D4341
_SCHEMA_VERSION = 4
_UNCHANGED = object()
_DATE_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}\Z")
_TIME_PATTERN = re.compile(r"\d{2}:\d{2}\Z")
_MAX_RECURRENCES = 366
_MAX_RECURRENCE_INTERVAL = 30


def validate_meeting_link(link):
    """Allow an empty link; preserve the complete supported URL without opening it."""
    if not isinstance(link, str):
        raise ValueError("Enter a supported meeting link or leave it empty.")  # noqa: TRY004
    link = link.strip()
    if link and not validate_url(link):
        raise ValueError("The meeting link is unsupported or invalid. Edit it or leave it empty.")
    return link


def calendar_database_path(database_path):
    """Return a separate calendar database path beside the meeting database."""
    path = Path(database_path)
    if str(database_path) == ":memory:":
        raise ValueError("A calendar database needs a file-backed meeting database path.")
    return path.with_name(f"{path.stem}.calendar.sqlite3")


def validate_event(title, event_date, start_time, end_time, overnight=False):
    """Validate an event's system-local wall date/times and optional next-day end."""
    if not isinstance(title, str) or not title.strip():
        raise ValueError("Enter an event title.")
    title = title.strip()
    if not isinstance(event_date, str) or not _DATE_PATTERN.fullmatch(event_date):
        raise ValueError("Enter a date in YYYY-MM-DD format.")
    try:
        date.fromisoformat(event_date)
    except ValueError as exc:
        raise ValueError("Enter a valid date in YYYY-MM-DD format.") from exc

    for label, value in (("start", start_time), ("end", end_time)):
        if not isinstance(value, str) or not _TIME_PATTERN.fullmatch(value):
            raise ValueError(f"Enter a {label} time in HH:MM format.")
        try:
            datetime.strptime(value, "%H:%M")
        except ValueError as exc:
            raise ValueError(f"Enter a valid {label} time in HH:MM format.") from exc
    if not isinstance(overnight, bool):
        raise TypeError("Choose whether the event ends the next day.")
    if (overnight and start_time <= end_time) or (not overnight and start_time >= end_time):
        raise ValueError(
            "For an overnight event, the end time must be earlier than the start time."
            if overnight else "The end time must be later than the start time."
        )
    if overnight and date.fromisoformat(event_date) == date.max:
        raise ValueError("An overnight event must end within the supported calendar.")
    return title, event_date, start_time, end_time


class CalendarStore:
    """A versioned, isolated SQLite store for local calendar events."""

    def __init__(self, database_path):
        self.path = calendar_database_path(database_path)
        try:
            self._db = sqlite3.connect(self.path)
            self._db.row_factory = sqlite3.Row
            self._db.execute("PRAGMA foreign_keys = ON")
            self._initialize()
        except sqlite3.Error as exc:
            if hasattr(self, "_db"):
                self._db.close()
            raise ValueError("The local calendar could not be opened or saved.") from exc
        except BaseException:
            if hasattr(self, "_db"):
                self._db.close()
            raise

    @contextmanager
    def _write(self):
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self._db.commit()
        except BaseException:
            self._db.rollback()
            raise

    def _initialize(self):
        version = self._db.execute("PRAGMA user_version").fetchone()[0]
        migrating = version in (1, 2)
        if migrating:
            self._db.execute("PRAGMA foreign_keys = OFF")
        try:
            with self._write():
                app_id = self._db.execute("PRAGMA application_id").fetchone()[0]
                objects = self._db.execute(
                    "SELECT name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
                ).fetchall()
                if version == 0 and app_id == 0 and not objects:
                    self._create_v3_schema()
                    self._db.execute(f"PRAGMA application_id = {_APPLICATION_ID}")
                    app_id = _APPLICATION_ID
                    version = 3
                if version not in (1, 2, 3, _SCHEMA_VERSION) or app_id != _APPLICATION_ID:
                    raise ValueError("The local calendar database has an unsupported schema.")
                self._db.execute(
                    "SELECT id, title, event_date, start_time, end_time FROM events LIMIT 0"
                )
                if version == 1:
                    self._db.execute(
                        """CREATE TABLE reminders (
                            id TEXT PRIMARY KEY,
                            event_id TEXT NOT NULL REFERENCES events(id) ON DELETE CASCADE,
                            lead_minutes INTEGER NOT NULL CHECK (lead_minutes >= 0),
                            state TEXT NOT NULL DEFAULT 'pending'
                                CHECK (state IN ('pending', 'dismissed', 'expired')),
                            snooze_until REAL,
                            time_zone TEXT NOT NULL DEFAULT 'system-local'
                        )"""
                    )
                    self._db.execute("CREATE INDEX reminders_by_event ON reminders(event_id)")
                    version = 2
                if version == 2:
                    self._migrate_v2_to_v3()
                    version = 3
                if version == 3:
                    self._db.execute(
                        "ALTER TABLE events ADD COLUMN meeting_link TEXT NOT NULL DEFAULT ''"
                    )
                    self._db.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
                self._db.execute(
                    "SELECT id, event_id, lead_minutes, state, snooze_until, time_zone "
                    "FROM reminders LIMIT 0"
                )
                self._db.execute("SELECT meeting_link FROM events LIMIT 0")
        finally:
            if migrating:
                self._db.execute("PRAGMA foreign_keys = ON")

    def _create_v3_schema(self):
        for statement in (
            """CREATE TABLE event_series (
                id TEXT PRIMARY KEY,
                frequency TEXT NOT NULL CHECK (frequency IN ('daily', 'weekly')),
                interval INTEGER NOT NULL CHECK (interval BETWEEN 1 AND 30),
                occurrence_count INTEGER NOT NULL CHECK (occurrence_count BETWEEN 2 AND 366),
                start_date TEXT NOT NULL
            )""",
            """CREATE TABLE events (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL CHECK (length(trim(title)) > 0),
                event_date TEXT NOT NULL,
                start_time TEXT NOT NULL,
                end_time TEXT NOT NULL,
                overnight INTEGER NOT NULL DEFAULT 0 CHECK (overnight IN (0, 1)),
                series_id TEXT REFERENCES event_series(id) ON DELETE CASCADE,
                occurrence_index INTEGER,
                CHECK (length(event_date) = 10),
                CHECK (length(start_time) = 5),
                CHECK (length(end_time) = 5),
                CHECK ((overnight = 0 AND start_time < end_time) OR
                       (overnight = 1 AND start_time > end_time)),
                CHECK ((series_id IS NULL AND occurrence_index IS NULL) OR
                       (series_id IS NOT NULL AND occurrence_index BETWEEN 1 AND 366))
            )""",
            "CREATE INDEX events_by_date_time ON events(event_date, start_time, end_time, title)",
            "CREATE INDEX events_by_series ON events(series_id, occurrence_index)",
            (
                "CREATE UNIQUE INDEX events_unique_series_occurrence "
                "ON events(series_id, occurrence_index) WHERE series_id IS NOT NULL"
            ),
            """CREATE TABLE reminders (
                id TEXT PRIMARY KEY,
                event_id TEXT NOT NULL REFERENCES events(id) ON DELETE CASCADE,
                lead_minutes INTEGER NOT NULL CHECK (lead_minutes >= 0),
                state TEXT NOT NULL DEFAULT 'pending'
                    CHECK (state IN ('pending', 'dismissed', 'expired')),
                snooze_until REAL,
                time_zone TEXT NOT NULL DEFAULT 'system-local'
            )""",
            "CREATE INDEX reminders_by_event ON reminders(event_id)",
        ):
            self._db.execute(statement)

    def _migrate_v2_to_v3(self):
        self._db.execute(
            """CREATE TABLE event_series (
                id TEXT PRIMARY KEY,
                frequency TEXT NOT NULL CHECK (frequency IN ('daily', 'weekly')),
                interval INTEGER NOT NULL CHECK (interval BETWEEN 1 AND 30),
                occurrence_count INTEGER NOT NULL CHECK (occurrence_count BETWEEN 2 AND 366),
                start_date TEXT NOT NULL
            )"""
        )
        self._db.execute(
            """CREATE TABLE events_v3 (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL CHECK (length(trim(title)) > 0),
                event_date TEXT NOT NULL,
                start_time TEXT NOT NULL,
                end_time TEXT NOT NULL,
                overnight INTEGER NOT NULL DEFAULT 0 CHECK (overnight IN (0, 1)),
                series_id TEXT REFERENCES event_series(id) ON DELETE CASCADE,
                occurrence_index INTEGER,
                CHECK (length(event_date) = 10),
                CHECK (length(start_time) = 5),
                CHECK (length(end_time) = 5),
                CHECK ((overnight = 0 AND start_time < end_time) OR
                       (overnight = 1 AND start_time > end_time)),
                CHECK ((series_id IS NULL AND occurrence_index IS NULL) OR
                       (series_id IS NOT NULL AND occurrence_index BETWEEN 1 AND 366))
            )"""
        )
        self._db.execute(
            """INSERT INTO events_v3
               (id, title, event_date, start_time, end_time, overnight)
               SELECT id, title, event_date, start_time, end_time, 0 FROM events"""
        )
        self._db.execute("DROP TABLE events")
        self._db.execute("ALTER TABLE events_v3 RENAME TO events")
        self._db.execute(
            "CREATE INDEX events_by_date_time ON events(event_date, start_time, end_time, title)"
        )
        self._db.execute(
            "CREATE INDEX events_by_series ON events(series_id, occurrence_index)"
        )
        self._db.execute(
            "CREATE UNIQUE INDEX events_unique_series_occurrence "
            "ON events(series_id, occurrence_index) WHERE series_id IS NOT NULL"
        )
        self._db.execute("PRAGMA user_version = 3")

    @staticmethod
    def _event(row):
        event = {
            "id": row["id"],
            "title": row["title"],
            "date": row["event_date"],
            "start": row["start_time"],
            "end": row["end_time"],
            "overnight": bool(row["overnight"]),
            "series_id": row["series_id"],
            "occurrence_index": row["occurrence_index"],
            "meeting_link": row["meeting_link"],
        }
        event["recurrence_frequency"] = row["frequency"]
        event["recurrence_interval"] = row["interval"]
        event["occurrence_count"] = row["occurrence_count"]
        return event

    @staticmethod
    def _event_select():
        return """SELECT e.id, e.title, e.event_date, e.start_time, e.end_time, e.overnight,
                         e.series_id, e.occurrence_index, s.frequency, s.interval,
                         s.occurrence_count, e.meeting_link
                  FROM events e LEFT JOIN event_series s ON s.id = e.series_id"""

    def get_event(self, event_id):
        """Read current saved event details, including the link, by stable identity."""
        row = self._db.execute(
            self._event_select() + " WHERE e.id = ?", (event_id,)
        ).fetchone()
        if row is None:
            raise ValueError("That calendar event no longer exists.")
        return self._event(row)

    def list_events(self, event_date):
        if not isinstance(event_date, str) or not _DATE_PATTERN.fullmatch(event_date):
            raise ValueError("Enter a date in YYYY-MM-DD format.")
        try:
            date.fromisoformat(event_date)
        except ValueError as exc:
            raise ValueError("Enter a valid date in YYYY-MM-DD format.") from exc
        rows = self._db.execute(
            self._event_select() + """ WHERE e.event_date = ?
               ORDER BY e.start_time, e.end_time, e.title, e.id""",
            (event_date,),
        ).fetchall()
        return [self._event(row) for row in rows]

    def list_events_range(self, start_date, end_date=None):
        """Return events from start_date through end_date, inclusive; None means no end."""
        for value in (start_date, end_date):
            if value is not None:
                try:
                    if not _DATE_PATTERN.fullmatch(value) or date.fromisoformat(value).isoformat() != value:
                        raise ValueError
                except (ValueError, TypeError):
                    raise ValueError("Enter a valid date in YYYY-MM-DD format.") from None
        if end_date is not None and end_date < start_date:
            raise ValueError("The end date must not precede the start date.")
        rows = self._db.execute(
            self._event_select() + """ WHERE e.event_date >= ?
               AND (? IS NULL OR e.event_date <= ?)
               ORDER BY e.event_date, e.start_time, e.end_time, e.title, e.id""",
            (start_date, end_date, end_date),
        ).fetchall()
        return [self._event(row) for row in rows]

    def iter_recurring_events(self, start_date=None, end_date=None):
        """Stream stored recurring occurrences, optionally within inclusive ISO dates."""
        for value in (start_date, end_date):
            if value is not None:
                try:
                    if not _DATE_PATTERN.fullmatch(value) or date.fromisoformat(value).isoformat() != value:
                        raise ValueError
                except (ValueError, TypeError):
                    raise ValueError("Enter a valid date in YYYY-MM-DD format.") from None
        if start_date is not None and end_date is not None and end_date < start_date:
            raise ValueError("The end date must not precede the start date.")
        cursor = self._db.execute(
            self._event_select() + """ WHERE e.series_id IS NOT NULL
               AND (? IS NULL OR e.event_date >= ?) AND (? IS NULL OR e.event_date <= ?)
               ORDER BY e.event_date, e.start_time, e.id""",
            (start_date, start_date, end_date, end_date),
        )
        for row in cursor:
            yield self._event(row)

    @staticmethod
    def _validate_lead(lead_minutes):
        if isinstance(lead_minutes, bool) or not isinstance(lead_minutes, int) or not 0 <= lead_minutes <= 525600:
            raise ValueError("Enter a reminder lead time from 0 to 525600 minutes.")

    def _insert_reminder(self, event_id, lead_minutes):
        self._validate_lead(lead_minutes)
        reminder_id = str(uuid4())
        self._db.execute(
            "INSERT INTO reminders(id, event_id, lead_minutes) VALUES (?, ?, ?)",
            (reminder_id, event_id, lead_minutes),
        )
        return reminder_id

    def add_event(
        self, title, event_date, start_time, end_time, reminder_minutes=None,
        *, overnight=False, recurrence_frequency=None, recurrence_interval=1,
        occurrence_count=1, meeting_link="",
    ):
        title, event_date, start_time, end_time = validate_event(
            title, event_date, start_time, end_time, overnight
        )
        meeting_link = validate_meeting_link(meeting_link)
        if reminder_minutes is not None:
            self._validate_lead(reminder_minutes)
        first_date = date.fromisoformat(event_date)
        dates = [first_date]
        if recurrence_frequency is None:
            if (isinstance(occurrence_count, bool) or
                    not isinstance(occurrence_count, int) or occurrence_count != 1 or
                    isinstance(recurrence_interval, bool) or
                    not isinstance(recurrence_interval, int) or recurrence_interval != 1):
                raise ValueError("Choose a daily or weekly recurrence for repeated events.")
        else:
            if recurrence_frequency not in ("daily", "weekly"):
                raise ValueError("Choose no recurrence, daily, or weekly.")
            if (isinstance(recurrence_interval, bool) or
                    not isinstance(recurrence_interval, int) or
                    not 1 <= recurrence_interval <= _MAX_RECURRENCE_INTERVAL):
                raise ValueError("The recurrence interval must be from 1 to 30.")
            if (isinstance(occurrence_count, bool) or
                    not isinstance(occurrence_count, int) or
                    not 2 <= occurrence_count <= _MAX_RECURRENCES):
                raise ValueError("A recurring series must contain from 2 to 366 events.")
            days = recurrence_interval * (7 if recurrence_frequency == "weekly" else 1)
            try:
                dates = [first_date + timedelta(days=days * index)
                         for index in range(occurrence_count)]
            except OverflowError as exc:
                raise ValueError("The recurrence extends beyond the supported calendar.") from exc
        event_id = str(uuid4())
        series_id = str(uuid4()) if recurrence_frequency else None
        with self._write():
            if series_id:
                self._db.execute(
                    """INSERT INTO event_series
                       (id, frequency, interval, occurrence_count, start_date)
                       VALUES (?, ?, ?, ?, ?)""",
                    (series_id, recurrence_frequency, recurrence_interval,
                     occurrence_count, event_date),
                )
            for index, occurrence_date in enumerate(dates, 1):
                current_id = event_id if index == 1 else str(uuid4())
                self._db.execute(
                    """INSERT INTO events
                       (id, title, event_date, start_time, end_time, overnight,
                        series_id, occurrence_index, meeting_link)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (current_id, title, occurrence_date.isoformat(), start_time, end_time,
                     int(overnight), series_id, index if series_id else None, meeting_link),
                )
                if reminder_minutes is not None:
                    self._insert_reminder(current_id, reminder_minutes)
        return event_id

    def edit_event(self, event_id, title, event_date, start_time, end_time,
                   reminder_minutes=_UNCHANGED, *, overnight=False, meeting_link=_UNCHANGED):
        title, event_date, start_time, end_time = validate_event(
            title, event_date, start_time, end_time, overnight
        )
        if reminder_minutes is not _UNCHANGED and reminder_minutes is not None:
            self._validate_lead(reminder_minutes)
        if meeting_link is not _UNCHANGED:
            meeting_link = validate_meeting_link(meeting_link)
        with self._write():
            old = self._db.execute(
                "SELECT event_date, start_time FROM events WHERE id = ?", (event_id,)
            ).fetchone()
            cursor = self._db.execute(
                """UPDATE events SET title = ?, event_date = ?, start_time = ?, end_time = ?,
                                     overnight = ?
                   WHERE id = ?""",
                (title, event_date, start_time, end_time, int(overnight), event_id),
            )
            if cursor.rowcount != 1:
                raise ValueError("That calendar event no longer exists.")
            if meeting_link is not _UNCHANGED:
                self._db.execute(
                    "UPDATE events SET meeting_link = ? WHERE id = ?", (meeting_link, event_id)
                )
            if old["event_date"] != event_date or old["start_time"] != start_time:
                self._db.execute(
                    "UPDATE reminders SET state = 'pending', snooze_until = NULL WHERE event_id = ?",
                    (event_id,),
                )
            if reminder_minutes is not _UNCHANGED:
                # The event editor manages one reminder; preserve other reminders.
                reminder = self._db.execute(
                    "SELECT id, lead_minutes FROM reminders WHERE event_id = ? ORDER BY rowid LIMIT 1",
                    (event_id,),
                ).fetchone()
                if reminder is not None and reminder_minutes is None:
                    self._db.execute("DELETE FROM reminders WHERE id = ?", (reminder["id"],))
                elif reminder is None and reminder_minutes is not None:
                    self._insert_reminder(event_id, reminder_minutes)
                elif reminder is not None and reminder["lead_minutes"] != reminder_minutes:
                    self._db.execute(
                        "UPDATE reminders SET lead_minutes = ?, state = 'pending', snooze_until = NULL WHERE id = ?",
                        (reminder_minutes, reminder["id"]),
                    )

    def edit_series(self, event_id, title, event_date, start_time, end_time,
                    reminder_minutes=_UNCHANGED, *, overnight=False, meeting_link=_UNCHANGED):
        """Apply changes to every remaining occurrence in the selected series."""
        title, event_date, start_time, end_time = validate_event(
            title, event_date, start_time, end_time, overnight
        )
        if reminder_minutes is not _UNCHANGED and reminder_minutes is not None:
            self._validate_lead(reminder_minutes)
        if meeting_link is not _UNCHANGED:
            meeting_link = validate_meeting_link(meeting_link)
        target_date = date.fromisoformat(event_date)
        with self._write():
            selected = self._db.execute(
                "SELECT series_id, event_date, occurrence_index FROM events WHERE id = ?",
                (event_id,),
            ).fetchone()
            if selected is None or selected["series_id"] is None:
                raise ValueError("That recurring series no longer exists.")
            events = self._db.execute(
                "SELECT id, event_date, start_time FROM events WHERE series_id = ?",
                (selected["series_id"],),
            ).fetchall()
            shift = (target_date - date.fromisoformat(selected["event_date"])).days
            series = self._db.execute(
                "SELECT start_date FROM event_series WHERE id = ?", (selected["series_id"],)
            ).fetchone()
            try:
                new_start = date.fromisoformat(series["start_date"]) + timedelta(days=shift)
            except OverflowError as exc:
                raise ValueError("The recurring series extends beyond the supported calendar.") from exc
            self._db.execute(
                "UPDATE event_series SET start_date = ? WHERE id = ?",
                (new_start.isoformat(), selected["series_id"]),
            )
            for occurrence in events:
                try:
                    new_date = date.fromisoformat(occurrence["event_date"]) + timedelta(days=shift)
                except OverflowError as exc:
                    raise ValueError("The recurring series extends beyond the supported calendar.") from exc
                self._db.execute(
                    """UPDATE events SET title = ?, event_date = ?, start_time = ?,
                                         end_time = ?, overnight = ?
                       WHERE id = ?""",
                    (title, new_date.isoformat(), start_time, end_time, int(overnight),
                     occurrence["id"]),
                )
                if (occurrence["event_date"] != new_date.isoformat() or
                        occurrence["start_time"] != start_time):
                    self._db.execute(
                        "UPDATE reminders SET state = 'pending', snooze_until = NULL WHERE event_id = ?",
                        (occurrence["id"],),
                    )
                self._sync_first_reminder(occurrence["id"], reminder_minutes)
            if meeting_link is not _UNCHANGED:
                self._db.execute(
                    "UPDATE events SET meeting_link = ? WHERE series_id = ?",
                    (meeting_link, selected["series_id"]),
                )

    def _sync_first_reminder(self, event_id, reminder_minutes):
        if reminder_minutes is _UNCHANGED:
            return
        reminder = self._db.execute(
            "SELECT id, lead_minutes FROM reminders WHERE event_id = ? ORDER BY rowid LIMIT 1",
            (event_id,),
        ).fetchone()
        if reminder is not None and reminder_minutes is None:
            self._db.execute("DELETE FROM reminders WHERE id = ?", (reminder["id"],))
        elif reminder is None and reminder_minutes is not None:
            self._insert_reminder(event_id, reminder_minutes)
        elif reminder is not None and reminder["lead_minutes"] != reminder_minutes:
            self._db.execute(
                "UPDATE reminders SET lead_minutes = ?, state = 'pending', snooze_until = NULL WHERE id = ?",
                (reminder_minutes, reminder["id"]),
            )

    def add_reminder(self, event_id, lead_minutes):
        self._validate_lead(lead_minutes)
        with self._write():
            if not self._db.execute("SELECT 1 FROM events WHERE id = ?", (event_id,)).fetchone():
                raise ValueError("That calendar event no longer exists.")
            return self._insert_reminder(event_id, lead_minutes)

    def edit_reminder(self, reminder_id, lead_minutes):
        self._validate_lead(lead_minutes)
        with self._write():
            cursor = self._db.execute(
                "UPDATE reminders SET lead_minutes = ?, state = 'pending', snooze_until = NULL "
                "WHERE id = ?", (lead_minutes, reminder_id),
            )
            if cursor.rowcount != 1:
                raise ValueError("That reminder no longer exists.")

    def delete_reminder(self, reminder_id):
        with self._write():
            cursor = self._db.execute("DELETE FROM reminders WHERE id = ?", (reminder_id,))
            if cursor.rowcount != 1:
                raise ValueError("That reminder no longer exists.")

    def list_reminders(self, event_id=None):
        rows = self._db.execute(
            """SELECT r.id, r.event_id, r.lead_minutes, r.state, r.snooze_until, r.time_zone,
                      e.title, e.event_date AS date, e.start_time AS start, e.end_time AS end,
                      e.overnight
               FROM reminders r JOIN events e ON e.id = r.event_id
               WHERE (? IS NULL OR r.event_id = ?)
               ORDER BY e.event_date, e.start_time, r.lead_minutes DESC, r.rowid""",
            (event_id, event_id),
        ).fetchall()
        return [dict(row) for row in rows]

    def set_reminder_state(self, reminder_id, state, snooze_until=None):
        if state not in ("pending", "dismissed", "expired"):
            raise ValueError("Invalid reminder state.")
        if snooze_until is not None and (state != "pending" or
                                          not isinstance(snooze_until, (int, float))):
            raise ValueError("Invalid snooze time.")
        with self._write():
            cursor = self._db.execute(
                "UPDATE reminders SET state = ?, snooze_until = ? WHERE id = ?",
                (state, snooze_until, reminder_id),
            )
            if cursor.rowcount != 1:
                raise ValueError("That reminder no longer exists.")

    def delete_event(self, event_id):
        with self._write():
            row = self._db.execute(
                "SELECT series_id FROM events WHERE id = ?", (event_id,)
            ).fetchone()
            cursor = self._db.execute("DELETE FROM events WHERE id = ?", (event_id,))
            if cursor.rowcount != 1:
                raise ValueError("That calendar event no longer exists.")
            if row["series_id"] and not self._db.execute(
                "SELECT 1 FROM events WHERE series_id = ?", (row["series_id"],)
            ).fetchone():
                self._db.execute("DELETE FROM event_series WHERE id = ?", (row["series_id"],))

    def delete_series(self, event_id):
        with self._write():
            row = self._db.execute(
                "SELECT series_id FROM events WHERE id = ?", (event_id,)
            ).fetchone()
            if row is None or row["series_id"] is None:
                raise ValueError("That recurring series no longer exists.")
            self._db.execute("DELETE FROM event_series WHERE id = ?", (row["series_id"],))

    def backup_to(self, destination):
        """Snapshot calendar/reminders and complete private links, unencrypted; never overwrite."""
        destination = Path(destination)
        if destination.resolve() == self.path.resolve():
            raise ValueError("Choose a different file for the calendar backup.")
        created = False
        try:
            with destination.open("xb"):
                created = True
            with sqlite3.connect(destination) as backup:
                self._db.backup(backup)
        except BaseException:
            if created:
                destination.unlink(missing_ok=True)
            raise

    def _checked_backup(self, source):
        source = Path(source)
        if source.resolve() == self.path.resolve():
            raise ValueError("Choose a separate calendar backup file.")
        connection = sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("The calendar backup failed its integrity check.")
            if (connection.execute("PRAGMA application_id").fetchone()[0] != _APPLICATION_ID or
                    connection.execute("PRAGMA user_version").fetchone()[0] not in (1, 2, 3, _SCHEMA_VERSION)):
                raise ValueError("The calendar backup has an unsupported schema.")
            if connection.execute("PRAGMA user_version").fetchone()[0] != _SCHEMA_VERSION:
                upgraded = sqlite3.connect(":memory:")
                try:
                    connection.backup(upgraded)
                    migrator = CalendarStore.__new__(CalendarStore)
                    migrator._db = upgraded
                    migrator._initialize()
                except BaseException:
                    upgraded.close()
                    raise
                connection.close()
                connection = upgraded
            expected = CalendarStore.__new__(CalendarStore)
            expected._db = sqlite3.connect(":memory:")
            try:
                expected._initialize()
                query = ("SELECT type, name, tbl_name, sql FROM sqlite_master "
                         "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name")
                def schema(db):
                    return [
                        (kind, name, table, re.sub(r"\s+", "", sql.replace('"', "")))
                        for kind, name, table, sql in db.execute(query)
                    ]
                if schema(connection) != schema(expected._db):
                    raise ValueError("The calendar backup has an unsupported schema.")
            finally:
                expected.close()
            if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise ValueError("The calendar backup has invalid reminder references.")
            for title, event_date, start, end, overnight, link in connection.execute(
                "SELECT title, event_date, start_time, end_time, overnight, meeting_link FROM events"
            ):
                validate_event(title, event_date, start, end, bool(overnight))
                validate_meeting_link(link)
            for frequency, interval, count in connection.execute(
                "SELECT frequency, interval, occurrence_count FROM event_series"
            ):
                if (frequency not in ("daily", "weekly") or
                        not 1 <= interval <= _MAX_RECURRENCE_INTERVAL or
                        not 2 <= count <= _MAX_RECURRENCES):
                    raise ValueError("The calendar backup has an invalid recurrence.")
            for series_id, start_date, expected_count in connection.execute(
                "SELECT id, start_date, occurrence_count FROM event_series"
            ):
                try:
                    if date.fromisoformat(start_date).isoformat() != start_date:
                        raise ValueError
                except ValueError:
                    raise ValueError("The calendar backup has an invalid recurrence date.") from None
                actual_count = connection.execute(
                    "SELECT count(*) FROM events WHERE series_id = ?", (series_id,)
                ).fetchone()[0]
                if actual_count < 1 or actual_count > expected_count:
                    raise ValueError("The calendar backup has an invalid recurrence occurrence count.")
            for lead, zone in connection.execute("SELECT lead_minutes, time_zone FROM reminders"):
                self._validate_lead(lead)
                if zone != "system-local":
                    raise ValueError("The calendar backup has an unsupported reminder time zone.")
            return connection
        except BaseException:
            connection.close()
            raise

    def validate_backup(self, source):
        self._checked_backup(source).close()

    def restore_from(self, source):
        """Validate and atomically replace this calendar, never the meeting library."""
        connection = self._checked_backup(source)
        try:
            connection.backup(self._db)
        finally:
            connection.close()

    def close(self):
        self._db.close()
