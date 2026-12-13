"""Explicit Google Calendar operations for integration by the desktop UI.

Callers must persist a complete sync result and its token in one transaction,
separately from local-only events. Never persist a token after a partial apply.
Remote event dictionaries are sensitive, untrusted data.
"""

import json
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from .google_auth import _NoRedirect

_BASE = "https://www.googleapis.com/calendar/v3"
_MAX_RESPONSE = 4 * 1024 * 1024
_MAX_ITEMS = 25000
_MAX_PAGES = 100
_MAX_TOKEN = 8192
_EDITABLE = frozenset({"summary", "description", "location", "start", "end"})
_SEND_UPDATES = frozenset({"all", "externalOnly", "none"})
NOTIFICATION_NOTICE = (
    "Changing or deleting this Google event can affect guests. Google may send "
    "notifications even when notifications are disabled. Choose a notification "
    "option and confirm separately before continuing."
)


class GoogleCalendarError(Exception):
    """A safe-to-display error without private server response content."""


class GoogleConflict(GoogleCalendarError):
    """Reload and compare the remote event with the user's unsaved edits."""


class GoogleSyncExpired(GoogleCalendarError):
    """A complete resync is needed; retain local pending changes for review."""


class GoogleWriteUncertain(GoogleCalendarError):
    """A write may have succeeded. Check the server before doing anything else."""


class GoogleUnsupportedEvent(GoogleCalendarError):
    """The operation cannot be performed without risking unsupported data."""


class _HttpError(Exception):
    def __init__(self, status):
        self.status = status


def _request(method, path, query, token, body=None, headers=None, timeout=15):
    url = _BASE + path
    if query:
        url += "?" + urllib.parse.urlencode(query)
    request_headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
    request_headers.update(headers or {})
    payload = None
    if body is not None:
        payload = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(payload) > _MAX_RESPONSE:
            raise GoogleCalendarError("The event is too large to send.")
        request_headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, payload, request_headers, method=method)
    try:
        with urllib.request.build_opener(_NoRedirect()).open(request, timeout=timeout) as response:
            content = response.read(_MAX_RESPONSE + 1)
            if len(content) > _MAX_RESPONSE:
                if method != "GET":
                    raise GoogleWriteUncertain(
                        "The change may have reached Google. Reload and compare before retrying."
                    )
                raise GoogleCalendarError("Google returned an oversized response.")
            if not content:
                return {}
            value = json.loads(content)
            if not isinstance(value, dict):
                raise TypeError()
            return value
    except urllib.error.HTTPError as exc:
        raise _HttpError(exc.code) from None
    except (OSError, ValueError, TypeError, UnicodeError):
        if method != "GET":
            raise GoogleWriteUncertain(
                "The change may have reached Google. Reload and compare before retrying."
            ) from None
        raise GoogleCalendarError("Google Calendar could not be reached or returned invalid data.") from None


def _identifier(value):
    if not isinstance(value, str) or not value or len(value) > 1024:
        raise ValueError("A valid Google calendar or event identifier is required.")
    return urllib.parse.quote(value, safe="")


def _token(value):
    if not isinstance(value, str) or not value or len(value) > _MAX_TOKEN:
        raise GoogleCalendarError("Google returned an invalid pagination or synchronization token.")
    return value


def _etag(value):
    if (not isinstance(value, str) or not value or len(value) > 1024
            or "\r" in value or "\n" in value or value == "*"):
        raise ValueError("An exact Google event version is required.")
    return value


@dataclass(frozen=True)
class SyncCursor:
    """A token bound to its calendar; discard on account or client change."""

    calendar_id: str
    token: str = field(repr=False)


@dataclass(frozen=True)
class SyncBatch:
    """Complete remote snapshot/delta; token is bound to the selected calendar."""

    calendar_id: str
    items: tuple = field(repr=False)
    cursor: SyncCursor = field(repr=False)
    full: bool
    previous_cursor: SyncCursor | None = field(default=None, repr=False)


class GoogleCalendar:
    """The caller selects a writable calendar and explicitly enables two-way use.

    Network methods are blocking and must run off the wx event thread. No method
    opens a meeting link. Event content and IDs must not be written to logs.
    """

    def __init__(self, authorization, calendar_id, *, two_way_enabled=False, read_only=False,
                 request=_request, cancel_event=None):
        _identifier(calendar_id)
        if read_only is not True and two_way_enabled is not True:
            raise ValueError("Explicit two-way synchronization consent is required.")
        if read_only is True and two_way_enabled is True:
            raise ValueError("Choose either read-only browsing or two-way synchronization.")
        self.read_only = read_only is True
        self.authorization = authorization
        self.account_subject = authorization.account_subject()
        self.calendar_id = calendar_id
        self._request = request
        self._cancel_event = cancel_event

    def _call(self, method, path, query=None, body=None, headers=None):
        if self.read_only and method != "GET":
            raise GoogleCalendarError("This Google connection is read-only.")
        if self._cancel_event and self._cancel_event.is_set():
            raise GoogleCalendarError("The Google operation was cancelled.")
        try:
            token = self.authorization.access_token(expected_subject=self.account_subject)
            if self._cancel_event and self._cancel_event.is_set():
                raise GoogleCalendarError("The Google operation was cancelled.")
            return self._request(method, path, query or {}, token,
                                 body=body, headers=headers)
        except _HttpError as exc:
            if exc.status == 412:
                raise GoogleConflict(
                    "This event changed on Google. Reload it and compare before choosing a resolution."
                ) from None
            if exc.status == 410 and method == "GET":
                raise GoogleSyncExpired(
                    "Google requires a full resync. Keep unsynced local edits for review."
                ) from None
            if method != "GET" and (exc.status >= 500 or exc.status in (408, 429)):
                raise GoogleWriteUncertain(
                    "The change may have reached Google. Reload and compare before retrying."
                ) from None
            if exc.status == 404:
                raise GoogleConflict("The event or calendar is no longer available. Reload and review.") from None
            raise GoogleCalendarError(
                "Google Calendar rejected the request. Check access and connection settings."
            ) from None

    def _pages(self, path, query, *, sync=False):
        items = []
        seen = set()
        for _ in range(_MAX_PAGES):
            page = self._call("GET", path, query)
            values = page.get("items", [])
            if not isinstance(values, list) or any(not isinstance(item, dict) for item in values):
                raise GoogleCalendarError("Google returned an invalid calendar response.")
            items.extend(values)
            if len(items) > _MAX_ITEMS:
                raise GoogleCalendarError("The calendar is too large to synchronize safely.")
            next_page = page.get("nextPageToken")
            if next_page:
                next_page = _token(next_page)
                if next_page in seen or page.get("nextSyncToken"):
                    raise GoogleCalendarError("Google returned inconsistent pagination.")
                seen.add(next_page)
                query = dict(query, pageToken=next_page)
            else:
                final = _token(page.get("nextSyncToken")) if sync else None
                return tuple(items), final
        raise GoogleCalendarError("Google returned too many calendar pages.")

    def list_writable_calendars(self):
        """Return writable calendar metadata for the user to select."""
        items, _ = self._pages("/users/me/calendarList", {
            "maxResults": 250, "minAccessRole": "writerWithoutPrivateAccess",
            "showHidden": "true",
        })
        return tuple(item for item in items if item.get("accessRole") in {
            "writerWithoutPrivateAccess", "writer", "owner",
        } and not item.get("deleted"))

    def list_calendars(self):
        """Return calendars with event-detail access, including read-only calendars."""
        items, _ = self._pages("/users/me/calendarList", {
            "maxResults": 250, "showHidden": "true",
        })
        return tuple(item for item in items if item.get("accessRole") in {
            "reader", "writerWithoutPrivateAccess", "writer", "owner",
        } and not item.get("deleted") and isinstance(item.get("id"), str) and item["id"])

    def sync(self, cursor=None):
        """Fetch all masters, exceptions and tombstones; no local changes are made."""
        query = {"maxResults": 250, "showDeleted": "true", "singleEvents": "false"}
        if cursor is not None:
            if not isinstance(cursor, SyncCursor) or cursor.calendar_id != self.calendar_id:
                raise ValueError("The sync cursor belongs to a different calendar.")
            query["syncToken"] = _token(cursor.token)
        path = "/calendars/" + _identifier(self.calendar_id) + "/events"
        items, next_token = self._pages(path, query, sync=True)
        return SyncBatch(self.calendar_id, items, SyncCursor(self.calendar_id, next_token),
                         cursor is None, cursor)

    def occurrences(self, time_min, time_max):
        """Fetch expanded occurrences for display, including recurring exceptions.

        Time bounds are RFC3339 timestamps supplied by the UI. This is a display
        query, not a synchronization baseline, and must not replace the raw sync.
        """
        if not all(isinstance(v, str) and len(v) <= 64 and
                   re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)", v)
                   for v in (time_min, time_max)):
            raise ValueError("Use RFC3339 dates with explicit time zones.")
        path = "/calendars/" + _identifier(self.calendar_id) + "/events"
        items, _ = self._pages(path, {
            "maxResults": 250, "singleEvents": "true", "timeMin": time_min,
            "timeMax": time_max, "showDeleted": "false", "orderBy": "startTime",
        })
        return items

    def get_event(self, event_id):
        return self._call("GET", self._event_path(event_id))

    def _event_path(self, event_id):
        return "/calendars/" + _identifier(self.calendar_id) + "/events/" + _identifier(event_id)

    def _write_options(self, *, confirmed, notifications_confirmed, send_updates):
        if self.read_only:
            raise GoogleCalendarError("This Google connection is read-only.")
        if (confirmed is not True or notifications_confirmed is not True
                or send_updates not in _SEND_UPDATES):
            raise ValueError("Confirm the calendar and guest notification consequences separately.")
        return {"sendUpdates": send_updates, "conferenceDataVersion": 1,
                "supportsAttachments": "true"}

    def _check_remote(self, event_id, etag):
        expected = _etag(etag)
        current = self.get_event(event_id)
        if current.get("etag") != expected:
            raise GoogleConflict("This event changed on Google. Reload and compare before choosing a resolution.")
        if (current.get("recurrence") or current.get("recurringEventId")
                or current.get("originalStartTime") or current.get("status") == "cancelled"
                or current.get("eventType", "default") != "default"):
            raise GoogleUnsupportedEvent(
                "Recurring, cancelled, and special Google events must be edited in Google Calendar."
            )
        return current

    @staticmethod
    def _check_changes(changes, *, create=False):
        if not isinstance(changes, dict) or not changes or not set(changes) <= _EDITABLE:
            raise GoogleUnsupportedEvent("Only event title, description, location, start and end can be changed.")
        if create and not {"summary", "start", "end"} <= set(changes):
            raise ValueError("A title, start, and end are required.")
        for key, value in changes.items():
            if key in {"start", "end"}:
                if (not isinstance(value, dict) or not set(value) <= {"date", "dateTime", "timeZone"}
                        or ("date" in value) == ("dateTime" in value)
                        or any(not isinstance(v, str) or not v or len(v) > 128 for v in value.values())):
                    raise ValueError("Event start and end must be Google date or dateTime objects.")
            elif not isinstance(value, str) or len(value) > 100000:
                raise ValueError("An event text field is invalid or too large.")

    def create_event(self, changes, *, confirmed, notifications_confirmed, send_updates, event_id=None):
        """Create a one-off event; on uncertainty inspect the generated ID before retrying."""
        query = self._write_options(confirmed=confirmed, notifications_confirmed=notifications_confirmed,
                                    send_updates=send_updates)
        self._check_changes(changes, create=True)
        if event_id is None:
            event_id = secrets.token_hex(16)
        if not isinstance(event_id, str) or not re.fullmatch(r"[0-9a-v]{5,1024}", event_id):
            raise ValueError("The event ID must use Google Calendar's base32hex alphabet.")
        body = dict(changes, id=event_id)
        try:
            return self._call("POST", "/calendars/" + _identifier(self.calendar_id) + "/events",
                              query, body)
        except GoogleWriteUncertain as exc:
            # The ID is needed for an explicit lookup, not for logging.
            exc.event_id = body["id"]
            raise

    def update_event(self, event_id, etag, changes, *, confirmed, notifications_confirmed, send_updates):
        query = self._write_options(confirmed=confirmed, notifications_confirmed=notifications_confirmed,
                                    send_updates=send_updates)
        self._check_changes(changes)
        self._check_remote(event_id, etag)
        return self._call("PATCH", self._event_path(event_id), query, changes,
                          {"If-Match": _etag(etag)})

    def delete_event(self, event_id, etag, *, confirmed, delete_confirmed,
                     notifications_confirmed, send_updates):
        if delete_confirmed is not True:
            raise ValueError("Confirm deletion separately before deleting this Google event.")
        query = self._write_options(confirmed=confirmed, notifications_confirmed=notifications_confirmed,
                                    send_updates=send_updates)
        self._check_remote(event_id, etag)
        return self._call("DELETE", self._event_path(event_id), query,
                          headers={"If-Match": _etag(etag)})
