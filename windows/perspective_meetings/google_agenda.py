"""Persistent, explicitly enrolled Google account for a combined agenda.

All network operations are blocking and must run on a worker thread. The record
contains a desktop client secret and OAuth tokens, encrypted to the current
Windows user by DPAPI. Event dictionaries are sensitive and must not be logged.
"""

import contextlib
import os
import secrets
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from .google_auth import (
    READ_ONLY_SCOPE_NOTICE,
    SCOPE_NOTICE,
    GoogleAuthorization,
    WindowsTokenCache,
    _post,
    _verify_identity,
)
from .google_calendar import (
    GoogleCalendar,
    GoogleConflict,
    GoogleUnsupportedEvent,
    _request,
)

_PATH_LOCKS = {}
_PATH_LOCKS_GUARD = threading.Lock()
_MAX_RANGE = timedelta(days=366)
_WRITABLE = frozenset({"owner", "writer", "writerWithoutPrivateAccess"})
READ_CONSENT_NOTICE = READ_ONLY_SCOPE_NOTICE
WRITE_SCOPE_NOTICE = SCOPE_NOTICE + (
    " Editing or deleting events can affect guests and send notifications, "
    "even when notifications are disabled."
)


class GoogleAgendaError(Exception):
    """Safe-to-display enrollment or connection state error."""


class _MemoryCache:
    def __init__(self):
        self.value = None

    def load(self):
        return None if self.value is None else dict(self.value)

    def save(self, data):
        self.value = dict(data)


@contextlib.contextmanager
def _lock_file(path):
    """Serialize account operations in this process and across Windows processes."""
    normalized = os.path.normcase(os.path.abspath(os.fspath(path)))
    with _PATH_LOCKS_GUARD:
        lock = _PATH_LOCKS.setdefault(normalized, threading.Lock())
    if not lock.acquire(timeout=15):
        raise GoogleAgendaError("This Google account is busy. Try again.")
    stream = None
    acquired = False
    try:
        if os.name != "nt":
            raise GoogleAgendaError("Windows user-bound account storage is required.")
        import msvcrt

        lock_path = Path(normalized + ".lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        stream = lock_path.open("a+b")
        stream.seek(0, os.SEEK_END)
        if stream.tell() == 0:
            stream.write(b"\0")
            stream.flush()
        deadline = time.monotonic() + 15
        while True:
            try:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                acquired = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise GoogleAgendaError("This Google account is busy. Try again.") from None
                time.sleep(0.05)
        yield
    finally:
        if stream is not None:
            if acquired:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            stream.close()
        lock.release()


def _date_range(start, end):
    def parse(value):
        if not isinstance(value, str) or len(value) > 64:
            raise ValueError()
        instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if instant.tzinfo is None or instant.utcoffset() is None:
            raise ValueError()
        return instant

    try:
        begin, finish = parse(start), parse(end)
        if not timedelta(0) < finish - begin <= _MAX_RANGE:
            raise ValueError()
    except (ValueError, TypeError, OverflowError):
        raise ValueError("Choose a date range with time zones, no longer than 366 days.") from None


class GoogleEnrollment:
    """Temporary authorized session; credentials are not persisted until selection."""

    def __init__(self, path, auth, cache, calendars, write_access, request, post, lock_factory):
        self._path = Path(path)
        self._auth = auth
        self._cache = cache
        self._calendars = calendars
        self._write_access = write_access
        self._request = request
        self._post = post
        self._lock_factory = lock_factory
        self._used = False

    @property
    def calendars(self):
        """Return calendar metadata; treat names and IDs as private."""
        return tuple(dict(item) for item in self._calendars)

    def select(self, calendar_id, *, confirmed, replace_existing=False):
        """Persist the chosen account and calendar after explicit confirmation."""
        if confirmed is not True:
            raise ValueError("Confirm the Google account and calendar before saving.")
        if self._used:
            raise GoogleAgendaError("This Google enrollment is no longer available.")
        matches = [item for item in self._calendars if item.get("id") == calendar_id]
        if len(matches) != 1:
            raise GoogleAgendaError("Select an available Google calendar.")
        if self._write_access and matches[0].get("accessRole") not in _WRITABLE:
            raise GoogleAgendaError("Choose a writable calendar or connect with read-only access.")
        credentials = self._cache.load()
        if not credentials:
            raise GoogleAgendaError("Google sign-in expired. Start again.")
        credentials.update({
            "client_secret": self._auth.client_secret,
            "calendar_id": calendar_id,
            "calendar_name": (matches[0].get("summary")
                              if isinstance(matches[0].get("summary"), str) else "")[:1000],
            "write_access": self._write_access,
            "binding": secrets.token_hex(24),
            "format_version": 1,
        })
        with self._lock_factory(self._path):
            cache = WindowsTokenCache(self._path)
            if self._path.exists():
                existing = cache.load()
                GoogleAgenda._validate(existing)
                if existing.get("pending_write"):
                    raise GoogleAgendaError("Review the pending Google write before replacing this connection.")
                if replace_existing is not True:
                    raise GoogleAgendaError("This connection already exists. Confirm replacing it.")
            cache.save(credentials)
        self._used = True
        return GoogleAgenda(
            self._path, credentials["binding"], credentials["subject"], calendar_id,
            credentials["calendar_name"], self._write_access, self._request, self._post, self._lock_factory)


def authorize_google(path, client_id, client_secret, *, consent, write_access=False, write_consent=False,
                     browser_open=None, cancel_event=None, post=_post,
                     verify_identity=_verify_identity, request=_request, lock_factory=_lock_file):
    """Interactively sign in, then return an enrollment for explicit calendar selection.

    Read-only requests event/list read scopes and OpenID. Write mode requests
    event read/write across all writable calendars, list read and OpenID;
    disclose this broad grant before obtaining consent. Nothing is persisted
    until ``enrollment.select(..., confirmed=True)``.
    """
    if consent is not True or type(write_access) is not bool:
        raise ValueError("Explicit Google permission and access mode are required.")
    if write_access and write_consent is not True:
        raise ValueError("Explicit consent to Google's calendar write scope is required.")
    cache = _MemoryCache()
    auth = GoogleAuthorization(client_id, client_secret, cache, post=post,
                               verify_identity=verify_identity, read_only=not write_access)
    options = {"consent": True, "cancel_event": cancel_event}
    if browser_open is not None:
        options["browser_open"] = browser_open
    auth.connect(**options)
    client = GoogleCalendar(auth, "primary", read_only=not write_access,
                            two_way_enabled=write_access, request=request, cancel_event=cancel_event)
    calendars = client.list_calendars()
    return GoogleEnrollment(path, auth, cache, calendars, write_access, request, post, lock_factory)


class GoogleAgenda:
    """Noninteractive account restoration and bounded raw event operations."""

    def __init__(self, path, binding, subject, calendar_id, calendar_name, write_access,
                 request, post, lock_factory):
        self._path = Path(path)
        self._binding = binding
        self._subject = subject
        self.calendar_id = calendar_id
        self.calendar_name = calendar_name
        self.write_access = write_access
        self._request = request
        self._post = post
        self._lock_factory = lock_factory

    @classmethod
    def restore(cls, path, *, request=_request, post=_post, lock_factory=_lock_file):
        """Restore without a browser or network request; call on explicit opt-in only."""
        with lock_factory(Path(path)):
            data = WindowsTokenCache(path).load()
            cls._validate(data)
            return cls(path, data["binding"], data["subject"], data["calendar_id"],
                       data["calendar_name"], data["write_access"], request, post, lock_factory)

    @property
    def account_subject(self):
        """Return the verified stable account identifier; treat it as private."""
        return self._subject

    @staticmethod
    def _validate(data):
        keys = ("client_id", "client_secret", "subject", "calendar_id", "binding", "refresh_token")
        if (not isinstance(data, dict) or data.get("format_version") != 1
                or type(data.get("write_access")) is not bool
                or not isinstance(data.get("calendar_name"), str)
                or any(not isinstance(data.get(key), str) or not data[key] or len(data[key]) > 16384
                       for key in keys)):
            raise GoogleAgendaError("The Google account is unavailable. Connect it again.")

    def _bound_data(self):
        cache = WindowsTokenCache(self._path)
        data = cache.load()
        self._validate(data)
        if (data["binding"] != self._binding or data["subject"] != self._subject
                or data["calendar_id"] != self.calendar_id or data["write_access"] != self.write_access):
            raise GoogleAgendaError("The Google account or selected calendar changed. Restore it again.")
        return cache, data

    def _client(self, cancel_event=None):
        cache, data = self._bound_data()
        auth = GoogleAuthorization(data["client_id"], data["client_secret"], cache,
                                   read_only=not self.write_access, post=self._post)
        return GoogleCalendar(auth, self.calendar_id, read_only=not self.write_access,
                              two_way_enabled=self.write_access, request=self._request,
                              cancel_event=cancel_event)

    def list_events(self, start, end, *, cancel_event=None):
        """Return raw expanded occurrences in a bounded RFC3339 range, no local conversions."""
        _date_range(start, end)
        with self._lock_factory(self._path):
            return self._client(cancel_event).occurrences(start, end)

    def get_event(self, event_id, *, cancel_event=None):
        """Return the raw event, including recurrence metadata if supplied by Google."""
        with self._lock_factory(self._path):
            return self._client(cancel_event).get_event(event_id)

    def update_event(self, event_id, etag, changes, *, calendar_confirmed,
                     notifications_confirmed, send_updates):
        """Patch supported fields with If-Match; conflicts/uncertain results are never retried."""
        if not self.write_access:
            raise GoogleAgendaError("This Google account was connected read-only.")
        with self._lock_factory(self._path):
            client = self._client()
            client._write_options(confirmed=calendar_confirmed, notifications_confirmed=notifications_confirmed,
                                  send_updates=send_updates)
            client._check_changes(changes)
            return self._write(
                "update", event_id, etag,
                lambda: client.update_event(event_id, etag, changes, confirmed=calendar_confirmed,
                                            notifications_confirmed=notifications_confirmed,
                                            send_updates=send_updates))

    def delete_event(self, event_id, etag, *, calendar_confirmed, delete_confirmed,
                     notifications_confirmed, send_updates):
        """Conditionally delete only after separate calendar, deletion and guest confirmation."""
        if not self.write_access:
            raise GoogleAgendaError("This Google account was connected read-only.")
        with self._lock_factory(self._path):
            if delete_confirmed is not True:
                raise ValueError("Confirm deletion separately before deleting this Google event.")
            client = self._client()
            client._write_options(confirmed=calendar_confirmed, notifications_confirmed=notifications_confirmed,
                                  send_updates=send_updates)
            return self._write(
                "delete", event_id, etag,
                lambda: client.delete_event(event_id, etag, confirmed=calendar_confirmed,
                                            delete_confirmed=delete_confirmed,
                                            notifications_confirmed=notifications_confirmed,
                                            send_updates=send_updates))

    def _write(self, operation, event_id, etag, action):
        from .google_calendar import _etag, _identifier

        _identifier(event_id)
        _etag(etag)
        cache, data = self._bound_data()
        if data.get("pending_write"):
            raise GoogleAgendaError("Review the previous uncertain Google write before another change.")
        data["pending_write"] = {"operation": operation, "event_id": event_id, "etag": etag}
        cache.save(data)
        try:
            result = action()
        except (GoogleConflict, GoogleUnsupportedEvent):
            cache, data = self._bound_data()
            data.pop("pending_write", None)
            cache.save(data)
            raise
        cache, data = self._bound_data()
        data.pop("pending_write", None)
        cache.save(data)
        return result

    def pending_write(self):
        """Return a sensitive uncertain-write marker, if any; never log it."""
        with self._lock_factory(self._path):
            _, data = self._bound_data()
            pending = data.get("pending_write")
            return dict(pending) if isinstance(pending, dict) else None

    def review_pending_write(self, event_id, *, reviewed, outcome):
        """After manual remote review, clear the marker; this never retries a write."""
        if reviewed is not True or outcome not in {"applied", "not_applied"}:
            raise ValueError("Review the Google event and confirm the outcome.")
        with self._lock_factory(self._path):
            cache, data = self._bound_data()
            pending = data.get("pending_write")
            if not isinstance(pending, dict) or pending.get("event_id") != event_id:
                raise GoogleAgendaError("The pending Google write no longer matches.")
            data.pop("pending_write")
            cache.save(data)

    def disconnect(self):
        """Remove local credentials only; does not revoke Google's server-side consent."""
        with self._lock_factory(self._path):
            data = WindowsTokenCache(self._path).load()
            self._validate(data)
            if data["binding"] != self._binding:
                raise GoogleAgendaError("The Google account changed. Restore it again.")
            if data.get("pending_write"):
                raise GoogleAgendaError("Review the pending Google write before disconnecting.")
            WindowsTokenCache(self._path).clear()
